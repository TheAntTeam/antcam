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


def test_cli_demo_report_contract() -> None:
    report, result = run_demo(base_cell_mm=10.0, min_cell_mm=2.5, layer_height_mm=2.0)
    assert report["backend"] == "smooth_columns"
    assert report["moves"] >= 1
    assert report["removed_volume_mm3"] > 0.0
    assert report["columns"] > 0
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
    # Every edge of a closed surface is shared by exactly two triangles.
    tri = mesh.triangles
    edges = np.sort(np.concatenate((tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]])), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    assert (counts == 2).all()
