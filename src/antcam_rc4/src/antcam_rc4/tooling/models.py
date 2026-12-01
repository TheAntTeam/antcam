"""Tool lifecycle contracts: models, physical tools, usage and wear state."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

ToolStatus = Literal["active", "monitor", "replace_soon", "replace", "retired", "broken", "unknown"]
ToolEventKind = Literal["regrind", "replace", "retire", "breakage", "measure", "note"]


@dataclass(frozen=True, slots=True)
class ToolModel:
    """Catalog data shared by every physical copy of a tool."""

    id: str
    name: str
    kind: str
    diameter_mm: float
    flutes: int
    material: str = ""
    coating: str = ""
    vendor: str = ""
    part_number: str = ""
    cost: float | None = None
    currency: str = "EUR"
    corner_radius_mm: float = 0.0
    v_angle_deg: float | None = None
    tip_diameter_mm: float = 0.0

    # Geometry / capability needed by the toolpath engine. Defaults are
    # conservative: a model that does not declare center-cutting is not
    # allowed to plunge vertically.
    flute_length_mm: float | None = None
    stickout_mm: float | None = None
    center_cutting: bool = False
    plunge_capable: bool = False
    ramp_capable: bool = True
    helix_capable: bool = False
    max_ramp_angle_deg: float = 10.0
    max_axial_engagement_mm: float | None = None
    max_radial_engagement_mm: float | None = None
    chip_evacuation: str = "unknown"

    # Tool-life basis: at least one is required to estimate wear.
    nominal_life_min: float | None = None
    nominal_life_mm: float | None = None
    nominal_life_mm3: float | None = None
    vb_limit_mm: float | None = 0.3
    regrindable: bool = False
    max_regrinds: int = 0
    source_id: str | None = None
    notes: str = ""
    created_at: str = ""

    @property
    def life_basis(self) -> str:
        if self.nominal_life_min is not None:
            return "time"
        if self.nominal_life_mm is not None:
            return "length"
        if self.nominal_life_mm3 is not None:
            return "volume"
        return "none"

    def to_dict(self) -> dict:
        data = asdict(self)
        for key in ("center_cutting", "plunge_capable", "ramp_capable", "helix_capable", "regrindable"):
            data[key] = bool(data[key])
        return data

    @classmethod
    def from_dict(cls, data: dict) -> ToolModel:
        values = {key: data[key] for key in cls.__dataclass_fields__ if key in data}
        for key in ("center_cutting", "plunge_capable", "ramp_capable", "helix_capable", "regrindable"):
            if key in values:
                values[key] = bool(values[key])
        return cls(**values)


@dataclass(frozen=True, slots=True)
class Tool:
    """One physical tool with a unique code/QR label."""

    id: str
    model_id: str
    label: str = ""
    serial: str = ""
    location: str = ""
    purchased_at: str = ""
    status: str = "active"
    regrind_count: int = 0
    current_diameter_mm: float | None = None
    notes: str = ""
    created_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Tool:
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})


@dataclass(frozen=True, slots=True)
class ToolUsage:
    """One cutting interval attributed to a physical tool."""

    tool_id: str
    job_id: str = ""
    operation_id: str = ""
    material_id: str = ""
    machine_id: str = ""
    started_at: str = ""
    cut_time_s: float = 0.0
    spindle_time_s: float = 0.0
    cut_length_mm: float = 0.0
    removed_volume_mm3: float = 0.0
    rpm: float | None = None
    feed_mm_min: float | None = None
    ae_mm: float | None = None
    ap_mm: float | None = None
    cooling_id: str = ""
    note: str = ""
    # Filled by the wear model when the usage is logged.
    severity_factor: float = 1.0
    wear_increment: float = 0.0
    id: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ToolEvent:
    id: int | None
    tool_id: str
    kind: ToolEventKind
    at: str
    note: str = ""
    data: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolMeasurement:
    id: int | None
    tool_id: str
    at: str
    vb_mm: float | None
    note: str = ""


@dataclass(frozen=True, slots=True)
class ToolRecommendation:
    tool_id: str
    model_id: str
    model_name: str
    status: ToolStatus
    wear_score: float
    remaining_fraction: float
    remaining_life_min: float | None
    cut_time_h: float
    cut_length_m: float
    removed_volume_cm3: float
    usage_count: int
    last_used: str | None
    confidence: str
    reason: str
    measured_vb_mm: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)
