"""First-pass engagement estimator.

This is an *areal material fraction*: how much of the cutter disk intersects the
uncut region. It is a screening metric, not the radial engagement angle and not
a substitute for a stock simulation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.geometry import Point, Polygon

from antcam_rc4.toolpath.capabilities import ToolAsset

Point2 = tuple[float, float]


@dataclass(frozen=True, slots=True)
class EngagementReport:
    avg_fraction: float
    max_fraction: float
    sample_count: int
    warnings: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = (
        "Areal material fraction of the cutter disk, not radial engagement angle.",
        "Computed against the uncut region; not a stock-removal simulation.",
    )

    def to_dict(self) -> dict:
        return {
            "avg_fraction": self.avg_fraction,
            "max_fraction": self.max_fraction,
            "sample_count": self.sample_count,
            "warnings": list(self.warnings),
            "assumptions": list(self.assumptions),
        }


def estimate_engagement(
    region: Polygon,
    points: tuple[Point2, ...] | list[Point2],
    tool: ToolAsset,
    *,
    samples_per_segment: int = 8,
    high_threshold: float = 0.75,
) -> EngagementReport:
    """Estimate the fraction of the cutter disk in contact with material."""
    if region.is_empty:
        return EngagementReport(avg_fraction=0.0, max_fraction=0.0, sample_count=0)
    if tool.radius_mm <= 0.0:
        raise ValueError("tool radius must be positive")
    if len(points) < 2:
        return EngagementReport(avg_fraction=0.0, max_fraction=0.0, sample_count=0)
    if samples_per_segment < 1:
        raise ValueError("samples_per_segment must be at least 1")

    disc_area = math.pi * tool.radius_mm * tool.radius_mm
    fractions: list[float] = []
    for start, end in zip(points, points[1:], strict=False):
        for index in range(samples_per_segment + 1):
            t = index / samples_per_segment
            x = start[0] + (end[0] - start[0]) * t
            y = start[1] + (end[1] - start[1]) * t
            disc = Point(x, y).buffer(tool.radius_mm, quad_segs=12)
            intersection = disc.intersection(region)
            fractions.append(float(intersection.area) / disc_area)

    if not fractions:
        return EngagementReport(avg_fraction=0.0, max_fraction=0.0, sample_count=0)
    average = sum(fractions) / len(fractions)
    maximum = max(fractions)
    warnings: list[str] = []
    if maximum > high_threshold:
        warnings.append(
            f"maximum areal engagement {maximum:.2%} exceeds {high_threshold:.0%}: verify chip evacuation/power"
        )
    if average > high_threshold:
        warnings.append(f"average areal engagement {average:.2%} is high")
    return EngagementReport(
        avg_fraction=average,
        max_fraction=maximum,
        sample_count=len(fractions),
        warnings=tuple(warnings),
    )
