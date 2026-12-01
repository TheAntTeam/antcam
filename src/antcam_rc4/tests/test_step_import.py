"""Tests for the pure STEP importer."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from antcam_rc4.step_import import StepImportError, flat_triangle_data, import_step


def _write_box_step(path: Path, x: float = 10.0, y: float = 20.0, z: float = 30.0) -> None:
    """Write a simple axis-aligned box STEP file with OpenCascade."""
    pytest.importorskip("OCP")
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer

    shape = BRepPrimAPI_MakeBox(x, y, z).Shape()
    writer = STEPControl_Writer()
    assert writer.Transfer(shape, STEPControl_StepModelType.STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone


def test_import_box_step(tmp_path: Path) -> None:
    step_path = tmp_path / "box.step"
    _write_box_step(step_path)

    model = import_step(step_path)

    assert model.path == step_path
    assert len(model.bodies) == 1
    body = model.bodies[0]
    assert body.face_count == 6
    assert body.triangle_count == 12
    assert body.vertex_count == 8
    assert model.face_count == 6
    assert model.triangle_count == 12

    assert model.bbox_min == pytest.approx((0.0, 0.0, 0.0), abs=1e-6)
    assert model.bbox_max == pytest.approx((10.0, 20.0, 30.0), abs=1e-6)
    assert model.size_mm == pytest.approx((10.0, 20.0, 30.0), abs=1e-6)
    assert model.diagonal_mm > 0.0
    assert model.import_seconds >= 0.0
    assert model.warnings == ()

    positions, normals = flat_triangle_data(body)
    assert positions.shape == (36, 3)
    assert normals.shape == (36, 3)
    assert np.isfinite(positions).all()
    assert np.isfinite(normals).all()
    lengths = np.linalg.norm(normals.reshape(-1, 3, 3)[:, 0, :], axis=1)
    assert np.allclose(lengths, 1.0, atol=1e-6)


def test_import_missing_file(tmp_path: Path) -> None:
    with pytest.raises(StepImportError, match="not found"):
        import_step(tmp_path / "missing.step")


def test_import_rejects_non_step_extension(tmp_path: Path) -> None:
    path = tmp_path / "part.dxf"
    path.write_text("0\nEOF\n", encoding="utf-8")
    with pytest.raises(StepImportError, match="unsupported STEP extension"):
        import_step(path)


def test_import_rejects_invalid_tolerance(tmp_path: Path) -> None:
    step_path = tmp_path / "box.step"
    _write_box_step(step_path)
    with pytest.raises(ValueError, match="tolerance_mm"):
        import_step(step_path, tolerance_mm=0.0)
