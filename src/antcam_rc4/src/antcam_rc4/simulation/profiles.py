"""Tool surface profiles used by simulation backends."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

from antcam_rc4.simulation.contracts import ToolProfile


@dataclass(frozen=True, slots=True)
class RevolvedToolProfile:
    """Axisymmetric cutter profile.

    The tool tip is at local ``(0, 0, tip_z)``. ``bottom_z`` returns the cutter
    bottom surface as a function of local XY offset. ``+inf`` means the point is
    outside the cutter footprint.

    ``flute_length_mm`` is where the cutting edges end: the removal volume is the *tool body* (bottom
    profile, then a cylinder of ``radius_mm`` up the shank) and it stops there, because above the
    flutes the tool is not cutting any more (it collides instead, see ``simulation/holder.py``).
    ``None`` means "unknown": the flutes are assumed to reach as far as the material does, which is
    the conservative assumption for a carve that must not leave material behind.
    """

    kind: str
    diameter_mm: float
    corner_radius_mm: float = 0.0
    v_angle_deg: float | None = None
    tip_diameter_mm: float = 0.0
    drill_point_angle_deg: float = 118.0
    center_cutting: bool = False
    plunge_capable: bool = False
    flute_length_mm: float | None = None
    shank_diameter_mm: float | None = None  # narrower than the cutter on a necked/long-reach tool

    def __post_init__(self) -> None:
        if self.diameter_mm <= 0.0:
            raise ValueError("diameter_mm must be positive")
        if self.kind not in {"flat", "ball", "bull", "vbit", "drill"}:
            raise ValueError(f"unsupported tool kind: {self.kind}")
        if self.kind == "bull" and not (0.0 < self.corner_radius_mm <= self.radius_mm):
            raise ValueError("bull tool needs 0 < corner_radius_mm <= radius")
        if self.kind == "vbit" and (self.v_angle_deg is None or not 0.0 < self.v_angle_deg < 180.0):
            raise ValueError("vbit needs 0 < v_angle_deg < 180")
        if self.flute_length_mm is not None and self.flute_length_mm <= 0.0:
            raise ValueError("flute_length_mm must be positive when given")
        if self.shank_diameter_mm is not None and self.shank_diameter_mm <= 0.0:
            raise ValueError("shank_diameter_mm must be positive when given")

    @property
    def radius_mm(self) -> float:
        return self.diameter_mm * 0.5

    @property
    def shank_radius_mm(self) -> float:
        """Radius above the flutes: the shank may be necked down to less than the cutter."""
        return (self.shank_diameter_mm or self.diameter_mm) * 0.5

    def footprint_radius_mm(self) -> float:
        return self.radius_mm

    def bottom_z(self, tip_z: float, dx: npt.ArrayLike, dy: npt.ArrayLike) -> np.ndarray:
        dx = np.asarray(dx, dtype=np.float64)
        dy = np.asarray(dy, dtype=np.float64)
        radius = np.hypot(dx, dy)
        result = np.full(np.broadcast(dx, dy).shape, np.inf, dtype=np.float64)
        outside = radius > self.radius_mm + 1e-12

        if self.kind == "flat":
            result[~outside] = tip_z
        elif self.kind == "ball":
            inside = ~outside
            r = radius[inside]
            result[inside] = tip_z + self.radius_mm - np.sqrt(np.maximum(0.0, self.radius_mm * self.radius_mm - r * r))
        elif self.kind == "bull":
            inside = ~outside
            r = radius[inside]
            flat_radius = self.radius_mm - self.corner_radius_mm
            flat = r <= flat_radius
            corner = ~flat
            values = np.full_like(r, tip_z)
            corner_r = r[corner] - flat_radius
            values[corner] = (
                tip_z
                + self.corner_radius_mm
                - np.sqrt(np.maximum(0.0, self.corner_radius_mm * self.corner_radius_mm - corner_r * corner_r))
            )
            result[inside] = values
        elif self.kind == "vbit":
            inside = ~outside
            r = radius[inside]
            tip_radius = self.tip_diameter_mm * 0.5
            half_angle = math.radians((self.v_angle_deg or 60.0) * 0.5)
            result[inside] = tip_z + np.maximum(0.0, r - tip_radius) / math.tan(half_angle)
        elif self.kind == "drill":
            inside = ~outside
            half_angle = math.radians(self.drill_point_angle_deg * 0.5)
            result[inside] = tip_z + radius[inside] / math.tan(half_angle)

        return result

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def profile_from_tool(tool: Any) -> RevolvedToolProfile:
    """Adapt a ToolAsset/ToolModel-like object to a simulation profile."""
    kind = getattr(tool, "kind", "flat")
    if kind not in {"flat", "ball", "bull", "vbit", "drill"}:
        kind = "flat"
    return RevolvedToolProfile(
        kind=kind,
        diameter_mm=float(tool.diameter_mm),
        corner_radius_mm=float(getattr(tool, "corner_radius_mm", 0.0) or 0.0),
        v_angle_deg=getattr(tool, "v_angle_deg", None),
        tip_diameter_mm=float(getattr(tool, "tip_diameter_mm", 0.0) or 0.0),
        center_cutting=bool(getattr(tool, "center_cutting", False)),
        plunge_capable=bool(getattr(tool, "plunge_capable", False)),
        # The removal volume stops at the end of the flutes: take it from the tool data when known.
        flute_length_mm=getattr(tool, "flute_length_mm", None),
        shank_diameter_mm=getattr(tool, "shank_diameter_mm", None),
    )


def body_height_mm(tool: RevolvedToolProfile) -> float:
    """Height above the tip where the bottom profile reaches the shank radius.

    Above it the tool body is the plain shank cylinder (a V-bit cone cannot keep widening past the
    shank it is ground on), which is why the removal volume is capped there.
    """
    radius = float(tool.radius_mm)
    if tool.kind == "ball":
        return radius
    if tool.kind == "bull":
        return float(tool.corner_radius_mm)
    if tool.kind in {"vbit", "drill"}:
        half = (tool.v_angle_deg or 60.0) * 0.5 if tool.kind == "vbit" else tool.drill_point_angle_deg * 0.5
        k = float(math.tan(math.radians(half)))
        tip_radius = float(tool.tip_diameter_mm) * 0.5 if tool.kind == "vbit" else 0.0
        return (radius - tip_radius) / k if k > 0.0 else 0.0
    return 0.0


__all__ = ["RevolvedToolProfile", "ToolProfile", "body_height_mm", "profile_from_tool"]
