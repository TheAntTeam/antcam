"""CSV worksheet generator for parametric machining calculations."""

from __future__ import annotations

import csv
from pathlib import Path

from antcam_rc4.calculators.machining import calculate
from antcam_rc4.calculators.models import MachineSpec, MaterialSpec, OperationSpec, TaylorSpec, ToolSpec

_COLUMNS = (
    "tool_id",
    "tool_kind",
    "diameter_mm",
    "flutes",
    "material_id",
    "material_family",
    "operation_id",
    "vc_requested_m_min",
    "rpm",
    "feed_mm_min",
    "fz_mm_tooth",
    "hm_max_mm",
    "ae_mm",
    "ap_mm",
    "effective_diameter_mm",
    "fc_n",
    "power_w",
    "power_ok",
    "mrr_mm3_min",
    "scallop_mm",
    "taylor_life_min",
    "deflection_mm",
    "warnings",
)


def worksheet_rows(
    tools: list[ToolSpec],
    materials: list[MaterialSpec],
    operations: list[OperationSpec],
    machine: MachineSpec,
    *,
    vc_values: list[float],
    fz_values: list[float],
    taylor: TaylorSpec | None = None,
) -> list[dict]:
    """Compute a row for every tool/material/operation/Vc/fz combination."""
    rows: list[dict] = []
    for tool in tools:
        for material in materials:
            for operation in operations:
                for vc in vc_values:
                    for fz in fz_values:
                        try:
                            result = calculate(
                                tool,
                                material,
                                machine,
                                operation,
                                vc_m_min=vc,
                                fz_mm_tooth=fz,
                                taylor=taylor,
                            )
                        except (ValueError, ZeroDivisionError) as exc:
                            rows.append(
                                {
                                    "tool_id": tool.id,
                                    "tool_kind": tool.kind,
                                    "diameter_mm": tool.diameter_mm,
                                    "flutes": tool.flutes,
                                    "material_id": material.id,
                                    "material_family": material.family,
                                    "operation_id": operation.id,
                                    "vc_requested_m_min": vc,
                                    "warnings": f"ERROR: {exc}",
                                }
                            )
                            continue
                        row = result.to_dict()
                        row["vc_requested_m_min"] = vc
                        row["warnings"] = " | ".join(result.warnings)
                        row["material_family"] = material.family
                        row["tool_kind"] = tool.kind
                        row["diameter_mm"] = tool.diameter_mm
                        row["flutes"] = tool.flutes
                        row["effective_diameter_mm"] = result.effective_diameter_mm
                        rows.append(row)
    return rows


def write_csv(path: str | Path, rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in _COLUMNS})
