"""Tool-aware CAM toolpath primitives and decisions."""

from antcam_rc4.toolpath.area_clearing import (
    ClearingLoop,
    ClearingResult,
    ClearingSettings,
    clear_area,
    clear_polygon,
)
from antcam_rc4.toolpath.capabilities import (
    EntryDecision,
    EntryMethod,
    ExitDecision,
    FeatureAccess,
    MaterialContext,
    ToolAsset,
    decide_entry,
    decide_exit,
    default_capabilities,
)
from antcam_rc4.toolpath.engagement import EngagementReport, estimate_engagement
from antcam_rc4.toolpath.finishing import FinishingResult, FinishingSettings, finish_contour
from antcam_rc4.toolpath.motion import MotionSettings, clearing_moves, finishing_moves, level_depths_mm
from antcam_rc4.toolpath.ordering import order_loops, sequence_cost
from antcam_rc4.toolpath.rest import RestMachiningResult, RestRegion, rest_machining, rest_region
from antcam_rc4.toolpath.trochoidal import TrochoidalResult, TrochoidalSettings, trochoidal_slot

__all__ = [
    "ClearingLoop",
    "ClearingResult",
    "ClearingSettings",
    "EntryDecision",
    "EngagementReport",
    "EntryMethod",
    "ExitDecision",
    "FinishingResult",
    "FinishingSettings",
    "FeatureAccess",
    "MaterialContext",
    "RestMachiningResult",
    "MotionSettings",
    "RestRegion",
    "ToolAsset",
    "TrochoidalResult",
    "TrochoidalSettings",
    "clear_area",
    "clearing_moves",
    "clear_polygon",
    "decide_entry",
    "decide_exit",
    "default_capabilities",
    "estimate_engagement",
    "finish_contour",
    "finishing_moves",
    "level_depths_mm",
    "order_loops",
    "rest_machining",
    "rest_region",
    "sequence_cost",
    "trochoidal_slot",
]
