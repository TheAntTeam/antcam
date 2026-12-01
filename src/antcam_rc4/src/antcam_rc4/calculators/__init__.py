"""Parametric machining calculator and worksheet generator."""

from antcam_rc4.calculators.machining import (
    calculate,
    engage_angle_rad,
    fz_for_target_hm_mm,
    max_chip_thickness_mm,
    scallop_from_stepover_mm,
    stepover_from_scallop_mm,
)
from antcam_rc4.calculators.models import (
    CutResult,
    MachineSpec,
    MaterialSpec,
    OperationSpec,
    TaylorSpec,
    ToolSpec,
)
from antcam_rc4.calculators.presets import MACHINES, MATERIALS, OPERATIONS, TOOLS
from antcam_rc4.calculators.worksheet import worksheet_rows, write_csv

__all__ = [
    "CutResult",
    "MACHINES",
    "MATERIALS",
    "MachineSpec",
    "MaterialSpec",
    "OPERATIONS",
    "OperationSpec",
    "TOOLS",
    "TaylorSpec",
    "ToolSpec",
    "calculate",
    "engage_angle_rad",
    "fz_for_target_hm_mm",
    "max_chip_thickness_mm",
    "scallop_from_stepover_mm",
    "stepover_from_scallop_mm",
    "worksheet_rows",
    "write_csv",
]
