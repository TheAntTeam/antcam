"""Tests for the tool-aware entry/exit decision layer."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from antcam_rc4.calculators.presets import MATERIALS, TOOLS
from antcam_rc4.tooling.models import ToolModel
from antcam_rc4.tooling.store import ToolStore
from antcam_rc4.toolpath.capabilities import (
    EntryMethod,
    FeatureAccess,
    MaterialContext,
    ToolAsset,
    decide_entry,
    decide_exit,
    default_capabilities,
)


def test_tool_asset_from_spec_and_model(tmp_path: Path) -> None:
    asset = ToolAsset.from_tool_spec(TOOLS["o_flute_2mm"])
    assert asset.center_cutting is False
    assert asset.ramp_capable is True
    assert asset.chip_evacuation == "excellent"

    model = ToolModel(
        id="m1",
        name="center cutter",
        kind="flat",
        diameter_mm=3.175,
        flutes=2,
        center_cutting=True,
        plunge_capable=True,
    )
    asset2 = ToolAsset.from_tool_model(model)
    assert asset2.center_cutting is True
    assert asset2.plunge_capable is True


def test_o_flute_cannot_plunge_and_selects_ramp() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["o_flute_2mm"])
    material = MaterialContext.from_material_spec(MATERIALS["acrylic"])
    feature = FeatureAccess(
        kind="pocket",
        depth_mm=2.0,
        pocket_radius_mm=10.0,
        available_ramp_length_mm=20.0,
    )
    decision = decide_entry(tool, material, feature)
    assert decision.allowed
    assert decision.selected is EntryMethod.RAMP
    assert EntryMethod.PLUNGE not in decision.candidates
    assert any("not center-cutting" in reason for reason in decision.blocked_reasons)
    assert decision.parameters["ramp_length_mm"] > 0


def test_no_ramp_space_blocks_non_center_cutting_tool() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["o_flute_2mm"])
    material = MaterialContext.from_material_spec(MATERIALS["acrylic"])
    feature = FeatureAccess(
        kind="pocket",
        depth_mm=2.0,
        pocket_radius_mm=10.0,
        available_ramp_length_mm=2.0,
    )
    decision = decide_entry(tool, material, feature)
    assert not decision.allowed
    assert decision.selected is None
    assert any("ramp needs" in reason for reason in decision.blocked_reasons)


def test_center_cutting_tool_can_plunge() -> None:
    model = ToolModel(
        id="m2",
        name="center cutter",
        kind="flat",
        diameter_mm=3.175,
        flutes=2,
        center_cutting=True,
        plunge_capable=True,
        ramp_capable=False,
    )
    tool = ToolAsset.from_tool_model(model)
    material = MaterialContext.from_family("aluminum")
    feature = FeatureAccess(kind="pocket", depth_mm=2.0, pocket_radius_mm=10.0)
    decision = decide_entry(tool, material, feature)
    assert decision.allowed
    assert decision.selected is EntryMethod.PLUNGE


def test_drill_uses_plunge() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["drill_2mm"])
    material = MaterialContext.from_material_spec(MATERIALS["aluminum_6061"])
    feature = FeatureAccess(kind="hole", depth_mm=5.0, closed_pocket=True)
    decision = decide_entry(tool, material, feature)
    assert decision.allowed
    assert decision.selected is EntryMethod.PLUNGE
    assert decision.parameters["plunge_feed_factor"] == 0.35


def test_vbit_uses_ramp_and_can_be_blocked() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["vbit_30"])
    material = MaterialContext.from_material_spec(MATERIALS["wood_soft"])
    ok = decide_entry(
        tool,
        material,
        FeatureAccess(kind="vcarve", depth_mm=1.0, available_ramp_length_mm=20.0),
    )
    assert ok.allowed
    assert ok.selected is EntryMethod.RAMP

    blocked = decide_entry(
        tool,
        material,
        FeatureAccess(kind="vcarve", depth_mm=2.0, available_ramp_length_mm=10.0),
    )
    assert not blocked.allowed


def test_helix_requires_room_and_is_preferred_for_heat_sensitive_material() -> None:
    model = ToolModel(
        id="m3",
        name="helix cutter",
        kind="flat",
        diameter_mm=3.175,
        flutes=2,
        center_cutting=False,
        plunge_capable=False,
        ramp_capable=False,
        helix_capable=True,
    )
    tool = ToolAsset.from_tool_model(model)
    material = MaterialContext.from_material_spec(MATERIALS["acrylic"])
    decision = decide_entry(
        tool,
        material,
        FeatureAccess(kind="pocket", depth_mm=2.0, pocket_radius_mm=10.0),
    )
    assert decision.allowed
    assert decision.selected is EntryMethod.HELIX
    assert decision.parameters["helix_radius_mm"] > 0

    too_small = decide_entry(
        tool,
        material,
        FeatureAccess(kind="pocket", depth_mm=2.0, pocket_radius_mm=1.0),
    )
    assert not too_small.allowed


def test_flute_length_and_wear_are_hard_gates() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"])
    material = MaterialContext.from_family("wood")
    too_deep = decide_entry(
        replace(tool, flute_length_mm=1.0),
        material,
        FeatureAccess(kind="pocket", depth_mm=2.0, available_ramp_length_mm=50.0),
    )
    assert not too_deep.allowed
    assert any("flute length" in reason for reason in too_deep.blocked_reasons)

    worn = decide_entry(
        tool.with_wear(1.0),
        material,
        FeatureAccess(kind="pocket", depth_mm=2.0, available_ramp_length_mm=50.0),
    )
    assert not worn.allowed
    assert any("worn out" in reason for reason in worn.blocked_reasons)


def test_exit_lead_out_and_stay_down() -> None:
    tool = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"])
    material = MaterialContext.from_family("wood")
    feature = FeatureAccess(
        kind="profile",
        depth_mm=2.0,
        next_feature_distance_mm=2.0,
    )
    exit_decision = decide_exit(tool, material, feature, clearance_mm=5.0)
    assert exit_decision.lead_out is True
    assert exit_decision.stay_down is True
    assert exit_decision.retract_to_clearance is False


def test_tool_model_capabilities_persist(tmp_path: Path) -> None:
    model = ToolModel(
        id="m4",
        name="capability model",
        kind="flat",
        diameter_mm=3.175,
        flutes=2,
        flute_length_mm=12.0,
        stickout_mm=20.0,
        center_cutting=True,
        plunge_capable=True,
        ramp_capable=True,
        helix_capable=True,
        max_ramp_angle_deg=12.0,
        max_axial_engagement_mm=4.0,
        max_radial_engagement_mm=1.5,
        chip_evacuation="good",
    )
    with ToolStore(tmp_path / "tools.db") as store:
        store.add_model(model)
        loaded = store.get_model("m4")
    assert loaded is not None
    assert loaded.center_cutting is True
    assert loaded.helix_capable is True
    assert loaded.flute_length_mm == 12.0
    assert loaded.chip_evacuation == "good"


def test_tool_asset_from_registry_includes_wear(tmp_path: Path) -> None:
    model = ToolModel(
        id="m5",
        name="registry cutter",
        kind="flat",
        diameter_mm=3.175,
        flutes=2,
        center_cutting=True,
        plunge_capable=True,
        nominal_life_min=10.0,
    )
    from antcam_rc4.tooling.models import Tool, ToolUsage

    with ToolStore(tmp_path / "tools.db") as store:
        store.add_model(model)
        store.add_tool(Tool(id="T-9000", model_id="m5"))
        store.log_usage(
            ToolUsage(
                tool_id="T-9000",
                operation_id="slot",
                material_id="aluminum_6061",
                started_at="2026-01-01T00:00:00+00:00",
                cut_time_s=120.0,
                cut_length_mm=200.0,
                ae_mm=3.175,
                ap_mm=1.0,
            )
        )
        asset = ToolAsset.from_registry(store, "T-9000")
    assert asset.id == "T-9000"
    assert asset.wear_score > 0.0
    assert asset.center_cutting is True


def test_default_capabilities_are_conservative() -> None:
    flat = default_capabilities("flat")
    assert flat["center_cutting"] is False
    assert flat["plunge_capable"] is False
    assert flat["ramp_capable"] is True
    drill = default_capabilities("drill")
    assert drill["center_cutting"] is True
    assert drill["plunge_capable"] is True
    assert drill["ramp_capable"] is False
