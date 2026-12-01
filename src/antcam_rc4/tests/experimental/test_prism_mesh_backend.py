"""Tests for the layered adaptive prism-mesh backend."""

from __future__ import annotations

import math

import pytest

from antcam_rc4.features.models import (
    ContourSegment,
    ContourSegmentKind,
    FeatureGraph,
    FeatureKind,
    MachiningFeature,
)
from antcam_rc4.simulation import (
    CollisionKind,
    MotionKind,
    Move,
    RevolvedToolProfile,
    StockBounds,
    create_backend,
)
from antcam_rc4.simulation.experimental.feature_mesh import (
    FeatureMeshSettings,
    build_feature_mesh,
)
from antcam_rc4.simulation.experimental.mesh import (
    PrismKind,
)
from antcam_rc4.simulation.experimental.prism_mesh import (
    PrismMeshBackend,
)


def _line(edge_index: int, start: tuple[float, float, float], end: tuple[float, float, float]) -> ContourSegment:
    return ContourSegment(
        edge_index=edge_index,
        kind=ContourSegmentKind.LINE,
        start=start,
        end=end,
        points=(start, end),
        exact=True,
    )


def _pocket_feature(
    x0: float = 10.0,
    y0: float = 10.0,
    x1: float = 40.0,
    y1: float = 30.0,
    floor_z: float = 8.0,
    top_z: float = 10.0,
) -> MachiningFeature:
    edges = (
        _line(0, (x0, y0, top_z), (x1, y0, top_z)),
        _line(1, (x1, y0, top_z), (x1, y1, top_z)),
        _line(2, (x1, y1, top_z), (x0, y1, top_z)),
        _line(3, (x0, y1, top_z), (x0, y0, top_z)),
    )
    return MachiningFeature(
        id="feat_pocket",
        kind=FeatureKind.POCKET,
        body_id="body",
        face_indices=(1, 2, 3, 4, 5),
        edge_indices=(0, 1, 2, 3),
        bbox_min=(x0, y0, floor_z),
        bbox_max=(x1, y1, top_z),
        depth_mm=top_z - floor_z,
        opening_radius_mm=math.sqrt((x1 - x0) * (y1 - y0) / math.pi),
        axis=(0.0, 0.0, 1.0),
        through=False,
        area_mm2=(x1 - x0) * (y1 - y0),
        confidence=0.9,
        role="closed_pocket",
        entry_z_mm=top_z,
        contour_segments=edges,
    )


def _hole_feature(
    cx: float = 45.0,
    cy: float = 35.0,
    radius: float = 5.0,
    bottom_z: float = 0.0,
    top_z: float = 10.0,
) -> MachiningFeature:
    return MachiningFeature(
        id="feat_hole",
        kind=FeatureKind.HOLE,
        body_id="body",
        face_indices=(10,),
        bbox_min=(cx - radius, cy - radius, bottom_z),
        bbox_max=(cx + radius, cy + radius, top_z),
        depth_mm=top_z - bottom_z,
        opening_radius_mm=radius,
        axis=(0.0, 0.0, 1.0),
        through=True,
        area_mm2=math.pi * radius * radius,
        confidence=0.95,
        role="hole",
        entry_z_mm=top_z,
        setup="3axis",
    )


def _graph(*features: MachiningFeature) -> FeatureGraph:
    return FeatureGraph(body_id="body", features=tuple(features))


def test_feature_mesh_builds_layers_and_boundary_prisms() -> None:
    stock = StockBounds(0.0, 0.0, 60.0, 50.0, 10.0, 0.0)
    graph = _graph(_pocket_feature(13.3, 12.2, 36.7, 27.8))
    build = build_feature_mesh(
        graph,
        stock,
        FeatureMeshSettings(base_cell_mm=10.0, min_cell_mm=2.5, layer_height_mm=2.0),
    )
    assert build.layers
    assert len(build.layers) == 5  # 0-8 in four 2 mm layers + 8-10
    assert any(layer.boundary_cells > 0 for layer in build.layers)
    assert any(prism.kind is PrismKind.TRI for layer in build.layers for prism in layer.prisms)
    assert sum(len(layer.prisms) for layer in build.layers) > 0
    assert build.stats


def test_prism_backend_from_feature_graph_and_volume() -> None:
    stock = StockBounds(0.0, 0.0, 60.0, 50.0, 10.0, 0.0)
    graph = _graph(_pocket_feature())
    backend = PrismMeshBackend.from_feature_graph(
        graph,
        stock,
        FeatureMeshSettings(base_cell_mm=10.0, min_cell_mm=2.5, layer_height_mm=2.0),
    )
    assert backend.capabilities.supports_vertical_walls
    assert not backend.capabilities.supports_inclined_surfaces
    assert backend.volume_mm3() < 60.0 * 50.0 * 10.0
    assert backend.snapshot().element_count > 0
    assert backend.fingerprint() == backend.fingerprint()

    registered = create_backend(
        "prism_mesh",
        stock,
        {"graph": graph, "settings": {"base_cell_mm": 10.0, "min_cell_mm": 2.5, "layer_height_mm": 2.0}},
    )
    assert isinstance(registered, PrismMeshBackend)


def test_prism_backend_hole_is_removed_in_all_layers() -> None:
    stock = StockBounds(0.0, 0.0, 60.0, 50.0, 10.0, 0.0)
    backend = PrismMeshBackend.from_feature_graph(
        _graph(_hole_feature()),
        stock,
        FeatureMeshSettings(base_cell_mm=10.0, min_cell_mm=2.5, layer_height_mm=2.0),
    )
    assert backend.volume_mm3() < 60.0 * 50.0 * 10.0
    assert all(layer.volume < 60.0 * 50.0 * layer.height for layer in backend.layers)


def test_prism_backend_apply_move_removes_upper_layers() -> None:
    stock = StockBounds(0.0, 0.0, 20.0, 20.0, 10.0, 0.0)
    backend = PrismMeshBackend.from_feature_graph(
        _graph(),
        stock,
        FeatureMeshSettings(base_cell_mm=10.0, min_cell_mm=5.0, layer_height_mm=2.0),
    )
    tool = RevolvedToolProfile("flat", 4.0)
    before = backend.volume_mm3()
    delta = backend.apply_move(
        Move(MotionKind.CUT, (10.0, 5.0, 6.0), (10.0, 15.0, 6.0)),
        tool,
    )
    assert delta.changed
    assert delta.removed_volume_mm3 > 0.0
    assert backend.volume_mm3() < before
    # Layers below the tool tip remain.
    assert any(layer.z1 <= 6.0 and layer.prisms for layer in backend.layers)


def test_prism_backend_cuts_layer_wise_with_flat_profile() -> None:
    stock = StockBounds(0.0, 0.0, 20.0, 20.0, 10.0, 0.0)
    tool = RevolvedToolProfile("flat", 4.0)
    move = Move(MotionKind.CUT, (10.0, 5.0, 7.0), (10.0, 15.0, 7.0))
    backend = PrismMeshBackend.from_feature_graph(
        _graph(),
        stock,
        FeatureMeshSettings(base_cell_mm=10.0, min_cell_mm=5.0, layer_height_mm=2.0),
        moves=[move],
        tool=tool,
    )
    before = backend.volume_mm3()
    backend.apply_move(move, tool)
    # Z=7 is a layer boundary because the backend receives the toolpath.
    below = next(layer for layer in backend.layers if layer.z1 == pytest.approx(7.0))
    assert below.volume == pytest.approx(20.0 * 20.0 * (below.z1 - below.z0))
    above = next(layer for layer in backend.layers if layer.z0 == pytest.approx(7.0))
    full_above = 20.0 * 20.0 * (above.z1 - above.z0)
    assert above.volume < full_above
    assert backend.volume_mm3() < before


def test_prism_rest_engagement_and_collision() -> None:
    stock = StockBounds(0.0, 0.0, 20.0, 20.0, 10.0, 0.0)
    backend = PrismMeshBackend.from_feature_graph(
        _graph(),
        stock,
        FeatureMeshSettings(base_cell_mm=10.0, min_cell_mm=5.0, layer_height_mm=2.0),
    )
    rest = backend.rest_state(6.0)
    assert rest.excess_volume_mm3 > 0.0
    assert rest.regions

    tool = RevolvedToolProfile("flat", 4.0)
    sample = backend.engagement_at((10.0, 10.0, 6.0), tool)
    assert sample.radial_fraction > 0.0
    assert sample.axial_engagement_mm > 0.0

    issues = backend.collision_checks(
        Move(MotionKind.RAPID, (5.0, 5.0, 5.0), (15.0, 5.0, 5.0)),
        tool,
    )
    assert any(issue.kind is CollisionKind.RAPID_THROUGH_MATERIAL for issue in issues)
