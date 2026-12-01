"""STEP import through the in-tree kernel (``antcam_rc4.geometry``)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from antcam_rc4.geometry import StepImportError, flat_triangle_data, load_step

DATA = Path(__file__).parent / "data" / "step"
BOX = DATA / "synthetic" / "box_10x20x30.step"


def test_import_box_step() -> None:
    model = load_step(BOX)

    assert model.path == BOX
    assert len(model.bodies) == 1
    body = model.bodies[0]
    assert body.closed
    assert body.face_count == 6
    assert body.edge_count == 12
    # The kernel mesher may split planar faces: only lower bounds are stable.
    assert body.triangle_count >= 12
    assert body.vertex_count >= 8
    assert model.face_count == 6
    assert model.triangle_count == body.triangle_count

    assert model.bbox_min == pytest.approx((0.0, 0.0, 0.0), abs=1e-6)
    assert model.bbox_max == pytest.approx((10.0, 20.0, 30.0), abs=1e-6)
    assert model.size_mm == pytest.approx((10.0, 20.0, 30.0), abs=1e-6)
    assert model.diagonal_mm == pytest.approx(np.sqrt(10**2 + 20**2 + 30**2))
    assert model.import_seconds >= 0.0
    assert model.warnings == ()
    assert body.brep.volume() == pytest.approx(6000.0, rel=1e-6)

    positions, normals = flat_triangle_data(body)
    assert positions.shape == (3 * body.triangle_count, 3)
    assert normals.shape == positions.shape
    assert np.isfinite(positions).all()
    assert np.isfinite(normals).all()
    lengths = np.linalg.norm(normals.reshape(-1, 3, 3)[:, 0, :], axis=1)
    assert np.allclose(lengths, 1.0, atol=1e-6)


def test_tri_face_maps_triangles_to_brep_faces() -> None:
    model = load_step(DATA / "flange.step")
    body = model.bodies[0]
    assert body.tri_face.shape == (body.triangle_count,)
    assert set(np.unique(body.tri_face)) == set(range(body.face_count))
    assert len(body.edges) == body.edge_count

    # Mesh area per face matches the B-rep face area (same face indices as the topology).
    p = body.positions
    t = body.triangles
    areas = 0.5 * np.linalg.norm(np.cross(p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]]), axis=1)
    mesh_area = np.bincount(body.tri_face, weights=areas, minlength=body.face_count)
    brep_area = np.array([face.area for face in body.brep.topology().faces])
    assert np.allclose(mesh_area, brep_area, rtol=0.03)


def test_progress_callback_reports_read_and_mesh() -> None:
    events: list[tuple[str, int, int]] = []
    load_step(BOX, progress=lambda stage, done, total: events.append((stage, done, total)))
    assert any(stage == "mesh" for stage, _, _ in events)
    assert events[-1] == ("mesh", 1, 1)


def test_finer_tolerance_produces_more_triangles() -> None:
    coarse = load_step(DATA / "flange.step", tolerance_mm=0.5, angle_deg=10.0)
    fine = load_step(DATA / "flange.step", tolerance_mm=0.02, angle_deg=2.0)
    assert fine.triangle_count > coarse.triangle_count


def test_import_missing_file(tmp_path: Path) -> None:
    with pytest.raises(StepImportError, match="not found"):
        load_step(tmp_path / "missing.step")


def test_import_rejects_non_step_extension(tmp_path: Path) -> None:
    path = tmp_path / "part.dxf"
    path.write_text("0\nEOF\n", encoding="utf-8")
    with pytest.raises(StepImportError, match="unsupported STEP extension"):
        load_step(path)


def test_import_rejects_garbage_file(tmp_path: Path) -> None:
    path = tmp_path / "broken.step"
    path.write_text("this is not a STEP file\n", encoding="utf-8")
    with pytest.raises(StepImportError):
        load_step(path)


def test_import_rejects_invalid_tolerance() -> None:
    with pytest.raises(ValueError, match="tolerance_mm"):
        load_step(BOX, tolerance_mm=0.0)
    with pytest.raises(ValueError, match="angle_deg"):
        load_step(BOX, angle_deg=0.0)
