"""Part analysis service (import + feature recognition) and feature summaries."""

from __future__ import annotations

from pathlib import Path

from antcam_rc4.features.describe import feature_summary
from antcam_rc4.features.models import FeatureKind
from antcam_rc4.part import analyze_part

DATA = Path(__file__).parent / "data" / "step"


def test_analyze_part_recognizes_features_per_body() -> None:
    events: list[str] = []
    analysis = analyze_part(DATA / "flange.step", progress=lambda stage, done, total: events.append(stage))
    assert "mesh" in events
    assert len(analysis.graphs) == len(analysis.model.bodies) == 1
    graph = analysis.graphs[0]
    assert graph is not None
    assert graph.body_id == "body0"
    assert len(graph.by_kind(FeatureKind.HOLE)) == 5
    assert analysis.feature_count == len(graph.features)
    assert analysis.feature_warnings == ()
    # Feature faces are valid indices of the display mesh (tri_face) of the same body.
    body = analysis.model.bodies[0]
    faces = {face for feature in graph.features for face in feature.face_indices}
    assert faces <= set(body.tri_face.tolist())


def test_open_body_is_imported_without_features() -> None:
    analysis = analyze_part(DATA / "planar_surf.stp")
    assert analysis.model.bodies
    assert analysis.graphs == (None,)
    assert any("open body" in warning for warning in analysis.feature_warnings)


def test_feature_summaries() -> None:
    graph = analyze_part(DATA / "synthetic" / "horizontal_hole.step").graphs[0]
    assert graph is not None
    hole = graph.by_kind(FeatureKind.HOLE)[0]
    assert feature_summary(hole) == "Ø6.00 · depth 40.00 · through · 4th axis"

    slot_graph = analyze_part(DATA / "synthetic" / "open_slot.step").graphs[0]
    assert slot_graph is not None
    slot = slot_graph.by_kind(FeatureKind.SLOT)[0]
    assert feature_summary(slot) == "open slot · w 6.00 · l 40.00 · depth 5.00 · open (2)"
