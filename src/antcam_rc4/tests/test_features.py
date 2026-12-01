"""Deterministic feature recognition tests."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("antcam_solidcraft")

from antcam_solidcraft import StepDocument  # noqa: E402

from antcam_rc4.features.contours import reconstruct_face_loops  # noqa: E402
from antcam_rc4.features.graph import FaceGraph  # noqa: E402
from antcam_rc4.features.models import (  # noqa: E402
    ContourSegmentKind,
    FeatureKind,
    FeatureOptions,
)
from antcam_rc4.features.recognizer import recognize_features  # noqa: E402

DATA = Path(__file__).parents[2] / "antcam_rc2" / "tests" / "data"


def _body(name: str):
    path = DATA / name
    if not path.is_file():
        pytest.skip(f"missing STEP fixture: {path}")
    return StepDocument.from_path(str(path)).body(0)


def _recognize(name: str, **options):
    body = _body(name)
    topology = body.topology(include_circles=True)
    graph = recognize_features(body, topology=topology, options=FeatureOptions(**options))
    return body, topology, graph


def test_flange_holes_and_contours() -> None:
    body, topology, graph = _recognize("flange.step")
    holes = graph.by_kind(FeatureKind.HOLE)
    assert len(holes) == 5
    central = next(hole for hole in holes if hole.opening_radius_mm and hole.opening_radius_mm > 10.0)
    assert central.opening_radius_mm == pytest.approx(12.0, abs=1e-3)
    assert central.depth_mm == pytest.approx(18.0, abs=1e-3)
    assert central.through is True
    assert central.entry_z_mm == pytest.approx(body.bbox_max[2], abs=1e-3)

    small = [hole for hole in holes if hole.opening_radius_mm and hole.opening_radius_mm < 4.0]
    assert len(small) == 4
    assert all(hole.depth_mm == pytest.approx(5.0, abs=1e-3) for hole in small)
    assert all(hole.through is False for hole in small)
    assert all(hole.confidence >= 0.9 for hole in holes)

    assert len(graph.by_kind(FeatureKind.FACE_PLANAR)) >= 10
    assert len(graph.by_kind(FeatureKind.CONTOUR)) >= 2
    bosses = graph.by_kind(FeatureKind.BOSS)
    assert len(bosses) == 1
    assert bosses[0].depth_mm == pytest.approx(13.0, abs=1e-3)
    assert all(feature.id.startswith("feat_") for feature in graph.features)
    assert all(0.0 <= feature.confidence <= 1.0 for feature in graph.features)
    assert graph.relations
    assert topology.face_edges(0)


def test_bottle_holes_do_not_include_external_cylinders() -> None:
    _, _, graph = _recognize("bottle_opener.step")
    holes = graph.by_kind(FeatureKind.HOLE)
    assert len(holes) >= 5
    assert all(hole.opening_radius_mm is not None for hole in holes)
    # The bottle body has an external r=6 cylinder; it must not be reported as a hole.
    assert not any(abs(hole.opening_radius_mm - 6.0) < 0.1 for hole in holes if hole.opening_radius_mm)
    assert any(hole.through for hole in holes)
    assert any(hole.depth_mm and hole.depth_mm > 10.0 for hole in holes)


def test_spider_stepped_holes_are_not_pockets() -> None:
    _, _, graph = _recognize("mounting_spider.step")
    holes = graph.by_kind(FeatureKind.HOLE)
    radii = sorted({round(hole.opening_radius_mm or 0.0, 2) for hole in holes})
    assert 1.8 in radii
    assert 3.35 in radii
    assert 17.0 in radii
    # r=1.8 / r=3.35 counterbores share a centre and must not become pockets.
    counterbore_floors = {30, 44, 54}
    assert not any(
        pocket.face_indices and pocket.face_indices[0] in counterbore_floors
        for pocket in graph.by_kind(FeatureKind.POCKET)
    )
    assert any("coaxial radius step" in warning for hole in holes for warning in hole.warnings)


def test_face_graph_and_loop_reconstruction() -> None:
    body = _body("flange.step")
    topology = body.topology(include_circles=True)
    graph = FaceGraph.from_topology(topology, bbox_min=body.bbox_min, bbox_max=body.bbox_max)
    assert len(graph.faces) == body.face_count
    assert graph.face(0).neighbors
    assert graph.faces_of_edge(0) == tuple(topology.edge_faces_of(0))

    top = next(face for face in graph.faces if face.is_planar and face.centroid[2] > 4.9)
    loops = reconstruct_face_loops(top, topology, tolerance_mm=1e-4)
    assert loops
    assert loops[0].closed
    assert loops[0].area_mm2 > 0.0
    assert len(loops[0].edge_indices) >= 2


def test_contours_use_exact_line_and_arc_segments() -> None:
    _, _, graph = _recognize("flange.step")
    contours = graph.by_kind(FeatureKind.CONTOUR)
    assert contours
    contour = next(
        feature
        for feature in contours
        if len(feature.contour_segments) >= 4
        and any(segment.kind is ContourSegmentKind.ARC for segment in feature.contour_segments)
    )
    kinds = {segment.kind for segment in contour.contour_segments}
    assert ContourSegmentKind.LINE in kinds
    assert ContourSegmentKind.ARC in kinds
    assert all(segment.exact for segment in contour.contour_segments)
    arcs = [segment for segment in contour.contour_segments if segment.kind is ContourSegmentKind.ARC]
    assert all(segment.center is not None for segment in arcs)
    assert all(segment.axis is not None for segment in arcs)
    assert all(segment.radius and segment.radius > 0.0 for segment in arcs)
    assert all(segment.angle and segment.angle > 0.0 for segment in arcs)
    assert contour.area_mm2 == pytest.approx(8417.0973, abs=0.01)
    assert contour.to_dict()["contour_segments"]


def test_recognizer_is_reproducible() -> None:
    body = _body("flange.step")
    topology = body.topology(include_circles=True)
    first = recognize_features(body, topology=topology)
    second = recognize_features(body, topology=topology)
    assert first.to_dict() == second.to_dict()


def test_options_disable_features_and_filter_holes() -> None:
    body = _body("flange.step")
    topology = body.topology(include_circles=True)
    only_planar = recognize_features(
        body,
        topology=topology,
        options=FeatureOptions(include_holes=False, include_contours=False, include_pockets=False),
    )
    assert only_planar.by_kind(FeatureKind.HOLE) == ()
    assert only_planar.by_kind(FeatureKind.CONTOUR) == ()

    large_holes = recognize_features(
        body,
        topology=topology,
        options=FeatureOptions(min_hole_diameter_mm=10.0),
    )
    holes = large_holes.by_kind(FeatureKind.HOLE)
    assert len(holes) == 1
    assert holes[0].opening_radius_mm == pytest.approx(12.0, abs=1e-3)


def test_non_vertical_hole_is_recognized_and_tagged(tmp_path: Path) -> None:
    pytest.importorskip("OCP")
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer

    base = BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    cylinder = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(-5, 15, 5), gp_Dir(1, 0, 0)),
        3,
        50,
    ).Shape()
    path = tmp_path / "horizontal_hole.step"
    writer = STEPControl_Writer()
    assert writer.Transfer(
        BRepAlgoAPI_Cut(base, cylinder).Shape(),
        STEPControl_StepModelType.STEPControl_AsIs,
    ) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone

    body = StepDocument.from_path(str(path)).body(0)
    graph = recognize_features(body, topology=body.topology(include_circles=True))
    holes = graph.by_kind(FeatureKind.HOLE)
    assert len(holes) == 1
    hole = holes[0]
    assert hole.axis == pytest.approx((1.0, 0.0, 0.0), abs=1e-6)
    assert hole.opening_radius_mm == pytest.approx(3.0, abs=1e-3)
    assert hole.depth_mm == pytest.approx(40.0, abs=1e-3)
    assert hole.through is True
    assert hole.setup == "indexed_4axis"
    assert any("indexed 4th axis" in warning for warning in hole.warnings)

    vertical_only = recognize_features(
        body,
        topology=body.topology(include_circles=True),
        options=FeatureOptions(require_vertical_holes=True),
    )
    assert not vertical_only.by_kind(FeatureKind.HOLE)


def test_synthetic_open_pocket(tmp_path: Path) -> None:
    pytest.importorskip("OCP")
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer

    base = BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    notch = BRepPrimAPI_MakeBox(gp_Pnt(-5, 10, 5), 10, 10, 10).Shape()
    path = tmp_path / "open_pocket.step"
    writer = STEPControl_Writer()
    assert writer.Transfer(
        BRepAlgoAPI_Cut(base, notch).Shape(),
        STEPControl_StepModelType.STEPControl_AsIs,
    ) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone

    body = StepDocument.from_path(str(path)).body(0)
    graph = recognize_features(body, topology=body.topology(include_circles=True))
    pockets = graph.by_kind(FeatureKind.POCKET)
    assert len(pockets) == 1
    pocket = pockets[0]
    assert pocket.role == "open_pocket"
    assert pocket.open is True
    assert pocket.open_sides == 1
    assert pocket.opening_width_mm == pytest.approx(10.0, abs=1e-3)
    assert pocket.slot_width_mm is None
    assert pocket.depth_mm == pytest.approx(5.0, abs=1e-3)


def test_synthetic_pocket_and_slot(tmp_path: Path) -> None:
    pytest.importorskip("OCP")
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer

    def write(shape, path: Path) -> None:
        writer = STEPControl_Writer()
        assert writer.Transfer(shape, STEPControl_StepModelType.STEPControl_AsIs) == IFSelect_RetDone
        assert writer.Write(str(path)) == IFSelect_RetDone

    base = BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    pocket_tool = BRepPrimAPI_MakeBox(gp_Pnt(10, 10, 5), 20, 10, 10).Shape()
    pocket_path = tmp_path / "pocket.step"
    write(BRepAlgoAPI_Cut(base, pocket_tool).Shape(), pocket_path)

    slot_tool = BRepPrimAPI_MakeBox(gp_Pnt(-5, 12, 5), 50, 6, 10).Shape()
    slot_path = tmp_path / "slot.step"
    write(BRepAlgoAPI_Cut(base, slot_tool).Shape(), slot_path)

    pocket_body = StepDocument.from_path(str(pocket_path)).body(0)
    pocket_graph = recognize_features(
        pocket_body,
        topology=pocket_body.topology(include_circles=True),
    )
    pockets = pocket_graph.by_kind(FeatureKind.POCKET)
    assert len(pockets) == 1
    assert pockets[0].role == "closed_pocket"
    assert pockets[0].open is False
    assert pockets[0].open_sides == 0
    assert pockets[0].depth_mm == pytest.approx(5.0, abs=1e-3)
    assert pockets[0].area_mm2 == pytest.approx(200.0, abs=1e-2)
    assert pockets[0].confidence >= 0.8
    assert pockets[0].contour_segments
    contour = next(
        feature
        for feature in pocket_graph.by_kind(FeatureKind.CONTOUR)
        if feature.face_indices == (pockets[0].face_indices[0],)
    )
    assert contour.contour_segments
    assert all(segment.kind is ContourSegmentKind.LINE for segment in contour.contour_segments)
    assert all(segment.exact for segment in contour.contour_segments)

    slot_body = StepDocument.from_path(str(slot_path)).body(0)
    slot_graph = recognize_features(
        slot_body,
        topology=slot_body.topology(include_circles=True),
    )
    slots = slot_graph.by_kind(FeatureKind.SLOT)
    assert len(slots) == 1
    assert slots[0].role == "open_slot"
    assert slots[0].open is True
    assert slots[0].open_sides == 2
    assert slots[0].opening_width_mm == pytest.approx(6.0, abs=1e-3)
    assert slots[0].slot_width_mm == pytest.approx(6.0, abs=1e-3)
    assert slots[0].slot_length_mm == pytest.approx(40.0, abs=1e-3)
    assert slots[0].depth_mm == pytest.approx(5.0, abs=1e-3)
    assert slots[0].area_mm2 == pytest.approx(240.0, abs=1e-2)

    not_a_slot = recognize_features(
        slot_body,
        topology=slot_body.topology(include_circles=True),
        options=FeatureOptions(slot_min_aspect_ratio=20.0),
    )
    assert not not_a_slot.by_kind(FeatureKind.SLOT)
    assert any(pocket.role == "open_pocket" for pocket in not_a_slot.by_kind(FeatureKind.POCKET))

def _write_shape(shape, path: Path) -> None:
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer

    writer = STEPControl_Writer()
    assert writer.Transfer(shape, STEPControl_StepModelType.STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone


def test_synthetic_boss(tmp_path: Path) -> None:
    pytest.importorskip("OCP")
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    base = BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    boss = BRepPrimAPI_MakeBox(gp_Pnt(15, 10, 10), 10, 10, 5).Shape()
    path = tmp_path / "boss.step"
    _write_shape(BRepAlgoAPI_Fuse(base, boss).Shape(), path)

    body = StepDocument.from_path(str(path)).body(0)
    graph = recognize_features(body, topology=body.topology(include_circles=True))
    bosses = graph.by_kind(FeatureKind.BOSS)
    assert len(bosses) == 1
    feature = bosses[0]
    assert feature.depth_mm == pytest.approx(5.0, abs=1e-3)
    assert feature.axis == pytest.approx((0.0, 0.0, 1.0), abs=1e-6)
    assert feature.role == "boss"
    assert feature.area_mm2 == pytest.approx(100.0, abs=1e-3)
    assert feature.confidence >= 0.9


def test_synthetic_chamfer(tmp_path: Path) -> None:
    pytest.importorskip("OCP")
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    base = BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    cone = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(20, 15, 10), gp_Dir(0, 0, -1)), 8, 3, 3).Shape()
    path = tmp_path / "chamfer.step"
    _write_shape(BRepAlgoAPI_Cut(base, cone).Shape(), path)

    body = StepDocument.from_path(str(path)).body(0)
    graph = recognize_features(body, topology=body.topology(include_circles=True))
    chamfers = graph.by_kind(FeatureKind.CHAMFER)
    assert len(chamfers) == 1
    feature = chamfers[0]
    assert feature.depth_mm == pytest.approx(3.0, abs=1e-3)
    assert feature.opening_radius_mm == pytest.approx(8.0, abs=1e-3)
    assert feature.role == "chamfer"
    assert feature.confidence >= 0.8


def test_synthetic_fillet(tmp_path: Path) -> None:
    pytest.importorskip("OCP")
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus

    path = tmp_path / "fillet.step"
    _write_shape(BRepPrimAPI_MakeTorus(10, 2).Shape(), path)

    body = StepDocument.from_path(str(path)).body(0)
    graph = recognize_features(body, topology=body.topology(include_circles=True))
    fillets = graph.by_kind(FeatureKind.FILLET)
    assert len(fillets) == 1
    feature = fillets[0]
    assert feature.opening_radius_mm == pytest.approx(2.0, abs=1e-3)
    assert feature.depth_mm == pytest.approx(2.0, abs=1e-3)
    assert feature.role == "fillet"
    assert feature.confidence >= 0.8

