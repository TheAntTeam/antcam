"""Shared demo data for CLI, standalone viewer and the RC4 main window."""

from __future__ import annotations

import math
from dataclasses import dataclass

from antcam_rc4.calculators.presets import TOOLS
from antcam_rc4.features.models import (
    ContourSegment,
    ContourSegmentKind,
    FeatureGraph,
    FeatureKind,
    MachiningFeature,
)
from antcam_rc4.simulation.backends.heightfield import HeightfieldBackend, HeightfieldSettings
from antcam_rc4.simulation.backends.smooth_columns import SmoothColumnsBackend, SmoothColumnsSettings
from antcam_rc4.simulation.contracts import MotionKind, Move, StockBounds
from antcam_rc4.simulation.holder import HolderProfile, check_assembly
from antcam_rc4.simulation.profiles import RevolvedToolProfile, profile_from_tool
from antcam_rc4.simulation.sdf3d import SdfGrid, carve_moves, material_distance_sampler
from antcam_rc4.simulation.timeline import SimulationTimeline

DEMO_TOOL_KEYS: tuple[str, ...] = (
    "flat_3_175_2f",
    "ball_6mm_2f",
    "bull_6mm_r1",
    "vbit_30",
    "drill_2mm",
    "ball_12mm_demo",
)

DEMO_CUSTOM_PROFILES: dict[str, RevolvedToolProfile] = {
    "ball_12mm_demo": RevolvedToolProfile("ball", 12.0),
}


@dataclass(frozen=True, slots=True)
class DemoTool:
    key: str
    name: str
    kind: str
    diameter_mm: float


@dataclass(frozen=True, slots=True)
class DemoJob:
    key: str
    name: str
    tool_key: str
    description: str


DEMO_JOBS: tuple[DemoJob, ...] = (
    DemoJob(
        key="pocket",
        name="Pocket 30×18 · flat 3.175 mm",
        tool_key="flat_3_175_2f",
        description="Raster pocket from a FeatureGraph pocket, floor at 6 mm.",
    ),
    DemoJob(
        key="vbit",
        name="V-bit engraving · 30° cone",
        tool_key="vbit_30",
        description="Five-point star engraved with a conical V-bit, 3.5 mm deep.",
    ),
    DemoJob(
        key="ball",
        name="Ball-end relief · Ø12 mm demo",
        tool_key="ball_12mm_demo",
        description="Parallel ball-nose passes with varying depth to expose scallops.",
    ),
    DemoJob(
        key="bull",
        name="Bull-nose pocket · Ø6 r1",
        tool_key="bull_6mm_r1",
        description="Same raster pocket machined with a bull-nose cutter (corner radius).",
    ),
    DemoJob(
        key="drill",
        name="Drilling · Ø2 mm 118°",
        tool_key="drill_2mm",
        description="Six plunges with a drill point: conical bottom, cylindrical walls.",
    ),
)


def demo_jobs() -> tuple[DemoJob, ...]:
    return DEMO_JOBS


def demo_job(key: str = "pocket") -> DemoJob:
    for job in DEMO_JOBS:
        if job.key == key:
            return job
    raise ValueError(f"unknown demo job: {key}")


def demo_tools() -> tuple[DemoTool, ...]:
    tools: list[DemoTool] = []
    for key in DEMO_TOOL_KEYS:
        spec = TOOLS.get(key)
        if spec is not None:
            tools.append(DemoTool(key=key, name=spec.name, kind=spec.kind, diameter_mm=spec.diameter_mm))
            continue
        if key in DEMO_CUSTOM_PROFILES:
            profile = DEMO_CUSTOM_PROFILES[key]
            tools.append(
                DemoTool(
                    key=key,
                    name=f"{profile.diameter_mm:g} mm ball nose (demo)",
                    kind=profile.kind,
                    diameter_mm=profile.diameter_mm,
                )
            )
    return tuple(tools)


def _line(index: int, start: tuple[float, float, float], end: tuple[float, float, float]) -> ContourSegment:
    return ContourSegment(
        edge_index=index,
        kind=ContourSegmentKind.LINE,
        start=start,
        end=end,
        points=(start, end),
        exact=True,
    )


def demo_feature() -> MachiningFeature:
    x0, y0, x1, y1 = 12.0, 10.0, 42.0, 28.0
    floor_z, top_z = 8.0, 10.0
    segments = (
        _line(0, (x0, y0, top_z), (x1, y0, top_z)),
        _line(1, (x1, y0, top_z), (x1, y1, top_z)),
        _line(2, (x1, y1, top_z), (x0, y1, top_z)),
        _line(3, (x0, y1, top_z), (x0, y0, top_z)),
    )
    return MachiningFeature(
        id="feat_demo_pocket",
        kind=FeatureKind.POCKET,
        body_id="demo_body",
        face_indices=(1, 2, 3, 4, 5),
        edge_indices=(0, 1, 2, 3),
        bbox_min=(x0, y0, floor_z),
        bbox_max=(x1, y1, top_z),
        depth_mm=top_z - floor_z,
        opening_radius_mm=math.sqrt((x1 - x0) * (y1 - y0) / math.pi),
        axis=(0.0, 0.0, 1.0),
        through=False,
        area_mm2=(x1 - x0) * (y1 - y0),
        confidence=0.98,
        role="closed_pocket",
        entry_z_mm=top_z,
        contour_segments=segments,
    )


def demo_graph(demo_key: str = "pocket") -> FeatureGraph:
    if demo_key == "pocket":
        return FeatureGraph(body_id="demo_body", features=(demo_feature(),))
    return FeatureGraph(body_id="demo_body", features=())


def _star_points(cx: float, cy: float, outer: float, inner: float, points: int = 5) -> list[tuple[float, float]]:
    result: list[tuple[float, float]] = []
    for index in range(points * 2):
        angle = math.pi * index / points - math.pi / 2.0
        radius = outer if index % 2 == 0 else inner
        result.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    result.append(result[0])
    return result


def demo_moves(
    demo_key: str = "pocket",
    *,
    stepover_mm: float = 2.0,
    floor_z: float = 6.0,
) -> list[Move]:
    if demo_key == "vbit":
        points = _star_points(30.0, 20.0, 16.0, 6.5)
        return [
            Move(MotionKind.CUT, (start[0], start[1], 6.5), (end[0], end[1], 6.5), 600.0, "vbit_30")
            for start, end in zip(points, points[1:], strict=False)
        ]
    if demo_key == "ball":
        moves: list[Move] = []
        y = 11.0
        reverse = False
        while y <= 29.0 + 1e-9:
            z = 9.0 + 0.2 * math.sin((y - 20.0) / 3.5)
            start = (14.0, y, z)
            end = (46.0, y, z)
            if reverse:
                start, end = end, start
            moves.append(Move(MotionKind.CUT, start, end, 700.0, "ball_6mm_2f"))
            y += 2.0
            reverse = not reverse
        return moves
    if demo_key == "drill":
        holes: list[Move] = []
        for x in (15.0, 30.0, 45.0):
            for y in (14.0, 26.0):
                holes.append(Move(MotionKind.PLUNGE, (x, y, 10.0), (x, y, 4.0), 200.0, "drill_2mm"))
        return holes
    if demo_key == "bull":
        demo_key = "pocket"  # same raster path, different cutter
    if demo_key != "pocket":
        raise ValueError(f"unknown demo job: {demo_key}")
    x0, y0, x1, y1 = 14.0, 12.0, 40.0, 26.0
    moves: list[Move] = []
    y = y0
    reverse = False
    while y <= y1 + 1e-9:
        start = (x0, y, floor_z)
        end = (x1, y, floor_z)
        if reverse:
            start, end = end, start
        moves.append(Move(MotionKind.CUT, start, end, feed_mm_min=800.0, tool_id="demo_tool"))
        y += stepover_mm
        reverse = not reverse
    return moves


@dataclass(frozen=True, slots=True)
class CollisionDemo:
    """Scene of the shank/holder collision demo (plan step C1): the scene and the holder to blame."""

    stock: StockBounds
    tool: RevolvedToolProfile
    moves: tuple[Move, ...]
    holder: HolderProfile
    key: str = "collision"
    name: str = "Collisione portautensile · cresta lasciata dalla sgrossatura"
    # 80x80x40 mm is 17 M voxels at 0.25 mm and 261 M at 0.1: the view uses at least this step.
    resolution_mm: float = 0.25


def collision_demo(depth_mm: float = 30.0) -> CollisionDemo:
    """Pocket machined around a rib that stands above the holder, and a holder that runs into it.

    This is what a collision check is for. An 80x80x40 block, pocket floor 30 mm down. Two step-downs
    with a Ø10 cutter (20 mm flutes, 22 mm stickout, Ø30 holder): a roughing pass at 15 mm that skips
    the middle band, so a 16 mm wide rib stays standing up to the top face, then a finishing pass at
    the floor 7 mm beside it. The flutes (radius 5) never reach the rib; the holder (radius 15), 22 mm
    up the shank, is inside it.

    Nothing here is tuned to make the check fire: with a narrower holder — or without the rib — the
    same path is collision free, and `test_collision_demo_geometry_actually_collides` covers both.
    """
    stock = StockBounds(0.0, 0.0, 80.0, 80.0, 40.0, 0.0)
    tool = RevolvedToolProfile("flat", 10.0, flute_length_mm=20.0)
    floor = stock.top_z - depth_mm

    # Rib between the roughing swaths: lines at 27 and 53 with a Ø10 cutter leave 32..48 standing.
    rough_lines = (10.0, 20.0, 27.0, 53.0, 60.0, 70.0)
    finish_lines = (25.0, 55.0)  # 7 mm from the rib faces on both sides
    moves = tuple(
        [Move(MotionKind.CUT, (10.0, y, floor + 15.0), (70.0, y, floor + 15.0), 800.0) for y in rough_lines]
        + [Move(MotionKind.CUT, (10.0, y, floor), (70.0, y, floor), 800.0) for y in finish_lines]
    )
    holder = HolderProfile.from_tool(tool, stickout_mm=22.0, holder_diameter_mm=30.0)
    return CollisionDemo(stock=stock, tool=tool, moves=moves, holder=holder)


def collision_demo_check(demo: CollisionDemo, resolution_mm: float = 0.5):
    """Run the C1 assembly check on the demo on a coarse CPU grid (the view can use a finer one)."""
    grid = SdfGrid(demo.stock, resolution_mm)
    carve_moves(grid, demo.moves, demo.tool, step_mm=resolution_mm)
    return check_assembly(
        demo.moves,
        demo.holder,
        material_distance_sampler(grid),
        top_z=demo.stock.top_z,
        margin_mm=resolution_mm,
    )


@dataclass(frozen=True, slots=True)
class DemoScene:
    """What a demo key means to a *viewer*: stock, tool, path, and the holder to track (if any).

    One function decides this for every key (`scene_for_demo`) so a view cannot build the scene for one
    demo and forget to rebuild it when switching to another — the stock of the collision demo (80x80x40
    with a standing rib) used to stay on screen when moving back to a normal job.
    """

    key: str
    title: str
    stock: StockBounds
    tool: RevolvedToolProfile
    moves: tuple[Move, ...]
    holder: HolderProfile | None = None
    resolution_mm: float | None = None


def scene_for_demo(key: str, *, base_resolution_mm: float = 0.1) -> DemoScene:
    """Scene of ``key``: the collision demo carries a holder, every other job comes from the catalogue."""
    collision = collision_demo()
    if key == collision.key:
        return DemoScene(
            key=key,
            title=f"AntCAM RC4 — {collision.name}",
            stock=collision.stock,
            tool=collision.tool,
            moves=tuple(collision.moves),
            holder=collision.holder,
            resolution_mm=max(base_resolution_mm, collision.resolution_mm),
        )
    stock, _, _, tool, moves = demo_session(demo_key=key, backend_name="heightfield")
    return DemoScene(
        key=key,
        title=f"AntCAM RC4 — GPU SDF view · {tool.kind} Ø{tool.diameter_mm:g} mm",
        stock=stock,
        tool=tool,
        moves=tuple(moves),
    )


def demo_session(
    *,
    demo_key: str = "pocket",
    tool_key: str | None = None,
    tool_diameter_mm: float | None = None,
    base_cell_mm: float = 10.0,
    min_cell_mm: float = 0.15,
    layer_height_mm: float = 0.5,
    stepover_mm: float = 2.0,
    floor_z: float = 6.0,
    backend_name: str = "smooth_columns",
):
    job = demo_job(demo_key)
    stock = StockBounds(0.0, 0.0, 60.0, 40.0, 10.0, 0.0)
    if tool_diameter_mm is not None:
        tool = RevolvedToolProfile("flat", tool_diameter_mm)
    else:
        key = tool_key or job.tool_key
        spec = TOOLS.get(key)
        if spec is not None:
            tool = profile_from_tool(spec)
        elif key in DEMO_CUSTOM_PROFILES:
            tool = DEMO_CUSTOM_PROFILES[key]
        else:
            raise ValueError(f"unknown demo tool: {key}")
    moves = demo_moves(demo_key, stepover_mm=stepover_mm, floor_z=floor_z)
    if backend_name == "heightfield":
        settings = HeightfieldSettings(resolution_mm=min_cell_mm)
        backend = HeightfieldBackend(stock, settings)
    elif backend_name == "sdf":
        from antcam_rc4.simulation.backends.sdf import SdfBackend, SdfSettings

        settings = SdfSettings(resolution_mm=min_cell_mm)
        backend = SdfBackend(stock, settings)
    elif backend_name == "smooth_columns":
        settings = SmoothColumnsSettings(base_cell_mm=base_cell_mm, fine_cell_mm=0.5, fine_margin_mm=0.5)
        backend = SmoothColumnsBackend.from_moves(stock, moves, tool, settings)
    else:
        # An unknown name used to fall into `smooth_columns` in silence, so asking for the SDF engine
        # quietly played the view backend instead. A simulation must not be a different simulation.
        raise ValueError(f"unknown backend {backend_name!r}: expected one of heightfield, sdf, smooth_columns")
    return stock, settings, backend, tool, moves


def build_demo_timeline(
    *,
    demo_key: str = "pocket",
    tool_key: str | None = None,
    tool_diameter_mm: float | None = None,
    step_mm: float = 2.0,
    base_cell_mm: float = 10.0,
    min_cell_mm: float = 0.15,
    layer_height_mm: float = 0.5,
    stepover_mm: float = 2.0,
    floor_z: float = 6.0,
    backend_name: str = "smooth_columns",
) -> tuple[SimulationTimeline, RevolvedToolProfile]:
    stock, settings, backend, tool, moves = demo_session(
        demo_key=demo_key,
        tool_key=tool_key,
        tool_diameter_mm=tool_diameter_mm,
        base_cell_mm=base_cell_mm,
        min_cell_mm=min_cell_mm,
        layer_height_mm=layer_height_mm,
        stepover_mm=stepover_mm,
        floor_z=floor_z,
        backend_name=backend_name,
    )
    return (
        SimulationTimeline.build(backend, moves, tool, step_mm=step_mm),
        tool,
    )


__all__ = [
    "DEMO_TOOL_KEYS",
    "DEMO_JOBS",
    "DemoJob",
    "DemoTool",
    "build_demo_timeline",
    "demo_job",
    "demo_jobs",
    "demo_feature",
    "demo_graph",
    "demo_moves",
    "demo_session",
    "demo_tools",
]
