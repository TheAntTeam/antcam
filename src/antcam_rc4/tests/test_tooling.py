"""Tests for the tool lifecycle registry and wear model."""

from __future__ import annotations

from pathlib import Path

import pytest

from antcam_rc4.calculators.models import CutResult
from antcam_rc4.tooling.models import Tool, ToolEvent, ToolModel, ToolUsage
from antcam_rc4.tooling.store import ToolingError, ToolStore
from antcam_rc4.tooling.wear import material_factor, operation_factor, status_from_wear


def _model(model_id: str = "test_model", life_min: float = 10.0) -> ToolModel:
    return ToolModel(
        id=model_id,
        name="Test tool",
        kind="flat",
        diameter_mm=3.175,
        flutes=2,
        material="carbide",
        coating="TiAlN",
        nominal_life_min=life_min,
        vb_limit_mm=0.3,
        regrindable=True,
        max_regrinds=3,
    )


def _tool(tool_id: str = "T-0001") -> Tool:
    return Tool(id=tool_id, model_id="test_model", label="test")


def _usage(
    tool_id: str, *, minutes: float, material: str = "aluminum_6061", operation: str = "slot", at: str
) -> ToolUsage:
    return ToolUsage(
        tool_id=tool_id,
        operation_id=operation,
        material_id=material,
        started_at=at,
        cut_time_s=minutes * 60.0,
        cut_length_mm=100.0,
        removed_volume_mm3=500.0,
        ae_mm=3.175,
        ap_mm=1.0,
        cooling_id="mist",
    )


def test_usage_accumulates_wear_and_changes_status(tmp_path: Path) -> None:
    with ToolStore(tmp_path / "tools.db") as store:
        store.add_model(_model())
        store.add_tool(_tool())

        saved = store.log_usage(_usage("T-0001", minutes=3.0, at="2026-01-01T00:00:00+00:00"))
        assert saved.id is not None
        assert saved.wear_increment > 0.0
        rec = store.recommendation("T-0001")
        assert rec.usage_count == 1
        assert rec.wear_score > 0.0
        assert rec.status in {"active", "monitor"}

        store.log_usage(_usage("T-0001", minutes=3.0, at="2026-01-01T00:01:00+00:00"))
        rec = store.recommendation("T-0001")
        assert rec.wear_score > 0.0
        assert rec.cut_time_h == pytest.approx(0.1)


def test_status_thresholds() -> None:
    assert status_from_wear(0.1) == "active"
    assert status_from_wear(0.75) == "monitor"
    assert status_from_wear(0.90) == "replace_soon"
    assert status_from_wear(1.0) == "replace"
    assert status_from_wear(0.1, tool_status="retired") == "retired"
    assert status_from_wear(0.1, has_life_basis=False) == "unknown"


def test_material_and_operation_factors() -> None:
    assert material_factor("mdf") > material_factor("wood_soft")
    assert operation_factor("slot") > operation_factor("finish_ball")
    assert operation_factor("unknown") == 1.0


def test_regrind_starts_a_new_wear_epoch(tmp_path: Path) -> None:
    with ToolStore(tmp_path / "tools.db") as store:
        store.add_model(_model(life_min=10.0))
        store.add_tool(_tool())
        store.log_usage(_usage("T-0001", minutes=8.0, at="2026-01-01T00:00:00+00:00"))
        before = store.recommendation("T-0001")
        assert before.wear_score > 0.5

        store.regrind("T-0001", 3.0, note="test regrind", at="2026-01-02T00:00:00+00:00")

        after = store.recommendation("T-0001")
        assert after.wear_score == pytest.approx(0.0)
        assert after.usage_count == 0


def test_measurement_can_drive_replacement(tmp_path: Path) -> None:
    with ToolStore(tmp_path / "tools.db") as store:
        store.add_model(_model(life_min=100.0))
        store.add_tool(_tool())
        store.log_usage(_usage("T-0001", minutes=1.0, at="2026-01-01T00:00:00+00:00"))
        store.measure("T-0001", 0.27, at="2026-01-01T01:00:00+00:00")
        rec = store.recommendation("T-0001")
        assert rec.measured_vb_mm == pytest.approx(0.27)
        assert rec.wear_score >= 0.9
        assert rec.status == "replace_soon"


def test_log_cut_result_uses_calculator_operating_point(tmp_path: Path) -> None:
    result = CutResult(
        tool_id="T-0001",
        material_id="aluminum_6061",
        operation_id="adaptive",
        rpm=12000.0,
        feed_mm_min=400.0,
        fz_mm_tooth=0.0167,
        hm_max_mm=0.0167,
        vc_effective_m_min=120.0,
        ae_mm=0.5,
        ap_mm=2.0,
        effective_diameter_mm=3.175,
        fc_n=None,
        power_w=None,
        power_ok=None,
        mrr_mm3_min=400.0,
        scallop_mm=None,
        taylor_life_min=None,
        deflection_mm=None,
    )
    with ToolStore(tmp_path / "tools.db") as store:
        store.add_model(_model())
        store.add_tool(_tool())
        saved = store.log_cut_result(
            "T-0001",
            result,
            cut_time_s=120.0,
            cut_length_mm=900.0,
            job_id="job-1",
            material_id="aluminum_6061",
            machine_id="hobby_150w",
            cooling_id="mist",
        )
        assert saved.id is not None
        assert saved.operation_id == "adaptive"
        assert saved.rpm == 12000.0
        assert saved.wear_increment > 0.0


def test_retired_tool_cannot_log_usage(tmp_path: Path) -> None:
    with ToolStore(tmp_path / "tools.db") as store:
        store.add_model(_model())
        store.add_tool(_tool())
        store.add_event(
            ToolEvent(
                id=None,
                tool_id="T-0001",
                kind="retire",
                at="2026-01-01T00:00:00+00:00",
                note="worn out",
                data={},
            )
        )
        with pytest.raises(ToolingError):
            store.log_usage(_usage("T-0001", minutes=1.0, at="2026-01-01T01:00:00+00:00"))
