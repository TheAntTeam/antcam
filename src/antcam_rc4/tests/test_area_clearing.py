"""Tests for the first tool-aware 2.5D area-clearing pass."""

from __future__ import annotations

from dataclasses import replace

from antcam_rc4.calculators.presets import MATERIALS, TOOLS
from antcam_rc4.tooling.models import ToolModel
from antcam_rc4.toolpath.area_clearing import ClearingSettings, clear_area
from antcam_rc4.toolpath.capabilities import EntryMethod, MaterialContext, ToolAsset


def _square(width: float, height: float) -> list[tuple[float, float]]:
    return [(0.0, 0.0), (width, 0.0), (width, height), (0.0, height)]


def test_offset_clearing_uses_tool_radius_and_entry_decision() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["o_flute_3_175"])
    material = MaterialContext.from_material_spec(MATERIALS["acrylic"])
    result = clear_area(
        tool,
        material,
        _square(40.0, 30.0),
        settings=ClearingSettings(
            depth_mm=2.0,
            stepdown_mm=1.0,
            stepover_mm=1.0,
            available_ramp_length_mm=20.0,
        ),
    )
    assert result.loops
    assert result.entry.allowed
    assert result.entry.selected is EntryMethod.RAMP
    assert result.offset_mm == tool.radius_mm
    assert result.stepover_mm == 1.0
    assert result.depth_passes == 2
    assert result.total_length_mm > 0.0
    assert all(loop.points[0] == loop.points[-1] for loop in result.loops)


def test_islands_are_kept_clear() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"])
    material = MaterialContext.from_material_spec(MATERIALS["wood_soft"])
    result = clear_area(
        tool,
        material,
        _square(40.0, 30.0),
        holes=[[(15.0, 10.0), (25.0, 10.0), (25.0, 20.0), (15.0, 20.0)]],
        settings=ClearingSettings(
            depth_mm=3.0,
            stepdown_mm=1.0,
            stepover_mm=1.0,
            available_ramp_length_mm=20.0,
        ),
    )
    assert result.loops
    assert any(loop.kind == "island" for loop in result.loops)


def test_tool_that_does_not_fit_produces_no_loops() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["flat_6mm_2f"])
    material = MaterialContext.from_family("wood")
    result = clear_area(
        tool,
        material,
        _square(4.0, 4.0),
        settings=ClearingSettings(
            depth_mm=1.0,
            stepdown_mm=1.0,
            stepover_mm=1.0,
            available_ramp_length_mm=10.0,
        ),
    )
    assert not result.loops
    assert not result.allowed
    assert any("does not fit" in warning or "empty" in warning for warning in result.warnings)


def test_stepover_above_diameter_is_clamped_and_warned() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"])
    material = MaterialContext.from_family("wood")
    result = clear_area(
        tool,
        material,
        _square(40.0, 30.0),
        settings=ClearingSettings(
            depth_mm=1.0,
            stepdown_mm=1.0,
            stepover_mm=10.0,
            available_ramp_length_mm=20.0,
        ),
    )
    assert result.stepover_mm == tool.diameter_mm
    assert any("clamped" in warning for warning in result.warnings)


def test_center_cutting_tool_can_plunge_when_ramp_is_absent() -> None:
    model = ToolModel(
        id="center",
        name="center cutter",
        kind="flat",
        diameter_mm=3.175,
        flutes=2,
        center_cutting=True,
        plunge_capable=True,
        ramp_capable=False,
        helix_capable=False,
    )
    tool = ToolAsset.from_tool_model(model)
    material = MaterialContext.from_family("aluminum")
    result = clear_area(
        tool,
        material,
        _square(20.0, 20.0),
        settings=ClearingSettings(
            depth_mm=2.0,
            stepdown_mm=1.0,
            stepover_mm=1.0,
            available_ramp_length_mm=0.0,
        ),
    )
    assert result.entry.selected is EntryMethod.PLUNGE
    assert result.entry.allowed


def test_entry_blocked_keeps_loops_but_result_not_allowed() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["o_flute_2mm"])
    material = MaterialContext.from_material_spec(MATERIALS["acrylic"])
    result = clear_area(
        tool,
        material,
        _square(20.0, 20.0),
        settings=ClearingSettings(
            depth_mm=2.0,
            stepdown_mm=1.0,
            stepover_mm=1.0,
            available_ramp_length_mm=0.0,
        ),
    )
    assert result.loops
    assert not result.entry.allowed
    assert not result.allowed
    assert any("entry is blocked" in warning for warning in result.warnings)


def test_worn_tool_blocks_entry() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"]).with_wear(1.0)
    material = MaterialContext.from_family("wood")
    result = clear_area(
        tool,
        material,
        _square(20.0, 20.0),
        settings=ClearingSettings(
            depth_mm=2.0,
            stepdown_mm=1.0,
            stepover_mm=1.0,
            available_ramp_length_mm=20.0,
        ),
    )
    assert not result.entry.allowed
    assert not result.allowed


def test_clearing_is_deterministic() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"])
    material = MaterialContext.from_family("wood")
    settings = ClearingSettings(
        depth_mm=2.0,
        stepdown_mm=1.0,
        stepover_mm=1.0,
        available_ramp_length_mm=20.0,
    )
    first = clear_area(tool, material, _square(40.0, 30.0), settings=settings)
    second = clear_area(tool, material, _square(40.0, 30.0), settings=settings)
    assert [loop.points for loop in first.loops] == [loop.points for loop in second.loops]


def test_unknown_strategy_is_rejected() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"])
    material = MaterialContext.from_family("wood")
    settings = replace(
        ClearingSettings(
            depth_mm=2.0,
            stepdown_mm=1.0,
            stepover_mm=1.0,
            available_ramp_length_mm=20.0,
        ),
        strategy="adaptive",  # type: ignore[arg-type]
    )
    try:
        clear_area(tool, material, _square(20.0, 20.0), settings=settings)
    except ValueError as exc:
        assert "unsupported clearing strategy" in str(exc)
    else:
        raise AssertionError("adaptive strategy should be rejected in Phase 2")
