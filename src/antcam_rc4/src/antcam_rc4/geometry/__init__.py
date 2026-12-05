"""Geometry access layer over the in-tree kernel (``antcam_solidcraft``).

The rest of the application imports STEP files and B-rep bodies only through this package.
"""

from antcam_rc4.geometry.part_height import HeightGrid, height_grid, part_heights
from antcam_rc4.geometry.section import (
    WELD_TOLERANCE_MM,
    SectionLoop,
    area_at,
    cross_section,
    silhouette,
)
from antcam_rc4.geometry.step import (
    DEFAULT_ANGLE_DEG,
    DEFAULT_TOLERANCE_MM,
    STEP_SUFFIXES,
    PartBody,
    PartModel,
    ProgressCallback,
    StepImportError,
    flat_triangle_data,
    load_step,
)

__all__ = [
    "DEFAULT_ANGLE_DEG",
    "WELD_TOLERANCE_MM",
    "SectionLoop",
    "area_at",
    "cross_section",
    "height_grid",
    "part_heights",
    "silhouette",
    "DEFAULT_TOLERANCE_MM",
    "STEP_SUFFIXES",
    "HeightGrid",
    "PartBody",
    "PartModel",
    "ProgressCallback",
    "StepImportError",
    "flat_triangle_data",
    "load_step",
]
