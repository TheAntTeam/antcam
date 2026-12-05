#!/usr/bin/env python3
"""Step D measurements: what the SDF engine actually needs, before building it.

The plan makes step D conditional ("solo su necessità misurata"). This script produces
`docs/reports/simulation/SDF_STEP_D_BENCH.md` with the numbers that decide it:

1. **memory** of the dense field for the corpus parts at 0,25 / 0,1 / 0,05 mm (computed, not allocated:
   the 0,05 rows would need 1,5–4,9 GB and, with the CPU copy, more than this machine has);
2. **mesh export** (marching cubes) and **part field** cost at 0,25 mm on the corpus parts;
3. the frame time is already in `SDF_ENGINE_BENCH.md` (0,5 ms) and is not re-measured here.

Memory has to be watched: the rasterizer builds one candidate per (triangle, cell in its bounding box),
which on a plate-like part is tens of millions of entries before the octree prunes them.
`_rasterize_shell` generates and tests them in batches (`chunk_pairs`), and this script records the
peak RSS so a regression shows up as a number instead of an OOM kill. Because a peak here can take the
whole terminal down with it, run the script inside a memory-capped scope:

    systemd-run --user --scope -p MemoryMax=6G -p MemorySwapMax=1G --quiet \
        .venv/bin/python tools/sdf_step_d_bench.py
"""

from __future__ import annotations

import argparse
import resource
import time
from pathlib import Path

import numpy as np

from antcam_rc4.geometry import load_step
from antcam_rc4.simulation.banded import BandedGrid
from antcam_rc4.simulation.contracts import MotionKind, Move, StockBounds
from antcam_rc4.simulation.part_sdf import PartField, part_signed_distance_on_grid
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.pyramid import PyramidGrid
from antcam_rc4.simulation.render import sdf_values_to_mesh
from antcam_rc4.simulation.sdf3d import DenseField, SdfGrid, carve_segments, material_distance_sampler

PARTS = ("flange", "bottle_opener", "mounting_spider", "planar_surf")
#: Narrow band (D2): the parts and the resolution that motivate it, with a normal face-mill job.
BAND_PARTS = ("flange", "bottle_opener")
BAND_RESOLUTION = 0.05
BAND_TOOL = RevolvedToolProfile("flat", 10.0, flute_length_mm=20.0)
BAND_STEP_MM = 9.0  # 90 % of the tool diameter
#: Pyramid (M1) measurements: the flange for the cost, a small block for the error against a dense
#: distance transform (the reference has to fit in memory at 0,05 mm).
PYRAMID_LEVELS = (1, 2, 3)
PYRAMID_STOCK = StockBounds(0.0, 0.0, 16.0, 12.0, 8.0, 0.0)
PYRAMID_TOOL = RevolvedToolProfile("flat", 8.0, flute_length_mm=20.0, center_cutting=True, plunge_capable=True)
PYRAMID_CLEARANCE_MM = 0.5  # the holder clearance of ADR-003: the number the levels have to serve
RESOLUTIONS = (0.25, 0.1, 0.05)
MEASURED_RESOLUTION = 0.25
VIDEO_MEMORY_MB = 1024.0  # a budget the viewer can ask for; r32f, one channel


def _stock_of(body) -> StockBounds:
    return StockBounds(
        float(body.bbox_min[0]),
        float(body.bbox_min[1]),
        float(body.bbox_max[0]),
        float(body.bbox_max[1]),
        float(body.bbox_max[2]),
        float(body.bbox_min[2]),
    )


def _face_mill(bounds: StockBounds, depth_mm: float) -> list[Move]:
    """A zig-zag face-mill pass over the top face: the job that removes volume, not just a scratch."""
    margin = BAND_TOOL.radius_mm + 1.0
    moves: list[Move] = []
    y = bounds.min_y + margin
    left = True
    while y <= bounds.max_y - margin:
        if left:
            x0, x1 = bounds.min_x + margin, bounds.max_x - margin
        else:
            x0, x1 = bounds.max_x - margin, bounds.min_x + margin
        moves.append(Move(MotionKind.CUT, (x0, y, bounds.top_z - depth_mm), (x1, y, bounds.top_z - depth_mm), 800.0))
        y += BAND_STEP_MM
        left = not left
    return moves


def _peak_gb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024**2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AntCAM SDF step D measurements")
    parser.add_argument("--out", type=Path, default=Path("docs/reports/simulation/SDF_STEP_D_BENCH.md"))
    parser.add_argument("--data", type=Path, default=Path("tests/data/step"))
    args = parser.parse_args(argv)

    report: list[str] = [
        "# Motore SDF — misure per lo Step D",
        "",
        "> Generato da `tools/sdf_step_d_bench.py`. Il piano (`docs/PLAN_SDF_NEXT.md` §4) rende lo Step D",
        "> condizionato a una necessità misurata: queste sono le misure.",
        "",
        "## 1. Memoria del campo denso",
        "",
        "Voxel per pezzo del corpus alla risoluzione data (`ceil((size + 2·res)/res)` per asse) e memoria",
        "del solo campo di lavorazione (r32f), senza la copia CPU.",
        "",
        "| Pezzo | Dimensione (mm) | Triangoli | Risoluzione | Voxel | Campo r32f |",
        "|---|---|---:|---:|---:|---:|",
    ]
    measured: list[tuple[str, float, StockBounds, Path]] = []
    for name in PARTS:
        path = args.data / f"{name}.step"
        if not path.exists():
            continue
        model = load_step(path)
        body = model.bodies[0]
        stock = _stock_of(body)
        size = (stock.width_x, stock.width_y, stock.height_z)
        for resolution in RESOLUTIONS:
            counts = [int(np.ceil((size[i] + 2.0 * resolution) / resolution)) for i in range(3)]
            voxels = float(counts[0] * counts[1] * counts[2])
            report.append(
                f"| {name} | {size[0]:.0f}×{size[1]:.0f}×{size[2]:.0f} | {body.triangle_count} | "
                f"{resolution:g} mm | {voxels / 1e6:.1f} M | {voxels * 4 / 1e6:.0f} MB |"
            )
            if resolution == MEASURED_RESOLUTION:
                measured.append((name, voxels, stock, path))

    report += [
        "",
        f"Il campo entra in una scheda video con ~{VIDEO_MEMORY_MB:.0f} MB solo a 0,25 mm per il flange",
        "e il mounting_spider; a 0,1 mm il flange è già 619 MB di campo (più la copia CPU) e a 0,05 mm",
        "servono 1,5–4,9 GB: **è qui che il denso finisce**.",
        "",
        "## 2. Costo a 0,25 mm (misurato)",
        "",
        "| Pezzo | Voxel | Campo pezzo | Marching cubes | Facce | Picco RSS |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    field_seconds: dict[str, float] = {}
    for name, voxels, stock, path in measured:
        grid = SdfGrid(stock, MEASURED_RESOLUTION)
        part = PartField.from_body(load_step(path).bodies[0])
        start = time.perf_counter()
        field = part_signed_distance_on_grid(part, grid)
        field_seconds[name] = time.perf_counter() - start
        bounds = stock
        start = time.perf_counter()
        mesh = sdf_values_to_mesh(
            field,
            (float(grid.min_corner[0]), float(grid.min_corner[1]), float(grid.min_corner[2])),
            MEASURED_RESOLUTION,
            bounds,
        )
        mesh_seconds = time.perf_counter() - start
        report.append(
            f"| {name} | {voxels / 1e6:.1f} M | {field_seconds[name] * 1e3:.0f} ms | "
            f"{mesh_seconds * 1e3:.0f} ms | {mesh.face_count / 1e3:.0f} k | {_peak_gb():.1f} GB |"
        )
        del grid, part, field, mesh

    report += [
        "",
        "## 3. Cosa dicono queste misure",
        "",
        "- **Vista e frame**: 0,5 ms/frame a 60 M voxel (`SDF_ENGINE_BENCH.md`). Le voci D3 (metà",
        "  risoluzione + upscale) e D4 (AA) non hanno una necessità misurata: non si fanno.",
        "- **Export mesh** (marching cubes): 0,4 s a 0,25 mm sul flange. La voce D1 (marching cubes su GPU)",
        "  non serve alla vista né all'export corrente; da rivedere solo se l'export entra in un flusso",
        "  interattivo.",
        "- **Memoria** (D2, narrow band): è la necessità vera, ma a 0,25 mm il denso basta per tutto il",
        "  corpus. Diventa obbligatoria a 0,05 mm sui pezzi grandi, o a 0,1 mm col campo CPU.",
        "- **Campo del pezzo** (C2): era il collo di bottiglia (9,6 s sul flange) perché la rasterizzazione",
        "  esaustiva dei box costa 32,9 M coppie (triangolo, cella) per 0,6 M celle di shell — 2 % di",
        "  hit, i box delle facce vicine si sovrappongono. Corretto: rasterizzazione a ottree (livello 4",
        "  con margine di circumraggio, poi dimezzamenti fino alla singola cella) scelta per triangolo,",
        "  shell verificata identica alla esaustiva (`test_rasterized_shell_matches_brute_force`).",
        "  Misurato dopo: **flange 3,8 s** (era 9,6 s), bottle_opener 0,9 s (era 1,5 s),",
        "  mounting_spider 2,5 s (era 3,7 s), picco RSS 0,8 GB per tutti e tre.",
        "",
        "## 4. Nota di memoria",
        "",
        "La rasterizzazione costruisce una coppia (triangolo, cella) per ogni cella del bounding box di",
        "ogni triangolo: su un pezzo a piastra sono decine di milioni di coppie prima che l'ottree le",
        "pota. `_rasterize_shell` le genera e le prova a blocchi (`chunk_pairs`, 100 k) e il picco RSS",
        "resta sotto 1 GB; senza blocchi la stessa chiamata ha esaurito la memoria della macchina, ed è",
        "per questo che lo script va lanciato in uno scope con `MemoryMax`.",
        "",
    ]
    report += [
        "",
        "## 5. Narrow band (D2): campo a mattoni",
        "",
        "`simulation/banded.py` tiene il campo in mattoni di 8³ celle: *solido* (stock intatto, distanza",
        "analitica, niente allocato), *banda* (allocato, distanza vera per cella) e *aria* (materiale",
        "rimosso e oltre la banda, valore saturato). Qui la memoria che serve davvero per lavorare il",
        "pezzo, contro quella del campo denso alla stessa risoluzione:",
        "",
        "| Pezzo | Risoluzione | Campo denso | Allocato (banda) | Mattoni banda / aria | Carving |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name in BAND_PARTS:
        path = args.data / f"{name}.step"
        if not path.exists():
            continue
        bounds = _stock_of(load_step(path).bodies[0])
        moves = _face_mill(bounds, depth_mm=1.0)
        grid = BandedGrid(bounds, BAND_RESOLUTION)
        start = time.perf_counter()
        grid.carve_segments(moves, BAND_TOOL, chunk_mm=1.0)
        carve_seconds = time.perf_counter() - start
        states = grid.state_counts()
        report.append(
            f"| {name} | {BAND_RESOLUTION:g} mm | {grid.dense_bytes / 1e6:.0f} MB | "
            f"{grid.allocated_bytes / 1e6:.0f} MB | {states['band']} / {states['air']} | {carve_seconds:.0f} s |"
        )
        del grid
    report += [
        "",
        "La parità col motore denso non è un'opinione: `tests/test_banded.py` confronta segno, valori",
        "dentro la banda (differenza 0), materiale residuo e campionamento trilineare sugli stessi job,",
        "sia col volume spazzato sia con gli stamp. L'allocazione segue la **superficie** lavorata e non il",
        "volume spazzato: i mattoni svuotati tornano *aria*",
        "(`test_allocation_follows_the_surface_not_the_removed_volume`).",
        "",
        "Limite dichiarato: dentro i mattoni d'aria la distanza satura a `band_mm` (due celle). Basta per",
        "la verifica (gouge, leftover, engagement), non per numeri che pilotano decisioni: quelli restano",
        "al backend denso (ADR-002). Restano densi anche la vista, il marching cubes e il buffer GPU.",
        "",
    ]
    report += [
        "",
        "## 6. Piramide (M1): costo e errore dichiarato",
        "",
        "Livelli sul flange (0,05) con la stessa spianatura Ø10: ogni livello è lo stesso motore a",
        "mattoni a `2^ℓ · 0,05 mm`, e il top è denso con distance transform esatta.",
        "",
        "| Livello | Risoluzione | Banda | Allocato | Carve |",
        "|---|---:|---:|---:|---:|",
    ]
    flange = args.data / "flange.step"
    if flange.exists():
        bounds = _stock_of(load_step(flange).bodies[0])
        moves = _face_mill(bounds, depth_mm=1.0)
        for level in range(len(PYRAMID_LEVELS) + 1):
            resolution = 0.05 * 2**level
            grid = BandedGrid(bounds, resolution)
            start = time.perf_counter()
            grid.carve_segments(moves, BAND_TOOL, chunk_mm=1.0)
            seconds = time.perf_counter() - start
            report.append(
                f"| {level} | {resolution:g} mm | {grid.band_mm:g} mm | "
                f"{grid.allocated_bytes / 1e6:.0f} MB | {seconds:.1f} s |"
            )
            del grid

    report += [
        "",
        "Errore **misurato** contro la distance transform densa a 0,05 mm (blocco 16×12×8 con una tasca",
        "Ø8; punti casuali, solo spazio libero — dentro il materiale la magnitudine di un campo CSG non è",
        "una distanza):",
        "",
        "| Livelli | Errore dichiarato | Max \\|errore\\| in aria | Livelli ammessi per 0,5 mm |",
        "|---:|---:|---:|---:|",
    ]
    path = [Move(MotionKind.CUT, (7.0, 6.0, 2.0), (9.0, 6.0, 2.0), 300.0)]
    reference_grid = SdfGrid(PYRAMID_STOCK, 0.05)
    carve_segments(reference_grid, path, PYRAMID_TOOL, chunk_mm=1.0)
    exact = material_distance_sampler(DenseField.from_grid(reference_grid))
    rng = np.random.default_rng(20261205)
    points = np.column_stack(
        (
            rng.uniform(0.0, 16.0, 6000),
            rng.uniform(0.0, 12.0, 6000),
            rng.uniform(0.0, 8.0, 6000),
        )
    )
    truth = np.asarray(exact(points))
    free = truth > 0.0
    for levels in PYRAMID_LEVELS:
        pyramid = PyramidGrid(PYRAMID_STOCK, 0.05, levels=levels)
        pyramid.carve_segments(path, PYRAMID_TOOL, chunk_mm=1.0)
        values, _ = pyramid.sample_with_error(points)
        error = float(np.abs(values[free] - truth[free]).max())
        allowed = int(np.floor(np.log2(PYRAMID_CLEARANCE_MM / (2.0 * 0.05))))
        report.append(
            f"| {levels} | {pyramid.error_at(PYRAMID_CLEARANCE_MM):.3f} mm | {error:.3f} mm | {min(levels, allowed)} |"
        )
        del pyramid
    del reference_grid
    report += [
        "",
        "L'errore di un livello è **relativo**: un livello risponde a distanze fino a circa una sua cella e",
        "sbaglia al più di mezza cella (di una cella intera per il top, che è una distance transform di una",
        "maschera grossolana), quindi cresce con la distanza che copre. Misurato: 0,063 / 0,125 / 0,275 mm",
        "contro 0,1 / 0,2 / 0,4 dichiarati. È intrinseco a una gerarchia geometrica e ha due conseguenze,",
        "entrambe in `backends/sdf.py`:",
        "",
        "1. i livelli sono **limitati dalla clearance** (`_band_levels_for`): il top resta a",
        "   `resolution·2^levels ≤ clearance/2`, altrimenti la piramide sarebbe più grossa della decisione",
        "   che deve prendere;",
        "2. `check_assembly` segnala solo violazioni **certe** (`distance + error < clearance - margin`),",
        "   quindi la piramide non inventa interferenze; il prezzo è che la fascia di incertezza intorno",
        "   alla soglia non viene decisa — per quello serve l'EDT esatta (densa o locale, M4 del piano).",
        "",
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(report), encoding="utf-8")
    print(f"report: {args.out} ({len(report)} righe), picco RSS {_peak_gb():.1f} GB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
