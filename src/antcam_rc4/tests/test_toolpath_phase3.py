"""Tests for Phase 3: ordering, trochoidal, rest, finishing, engagement."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from shapely.geometry import Polygon

from antcam_rc4.calculators.presets import MATERIALS, TOOLS
from antcam_rc4.tooling.models import ToolModel
from antcam_rc4.toolpath.area_clearing import ClearingSettings, clear_area
from antcam_rc4.toolpath.capabilities import EntryMethod, MaterialContext, ToolAsset
from antcam_rc4.toolpath.engagement import estimate_engagement
from antcam_rc4.toolpath.finishing import FinishingSettings, finish_contour
from antcam_rc4.toolpath.ordering import nearest_neighbor, order_loops, sequence_cost
from antcam_rc4.toolpath.rest import rest_machining, rest_region
from antcam_rc4.toolpath.trochoidal import TrochoidalSettings, trochoidal_slot

Point2 = tuple[float, float]


@dataclass(frozen=True)
class FakeLoop:
    start: Point2
    end: Point2


def _square(width: float, height: float) -> list[Point2]:
    return [(0.0, 0.0), (width, 0.0), (width, height), (0.0, height)]


def _tool(tool_id: str = "flat_3_175_2f") -> ToolAsset:
    return ToolAsset.from_tool_spec(TOOLS[tool_id])


def _material(material_id: str = "wood_soft") -> MaterialContext:
    return MaterialContext.from_material_spec(MATERIALS[material_id])


def test_ordering_is_deterministic_and_not_worse_than_nearest() -> None:
    loops = [
        FakeLoop((10.0, 0.0), (11.0, 0.0)),
        FakeLoop((0.0, 10.0), (1.0, 10.0)),
        FakeLoop((20.0, 20.0), (21.0, 20.0)),
        FakeLoop((5.0, 5.0), (6.0, 5.0)),
    ]
    nearest = nearest_neighbor(loops, start_point=(0.0, 0.0))
    ordered = order_loops(loops, start_point=(0.0, 0.0), retract_cost_mm=5.0)
    assert ordered == order_loops(loops, start_point=(0.0, 0.0), retract_cost_mm=5.0)
    assert sequence_cost(ordered, start_point=(0.0, 0.0)) <= sequence_cost(nearest, start_point=(0.0, 0.0)) + 1e-9
    assert order_loops([], start_point=(0.0, 0.0)) == []
    one = [FakeLoop((0.0, 0.0), (1.0, 0.0))]
    assert order_loops(one) == one


def test_trochoidal_slot_generates_loops_and_ramp_entry() -> None:
    tool = _tool("o_flute_3_175")
    result = trochoidal_slot(
        tool,
        _material("acrylic"),
        (0.0, 0.0),
        (40.0, 0.0),
        TrochoidalSettings(
            slot_width_mm=6.0,
            depth_mm=2.0,
            stepdown_mm=1.0,
            pitch_mm=2.0,
            available_ramp_length_mm=20.0,
        ),
    )
    assert result.points
    assert result.loop_count > 0
    assert result.entry.selected is EntryMethod.RAMP
    assert result.allowed
    assert result.loop_radius_mm == pytest.approx((6.0 - tool.diameter_mm) / 2.0)
    assert result.depth_passes == 2


def test_trochoidal_slot_rejects_narrow_slot() -> None:
    tool = _tool("flat_3_175_2f")
    result = trochoidal_slot(
        tool,
        _material(),
        (0.0, 0.0),
        (20.0, 0.0),
        TrochoidalSettings(
            slot_width_mm=2.0,
            depth_mm=1.0,
            stepdown_mm=1.0,
            available_ramp_length_mm=20.0,
        ),
    )
    assert not result.points
    assert result.blocked_reasons
    assert not result.allowed


def test_trochoidal_slot_degenerates_to_straight_line() -> None:
    tool = _tool("flat_3_175_2f")
    result = trochoidal_slot(
        tool,
        _material(),
        (0.0, 0.0),
        (20.0, 0.0),
        TrochoidalSettings(
            slot_width_mm=tool.diameter_mm,
            depth_mm=1.0,
            stepdown_mm=1.0,
            available_ramp_length_mm=20.0,
        ),
    )
    assert result.loop_radius_mm == 0.0
    assert result.loop_count == 1
    assert len(result.points) == 2


def test_trochoidal_entry_blocked_still_returns_preview_path() -> None:
    tool = _tool("o_flute_3_175")
    result = trochoidal_slot(
        tool,
        _material("acrylic"),
        (0.0, 0.0),
        (40.0, 0.0),
        TrochoidalSettings(
            slot_width_mm=6.0,
            depth_mm=2.0,
            stepdown_mm=1.0,
            pitch_mm=2.0,
            available_ramp_length_mm=0.0,
        ),
    )
    assert result.points
    assert not result.entry.allowed
    assert not result.allowed


def test_rest_machining_finds_residual_after_large_tool() -> None:
    big = _tool("flat_6mm_2f")
    small = ToolAsset.from_tool_model(
        ToolModel(
            id="small_1mm",
            name="1 mm flat",
            kind="flat",
            diameter_mm=1.0,
            flutes=2,
            center_cutting=False,
            plunge_capable=False,
            ramp_capable=True,
        )
    )
    material = _material()
    previous = clear_area(
        big,
        material,
        _square(40.0, 30.0),
        settings=ClearingSettings(
            depth_mm=2.0,
            stepdown_mm=1.0,
            stepover_mm=1.5,
            available_ramp_length_mm=20.0,
        ),
    )
    rest = rest_region(
        _square(40.0, 30.0),
        previous_loops=previous.loops,
        previous_tool=big,
    )
    assert rest.area_mm2 > 0.0
    assert rest.polygons

    result = rest_machining(
        _square(40.0, 30.0),
        previous_loops=previous.loops,
        previous_tool=big,
        new_tool=small,
        material=material,
        settings=ClearingSettings(
            depth_mm=2.0,
            stepdown_mm=1.0,
            stepover_mm=0.4,
            available_ramp_length_mm=20.0,
        ),
    )
    assert result.results
    assert result.total_loops > 0
    assert result.total_length_mm > 0.0


def test_rest_region_with_island() -> None:
    tool = _tool("flat_3_175_2f")
    result = rest_region(
        _square(40.0, 30.0),
        holes=[[(15.0, 10.0), (25.0, 10.0), (25.0, 20.0), (15.0, 20.0)]],
        previous_loops=[],
        previous_tool=tool,
    )
    assert result.area_mm2 > 0.0


def test_finish_contour_and_scallop() -> None:
    tool = _tool("ball_3_175_2f")
    result = finish_contour(
        tool,
        _material(),
        _square(40.0, 30.0),
        settings=FinishingSettings(
            depth_mm=2.0,
            stepdown_mm=1.0,
            stepover_mm=0.5,
            available_ramp_length_mm=20.0,
        ),
    )
    assert result.loops
    assert result.entry.allowed
    assert result.exit_decision.lead_out is True
    assert result.scallop_mm is not None and result.scallop_mm > 0.0
    assert result.total_length_mm > 0.0


def test_finish_contour_tool_too_large() -> None:
    tool = _tool("flat_6mm_2f")
    result = finish_contour(
        tool,
        _material(),
        _square(5.0, 5.0),
        settings=FinishingSettings(
            depth_mm=1.0,
            stepdown_mm=1.0,
            stepover_mm=0.5,
            available_ramp_length_mm=10.0,
        ),
    )
    assert not result.loops
    assert not result.allowed
    assert any("does not fit" in warning for warning in result.warnings)


def test_engagement_estimator() -> None:
    region = Polygon(_square(40.0, 30.0))
    tool = _tool("flat_3_175_2f")
    side_path = [(0.0, 2.0), (0.0, 28.0)]
    report = estimate_engagement(region, side_path, tool)
    assert 0.4 < report.avg_fraction < 0.6

    center_path = [(5.0, 15.0), (35.0, 15.0)]
    high = estimate_engagement(region, center_path, tool)
    assert high.max_fraction > 0.75
    assert high.warnings
    assert high.avg_fraction > report.avg_fraction
