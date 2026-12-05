"""Gouge and leftover against the design part (plan step C2).

Acceptance from the plan: a correct path gives overcut = 0, a path 1 mm too deep gives 1 mm ± 1 voxel.

The part is `tests/data/step/synthetic/open_pocket.step` (40x30x10 block, 5x10x5 pocket open on the
x = 0 side, floor at z = 5), so the stock envelope equals the part bounding box and machining the
pocket is exactly "reproduce the part".
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import antcam_rc4.simulation.part_sdf as part_sdf
from antcam_rc4.geometry import load_step
from antcam_rc4.simulation import MotionKind, Move, RevolvedToolProfile, StockBounds
from antcam_rc4.simulation.part_sdf import PartField, overcut_report, part_signed_distance_on_grid
from antcam_rc4.simulation.sdf3d import SdfGrid, box_sdf, carve_moves

DATA = Path(__file__).parent / "data" / "step"
BOX = DATA / "synthetic" / "box_10x20x30.step"
POCKET = DATA / "synthetic" / "open_pocket.step"
#: Ø4 cutter: the pocket is 5 mm wide, so the axis stays 2.5 mm from the open side and from the wall.
TOOL = RevolvedToolProfile("flat", 4.0, flute_length_mm=12.0)


def _part(path: Path) -> PartField:
    model = load_step(path)
    return PartField.from_body(model.bodies[0])


def _grid(resolution: float = 0.25) -> SdfGrid:
    return SdfGrid(StockBounds(0.0, 0.0, 40.0, 30.0, 10.0, 0.0), resolution)


def _pocket_path(floor_z: float) -> list[Move]:
    """One pass down the middle of the 5 x 10 pocket: (x = 2.5, y 12 -> 18) at ``floor_z``."""
    return [Move(MotionKind.CUT, (2.5, 12.0, floor_z), (2.5, 18.0, floor_z), 800.0)]


def test_part_field_has_the_analytic_box_distance() -> None:
    """The mesh field must agree with the exact box field: the sign everywhere, the value off the band."""
    bounds = StockBounds(0.0, 0.0, 10.0, 20.0, 30.0, 0.0)
    grid = SdfGrid(bounds, 0.5)
    field = part_signed_distance_on_grid(_part(BOX), grid)
    exact = box_sdf(*np.meshgrid(grid.x, grid.y, grid.z, indexing="ij"), bounds)

    assert field.shape == grid.values.shape
    assert (field < 0.0).sum() > 0
    # Inside the surface band the rasterization is one voxel coarse; outside it the sign is exact.
    band = np.abs(exact) <= 1.0
    assert np.all(np.sign(field[~band]) == np.sign(exact[~band]))
    assert np.abs(field[~band] - exact[~band]).max() < 2.0 * grid.resolution_mm


def test_correct_pocket_has_no_gouge() -> None:
    grid = _grid()
    carve_moves(grid, _pocket_path(floor_z=5.0), TOOL, step_mm=0.25)
    report = overcut_report(grid, part_signed_distance_on_grid(_part(POCKET), grid), tolerance_mm=0.5)

    assert not report.gouged, (report.max_depth_mm, report.point)
    assert report.max_depth_mm == 0.0
    assert report.volume_mm3 == 0.0
    # A Ø4 cutter cannot reach the square corners of the pocket: leftover is expected, not a bug.
    assert report.leftover_cells > 0
    assert report.leftover_volume_mm3 > 0.0


def test_one_millimetre_deeper_is_a_one_millimetre_gouge() -> None:
    """The acceptance number of step C2."""
    grid = _grid()
    carve_moves(grid, _pocket_path(floor_z=4.0), TOOL, step_mm=0.25)
    part = part_signed_distance_on_grid(_part(POCKET), grid)
    report = overcut_report(grid, part, tolerance_mm=0.5)

    assert report.gouged
    assert report.max_depth_mm == pytest.approx(1.0, abs=2.0 * grid.resolution_mm)
    assert report.volume_mm3 > 0.0
    assert report.point is not None
    # The gouge is the pocket floor, 1 mm below the design surface.
    assert report.point[2] == pytest.approx(4.5, abs=1.0)
    assert 0.0 <= report.point[0] <= 5.0
    assert 10.0 <= report.point[1] <= 20.0


def test_gouge_report_is_deterministic() -> None:
    grid = _grid(0.5)
    carve_moves(grid, _pocket_path(floor_z=4.0), TOOL, step_mm=0.5)
    part = part_signed_distance_on_grid(_part(POCKET), grid)
    first = overcut_report(grid, part)
    second = overcut_report(grid, part)
    assert first == second
    assert first.fingerprint() == second.fingerprint()


def _brute_force_shell(triangles: np.ndarray, grid: SdfGrid) -> np.ndarray:
    """Exhaustive reference: every grid cell against every triangle, no boxes, no octree."""
    reach = 0.55 * float(grid.resolution_mm)
    ii, jj, kk = np.meshgrid(np.arange(grid.nx), np.arange(grid.ny), np.arange(grid.nz), indexing="ij")
    cells = np.column_stack((ii.ravel(), jj.ravel(), kk.ravel()))
    centres = np.asarray(grid.min_corner, dtype=np.float64) + (cells + 0.5) * grid.resolution_mm
    shell = np.zeros((grid.nx, grid.ny, grid.nz), dtype=bool)
    for triangle in triangles:
        # (N, 1, 3) against (N, 1, 3, 3): the leading axis must be aligned, or numpy broadcasts the
        # cells against each other and the result is (N, N, 3).
        batch = np.broadcast_to(triangle, (centres.shape[0], 1, 3, 3))
        closest = part_sdf._closest_point_on_triangles(centres[:, None, :], batch)[:, 0, :]
        hit = np.linalg.norm(centres - closest, axis=1) <= reach
        shell[cells[hit, 0], cells[hit, 1], cells[hit, 2]] = True
    return shell


def _slivers(rng: np.random.Generator, count: int) -> np.ndarray:
    """Triangles of every shape a tessellator produces: slivers, diagonals, axis-aligned faces."""
    first = rng.uniform((0.5, 0.5, 0.5), (9.5, 7.5, 5.5), size=(count, 1, 3))
    # Second and third vertex 0,05..4 mm away: slivers, long thin triangles and fat ones.
    offsets = rng.uniform(-1.0, 1.0, size=(count, 2, 3)) * rng.uniform(0.05, 4.0, size=(count, 2, 1))
    return np.concatenate((first, first + offsets[:, :1], first + offsets[:, 1:]), axis=1)


@pytest.mark.parametrize("octree_min_cells", [0, 10**9])
def test_rasterized_shell_matches_brute_force(octree_min_cells: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The octree (and the batching) must not change the shell by a single cell.

    Both settings are checked: ``0`` sends every triangle through the octree, ``10**9`` none.
    """
    monkeypatch.setattr(part_sdf, "_OCTREE_MIN_CELLS", octree_min_cells)
    grid = SdfGrid(StockBounds(0.0, 0.0, 10.0, 8.0, 6.0, 0.0), 0.5)
    rng = np.random.default_rng(20261205)
    triangles = np.concatenate(
        (
            _slivers(rng, 12),
            np.asarray(PartField.from_body(load_step(BOX).bodies[0]).triangles, dtype=np.float64),
        )
    )
    assert np.array_equal(part_sdf._rasterize_shell(triangles, grid), _brute_force_shell(triangles, grid))
