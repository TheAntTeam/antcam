"""Calibratable tool-wear heuristics.

This is a first-principles bookkeeping model, not a physical wear law. It turns
cutting time/length/volume, material, operation, engagement, coating and cooling
into a normalized wear increment. Calibrate the factors with real measurements.
"""

from __future__ import annotations

from antcam_rc4.tooling.models import ToolModel, ToolStatus, ToolUsage

MATERIAL_FACTORS: dict[str, float] = {
    "wood_soft": 0.7,
    "wood_hard": 0.9,
    "mdf": 1.5,
    "plywood": 1.3,
    "acrylic": 0.9,
    "pom": 1.0,
    "hdpe": 0.8,
    "petg": 0.95,
    "aluminum_6061": 1.0,
    "aluminum_7075": 1.15,
}

OPERATION_FACTORS: dict[str, float] = {
    "slot": 1.3,
    "roughing": 1.2,
    "adaptive": 1.0,
    "pocket": 1.0,
    "profile": 0.9,
    "facing": 0.8,
    "finish_ball": 0.7,
    "vcarve": 0.8,
    "drill": 1.1,
}

COATING_FACTORS: dict[str, float] = {
    "": 1.0,
    "none": 1.0,
    "uncoated": 1.0,
    "tin": 0.85,
    "tialn": 0.70,
    "zrn": 0.80,
    "dlc": 0.75,
    "diamond": 0.60,
}

COOLING_FACTORS: dict[str, float] = {
    "": 1.0,
    "none": 1.15,
    "air": 1.0,
    "aerodust": 1.0,
    "mist": 0.95,
    "flood": 0.90,
}


def _normalized(value: str) -> str:
    return value.strip().lower().replace("-", "_").replace(" ", "_")


def material_factor(material_id: str) -> float:
    key = _normalized(material_id)
    if key in MATERIAL_FACTORS:
        return MATERIAL_FACTORS[key]
    if key.startswith("wood"):
        return 1.0
    if key.startswith(("acrylic", "pom", "hdpe", "petg", "plastic")):
        return 1.0
    if key.startswith("aluminum") or key.startswith("aluminium"):
        return 1.0
    return 1.0


def operation_factor(operation_id: str) -> float:
    return OPERATION_FACTORS.get(_normalized(operation_id), 1.0)


def coating_factor(coating: str) -> float:
    return COATING_FACTORS.get(_normalized(coating), 1.0)


def cooling_factor(cooling_id: str) -> float:
    return COOLING_FACTORS.get(_normalized(cooling_id), 1.0)


def engagement_factor(
    ae_mm: float | None,
    ap_mm: float | None,
    diameter_mm: float,
) -> float:
    if ae_mm is None and ap_mm is None:
        return 1.0
    if diameter_mm <= 0.0:
        return 1.0
    radial = max(0.0, min(1.0, (ae_mm or 0.0) / diameter_mm))
    axial = max(0.0, min(1.0, (ap_mm or 0.0) / diameter_mm))
    # Full slot / full depth -> 1.0; very light engagement -> 0.5.
    return 0.5 + 0.5 * max(radial, axial)


def severity_factor(usage: ToolUsage, model: ToolModel, *, diameter_mm: float | None = None) -> float:
    """How much faster this usage consumes life than the nominal basis."""
    diameter = diameter_mm or model.diameter_mm
    factor = (
        material_factor(usage.material_id)
        * operation_factor(usage.operation_id)
        * engagement_factor(usage.ae_mm, usage.ap_mm, diameter)
        / max(coating_factor(model.coating), 1e-9)
        / max(cooling_factor(usage.cooling_id), 1e-9)
    )
    return max(0.1, factor)


def normalized_usage(usage: ToolUsage, model: ToolModel) -> float:
    """Worst normalized usage against the model's declared life basis."""
    values: list[float] = []
    if model.nominal_life_min and model.nominal_life_min > 0.0 and usage.cut_time_s > 0.0:
        values.append((usage.cut_time_s / 60.0) / model.nominal_life_min)
    if model.nominal_life_mm and model.nominal_life_mm > 0.0 and usage.cut_length_mm > 0.0:
        values.append(usage.cut_length_mm / model.nominal_life_mm)
    if model.nominal_life_mm3 and model.nominal_life_mm3 > 0.0 and usage.removed_volume_mm3 > 0.0:
        values.append(usage.removed_volume_mm3 / model.nominal_life_mm3)
    return max(values) if values else 0.0


def wear_increment(usage: ToolUsage, model: ToolModel, *, diameter_mm: float | None = None) -> float:
    """Wear fraction consumed by one usage interval."""
    return normalized_usage(usage, model) * severity_factor(usage, model, diameter_mm=diameter_mm)


def status_from_wear(wear_score: float, *, tool_status: str = "active", has_life_basis: bool = True) -> ToolStatus:
    if tool_status in {"retired", "broken"}:
        return tool_status  # type: ignore[return-value]
    if not has_life_basis:
        return "unknown"
    if wear_score >= 1.0:
        return "replace"
    if wear_score >= 0.85:
        return "replace_soon"
    if wear_score >= 0.70:
        return "monitor"
    return "active"


def confidence(usage_count: int, measurement_count: int) -> str:
    if measurement_count > 0 and usage_count >= 5:
        return "high"
    if usage_count >= 5 or measurement_count > 0:
        return "medium"
    return "low"
