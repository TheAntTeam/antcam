"""Parametric machining calculator contracts.

The calculator is deliberately small and deterministic: it produces starting
parameters, force/power estimates and warnings. It is not a substitute for a
validated tool/material source or for simulation.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Literal

ToolKind = Literal["flat", "ball", "bull", "vbit", "drill", "o_flute", "compression", "t_slot", "thread_mill"]
MaterialFamily = Literal["wood", "plastic", "aluminum"]


@dataclass(frozen=True, slots=True)
class MachineSpec:
    id: str
    name: str
    spindle_power_w: float
    min_rpm: float
    max_rpm: float
    max_feed_mm_min: float
    power_margin: float = 0.80

    def usable_power_w(self) -> float:
        return self.spindle_power_w * self.power_margin


@dataclass(frozen=True, slots=True)
class MaterialSpec:
    id: str
    name: str
    family: MaterialFamily
    kc_n_mm2: float | None
    mc: float | None
    vc_default_m_min: float
    fz_default_mm_tooth: float
    vc_range_m_min: tuple[float, float] | None = None
    fz_range_mm_tooth: tuple[float, float] | None = None
    data_status: str = "indicative"
    notes: str = ""


@dataclass(frozen=True, slots=True)
class ToolSpec:
    id: str
    name: str
    kind: ToolKind
    diameter_mm: float
    flutes: int
    corner_radius_mm: float = 0.0
    v_angle_deg: float | None = None
    tip_diameter_mm: float = 0.0
    stickout_mm: float | None = None
    coating: str = ""
    notes: str = ""

    def effective_diameter_mm(self, axial_depth_mm: float | None = None) -> float:
        """Effective cutting diameter at the given axial depth.

        Flat/O-flute/compression: nominal diameter.
        Ball: chord diameter at depth (full diameter at or above the ball radius).
        Bull: nominal diameter (corner radius is used for scallop).
        V-bit: cone diameter at depth. Drill/thread/t-slot: nominal.
        """
        d = self.diameter_mm
        ap = axial_depth_mm or 0.0
        if self.kind == "ball":
            radius = d / 2.0
            if ap <= 0.0:
                return d
            chord = 2.0 * math.sqrt(max(0.0, 2.0 * radius * ap - ap * ap))
            return max(min(d, chord), 0.0)
        if self.kind == "vbit" and self.v_angle_deg:
            half = math.radians(self.v_angle_deg / 2.0)
            return max(self.tip_diameter_mm, 2.0 * max(ap, 0.0) * math.tan(half) + self.tip_diameter_mm)
        return d

    def corner_radius_for_scallop_mm(self) -> float | None:
        if self.kind == "ball":
            return self.diameter_mm / 2.0
        if self.kind == "bull" and self.corner_radius_mm > 0.0:
            return self.corner_radius_mm
        return None


@dataclass(frozen=True, slots=True)
class OperationSpec:
    id: str
    name: str
    radial_engagement_ratio: float
    axial_engagement_ratio: float
    kind: Literal["milling", "drilling", "vcarve", "finishing"] = "milling"
    notes: str = ""


@dataclass(frozen=True, slots=True)
class TaylorSpec:
    """Optional Taylor calibration: v_ref * life_ref^n = C."""

    v_ref_m_min: float
    life_ref_min: float
    n: float

    def life_min(self, vc_m_min: float) -> float | None:
        if vc_m_min <= 0.0 or self.n <= 0.0:
            return None
        return self.life_ref_min * (self.v_ref_m_min / vc_m_min) ** (1.0 / self.n)


@dataclass(frozen=True, slots=True)
class CutResult:
    tool_id: str
    material_id: str
    operation_id: str
    rpm: float
    feed_mm_min: float
    fz_mm_tooth: float
    hm_max_mm: float
    vc_effective_m_min: float
    ae_mm: float
    ap_mm: float
    effective_diameter_mm: float
    fc_n: float | None
    power_w: float | None
    power_ok: bool | None
    mrr_mm3_min: float
    scallop_mm: float | None
    taylor_life_min: float | None
    deflection_mm: float | None
    warnings: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return asdict(self)
