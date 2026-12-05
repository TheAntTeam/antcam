"""SDF backend specifics (ADR-003): what the 3-D engine adds to the shared contract.

The contract itself (`tests/test_backend_contract.py`) already runs against this backend. Here is what
only it can do: interference of the *non-cutting* part of the tool, and gouges measured against the
design part.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from antcam_rc4.geometry import load_step
from antcam_rc4.simulation import (
    CollisionKind,
    MotionKind,
    Move,
    RevolvedToolProfile,
    StockBounds,
    simulate,
)
from antcam_rc4.simulation.backends.sdf import SdfBackend, SdfSettings, SdfSnapshot
from antcam_rc4.simulation.banded import BandedGrid
from antcam_rc4.simulation.holder import HolderProfile
from antcam_rc4.simulation.part_sdf import PartField, overcut_report, part_signed_distance_on_grid
from antcam_rc4.simulation.pyramid import PyramidGrid
from antcam_rc4.simulation.sdf3d import DenseField, SdfGrid, carve_segments, material_distance_sampler

DATA = Path(__file__).parent / "data" / "step"
POCKET = DATA / "synthetic" / "open_pocket.step"
STOCK = StockBounds(0.0, 0.0, 60.0, 60.0, 30.0, 0.0)
POCKET_STOCK = StockBounds(0.0, 0.0, 40.0, 30.0, 10.0, 0.0)
#: Stock for the two-engine comparison: 0,1 mm here is 6,4 M cells, so the *dense* engine still fits
#: (a 60x60x30 stock at the same resolution would need ~5 GB just to build its field, which is the
#: point of the narrow band but not something a unit test should allocate).
BAND_STOCK = StockBounds(0.0, 0.0, 30.0, 20.0, 10.0, 0.0)
#: Job with a pocket, a second pass and a stepover: enough material removed for the two engines to
#: disagree if anything in the bricked bookkeeping were wrong.
BAND_MOVES = (
    Move(MotionKind.CUT, (8.0, 10.0, 7.0), (22.0, 10.0, 7.0), 600.0),
    Move(MotionKind.CUT, (22.0, 10.0, 5.0), (8.0, 10.0, 5.0), 600.0),
    Move(MotionKind.CUT, (8.0, 12.0, 6.0), (22.0, 12.0, 6.0), 600.0),
)


def _band_pair() -> tuple[SdfBackend, SdfBackend, float, float]:
    """The same job on the dense engine and on the bricked one, with both reported removals (step D2)."""
    tool = RevolvedToolProfile("flat", 4.0, flute_length_mm=12.0, center_cutting=True, plunge_capable=True)
    dense = SdfBackend(BAND_STOCK, SdfSettings(resolution_mm=0.1, narrow_band=False))
    banded = SdfBackend(BAND_STOCK, SdfSettings(resolution_mm=0.1, narrow_band=True))
    dense_result = simulate(dense, BAND_MOVES, tool)
    banded_result = simulate(banded, BAND_MOVES, tool)
    return dense, banded, dense_result.removal.removed_volume_mm3, banded_result.removal.removed_volume_mm3


def _backend(**settings) -> SdfBackend:
    return SdfBackend(STOCK, SdfSettings(resolution_mm=0.5, **settings))


def _grid_from(snapshot: SdfSnapshot) -> SdfGrid:
    assert snapshot.values is not None, "these tests read the dense snapshot of a dense backend"
    grid = SdfGrid(snapshot.bounds, snapshot.resolution_mm)
    grid.values = snapshot.values
    return grid


def test_capabilities_claim_what_the_engine_can_do() -> None:
    capabilities = _backend().capabilities
    assert capabilities.name == "sdf"
    assert capabilities.supports_undercut is True  # a Z-map cannot say this
    assert capabilities.supports_vertical_walls is True
    assert capabilities.supports_rest_map and capabilities.supports_engagement


def test_shank_interference_is_reported_per_move() -> None:
    """Material at the flute end, where only the shank can reach: a collision, reported, not fatal."""
    holder = HolderProfile(flute_length_mm=8.0, stickout_mm=30.0, shank_diameter_mm=6.0, holder_diameter_mm=30.0)
    tool = RevolvedToolProfile("flat", 6.0, flute_length_mm=8.0)
    # Two passes 6 mm apart: the second one runs the shank into the rib the first one left.
    moves = (
        Move(MotionKind.CUT, (10.0, 20.0, 20.0), (50.0, 20.0, 20.0), 800.0),
        Move(MotionKind.CUT, (10.0, 26.0, 20.0), (50.0, 26.0, 20.0), 800.0),
    )
    backend = _backend(holder=holder)
    simulate(backend, moves, tool)

    issues = backend.collision_checks(moves[1], tool, 1)
    kinds = {issue.kind for issue in issues}
    assert CollisionKind.SHANK_THROUGH_MATERIAL in kinds
    assert all(issue.move_index == 1 for issue in issues)


def test_without_a_holder_nothing_beyond_the_flutes_is_checked() -> None:
    tool = RevolvedToolProfile("flat", 6.0, flute_length_mm=8.0)
    move = Move(MotionKind.CUT, (10.0, 20.0, 20.0), (50.0, 20.0, 20.0), 800.0)
    plain = _backend()
    simulate(plain, (move,), tool)
    assert not [
        issue for issue in plain.collision_checks(move, tool) if issue.kind is not CollisionKind.TOOL_OUTSIDE_STOCK
    ]


def test_rapid_through_material_is_detected_on_the_field() -> None:
    tool = RevolvedToolProfile("flat", 6.0, flute_length_mm=20.0)
    cut = Move(MotionKind.CUT, (10.0, 30.0, 10.0), (50.0, 30.0, 10.0), 800.0)
    backend = _backend()
    simulate(backend, (cut,), tool)

    # A rapid along the floor of the slot is fine; one across the untouched stock is not.
    inside_slot = Move(MotionKind.RAPID, (20.0, 30.0, 20.0), (40.0, 30.0, 20.0), 5000.0)
    into_wall = Move(MotionKind.RAPID, (20.0, 30.0, 20.0), (20.0, 45.0, 20.0), 5000.0)
    assert not backend.collision_checks(inside_slot, tool)
    blocked = backend.collision_checks(into_wall, tool)
    assert blocked and blocked[0].kind is CollisionKind.RAPID_THROUGH_MATERIAL


def test_gouge_against_the_design_part_through_the_backend() -> None:
    """Same numbers as the standalone C2 test, but the field comes from the backend."""
    part = PartField.from_body(load_step(POCKET).bodies[0])
    tool = RevolvedToolProfile("flat", 4.0, flute_length_mm=12.0)

    correct = SdfBackend(POCKET_STOCK, SdfSettings(resolution_mm=0.25))
    simulate(correct, (Move(MotionKind.CUT, (2.5, 12.0, 5.0), (2.5, 18.0, 5.0), 800.0),), tool)
    clean = overcut_report(
        _grid_from(correct.snapshot()), part_signed_distance_on_grid(part, _grid_from(correct.snapshot()))
    )
    assert not clean.gouged

    deep = SdfBackend(POCKET_STOCK, SdfSettings(resolution_mm=0.25))
    simulate(deep, (Move(MotionKind.CUT, (2.5, 12.0, 4.0), (2.5, 18.0, 4.0), 800.0),), tool)
    grid = _grid_from(deep.snapshot())
    report = overcut_report(grid, part_signed_distance_on_grid(part, grid), tolerance_mm=0.5)
    assert report.gouged
    assert report.max_depth_mm == pytest.approx(1.0, abs=2.0 * grid.resolution_mm)


def test_backend_is_deterministic_and_snapshot_is_frozen() -> None:
    tool = RevolvedToolProfile("flat", 6.0, flute_length_mm=20.0)
    moves = (Move(MotionKind.CUT, (10.0, 30.0, 10.0), (50.0, 30.0, 10.0), 800.0),)
    first = _backend()
    second = _backend()
    assert simulate(first, moves, tool).fingerprint == simulate(second, moves, tool).fingerprint

    snapshot = first.snapshot()
    assert snapshot.values is not None
    values = snapshot.values.copy()
    simulate(second, (Move(MotionKind.CUT, (10.0, 40.0, 10.0), (50.0, 40.0, 10.0), 800.0),), tool)
    assert np.array_equal(snapshot.values, values)  # the copy did not follow the live field
    assert first.fingerprint() != second.fingerprint()


def test_narrow_band_is_chosen_by_size_and_by_setting() -> None:
    """Automatic above the cell threshold, forced by `narrow_band`, and never when it is `False`."""
    assert SdfBackend(STOCK, SdfSettings(resolution_mm=1.0)).narrow_band is False
    assert SdfBackend(STOCK, SdfSettings(resolution_mm=1.0, narrow_band=True)).narrow_band is True
    assert SdfBackend(STOCK, SdfSettings(resolution_mm=0.5, narrow_band_min_cells=10)).narrow_band is True
    forced_dense = SdfBackend(STOCK, SdfSettings(resolution_mm=0.5, narrow_band=False, narrow_band_min_cells=10))
    assert forced_dense.narrow_band is False


def test_narrow_band_and_dense_backend_remove_the_same_material() -> None:
    """The acceptance of step D2 at the backend level: same removal, a fraction of the memory."""
    dense, banded, dense_removed, banded_removed = _band_pair()
    assert isinstance(dense.grid, SdfGrid)
    assert isinstance(banded.grid, (BandedGrid, PyramidGrid))
    assert banded.grid.allocated_bytes < dense.grid.values.nbytes
    assert banded_removed == pytest.approx(dense_removed, rel=1e-9)
    assert banded_removed > 0.0
    notes = banded.capabilities.notes
    assert any("narrow band" in note for note in notes)


def test_narrow_band_snapshot_agrees_inside_the_band() -> None:
    """Sign everywhere, exact values in the band: the saturation only replaces numbers that say "far"."""
    dense, banded, _, _ = _band_pair()
    reference = np.asarray(dense.snapshot().values, dtype=np.float64)
    snapshot = banded.snapshot()
    got = np.asarray(snapshot.values, dtype=np.float64)
    assert np.array_equal(np.sign(got), np.sign(reference))
    grid = banded.grid
    assert isinstance(grid, (BandedGrid, PyramidGrid))
    band = np.abs(reference) <= grid.band_mm
    assert band.any()
    assert np.abs(got[band] - reference[band]).max() == 0.0
    assert any("narrow band" in warning for warning in snapshot.warnings)


def test_narrow_band_rest_map_and_engagement_match_the_dense_engine() -> None:
    dense, banded, _, _ = _band_pair()
    tool = RevolvedToolProfile("flat", 4.0, flute_length_mm=12.0)
    assert banded.rest_state(6.0).excess_volume_mm3 == pytest.approx(dense.rest_state(6.0).excess_volume_mm3)
    point = (15.0, 10.0, 5.0)
    assert banded.engagement_at(point, tool) == dense.engagement_at(point, tool)


def test_narrow_band_is_deterministic() -> None:
    first = SdfBackend(BAND_STOCK, SdfSettings(resolution_mm=0.1, narrow_band=True))
    second = SdfBackend(BAND_STOCK, SdfSettings(resolution_mm=0.1, narrow_band=True))
    tool = RevolvedToolProfile("flat", 4.0, flute_length_mm=12.0)
    simulate(first, BAND_MOVES, tool)
    simulate(second, BAND_MOVES, tool)
    assert first.fingerprint() == second.fingerprint()


def test_rest_map_and_snapshot_work_without_a_dense_copy() -> None:
    """Points 2 and 3 of the register: the rest map and the mesh come from the bricks, not from a copy."""
    tool = RevolvedToolProfile("flat", 4.0, flute_length_mm=12.0)
    bricked = SdfBackend(BAND_STOCK, SdfSettings(resolution_mm=0.1, narrow_band=True, dense_budget_mb=0.001))
    dense = SdfBackend(BAND_STOCK, SdfSettings(resolution_mm=0.1, narrow_band=False))
    bricked_result = simulate(bricked, BAND_MOVES, tool)
    dense_result = simulate(dense, BAND_MOVES, tool)

    assert bricked.capabilities.supports_rest_map
    assert bricked.capabilities.supports_snapshot
    assert bricked_result.rest_state.excess_volume_mm3 == pytest.approx(dense_result.rest_state.excess_volume_mm3)
    assert len(bricked_result.rest_state.regions) == len(dense_result.rest_state.regions)

    snapshot = bricked.snapshot()
    assert snapshot.values is None, "no dense copy was made"
    assert snapshot.grid is not None
    assert any("bricks" in warning for warning in snapshot.warnings)
    mesh = snapshot.render_meshes()[0]
    dense_mesh = dense.snapshot().render_meshes()[0]
    assert mesh.face_count == dense_mesh.face_count, "the bricked mesher must produce the same surface"
    # The triangles come out in a different order (per cluster) and the vertices are duplicated per
    # block, so the comparison is on the surface itself: same points, same area, same box.
    assert np.allclose(surface_points(mesh), surface_points(dense_mesh))
    assert surface_area(mesh) == pytest.approx(surface_area(dense_mesh), rel=1e-6)


def test_dense_copy_is_refused_when_it_is_asked_for_explicitly() -> None:
    """The budget still guards the paths that genuinely need the whole array in memory."""
    backend = SdfBackend(BAND_STOCK, SdfSettings(resolution_mm=0.1, narrow_band=True, dense_budget_mb=0.001))
    with pytest.raises(MemoryError, match="dense_budget_mb"):
        backend._dense_values()


def surface_points(mesh) -> np.ndarray:
    """Unique vertices of a mesh, sorted: the surface as a set, independent of triangle order."""
    return np.unique(np.round(np.asarray(mesh.vertices, dtype=np.float64), 4), axis=0)


def surface_area(mesh) -> float:
    triangles = np.asarray(mesh.vertices, dtype=np.float64)[np.asarray(mesh.triangles)]
    return float(
        0.5
        * np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), axis=1).sum()
    )


def _holder_case() -> tuple[StockBounds, RevolvedToolProfile, RevolvedToolProfile, HolderProfile, Move, Move]:
    """The geometry of `PLAN_SDF_NARROW_BAND.md` §2.1, without tangential walls.

    A Ø16 pocket 1 mm below the top, then a short-flute tool whose Ø14 collet goes inside it: real free
    space 2 mm under the collet and 2 mm to the walls.
    """
    stock = StockBounds(0.0, 0.0, 30.0, 20.0, 10.0, 0.0)
    pocket_tool = RevolvedToolProfile("flat", 16.0, flute_length_mm=20.0, center_cutting=True, plunge_capable=True)
    short = RevolvedToolProfile("flat", 6.0, flute_length_mm=2.0, center_cutting=True, plunge_capable=True)
    holder = HolderProfile(flute_length_mm=2.0, stickout_mm=4.0, shank_diameter_mm=6.0, holder_diameter_mm=14.0)
    pocket = Move(MotionKind.CUT, (14.0, 10.0, 1.0), (16.0, 10.0, 1.0), 300.0)
    inside = Move(MotionKind.CUT, (14.5, 10.0, 2.0), (15.5, 10.0, 2.0), 200.0)
    return stock, pocket_tool, short, holder, pocket, inside


def test_pyramid_clears_the_holder_false_positive() -> None:
    """3 mm of real free space must not be reported as 0,2 mm (the defect the pyramid exists to fix)."""
    stock, pocket_tool, short, holder, pocket, inside = _holder_case()
    backend = SdfBackend(stock, SdfSettings(resolution_mm=0.1, holder=holder, narrow_band=True))
    simulate(backend, (pocket,), pocket_tool)
    assert backend.narrow_band
    assert isinstance(backend.grid, PyramidGrid)
    assert backend.collision_checks(inside, short, 1) == (), "the pyramid must not invent an interference"
    # ...and the bare band, on the same job, still saturates: the reason the pyramid is the default.
    saturated = BandedGrid(stock, 0.1)
    saturated.carve_segments((pocket,), pocket_tool, chunk_mm=1.0)
    probe = np.array([[15.0, 10.0, 4.0]])
    assert float(saturated.sample(probe)[0]) == pytest.approx(saturated.band_mm)
    value = float(backend.grid.sample(probe)[0])
    assert value == pytest.approx(3.0, abs=0.5), "the pyramid should report the real distance"


def test_pyramid_detects_a_certain_violation() -> None:
    """No false positives must not become no detections: a real clearance violation is still flagged.

    In the pocket of `_holder_case` the Ø14 collet has **1 mm** to the Ø16 wall. Asking for 1,5 mm
    makes that gap a real violation, and the field must say so despite the declared error.
    """
    stock, pocket_tool, short, holder, pocket, inside = _holder_case()
    backend = SdfBackend(
        stock,
        SdfSettings(
            resolution_mm=0.1,
            holder=holder,
            holder_clearance_mm=1.5,
            narrow_band=True,
            band_levels=1,
            local_refine=False,  # the declared error is what this test is about
        ),
    )
    simulate(backend, (pocket,), pocket_tool)
    assert backend._field_error_mm() == pytest.approx(0.2), "top cell of 0,2 mm"
    kinds = {issue.kind for issue in backend.collision_checks(inside, short, 1)}
    assert CollisionKind.HOLDER_THROUGH_MATERIAL in kinds

    # The same geometry with the 0,5 mm clearance the ADR asks for: nothing to report.
    relaxed = SdfBackend(stock, SdfSettings(resolution_mm=0.1, holder=holder, narrow_band=True, local_refine=False))
    simulate(relaxed, (pocket,), pocket_tool)
    assert relaxed.collision_checks(inside, short, 1) == ()


def test_pyramid_error_is_declared_and_holds() -> None:
    """Against the dense distance transform: the value is within the declared error outside the band."""
    stock, pocket_tool, _, _, pocket, _ = _holder_case()
    dense = SdfGrid(stock, 0.05)
    carve_segments(dense, (pocket,), pocket_tool, chunk_mm=1.0)
    exact = material_distance_sampler(DenseField.from_grid(dense))
    backend = SdfBackend(stock, SdfSettings(resolution_mm=0.05, narrow_band=True, band_levels=2, dense_budget_mb=4096))
    simulate(backend, (pocket,), pocket_tool)
    grid = backend.grid
    assert isinstance(grid, PyramidGrid)

    rng = np.random.default_rng(20261205)
    points = np.column_stack((rng.uniform(0.0, 30.0, 8000), rng.uniform(0.0, 20.0, 8000), rng.uniform(0.0, 10.0, 8000)))
    values, errors = grid.sample_with_error(points)
    truth = np.asarray(exact(points))
    air = truth > 0.0  # inside material the CSG magnitude is not a distance: only free space is compared
    assert air.sum() > 100
    declared = np.maximum(errors[air], grid.error_at(1.0))
    # One cell of the reference (0.05 mm) is the accuracy of the comparison itself.
    assert np.abs(values[air] - truth[air]).max() <= declared.max() + 0.05


def test_pyramid_levels_are_capped_by_the_clearance() -> None:
    """A 0,5 mm clearance keeps the top cell at ≤ 0,25 mm: more levels would only coarsen it."""
    stock, _, _, holder, _, _ = _holder_case()
    fine = SdfBackend(
        stock, SdfSettings(resolution_mm=0.05, holder=holder, narrow_band=True, band_levels=3, local_refine=False)
    )
    coarse = SdfBackend(
        stock, SdfSettings(resolution_mm=0.1, holder=holder, narrow_band=True, band_levels=3, local_refine=False)
    )
    assert isinstance(fine.grid, PyramidGrid) and isinstance(coarse.grid, PyramidGrid)
    assert len(fine.grid.levels_grids) == 3  # levels 0, 1, 2 -> top 0,2 mm
    assert len(coarse.grid.levels_grids) == 2  # levels 0, 1 -> top 0,2 mm
    assert fine.grid.top_resolution_mm <= 0.5 * 0.5
    assert coarse.grid.top_resolution_mm <= 0.5 * 0.5
    assert fine._field_error_mm() == 0.2  # one top cell of 0,2 mm


def test_guardrail_refuses_a_field_that_cannot_decide_the_clearance(monkeypatch: pytest.MonkeyPatch) -> None:
    """M0: no silent weakening — an unbounded or too coarse field is refused, with a message."""
    stock, _, _, holder, _, _ = _holder_case()
    with pytest.raises(ValueError, match="band_levels > 0"):
        SdfBackend(
            stock,
            SdfSettings(resolution_mm=0.1, holder=holder, narrow_band=True, band_levels=0, local_refine=False),
        )
    with pytest.raises(ValueError, match="precise_distance"):
        SdfBackend(
            stock,
            SdfSettings(
                resolution_mm=0.1,
                holder=holder,
                narrow_band=False,
                precise_distance=False,
                local_refine=False,
            ),
        )
    # Bypass the automatic cap: a top too coarse for the clearance must still be refused.
    monkeypatch.setattr(SdfBackend, "_band_levels_for", lambda self, settings: 3)
    with pytest.raises(ValueError, match="more than half"):
        SdfBackend(stock, SdfSettings(resolution_mm=0.1, holder=holder, narrow_band=True, local_refine=False))


def test_local_refine_matches_the_dense_distance_transform() -> None:
    """M4: the refined sampler answers with the distance transform's own numbers, where it matters."""
    stock, pocket_tool, _, holder, pocket, _ = _holder_case()
    dense = SdfGrid(stock, 0.1)
    carve_segments(dense, (pocket,), pocket_tool, chunk_mm=1.0)
    exact = material_distance_sampler(DenseField.from_grid(dense))
    backend = SdfBackend(stock, SdfSettings(resolution_mm=0.1, holder=holder, narrow_band=True))
    simulate(backend, (pocket,), pocket_tool)
    sampler = backend._material_distance(1.0)

    rng = np.random.default_rng(11)
    points = np.column_stack((rng.uniform(0.0, 30.0, 4000), rng.uniform(0.0, 20.0, 4000), rng.uniform(0.0, 10.0, 4000)))
    truth = np.asarray(exact(points))
    got = np.asarray(sampler(points))
    near = np.abs(truth) < 1.5
    assert near.sum() > 500
    assert np.abs(got[near] - truth[near]).max() <= 0.5 * 0.1 + 1e-6
    # Everywhere else the sampler is a lower bound of the free space: it can only over-flag.
    assert np.all(got <= truth + 0.05)


def test_local_refine_decides_the_clearance_band() -> None:
    """The band the pyramid leaves uncertain is now decided: same geometry, two clearances."""
    stock, pocket_tool, short, holder, pocket, inside = _holder_case()

    # In the pocket the Ø14 collet has exactly 1 mm to the wall.
    def flags(clearance: float) -> bool:
        backend = SdfBackend(
            stock,
            SdfSettings(resolution_mm=0.1, holder=holder, holder_clearance_mm=clearance, narrow_band=True),
        )
        simulate(backend, (pocket,), pocket_tool)
        assert backend._field_error_mm() == 0.0, "the clearance is decided locally, nothing to declare"
        return bool(backend.collision_checks(inside, short, 1))

    assert flags(1.3) is True, "1 mm of free space violates a 1,3 mm clearance"
    assert flags(0.9) is False, "1 mm of free space is enough for a 0,9 mm clearance"


def test_local_refine_uses_a_single_band_too() -> None:
    """With the refinement the guardrail is not needed: even one saturating band decides correctly."""
    stock, pocket_tool, short, holder, pocket, inside = _holder_case()
    backend = SdfBackend(
        stock,
        SdfSettings(resolution_mm=0.1, holder=holder, holder_clearance_mm=0.9, narrow_band=True, band_levels=0),
    )
    simulate(backend, (pocket,), pocket_tool)
    assert backend.collision_checks(inside, short, 1) == ()


def test_local_refine_is_deterministic() -> None:
    stock, pocket_tool, _, holder, pocket, _ = _holder_case()
    samples = []
    for _ in range(2):
        backend = SdfBackend(stock, SdfSettings(resolution_mm=0.1, holder=holder, narrow_band=True))
        simulate(backend, (pocket,), pocket_tool)
        points = np.array([[15.0, 10.0, 3.0], [15.0, 2.5, 5.0], [8.0, 10.0, 7.0]])
        samples.append(np.asarray(backend._material_distance(1.0)(points)))
    assert np.array_equal(samples[0], samples[1])


def test_pyramid_is_conservative() -> None:
    """The true distance lies inside the declared interval, in free space (requirement R3)."""
    stock, pocket_tool, _, holder, pocket, _ = _holder_case()
    dense = SdfGrid(stock, 0.1)
    carve_segments(dense, (pocket,), pocket_tool, chunk_mm=1.0)
    exact = material_distance_sampler(DenseField.from_grid(dense))
    del holder  # no holder: the level count is not capped by a clearance here
    backend = SdfBackend(stock, SdfSettings(resolution_mm=0.1, narrow_band=True, band_levels=2, local_refine=False))
    simulate(backend, (pocket,), pocket_tool)
    assert isinstance(backend.grid, PyramidGrid)

    rng = np.random.default_rng(4242)
    points = np.column_stack((rng.uniform(0.0, 30.0, 6000), rng.uniform(0.0, 20.0, 6000), rng.uniform(0.0, 10.0, 6000)))
    values, errors = backend.grid.sample_with_error(points)
    truth = np.asarray(exact(points))
    air = truth > 0.0  # inside material the CSG magnitude is not a distance: only free space is bounded
    assert air.sum() > 500
    # One cell of the reference (0,1 mm) is the accuracy of the comparison itself.
    tolerance = 0.1
    assert np.all(values[air] - errors[air] <= truth[air] + tolerance), "the value must not overstate the distance"
    assert np.all(values[air] + errors[air] >= truth[air] - tolerance), "the value must not understate it"


def test_pyramid_level_switch_is_smooth() -> None:
    """Requirement R4: no jump at a level switch — the failure mode of `PLAN_SDF_NEXT.md` §3.5.

    A distance field is 1-Lipschitz, so along a ray the value can grow at most with the arc length. Here
    the ray crosses every level boundary; the allowed growth adds the two declared errors, and nothing
    else. A hard switch (or an interpolated jump) shows up immediately as a larger step.
    """
    stock, pocket_tool, _, holder, pocket, _ = _holder_case()
    del holder  # the full pyramid, not the clearance-capped one
    backend = SdfBackend(stock, SdfSettings(resolution_mm=0.1, narrow_band=True, band_levels=3, local_refine=False))
    simulate(backend, (pocket,), pocket_tool)
    grid = backend.grid
    assert isinstance(grid, PyramidGrid)

    # From just above the pocket floor straight up: the distance grows 0..3 mm across all the levels.
    start_z, end_z, step = 1.2, 4.2, 0.02
    ray = np.column_stack(
        (
            np.full(int((end_z - start_z) / step) + 1, 15.0),
            np.full(int((end_z - start_z) / step) + 1, 10.0),
            np.arange(start_z, end_z + 1e-9, step),
        )
    )
    values, errors = grid.sample_with_error(ray)
    used = grid.level_of(ray)
    assert len(np.unique(used)) >= 3, "the ray must cross more than one level for this test to mean anything"

    arc = float(np.linalg.norm(ray[1:] - ray[:-1], axis=1).max())
    growth = np.abs(np.diff(values))
    allowed = arc + errors[1:] + errors[:-1]
    assert np.all(growth <= allowed + 1e-6), (growth - allowed).max()
    # The step across each level boundary individually: same bound, so no cut is hiding in the mean.
    for boundary in np.unique(used)[:-1]:
        crossing = np.flatnonzero((used[:-1] == boundary) & (used[1:] == boundary + 1))
        if crossing.size:
            assert np.all(growth[crossing] <= allowed[crossing] + 1e-6)


def test_pyramid_memory_and_time_budget() -> None:
    """Requirement R6: the hierarchy costs ≤ 1,5× memory and ≤ 2,5× time of level 0."""
    import time

    stock, pocket_tool, _, holder, pocket, _ = _holder_case()
    del holder
    single = BandedGrid(stock, 0.1)
    start = time.perf_counter()
    single.carve_segments((pocket,), pocket_tool, chunk_mm=1.0)
    single_seconds = time.perf_counter() - start
    single_bytes = single.allocated_bytes

    pyramid = PyramidGrid(stock, 0.1, levels=3)
    start = time.perf_counter()
    pyramid.carve_segments((pocket,), pocket_tool, chunk_mm=1.0)
    pyramid_seconds = time.perf_counter() - start

    assert pyramid.allocated_bytes <= 1.5 * single_bytes, (
        f"{pyramid.allocated_bytes / 1e6:.1f} MB vs {single_bytes / 1e6:.1f} MB at level 0"
    )
    # Generous on time: CI machines vary, and the point is "the same order of magnitude", not a benchmark.
    assert pyramid_seconds <= 2.5 * single_seconds, (pyramid_seconds, single_seconds)
