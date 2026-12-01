"""Pluggable material simulation (see ADR-002).

The public contracts are backend-independent. Production backends:

- ``heightfield`` — verification backend: removed volume, rest map, engagement, collisions;
- ``smooth_columns`` — display backend for UI playback (constant-Z moves only).

Prototypes live in :mod:`antcam_rc4.simulation.experimental` and are not exported here.
"""

from antcam_rc4.simulation.backends import (
    HeightfieldBackend,
    HeightfieldSettings,
    HeightfieldSnapshot,
    SmoothColumnsBackend,
    SmoothColumnsSettings,
)
from antcam_rc4.simulation.contracts import (
    BackendCapabilities,
    CollisionIssue,
    CollisionKind,
    EngagementReport,
    EngagementSample,
    MotionKind,
    Move,
    RemovalDelta,
    RestRegion,
    RestState,
    SimulationBackend,
    SimulationResult,
    StockBounds,
    ToolProfile,
)
from antcam_rc4.simulation.local_smooth import SmoothColumn, SmoothMeshSnapshot
from antcam_rc4.simulation.profiles import RevolvedToolProfile, profile_from_tool
from antcam_rc4.simulation.registry import available_backends, create_backend, register_backend
from antcam_rc4.simulation.render import (
    LineSegment,
    RenderMesh,
    RenderScene,
    SelfRendering,
    heightfield_to_mesh,
    make_scene,
    material_meshes,
    snapshot_to_mesh,
    tool_to_mesh,
)
from antcam_rc4.simulation.runner import SimulationRunner, simulate
from antcam_rc4.simulation.timeline import SimulationTimeline, TimelineFrame

__all__ = [
    "BackendCapabilities",
    "CollisionIssue",
    "CollisionKind",
    "EngagementReport",
    "EngagementSample",
    "HeightfieldBackend",
    "HeightfieldSettings",
    "HeightfieldSnapshot",
    "LineSegment",
    "MotionKind",
    "Move",
    "RemovalDelta",
    "RenderMesh",
    "RenderScene",
    "RestRegion",
    "RestState",
    "RevolvedToolProfile",
    "SelfRendering",
    "SimulationBackend",
    "SimulationResult",
    "SimulationRunner",
    "SimulationTimeline",
    "SmoothColumn",
    "SmoothColumnsBackend",
    "SmoothColumnsSettings",
    "SmoothMeshSnapshot",
    "StockBounds",
    "TimelineFrame",
    "ToolProfile",
    "available_backends",
    "create_backend",
    "heightfield_to_mesh",
    "make_scene",
    "material_meshes",
    "profile_from_tool",
    "register_backend",
    "simulate",
    "snapshot_to_mesh",
    "tool_to_mesh",
]
