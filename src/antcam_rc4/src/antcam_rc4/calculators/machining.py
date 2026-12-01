"""Deterministic parametric machining calculator.

Five core relations:

    n  = 1000 * Vc / (pi * D)
    fz = vf / (z * n)
    Fc = kc * b * h^(1 - mc)          (Kienzle, simplified)
    P  = Fc * vc / 60000              (kW; vc in m/min)
    h  ~= ae^2 / (8R)                 (ball/bull scallop)

The models are deliberately conservative and expose assumptions. They are a
starting point, not a machining guarantee.
"""

from __future__ import annotations

import math

from antcam_rc4.calculators.models import (
    CutResult,
    MachineSpec,
    MaterialSpec,
    OperationSpec,
    TaylorSpec,
    ToolSpec,
)
from antcam_rc4.toolpath.capabilities import ToolAsset


def _clamp(
    value: float,
    low: float,
    high: float,
    label: str,
    warnings: list[str],
) -> float:
    if value < low:
        warnings.append(f"{label} clamped to minimum {low:g}")
        return low
    if value > high:
        warnings.append(f"{label} clamped to maximum {high:g}")
        return high
    return value


def engage_angle_rad(ae_mm: float, diameter_mm: float) -> float:
    """Approximate radial engagement angle for a straight-flute end mill."""
    if diameter_mm <= 0.0:
        return 0.0
    ratio = max(0.0, min(1.0, ae_mm / diameter_mm))
    return math.acos(1.0 - 2.0 * ratio)


def max_chip_thickness_mm(fz_mm_tooth: float, ae_mm: float, diameter_mm: float) -> float:
    """Maximum chip thickness for a straight flute at a given radial engagement.

    This is a geometric approximation. It is not the average chip thickness and
    does not include helix, runout or dynamic effects.
    """
    if fz_mm_tooth <= 0.0 or ae_mm <= 0.0 or diameter_mm <= 0.0:
        return 0.0
    angle = engage_angle_rad(ae_mm, diameter_mm)
    return fz_mm_tooth * math.sin(min(angle, math.pi / 2.0))


def fz_for_target_hm_mm(target_hm_mm: float, ae_mm: float, diameter_mm: float) -> float:
    """Feed per tooth needed to reach ``target_hm_mm`` (geometric approximation)."""
    angle = engage_angle_rad(ae_mm, diameter_mm)
    factor = math.sin(min(angle, math.pi / 2.0))
    if factor <= 1e-9:
        return 0.0
    return target_hm_mm / factor


def scallop_from_stepover_mm(stepover_mm: float, radius_mm: float) -> float | None:
    if radius_mm <= 0.0 or stepover_mm <= 0.0:
        return None
    return stepover_mm * stepover_mm / (8.0 * radius_mm)


def stepover_from_scallop_mm(scallop_mm: float, radius_mm: float) -> float | None:
    if radius_mm <= 0.0 or scallop_mm <= 0.0:
        return None
    return math.sqrt(8.0 * radius_mm * scallop_mm)


def calculate(
    tool: ToolSpec | ToolAsset,
    material: MaterialSpec,
    machine: MachineSpec,
    operation: OperationSpec,
    *,
    vc_m_min: float | None = None,
    fz_mm_tooth: float | None = None,
    feed_mm_min: float | None = None,
    rpm: float | None = None,
    ae_mm: float | None = None,
    ap_mm: float | None = None,
    target_hm_mm: float | None = None,
    scallop_mm: float | None = None,
    taylor: TaylorSpec | None = None,
    deflection_force_n: float | None = None,
    youngs_modulus_mpa: float = 600_000.0,
) -> CutResult:
    """Calculate a starting parameter set and its predicted force/power.

    All inputs are explicit. Missing values fall back to presets and are marked
    with a warning. Machine limits are hard clamps.
    """
    status = getattr(tool, "status", "active")
    if status in {"retired", "broken"}:
        raise ValueError(f"tool {tool.id} is {status}; replace it before calculating")
    if tool.diameter_mm <= 0.0:
        raise ValueError("tool diameter must be positive")
    if tool.flutes <= 0:
        raise ValueError("tool flutes must be positive")
    if machine.max_rpm <= 0.0 or machine.max_feed_mm_min <= 0.0:
        raise ValueError("machine limits must be positive")

    warnings: list[str] = []
    wear_score = float(getattr(tool, "wear_score", 0.0) or 0.0)
    if wear_score >= 0.85:
        warnings.append(f"tool {tool.id} is at {wear_score:.0%} wear: prefer a fresh tool for finishing")
    assumptions: list[str] = [
        "Kienzle force is an orthogonal approximation; use Altintas-style milling forces for accurate predictions.",
        "No chatter or machine dynamics are included unless you provide a stability/FRF model.",
        "Clamps are applied to the declared machine limits.",
    ]

    nominal_diameter = tool.diameter_mm
    if ap_mm is None:
        ap_mm = operation.axial_engagement_ratio * nominal_diameter
        if operation.kind == "drilling":
            ap_mm = nominal_diameter
        warnings.append(f"ap defaulted to {ap_mm:.3f} mm from operation preset")
    if ae_mm is None:
        ae_mm = operation.radial_engagement_ratio * nominal_diameter
        if operation.kind == "drilling":
            ae_mm = nominal_diameter
        warnings.append(f"ae defaulted to {ae_mm:.3f} mm from operation preset")
    if ap_mm <= 0.0:
        raise ValueError("ap must be positive")
    if ae_mm <= 0.0:
        raise ValueError("ae must be positive")
    if ae_mm > nominal_diameter:
        warnings.append(f"ae clamped from {ae_mm:.4f} to the cutter diameter {nominal_diameter:.4f} mm")
        ae_mm = nominal_diameter

    effective_diameter = tool.effective_diameter_mm(ap_mm)
    speed_diameter = effective_diameter if tool.kind == "vbit" else nominal_diameter
    if effective_diameter <= 0.0 or speed_diameter <= 0.0:
        raise ValueError("effective cutting diameter is not positive; check tool geometry and depth")

    # ---------------------------------------------------------------- speed
    if rpm is not None and vc_m_min is not None:
        warnings.append("rpm provided; vc_m_min ignored")
    if rpm is None:
        if vc_m_min is None:
            vc_m_min = material.vc_default_m_min
            warnings.append(f"Vc defaulted to {vc_m_min:g} m/min from material preset; verify on the real material")
        rpm = 1000.0 * vc_m_min / (math.pi * speed_diameter)
    rpm = _clamp(rpm, max(machine.min_rpm, 1.0), machine.max_rpm, "rpm", warnings)

    # ---------------------------------------------------------------- feed
    if operation.kind == "drilling":
        if feed_mm_min is None:
            feed_per_rev = fz_mm_tooth or material.fz_default_mm_tooth
            feed_mm_min = rpm * feed_per_rev
            warnings.append("drilling feed defaulted to feed per revolution from material preset")
        feed_mm_min = _clamp(feed_mm_min, 0.0, machine.max_feed_mm_min, "feed", warnings)
        feed_per_rev = feed_mm_min / rpm if rpm > 0.0 else 0.0
        hm = feed_per_rev / 2.0
        fz = feed_per_rev / max(tool.flutes, 1)
        vc_eff = math.pi * nominal_diameter * rpm / 1000.0
        mrr = math.pi * (nominal_diameter / 2.0) ** 2 * feed_mm_min
        fc = None
        if material.kc_n_mm2 is not None and material.mc is not None:
            fc = material.kc_n_mm2 * (nominal_diameter / 2.0) * (hm ** (1.0 - material.mc))
        else:
            warnings.append("kc/mc missing for this material: force and power not computed")
        power_w = fc * vc_eff / 60.0 if fc is not None else None
        power_ok = power_w is not None and power_w <= machine.usable_power_w()
        if power_w is not None and not power_ok:
            warnings.append(f"predicted {power_w:.1f} W exceeds usable spindle power {machine.usable_power_w():.1f} W")
        assumptions.append("Drilling force/power uses a simplified Kienzle estimate.")
        return CutResult(
            tool_id=tool.id,
            material_id=material.id,
            operation_id=operation.id,
            rpm=rpm,
            feed_mm_min=feed_mm_min,
            fz_mm_tooth=fz,
            hm_max_mm=hm,
            vc_effective_m_min=vc_eff,
            ae_mm=ae_mm,
            ap_mm=ap_mm,
            effective_diameter_mm=effective_diameter,
            fc_n=fc,
            power_w=power_w,
            power_ok=power_ok if power_w is not None else None,
            mrr_mm3_min=mrr,
            scallop_mm=None,
            taylor_life_min=taylor.life_min(vc_eff) if taylor is not None else None,
            deflection_mm=None,
            warnings=tuple(warnings),
            assumptions=tuple(assumptions),
        )

    # ---------------------------------------------------------------- milling
    scallop_radius = tool.corner_radius_for_scallop_mm()
    if scallop_mm is not None and scallop_radius is not None:
        ae_from_scallop = stepover_from_scallop_mm(scallop_mm, scallop_radius)
        if ae_from_scallop is not None:
            ae_mm = min(nominal_diameter, ae_from_scallop)
            warnings.append(f"ae set to {ae_mm:.4f} mm from requested scallop {scallop_mm:g} mm")

    if feed_mm_min is not None and fz_mm_tooth is not None:
        warnings.append("feed provided; fz_mm_tooth ignored for the feed calculation")
    if feed_mm_min is None:
        if fz_mm_tooth is None and target_hm_mm is not None:
            fz_mm_tooth = fz_for_target_hm_mm(target_hm_mm, ae_mm, nominal_diameter)
            if fz_mm_tooth <= 0.0:
                warnings.append("target hm produced fz=0: check ae/diameter")
        if fz_mm_tooth is None:
            fz_mm_tooth = material.fz_default_mm_tooth
            warnings.append("fz defaulted from material preset; verify on the real material")
        feed_mm_min = rpm * fz_mm_tooth * tool.flutes
    feed_mm_min = _clamp(feed_mm_min, 0.0, machine.max_feed_mm_min, "feed", warnings)

    fz = feed_mm_min / (rpm * tool.flutes) if rpm > 0.0 and tool.flutes > 0 else 0.0
    hm = max_chip_thickness_mm(fz, ae_mm, nominal_diameter)
    vc_eff = math.pi * speed_diameter * rpm / 1000.0
    mrr = ae_mm * ap_mm * feed_mm_min

    if hm <= 1e-9:
        warnings.append("hm is zero: engagement or feed is zero; rubbing risk")
    elif hm < 0.005:
        warnings.append(f"hm={hm:.4f} mm is very thin: rubbing/heat risk")
    if ae_mm / nominal_diameter < 0.05:
        warnings.append("radial engagement is under 5% of diameter: chip thinning is significant")

    if scallop_radius is not None and scallop_mm is None:
        scallop_mm = scallop_from_stepover_mm(ae_mm, scallop_radius)

    fc = None
    if material.kc_n_mm2 is None or material.mc is None:
        warnings.append("kc/mc missing for this material: force and power not computed")
    elif hm > 0.0:
        # b = axial depth, h = maximum chip thickness. This is a simplified
        # orthogonal Kienzle estimate, not a full milling-force model.
        fc = material.kc_n_mm2 * ap_mm * (hm ** (1.0 - material.mc))

    power_w = fc * vc_eff / 60.0 if fc is not None else None
    power_ok = power_w is not None and power_w <= machine.usable_power_w()
    if power_w is not None and not power_ok:
        warnings.append(f"predicted {power_w:.1f} W exceeds usable spindle power {machine.usable_power_w():.1f} W")

    if material.data_status != "verified":
        warnings.append("material kc/mc are indicative, not verified: calibrate before production")

    deflection_mm = None
    force_for_deflection = deflection_force_n if deflection_force_n is not None else fc
    if force_for_deflection is not None and tool.stickout_mm is not None:
        length = tool.stickout_mm
        inertia = math.pi * nominal_diameter**4 / 64.0
        if youngs_modulus_mpa > 0.0 and inertia > 0.0:
            deflection_mm = force_for_deflection * length**3 / (3.0 * youngs_modulus_mpa * inertia)
            if deflection_mm > 0.01:
                warnings.append(f"static deflection ~{deflection_mm:.4f} mm: use a shorter/stiffer tool or lower force")
            if length / nominal_diameter > 5.0:
                warnings.append(f"tool L/D is {length / nominal_diameter:.1f}: chatter/deflection risk")

    if tool.kind == "vbit":
        assumptions.append("V-bit effective diameter is depth-dependent; rpm uses the effective diameter.")
    if tool.kind == "ball":
        assumptions.append("Ball-nose scallop uses h ~= ae^2/(8R); verify on the real surface.")
    if tool.kind == "bull":
        assumptions.append("Bull-nose scallop uses the corner radius, not the full cutter radius.")

    return CutResult(
        tool_id=tool.id,
        material_id=material.id,
        operation_id=operation.id,
        rpm=rpm,
        feed_mm_min=feed_mm_min,
        fz_mm_tooth=fz,
        hm_max_mm=hm,
        vc_effective_m_min=vc_eff,
        ae_mm=ae_mm,
        ap_mm=ap_mm,
        effective_diameter_mm=effective_diameter,
        fc_n=fc,
        power_w=power_w,
        power_ok=power_ok if power_w is not None else None,
        mrr_mm3_min=mrr,
        scallop_mm=scallop_mm,
        taylor_life_min=taylor.life_min(vc_eff) if taylor is not None else None,
        deflection_mm=deflection_mm,
        warnings=tuple(warnings),
        assumptions=tuple(assumptions),
    )
