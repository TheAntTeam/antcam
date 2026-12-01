"""Smoke test for the PyO3 SolidCraft binding.

Run after building/installing the extension and bootstrapping third_party/solidcraft.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("antcam_solidcraft")

from antcam_solidcraft import StepDocument, StepDocumentReader  # noqa: E402

SAMPLE = Path(__file__).parents[4] / "antcam_rc2" / "tests" / "data" / "bottle_opener.step"


def test_import_mesh_and_ids() -> None:
    if not SAMPLE.is_file():
        pytest.skip(f"missing sample STEP: {SAMPLE}")

    doc = StepDocument.from_path(str(SAMPLE))
    assert doc.body_count == 1
    assert "AUTOMOTIVE_DESIGN" in doc.schema

    body = doc.body(0)
    assert body.closed
    assert body.face_count > 0
    assert body.edge_count > 0

    mesh = body.mesh(tolerance_mm=0.1, angle_deg=5.0)
    assert mesh.positions.shape[1] == 3
    assert mesh.normals.shape == mesh.positions.shape
    assert mesh.triangles.shape[1] == 3
    assert mesh.tri_face.shape[0] == mesh.triangles.shape[0]
    assert len(mesh.edges) == body.edge_count

    faces = body.faces()
    edges = body.edges()
    assert len(faces) == body.face_count
    assert len(edges) == body.edge_count
    assert all(face.area >= 0.0 for face in faces)
    assert all(edge.length >= 0.0 for edge in edges)
    assert any(face.surface is not None for face in faces)
    assert any(edge.circle is not None for edge in edges)
    assert any(edge.curve_kind == "circle" for edge in edges)
    assert all(edge.curve_kind in {"circle", "line", "freeform", "unknown"} for edge in edges)
    fast_edges = body.edges(include_circles=False)
    assert len(fast_edges) == len(edges)
    assert all(edge.curve_kind in {"line", "freeform", "unknown"} for edge in fast_edges)
    assert len(mesh.edge_faces) == len(mesh.edges)
    assert mesh.face_edges(0)

    topology = body.topology()
    assert len(topology.faces) == body.face_count
    assert len(topology.edges) == body.edge_count
    assert len(topology.edge_faces) == body.edge_count
    assert topology.face_edges(0)
    assert topology.edge_faces_of(0)
    assert body.topology().tolerance_mm > 0.0
    assert any(face.normal is not None for face in topology.faces)
    assert any((face.radial_dot or 0.0) < -0.5 for face in topology.faces)
    assert any((face.radial_dot or 0.0) > 0.5 for face in topology.faces)

    # Batch circle fitting must align with the edge list, and the fast mode
    # must not silently keep stale circles in the topology cache.
    fast_topology = body.topology(include_circles=False)
    assert len(fast_topology.edges) == body.edge_count
    assert all(edge.circle is None for edge in fast_topology.edges)
    circle_edges = [edge for edge in topology.edges if edge.circle is not None]
    assert circle_edges
    assert all(edge.curve_kind == "circle" for edge in circle_edges)
    assert all(edge.circle["radius"] > 0.0 for edge in circle_edges)
    assert [edge.index for edge in topology.edges] == list(range(body.edge_count))

    assert body.bbox_min[0] <= body.bbox_max[0]
    assert body.contains(body.bbox_min) is False


def test_incremental_reader() -> None:
    if not SAMPLE.is_file():
        pytest.skip(f"missing sample STEP: {SAMPLE}")

    reader = StepDocumentReader.from_path(str(SAMPLE))
    steps = 0
    while reader.step():
        steps += 1
    doc = reader.finish()
    assert steps >= 1
    assert doc.body_count == 1
