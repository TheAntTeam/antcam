"""Tool-aware entry/exit decisions for the CAM engine.

This is the first clean-room layer of the toolpath engine: it does not generate
motion yet. It decides whether a tool may enter a feature, with which method,
and which hard constraints block it.

The model is deliberately explicit: a tool that does not declare center-cutting
is never allowed to plunge vertically.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from antcam_rc4.calculators.models import MaterialSpec, ToolSpec
    from antcam_rc4.tooling.models import Tool, ToolModel


class EntryMethod(StrEnum):
    """Ways a cutter can enter material."""

    PLUNGE = "plunge"
    RAMP = "ramp"
    HELIX = "helix"
    PREDRILL = "predrill"
    LATERAL = "lateral"


@dataclass(frozen=True, slots=True)
class ToolAsset:
    """Canonical tool view used by the CAM engine.

    Combines catalog geometry, physical tool state and the capability flags the
    toolpath engine must respect. Build it from ``ToolSpec`` (calculator presets)
    or ``ToolModel`` + ``Tool`` (registry).
    """

    id: str
    model_id: str
    name: str
    kind: str
    diameter_mm: float
    flutes: int
    flute_length_mm: float | None = None
    stickout_mm: float | None = None
    corner_radius_mm: float = 0.0
    v_angle_deg: float | None = None
    tip_diameter_mm: float = 0.0
    material: str = ""
    coating: str = ""
    chip_evacuation: str = "unknown"
    center_cutting: bool = False
    plunge_capable: bool = False
    ramp_capable: bool = True
    helix_capable: bool = False
    max_ramp_angle_deg: float = 10.0
    max_axial_engagement_mm: float | None = None
    max_radial_engagement_mm: float | None = None
    wear_score: float = 0.0
    remaining_life_min: float | None = None
    status: str = "active"

    @property
    def radius_mm(self) -> float:
        return self.diameter_mm / 2.0

    @property
    def is_available(self) -> bool:
        return self.status not in {"retired", "broken"}

    def effective_diameter_mm(self, axial_depth_mm: float | None = None) -> float:
        """Effective cutting diameter at a given axial depth."""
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

    def with_wear(self, wear_score: float, remaining_life_min: float | None = None) -> ToolAsset:
        return replace(self, wear_score=wear_score, remaining_life_min=remaining_life_min)

    @classmethod
    def from_registry(cls, store: Any, tool_id: str) -> ToolAsset:
        """Build the asset from the tool registry, including its current wear."""
        tool = store.get_tool(tool_id)
        if tool is None:
            raise ValueError(f"tool not found: {tool_id}")
        model = store.get_model(tool.model_id)
        if model is None:
            raise ValueError(f"tool model not found: {tool.model_id}")
        recommendation = store.recommendation(tool_id)
        return cls.from_tool_model(
            model,
            tool,
            wear_score=recommendation.wear_score,
            remaining_life_min=recommendation.remaining_life_min,
        )

    @classmethod
    def from_tool_spec(
        cls,
        spec: ToolSpec,
        *,
        wear_score: float = 0.0,
        remaining_life_min: float | None = None,
        status: str = "active",
    ) -> ToolAsset:
        defaults = default_capabilities(spec.kind)
        return cls(
            id=spec.id,
            model_id=spec.id,
            name=spec.name,
            kind=spec.kind,
            diameter_mm=spec.diameter_mm,
            flutes=spec.flutes,
            stickout_mm=spec.stickout_mm,
            corner_radius_mm=spec.corner_radius_mm,
            v_angle_deg=spec.v_angle_deg,
            tip_diameter_mm=spec.tip_diameter_mm,
            coating=spec.coating,
            chip_evacuation=defaults["chip_evacuation"],
            center_cutting=defaults["center_cutting"],
            plunge_capable=defaults["plunge_capable"],
            ramp_capable=defaults["ramp_capable"],
            helix_capable=defaults["helix_capable"],
            max_ramp_angle_deg=defaults["max_ramp_angle_deg"],
            wear_score=wear_score,
            remaining_life_min=remaining_life_min,
            status=status,
        )

    @classmethod
    def from_tool_model(
        cls,
        model: ToolModel,
        tool: Tool | None = None,
        *,
        wear_score: float = 0.0,
        remaining_life_min: float | None = None,
    ) -> ToolAsset:
        diameter = tool.current_diameter_mm if tool and tool.current_diameter_mm else model.diameter_mm
        return cls(
            id=tool.id if tool else model.id,
            model_id=model.id,
            name=model.name,
            kind=model.kind,
            diameter_mm=diameter,
            flutes=model.flutes,
            flute_length_mm=model.flute_length_mm,
            stickout_mm=model.stickout_mm,
            corner_radius_mm=model.corner_radius_mm,
            v_angle_deg=model.v_angle_deg,
            tip_diameter_mm=model.tip_diameter_mm,
            material=model.material,
            coating=model.coating,
            chip_evacuation=model.chip_evacuation,
            center_cutting=model.center_cutting,
            plunge_capable=model.plunge_capable,
            ramp_capable=model.ramp_capable,
            helix_capable=model.helix_capable,
            max_ramp_angle_deg=model.max_ramp_angle_deg,
            max_axial_engagement_mm=model.max_axial_engagement_mm,
            max_radial_engagement_mm=model.max_radial_engagement_mm,
            wear_score=wear_score,
            remaining_life_min=remaining_life_min,
            status=tool.status if tool else "active",
        )

    def to_dict(self) -> dict:
        return asdict(self)


def default_capabilities(kind: str) -> dict:
    """Conservative defaults by tool kind.

    A model that does not declare center-cutting must not plunge. Specific tool
    data can override these defaults.
    """
    common = {
        "center_cutting": False,
        "plunge_capable": False,
        "ramp_capable": True,
        "helix_capable": False,
        "max_ramp_angle_deg": 10.0,
        "chip_evacuation": "unknown",
    }
    if kind == "drill":
        return {
            **common,
            "center_cutting": True,
            "plunge_capable": True,
            "ramp_capable": False,
            "helix_capable": False,
            "max_ramp_angle_deg": 0.0,
            "chip_evacuation": "good",
        }
    if kind == "vbit":
        return {
            **common,
            "max_ramp_angle_deg": 5.0,
            "chip_evacuation": "fair",
        }
    if kind == "o_flute":
        return {**common, "chip_evacuation": "excellent"}
    if kind == "compression":
        return {**common, "chip_evacuation": "good"}
    if kind in {"flat", "ball", "bull"}:
        return {**common, "chip_evacuation": "fair"}
    if kind == "thread_mill":
        return {**common, "helix_capable": True, "chip_evacuation": "fair"}
    if kind == "t_slot":
        return {**common, "ramp_capable": False, "chip_evacuation": "poor"}
    return common


@dataclass(frozen=True, slots=True)
class MaterialContext:
    """Process-relevant material flags (not a full material database)."""

    family: str
    heat_sensitive: bool = False
    chip_evacuation_critical: bool = False
    built_up_edge_risk: bool = False
    abrasive: bool = False
    dust: bool = False

    @classmethod
    def from_material_spec(cls, spec: MaterialSpec) -> MaterialContext:
        family = spec.family
        return cls(
            family=family,
            heat_sensitive=family in {"plastic", "wood"},
            chip_evacuation_critical=family in {"plastic", "wood", "aluminum"},
            built_up_edge_risk=family == "aluminum",
            abrasive=spec.id in {"mdf", "plywood"},
            dust=family == "wood",
        )

    @classmethod
    def from_family(cls, family: str) -> MaterialContext:
        return cls(
            family=family,
            heat_sensitive=family in {"plastic", "wood"},
            chip_evacuation_critical=family in {"plastic", "wood", "aluminum"},
            built_up_edge_risk=family == "aluminum",
            abrasive=family == "wood",
            dust=family == "wood",
        )


@dataclass(frozen=True, slots=True)
class FeatureAccess:
    """Geometric entry context for one feature."""

    kind: str
    depth_mm: float
    pocket_radius_mm: float | None = None
    available_ramp_length_mm: float | None = None
    has_pilot_hole: bool = False
    lateral_entry_possible: bool = False
    closed_pocket: bool = True
    next_feature_distance_mm: float | None = None


@dataclass(frozen=True, slots=True)
class EntryDecision:
    """Selected entry method, alternatives and evidence."""

    selected: EntryMethod | None
    candidates: tuple[EntryMethod, ...]
    blocked_reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    parameters: dict = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.selected is not None

    def to_dict(self) -> dict:
        return {
            "selected": self.selected.value if self.selected else None,
            "candidates": [candidate.value for candidate in self.candidates],
            "blocked_reasons": list(self.blocked_reasons),
            "warnings": list(self.warnings),
            "parameters": dict(self.parameters),
        }


@dataclass(frozen=True, slots=True)
class ExitDecision:
    """Exit/link policy for one feature."""

    retract_to_clearance: bool
    lead_out: bool
    stay_down: bool
    warnings: tuple[str, ...] = ()


def _ramp_length_mm(depth_mm: float, angle_deg: float) -> float | None:
    if depth_mm <= 0.0 or angle_deg <= 0.0 or angle_deg >= 90.0:
        return None
    return depth_mm / math.tan(math.radians(angle_deg))


def _blocked(*reasons: str) -> EntryDecision:
    return EntryDecision(selected=None, candidates=(), blocked_reasons=tuple(reasons))


def decide_entry(
    tool: ToolAsset,
    material: MaterialContext,
    feature: FeatureAccess,
    *,
    axial_depth_mm: float | None = None,
) -> EntryDecision:
    """Choose the entry method or explain why the tool cannot enter.

    Hard gates are applied before preferences. A non-center-cutting tool can
    never select ``PLUNGE``.
    """
    depth = axial_depth_mm if axial_depth_mm is not None else feature.depth_mm
    warnings: list[str] = []

    if not tool.is_available:
        return _blocked(f"tool {tool.id} is {tool.status}")
    if tool.diameter_mm <= 0.0 or tool.flutes <= 0:
        return _blocked(f"tool {tool.id} has invalid geometry")
    if depth <= 0.0:
        return _blocked("entry depth must be positive")
    if tool.wear_score >= 1.0:
        return _blocked(f"tool {tool.id} is worn out (wear {tool.wear_score:.0%})")
    if tool.wear_score >= 0.85:
        warnings.append(f"tool {tool.id} is at {tool.wear_score:.0%} wear: prefer a fresh tool for finishing")
    if tool.flute_length_mm is not None and depth > tool.flute_length_mm + 1e-9:
        return _blocked(f"depth {depth:.2f} mm exceeds flute length {tool.flute_length_mm:.2f} mm")
    if tool.max_axial_engagement_mm is not None and depth > tool.max_axial_engagement_mm + 1e-9:
        return _blocked(f"depth {depth:.2f} mm exceeds max axial engagement {tool.max_axial_engagement_mm:.2f} mm")
    if tool.stickout_mm is not None and depth > tool.stickout_mm + 1e-9:
        return _blocked(f"depth {depth:.2f} mm exceeds tool stickout {tool.stickout_mm:.2f} mm")
    if tool.stickout_mm is not None and tool.diameter_mm > 0 and tool.stickout_mm / tool.diameter_mm > 6.0:
        warnings.append(f"tool L/D is {tool.stickout_mm / tool.diameter_mm:.1f}: deflection/chatter risk")

    if tool.kind == "drill":
        if not tool.plunge_capable:
            return _blocked("drill model is not declared plunge-capable")
        if depth > 3.0 * tool.diameter_mm:
            warnings.append("deep drilling: use peck/retract cycles and verify chip evacuation")
        return EntryDecision(
            selected=EntryMethod.PLUNGE,
            candidates=(EntryMethod.PLUNGE,),
            blocked_reasons=(),
            warnings=tuple(warnings),
            parameters={"plunge_feed_factor": 0.35},
        )

    if tool.kind == "vbit":
        ramp_length = _ramp_length_mm(depth, tool.max_ramp_angle_deg)
        if not tool.ramp_capable or ramp_length is None:
            return _blocked("V-bit requires a ramp entry, but the tool/model does not allow one")
        if feature.available_ramp_length_mm is not None and feature.available_ramp_length_mm < ramp_length:
            return _blocked(
                f"V-bit ramp needs {ramp_length:.2f} mm but only "
                f"{feature.available_ramp_length_mm:.2f} mm are available"
            )
        if feature.available_ramp_length_mm is None:
            warnings.append("V-bit ramp space was not provided; verify it before cutting")
        return EntryDecision(
            selected=EntryMethod.RAMP,
            candidates=(EntryMethod.RAMP,),
            blocked_reasons=(),
            warnings=tuple(warnings),
            parameters={
                "ramp_length_mm": ramp_length,
                "ramp_angle_deg": tool.max_ramp_angle_deg,
                "ramp_feed_factor": 0.5,
            },
        )

    # General milling/drilling-like tools.
    allowed: list[tuple[EntryMethod, float]] = []
    reasons: list[str] = []

    if tool.center_cutting and tool.plunge_capable:
        allowed.append((EntryMethod.PLUNGE, 0.4 if material.heat_sensitive else 0.7))
    else:
        reasons.append("plunge not allowed: tool is not center-cutting/plunge-capable")

    if tool.ramp_capable and tool.max_ramp_angle_deg > 0.0:
        ramp_length = _ramp_length_mm(depth, tool.max_ramp_angle_deg)
        if ramp_length is None:
            reasons.append("ramp geometry is invalid")
        elif feature.available_ramp_length_mm is None:
            warnings.append(f"ramp space was not provided; requires ~{ramp_length:.2f} mm")
            allowed.append((EntryMethod.RAMP, 0.9))
        elif feature.available_ramp_length_mm + 1e-9 >= ramp_length:
            allowed.append((EntryMethod.RAMP, 0.9))
        else:
            reasons.append(
                f"ramp needs {ramp_length:.2f} mm but only {feature.available_ramp_length_mm:.2f} mm are available"
            )
    else:
        reasons.append("ramp not allowed by the tool model")

    if tool.helix_capable:
        if feature.pocket_radius_mm is None:
            reasons.append("helix requires the pocket radius")
        else:
            helix_radius = feature.pocket_radius_mm - tool.radius_mm
            if helix_radius <= 0.0:
                reasons.append("helix path radius is zero: tool does not fit the pocket")
            else:
                allowed.append((EntryMethod.HELIX, 1.0 if material.heat_sensitive else 0.8))
    else:
        reasons.append("helix not allowed by the tool model")

    if feature.has_pilot_hole:
        allowed.append((EntryMethod.PREDRILL, 0.6))
    if feature.lateral_entry_possible and not feature.closed_pocket:
        allowed.append((EntryMethod.LATERAL, 0.7))

    if not allowed:
        return _blocked(*(reasons or ["no valid entry method"]))

    # Prefer the safest chip-evacuating method; heat-sensitive materials get
    # helix/ramp ahead of plunge.
    order = {
        EntryMethod.HELIX: 5,
        EntryMethod.RAMP: 4,
        EntryMethod.PREDRILL: 3,
        EntryMethod.PLUNGE: 2,
        EntryMethod.LATERAL: 1,
    }
    if not material.heat_sensitive and not material.chip_evacuation_critical:
        order[EntryMethod.PLUNGE] = 4.5
    allowed.sort(key=lambda item: order[item[0]], reverse=True)
    selected = allowed[0][0]
    candidates = tuple(item[0] for item in allowed)

    parameters: dict = {}
    if selected is EntryMethod.RAMP:
        ramp_length = _ramp_length_mm(depth, tool.max_ramp_angle_deg)
        parameters = {
            "ramp_length_mm": ramp_length,
            "ramp_angle_deg": tool.max_ramp_angle_deg,
            "ramp_feed_factor": 0.7,
        }
    elif selected is EntryMethod.HELIX:
        assert feature.pocket_radius_mm is not None
        parameters = {
            "helix_radius_mm": feature.pocket_radius_mm - tool.radius_mm,
            "helix_pitch_mm": max(tool.diameter_mm * 0.5, 0.2),
            "helix_feed_factor": 0.6,
        }
    elif selected is EntryMethod.PLUNGE:
        parameters = {"plunge_feed_factor": 0.5 if material.family != "aluminum" else 0.35}
    elif selected is EntryMethod.PREDRILL:
        parameters = {"predrill_note": "use the existing pilot hole"}
    elif selected is EntryMethod.LATERAL:
        parameters = {"lateral_note": "enter from the open side"}

    if material.heat_sensitive and tool.chip_evacuation in {"poor", "unknown"}:
        warnings.append("heat-sensitive material with uncertain chip evacuation: use air blast/mist and verify")
    if material.built_up_edge_risk and tool.coating.lower() not in {"dlc", "zrn", "tialn"}:
        warnings.append("aluminium with a non-polished/non-coated cutter: built-up-edge risk")

    return EntryDecision(
        selected=selected,
        candidates=candidates,
        blocked_reasons=tuple(reasons),
        warnings=tuple(warnings),
        parameters=parameters,
    )


def decide_exit(
    tool: ToolAsset,
    material: MaterialContext,
    feature: FeatureAccess,
    *,
    clearance_mm: float = 5.0,
) -> ExitDecision:
    """Choose retract/lead-out/stay-down policy."""
    del material
    warnings: list[str] = []
    lead_out = feature.kind in {"profile", "contour", "finish"}
    stay_down = (
        feature.next_feature_distance_mm is not None
        and feature.next_feature_distance_mm <= clearance_mm
        and tool.is_available
    )
    if lead_out and tool.kind == "vbit":
        warnings.append("V-bit lead-out: verify the tip does not mark the finished surface")
    if stay_down and tool.kind == "drill":
        warnings.append("drill should retract between holes")
        stay_down = False
    return ExitDecision(
        retract_to_clearance=not stay_down,
        lead_out=lead_out,
        stay_down=stay_down,
        warnings=tuple(warnings),
    )
