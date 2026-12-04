"""Tests for render meshes, playback timeline and the simulation demo CLI."""

from __future__ import annotations

import numpy as np

from antcam_rc4.simulation import (
    HeightfieldBackend,
    HeightfieldSettings,
    MotionKind,
    Move,
    RevolvedToolProfile,
    SimulationTimeline,
    StockBounds,
    make_scene,
    snapshot_to_mesh,
    tool_to_mesh,
)
from antcam_rc4.simulation.cli import run_demo
from antcam_rc4.simulation.demo import build_demo_timeline, demo_jobs, demo_tools
from antcam_rc4.ui.simulation_viewer import _flat_vertices


def _backend() -> HeightfieldBackend:
    stock = StockBounds(0.0, 0.0, 20.0, 20.0, 10.0, 0.0)
    return HeightfieldBackend(stock, HeightfieldSettings(resolution_mm=0.5))


def test_render_mesh_and_tool_mesh_have_triangles() -> None:
    backend = _backend()
    snapshot = backend.snapshot()
    stock = snapshot_to_mesh(snapshot)
    tool = tool_to_mesh(RevolvedToolProfile("flat", 4.0), (10.0, 10.0, 6.0))
    assert stock.triangle_count > 0
    assert tool.triangle_count > 0
    assert stock.vertices.shape[1] == 3
    # Mesh shader expects 9 floats: position + normal + RGB color.
    assert _flat_vertices(stock).shape[1] == 9
    scene = make_scene(snapshot, RevolvedToolProfile("flat", 4.0), (10.0, 10.0, 6.0))
    assert len(scene.meshes) == 2
    assert scene.bbox_max[2] > scene.bbox_min[2]


def test_timeline_playback_frames() -> None:
    backend = _backend()
    tool = RevolvedToolProfile("flat", 4.0)
    moves = [
        Move(MotionKind.CUT, (5.0, 5.0, 6.0), (15.0, 5.0, 6.0)),
        Move(MotionKind.CUT, (15.0, 10.0, 6.0), (5.0, 10.0, 6.0)),
    ]
    timeline = SimulationTimeline.build(backend, moves, tool, step_mm=5.0)
    assert len(timeline.frames) >= 5
    assert timeline.path_segments == (((5.0, 5.0, 6.0), (15.0, 5.0, 6.0)), ((15.0, 10.0, 6.0), (5.0, 10.0, 6.0)))
    assert timeline.frames[0].volume_mm3 > timeline.frames[-1].volume_mm3
    assert timeline.duration_s > 0.0
    assert timeline.frames[-1].tip == (5.0, 10.0, 6.0)


def test_demo_tools_build_timelines() -> None:
    tools = demo_tools()
    assert len(tools) >= 3
    for tool in tools:
        timeline, profile = build_demo_timeline(tool_key=tool.key, step_mm=10.0)
        assert timeline.frames
        assert profile.kind == tool.kind
        assert timeline.frames[-1].snapshot.element_count > 0


def test_all_demo_jobs_build() -> None:
    jobs = demo_jobs()
    assert {job.key for job in jobs} >= {"pocket", "vbit", "ball"}
    for job in jobs:
        timeline, profile = build_demo_timeline(demo_key=job.key, step_mm=10.0)
        assert timeline.frames
        assert timeline.path_segments
        assert profile.kind in {"flat", "vbit", "ball", "bull", "drill"}


def test_demo_timeline_with_heightfield_backend() -> None:
    from antcam_rc4.simulation.backends.heightfield import HeightfieldSnapshot

    timeline, profile = build_demo_timeline(demo_key="pocket", backend_name="heightfield", step_mm=5.0)
    assert timeline.frames
    assert isinstance(timeline.frames[0].snapshot, HeightfieldSnapshot)
    # The cut removes material: volume decreases from the first to the last frame.
    assert timeline.frames[0].volume_mm3 > timeline.frames[-1].volume_mm3
    scene = make_scene(timeline.frames[-1].snapshot, profile, timeline.frames[-1].tip)
    assert any(mesh.normals is not None for mesh in scene.meshes)


def test_cli_demo_report_contract() -> None:
    report, result = run_demo(base_cell_mm=10.0, min_cell_mm=2.5, layer_height_mm=2.0)
    assert report["backend"] == "heightfield"
    assert report["moves"] >= 1
    assert report["removed_volume_mm3"] > 0.0
    assert report["elements"] > 0
    assert result.snapshot is not None


def test_heightfield_render_mesh_is_closed_and_follows_the_cut() -> None:
    backend = _backend()
    backend.apply_move(Move(MotionKind.CUT, (5.0, 10.0, 6.0), (15.0, 10.0, 6.0)), RevolvedToolProfile("flat", 4.0))
    mesh = snapshot_to_mesh(backend.snapshot())
    vertices = mesh.vertices
    assert mesh.triangles.max() < len(vertices)
    assert vertices[:, 2].min() == np.float32(0.0)  # skirt and bottom reach the stock bottom
    assert np.isclose(vertices[:, 2], 6.0).any()  # cut floor
    assert np.isclose(vertices[:, 2], 10.0).any()  # untouched top
    assert mesh.normals is not None and mesh.normals.shape == vertices.shape
    assert np.allclose(np.linalg.norm(mesh.normals, axis=1), 1.0, atol=1e-5)
    # Watertightness by position: every triangle edge has a reversed counterpart. Ring vertices
    # are duplicated at creases, so indices differ but positions coincide (compare rounded).
    tri = mesh.triangles
    a, b, c = vertices[tri[:, 0]], vertices[tri[:, 1]], vertices[tri[:, 2]]
    edges = np.concatenate((np.stack((a, b), axis=1), np.stack((b, c), axis=1), np.stack((c, a), axis=1)))
    keys = np.round(edges, 6).reshape(-1, 6)
    forward = np.sort(keys.reshape(-1, 2, 3), axis=1).reshape(-1, 6)
    _, counts = np.unique(forward, axis=0, return_counts=True)
    assert (counts == 2).all()


def test_heightfield_render_normals_are_smooth_on_top_and_flat_on_walls() -> None:
    backend = _backend()
    snapshot = backend.snapshot()
    mesh = snapshot_to_mesh(snapshot)
    normals = mesh.normals
    assert normals is not None
    inside = snapshot.inside
    # On the untouched flat top the gradient normal points straight up.
    top_indices = np.arange(inside.size)[inside.ravel()]
    top_normals = normals[top_indices]
    assert np.allclose(top_normals[:, 2], 1.0, atol=1e-3)
    # Wall vertices (the duplicated ring) carry a horizontal normal.
    wall_mask = np.abs(normals[:, 2]) < 1e-3
    assert wall_mask.any()
    assert np.all(np.abs(normals[wall_mask, 2]) < 1e-3)
    # Bottom vertices point straight down.
    assert (normals[:, 2] == -1.0).any()


def test_heightfield_render_colors_distinguish_stock_and_cut() -> None:
    backend = _backend()
    backend.apply_move(Move(MotionKind.CUT, (5.0, 10.0, 6.0), (15.0, 10.0, 6.0)), RevolvedToolProfile("flat", 4.0))
    snapshot = backend.snapshot()
    mesh = snapshot_to_mesh(snapshot)
    assert mesh.colors is not None and mesh.colors.shape == mesh.vertices.shape
    inside = snapshot.inside.ravel()
    top_colors = mesh.colors[np.arange(inside.size)[inside]]
    top_z = snapshot.z.ravel()[inside]
    is_cut = top_z < snapshot.bounds.top_z - 1e-4
    assert is_cut.any() and (~is_cut).any()
    cut = top_colors[is_cut]
    stock = top_colors[~is_cut]
    assert (cut[:, 0] > cut[:, 2]).all()  # orange
    assert (stock[:, 2] > stock[:, 0]).all()  # blue


def test_heightfield_render_steep_cells_get_wall_normals() -> None:
    backend = _backend()
    backend.apply_move(Move(MotionKind.CUT, (5.0, 10.0, 6.0), (15.0, 10.0, 6.0)), RevolvedToolProfile("flat", 4.0))
    mesh = snapshot_to_mesh(backend.snapshot())
    normals = mesh.normals
    assert normals is not None
    inside = backend.snapshot().inside.ravel()
    top_normals = normals[np.arange(inside.size)[inside]]
    horizontal = np.abs(top_normals[:, 2]) < 0.5
    assert horizontal.any()


def test_mesh_vertices_expand_through_triangles_with_colors() -> None:
    from antcam_rc4.ui.simulation_viewer import _mesh_vertices

    backend = _backend()
    mesh = snapshot_to_mesh(backend.snapshot())
    data = _mesh_vertices(mesh)
    assert data.shape == (3 * mesh.triangle_count, 9)
    assert mesh.colors is not None
    first = mesh.triangles[0][0]
    assert np.allclose(data[0, 6:9], mesh.colors[first])


def test_mesh_vertices_indexed_is_compact_and_keeps_normals_and_colors() -> None:
    from antcam_rc4.ui.simulation_viewer import _mesh_vertices_indexed

    backend = _backend()
    mesh = snapshot_to_mesh(backend.snapshot())
    interleaved, indices = _mesh_vertices_indexed(mesh)
    # Compact: one row per vertex (not one per triangle corner), indices uint32.
    assert interleaved.shape == (len(mesh.vertices), 9)
    assert indices.dtype == np.uint32
    assert len(indices) == 3 * mesh.triangle_count
    assert indices.max() < len(mesh.vertices)
    # Provided per-vertex normals/colors are preserved on the indexed rows.
    assert mesh.normals is not None and mesh.colors is not None
    assert np.allclose(interleaved[:, 3:6], mesh.normals, atol=1e-6)
    assert np.allclose(interleaved[:, 6:9], mesh.colors, atol=1e-6)


def test_vertex_normals_accumulate_face_normals() -> None:
    from antcam_rc4.simulation.render import vertex_normals

    # Two triangles sharing an edge: the shared vertex gets the sum of both face normals.
    vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], dtype=np.float32)
    triangles = np.array([[0, 1, 2], [1, 3, 2]], dtype=np.int32)
    normals = vertex_normals(vertices, triangles)
    assert np.allclose(normals, [[0, 0, 1]] * 4, atol=1e-6)
