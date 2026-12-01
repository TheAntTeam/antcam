"""Tests for the parametric machining calculator."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from antcam_rc4.calculators.machining import (
    calculate,
    fz_for_target_hm_mm,
    max_chip_thickness_mm,
    scallop_from_stepover_mm,
    stepover_from_scallop_mm,
)
from antcam_rc4.calculators.presets import MACHINES, MATERIALS, OPERATIONS, TOOLS
from antcam_rc4.calculators.worksheet import worksheet_rows, write_csv
from antcam_rc4.toolpath.capabilities import ToolAsset


def test_rpm_and_feed_from_vc_and_fz() -> None:
    result = calculate(
        TOOLS["flat_3_175_2f"],
        MATERIALS["aluminum_6061"],
        MACHINES["hobby_150w"],
        OPERATIONS["pocket"],
        vc_m_min=300.0,
        fz_mm_tooth=0.01,
    )
    requested_rpm = 1000.0 * 300.0 / (math.pi * 3.175)
    expected_rpm = min(requested_rpm, MACHINES["hobby_150w"].max_rpm)
    assert result.rpm == pytest.approx(expected_rpm)
    assert result.feed_mm_min == pytest.approx(expected_rpm * 0.01 * 2)


def test_hm_and_chip_thinning_inverse() -> None:
    fz = 0.02
    ae = 1.0
    d = 3.175
    hm = max_chip_thickness_mm(fz, ae, d)
    assert 0.0 < hm <= fz
    recovered = fz_for_target_hm_mm(hm, ae, d)
    assert recovered == pytest.approx(fz)


def test_kienzle_and_power() -> None:
    result = calculate(
        TOOLS["flat_3_175_2f"],
        MATERIALS["aluminum_6061"],
        MACHINES["hobby_150w"],
        OPERATIONS["slot"],
        vc_m_min=300.0,
        fz_mm_tooth=0.02,
        ap_mm=1.0,
    )
    assert result.fc_n is not None and result.fc_n > 0
    assert result.power_w is not None and result.power_w > 0
    assert result.power_ok is not None
    assert result.mrr_mm3_min > 0


def test_machine_clamps() -> None:
    result = calculate(
        TOOLS["flat_3_175_2f"],
        MATERIALS["aluminum_6061"],
        MACHINES["hobby_150w"],
        OPERATIONS["slot"],
        vc_m_min=10_000.0,
        fz_mm_tooth=1.0,
    )
    assert result.rpm <= MACHINES["hobby_150w"].max_rpm
    assert result.feed_mm_min <= MACHINES["hobby_150w"].max_feed_mm_min
    assert any("clamped" in warning for warning in result.warnings)


def test_scallop_roundtrip() -> None:
    h = scallop_from_stepover_mm(0.5, 1.5)
    assert h is not None
    ae = stepover_from_scallop_mm(h, 1.5)
    assert ae == pytest.approx(0.5)


def test_ball_effective_diameter() -> None:
    tool = TOOLS["ball_3_175_2f"]
    assert tool.effective_diameter_mm(0.0) == pytest.approx(3.175)
    assert tool.effective_diameter_mm(1.5875) == pytest.approx(3.175)
    assert tool.effective_diameter_mm(0.2) < 3.175


def test_power_warning_for_tiny_spindle() -> None:
    result = calculate(
        TOOLS["flat_6mm_2f"],
        MATERIALS["aluminum_6061"],
        MACHINES["hobby_150w"],
        OPERATIONS["slot"],
        vc_m_min=500.0,
        fz_mm_tooth=0.05,
        ap_mm=3.0,
    )
    assert result.power_w is not None
    assert result.power_ok is False
    assert any("exceeds usable spindle power" in warning for warning in result.warnings)


def test_calculator_accepts_tool_asset_and_warns_on_wear() -> None:
    asset = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"]).with_wear(0.9)
    result = calculate(
        asset,
        MATERIALS["aluminum_6061"],
        MACHINES["hobby_150w"],
        OPERATIONS["pocket"],
        vc_m_min=300.0,
        fz_mm_tooth=0.01,
    )
    assert result.tool_id == "flat_3_175_2f"
    assert any("wear" in warning for warning in result.warnings)


def test_calculator_rejects_retired_tool_asset() -> None:
    asset = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"])
    retired = ToolAsset(
        **{
            **asset.to_dict(),
            "status": "retired",
        }
    )
    with pytest.raises(ValueError, match="retired"):
        calculate(
            retired,
            MATERIALS["aluminum_6061"],
            MACHINES["hobby_150w"],
            OPERATIONS["pocket"],
            vc_m_min=300.0,
            fz_mm_tooth=0.01,
        )


def test_worksheet_csv(tmp_path: Path) -> None:
    rows = worksheet_rows(
        [TOOLS["o_flute_2mm"]],
        [MATERIALS["acrylic"]],
        [OPERATIONS["slot"]],
        MACHINES["hobby_150w"],
        vc_values=[200.0, 300.0],
        fz_values=[0.01, 0.02],
    )
    assert len(rows) == 4
    out = tmp_path / "sheet.csv"
    write_csv(out, rows)
    text = out.read_text(encoding="utf-8")
    assert "tool_id" in text
    assert "o_flute_2mm" in text
