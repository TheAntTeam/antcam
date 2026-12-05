"""Production material backends (see ADR-002).

- ``heightfield``: verification backend (metrics, rest, engagement, collisions);
- ``smooth_columns``: display backend for UI playback, constant-Z moves only.
"""

from antcam_rc4.simulation.backends.heightfield import (
    HeightfieldBackend,
    HeightfieldSettings,
    HeightfieldSnapshot,
)
from antcam_rc4.simulation.backends.smooth_columns import SmoothColumnsBackend, SmoothColumnsSettings

__all__ = [
    "HeightfieldBackend",
    "HeightfieldSettings",
    "HeightfieldSnapshot",
    "SmoothColumnsBackend",
    "SmoothColumnsSettings",
]
