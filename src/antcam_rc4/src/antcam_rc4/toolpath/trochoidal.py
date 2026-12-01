"""First trochoidal slot primitive.

A trochoid here is a chain of circular tool-center loops advancing along a slot.
It is deliberately a 2D primitive: Z motion and the planner are separate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from antcam_rc4.toolpath.capabilities import (
    EntryDecision,
    FeatureAccess,
    MaterialContext,
    ToolAsset,
    decide_entry,
)

Point2 = tuple[float, float]


@dataclass(frozen=True, slots=True)
class TrochoidalSettings:
    slot_width_mm: float
    depth_mm: float
    stepdown_mm: float
    pitch_mm: float | None = None
    loop_radius_mm: float | None = None
    available_ramp_length_mm: float | None = None
    samples_per_loop: int = 24
    max_loops: int = 500


@dataclass(frozen=True, slots=True)
class TrochoidalResult:
    points: tuple[Point2, ...]
    entry: EntryDecision
    loop_count: int
    pitch_mm: float
    loop_radius_mm: float
    length_mm: float
    depth_passes: int
    warnings: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    blocked_reasons: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return bool(self.points) and self.entry.allowed and not self.blocked_reasons

    def to_dict(self) -> dict:
        return {
            "loop_count": self.loop_count,
            "pitch_mm": self.pitch_mm,
            "loop_radius_mm": self.loop_radius_mm,
            "length_mm": self.length_mm,
            "depth_passes": self.depth_passes,
            "entry": self.entry.to_dict(),
            "warnings": list(self.warnings),
            "assumptions": list(self.assumptions),
            "blocked_reasons": list(self.blocked_reasons),
            "allowed": self.allowed,
        }


def _distance(a: Point2, b: Point2) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _path_length(points: tuple[Point2, ...]) -> float:
    return sum(_distance(a, b) for a, b in zip(points, points[1:], strict=False))


def _append_unique(points: list[Point2], point: Point2) -> None:
    if not points or points[-1] != point:
        points.append(point)


def trochoidal_slot(
    tool: ToolAsset,
    material: MaterialContext,
    start: Point2,
    end: Point2,
    settings: TrochoidalSettings,
) -> TrochoidalResult:
    """Generate a trochoidal tool-center path along a slot.

    The tool-center loop radius is ``(slot_width - tool.diameter) / 2`` unless
    supplied. With a slot exactly as wide as the cutter, the path degenerates to
    a straight centerline.
    """
    if settings.slot_width_mm <= 0.0:
        raise ValueError("slot_width_mm must be positive")
    if settings.depth_mm <= 0.0:
        raise ValueError("depth_mm must be positive")
    if settings.stepdown_mm <= 0.0:
        raise ValueError("stepdown_mm must be positive")
    if settings.samples_per_loop < 8:
        raise ValueError("samples_per_loop must be at least 8")
    if not tool.is_available:
        raise ValueError(f"tool {tool.id} is {tool.status}")

    warnings: list[str] = []
    blocked: list[str] = []
    assumptions: list[str] = [
        "Trochoidal path is a 2D tool-center primitive; Z motion is applied by the planner.",
        "Loop radius is derived from slot width and cutter diameter unless overridden.",
        "Pitch is the forward advance between loops.",
    ]

    length = _distance(start, end)
    if length <= 1e-9:
        raise ValueError("slot start and end must differ")

    max_loop_radius = max((settings.slot_width_mm - tool.diameter_mm) / 2.0, 0.0)
    if settings.slot_width_mm + 1e-9 < tool.diameter_mm:
        blocked.append(
            f"slot width {settings.slot_width_mm:.3f} mm is smaller than cutter diameter {tool.diameter_mm:.3f} mm"
        )
    loop_radius = settings.loop_radius_mm if settings.loop_radius_mm is not None else max_loop_radius
    if loop_radius < 0.0:
        blocked.append("loop radius must be non-negative")
        loop_radius = 0.0
    if loop_radius > max_loop_radius + 1e-9:
        warnings.append(f"loop radius {loop_radius:.3f} mm clamped to slot fit {max_loop_radius:.3f} mm")
        loop_radius = max_loop_radius

    default_pitch = max(tool.diameter_mm * 0.6, 0.1)
    pitch = settings.pitch_mm if settings.pitch_mm is not None else default_pitch
    if pitch <= 0.0:
        raise ValueError("pitch_mm must be positive")
    if loop_radius > 1e-9 and pitch > 2.0 * loop_radius:
        warnings.append(f"pitch {pitch:.3f} mm clamped to 2 x loop radius ({2.0 * loop_radius:.3f} mm)")
        pitch = 2.0 * loop_radius
    if loop_radius <= 1e-9:
        warnings.append("slot is as wide as the cutter: trochoid degenerates to a straight pass")

    points: list[Point2] = []
    loop_count = 0
    if loop_radius <= 1e-9:
        _append_unique(points, start)
        _append_unique(points, end)
        loop_count = 1
    else:
        direction = ((end[0] - start[0]) / length, (end[1] - start[1]) / length)
        station = 0.0
        while station <= length + 1e-9 and loop_count < settings.max_loops:
            center = (start[0] + direction[0] * station, start[1] + direction[1] * station)
            for index in range(settings.samples_per_loop):
                angle = 2.0 * math.pi * index / settings.samples_per_loop
                _append_unique(
                    points,
                    (
                        center[0] + loop_radius * math.cos(angle),
                        center[1] + loop_radius * math.sin(angle),
                    ),
                )
            _append_unique(points, center)
            loop_count += 1
            station += pitch
        if loop_count >= settings.max_loops:
            warnings.append(f"loop count reached the configured limit ({settings.max_loops})")

    entry_feature = FeatureAccess(
        kind="slot",
        depth_mm=settings.depth_mm,
        pocket_radius_mm=settings.slot_width_mm / 2.0,
        available_ramp_length_mm=settings.available_ramp_length_mm,
        closed_pocket=False,
    )
    entry = decide_entry(tool, material, entry_feature)
    if not entry.allowed:
        warnings.append("entry is blocked; trochoidal path is generated for preview/analysis only")
    warnings.extend(entry.warnings)

    depth_passes = max(1, math.ceil(settings.depth_mm / settings.stepdown_mm))
    if blocked:
        points = []
        loop_count = 0

    return TrochoidalResult(
        points=tuple(points),
        entry=entry,
        loop_count=loop_count,
        pitch_mm=pitch,
        loop_radius_mm=loop_radius,
        length_mm=_path_length(tuple(points)),
        depth_passes=depth_passes,
        warnings=tuple(warnings),
        assumptions=tuple(assumptions),
        blocked_reasons=tuple(blocked),
    )
