"""Precomputed simulation timeline for smooth 3D playback.

The current recommendation is playback, not live remeshing: the backend runs
once, snapshots are stored, and the viewer plays them at display rate. This
keeps the UI independent from Shapely/remeshing cost.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from antcam_rc4.simulation.contracts import Move, ToolProfile


@dataclass(frozen=True, slots=True)
class TimelineFrame:
    index: int
    tip: tuple[float, float, float]
    snapshot: Any
    volume_mm3: float


@dataclass(frozen=True, slots=True)
class SimulationTimeline:
    frames: tuple[TimelineFrame, ...]
    moves: tuple[Move, ...]
    path_segments: tuple[tuple[tuple[float, float, float], tuple[float, float, float]], ...]
    frame_interval_s: float = 1.0 / 30.0

    @property
    def duration_s(self) -> float:
        return len(self.frames) * self.frame_interval_s

    @classmethod
    def build(
        cls,
        backend,
        moves: tuple[Move, ...] | list[Move],
        tool: ToolProfile,
        *,
        step_mm: float = 2.0,
        frame_interval_s: float = 1.0 / 30.0,
    ) -> SimulationTimeline:
        if step_mm <= 0.0:
            raise ValueError("step_mm must be positive")
        moves = tuple(moves)
        frames: list[TimelineFrame] = []
        path_segments: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = []
        first_tip = (
            moves[0].start
            if moves
            else (
                backend.bounds.center_xy[0],
                backend.bounds.center_xy[1],
                backend.bounds.top_z,
            )
        )
        frames.append(
            TimelineFrame(
                index=0,
                tip=first_tip,
                snapshot=backend.snapshot(),
                volume_mm3=backend.volume_mm3(),
            )
        )
        for move in moves:
            path_segments.append((move.start, move.end))
            count = max(1, int(math.ceil(move.length_mm / step_mm)))
            for index in range(1, count + 1):
                t = index / count
                end = (
                    move.start[0] + (move.end[0] - move.start[0]) * t,
                    move.start[1] + (move.end[1] - move.start[1]) * t,
                    move.start[2] + (move.end[2] - move.start[2]) * t,
                )
                if move.is_cutting:
                    previous = frames[-1].tip if frames else move.start
                    sub = Move(move.kind, previous, end, move.feed_mm_min, move.tool_id)
                    backend.apply_move(sub, tool)
                frames.append(
                    TimelineFrame(
                        index=len(frames),
                        tip=end,
                        snapshot=backend.snapshot(),
                        volume_mm3=backend.volume_mm3(),
                    )
                )
        return cls(
            frames=tuple(frames),
            moves=moves,
            path_segments=tuple(path_segments),
            frame_interval_s=frame_interval_s,
        )


__all__ = ["SimulationTimeline", "TimelineFrame"]
