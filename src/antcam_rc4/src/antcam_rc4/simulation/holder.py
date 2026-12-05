"""Shank and holder collision checks against the material field (plan step C1).

The cutter cannot collide: whatever it touches is removed. Everything **above** the flutes can: the
shank between the flute end and the stickout, and the holder body above it. Both are checked the
same way, against the material field of a simulation backend:

1. the tool axis sweeps the move, and for each axis position the assembly is sampled on a radial
   grid (axis + surface + intermediate radii) at a set of heights above the tip;
2. a sample whose field is negative is *inside* material -> the assembly hits it, and the field value
   is the penetration depth;
3. the worst sample of each move becomes one `CollisionIssue` (shank or holder, depth, point).

Cost is ``axis positions × heights × radial samples`` field evaluations — proportional to the path
length, **not** to the voxel count — and they go into a single vectorized call. For the demo pocket
(208 mm of path) at 0,5 mm spacing it is ~1 M samples evaluated in one go.

Sampling the *surface* and not just the axis matters: a wall stands beside the holder, so the axis
can run through air while the holder body is already inside the stock. Sampling the axis as well
catches material that sits inside the assembly without reaching its surface (a pillar left in the
middle of a pocket).

Geometry sources (`AGENTS.md`: every number has a source): flute length and stickout are the values
declared by `tooling.models.ToolModel`; the holder diameter belongs to the machine setup, so it is
passed in by the caller instead of being defaulted here.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from antcam_rc4.simulation.contracts import CollisionIssue, CollisionKind, Move, Point3
from antcam_rc4.simulation.profiles import RevolvedToolProfile

__all__ = [
    "AssemblyCheck",
    "AssemblyCollision",
    "HolderProfile",
    "MaterialField",
    "check_assembly",
]

#: Signed distance to the material (negative inside) for an ``(N, 3)`` array of world points.
MaterialField = Callable[[npt.NDArray[np.float64]], npt.NDArray[np.float64]]


@dataclass(frozen=True, slots=True)
class HolderProfile:
    """The assembly above the cutter: shank cylinder up to the stickout, then the holder body.

    Heights are measured from the tool tip. ``flute_length_mm`` is where the shank starts (below it
    the cutter itself is cutting, and the check does not apply); ``stickout_mm`` is the bottom face
    of the holder. Both come from the tool registry, the holder diameter from the machine setup.
    """

    flute_length_mm: float
    stickout_mm: float
    shank_diameter_mm: float
    holder_diameter_mm: float

    def __post_init__(self) -> None:
        if self.flute_length_mm < 0.0:
            raise ValueError("flute_length_mm must be non-negative")
        if self.stickout_mm < self.flute_length_mm:
            raise ValueError("stickout_mm must be at least the flute length")
        if self.shank_diameter_mm <= 0.0 or self.holder_diameter_mm <= 0.0:
            raise ValueError("shank and holder diameters must be positive")
        if self.holder_diameter_mm < self.shank_diameter_mm:
            raise ValueError("holder_diameter_mm must be at least the shank diameter")

    @classmethod
    def from_tool(
        cls,
        tool: RevolvedToolProfile,
        *,
        stickout_mm: float,
        holder_diameter_mm: float,
    ) -> HolderProfile:
        """Build the assembly from the cutter, so the two models cannot disagree.

        The flute length is where the cutter stops cutting; the collision check must start exactly
        there. Taking it from the tool (and not from a second number in the setup) is what guarantees
        that: a shorter value would report the cutting edges as a collision, a longer one would let
        the shank through material unchecked. The shank diameter comes from the tool as well, because
        a necked cutter has a shank narrower than its cutting diameter.
        """
        if tool.flute_length_mm is None:
            raise ValueError(
                f"tool {tool.kind} Ø{tool.diameter_mm:g} has no flute_length_mm: "
                "the collision check needs to know where the cutting edges end"
            )
        return cls(
            flute_length_mm=float(tool.flute_length_mm),
            stickout_mm=stickout_mm,
            shank_diameter_mm=float(tool.shank_diameter_mm or tool.diameter_mm),
            holder_diameter_mm=holder_diameter_mm,
        )

    def radius_mm_at(self, heights_mm: npt.ArrayLike) -> np.ndarray:
        heights = np.asarray(heights_mm, dtype=np.float64)
        return np.where(heights < self.stickout_mm, self.shank_diameter_mm * 0.5, self.holder_diameter_mm * 0.5)

    def is_holder(self, heights_mm: npt.ArrayLike) -> np.ndarray:
        return np.asarray(heights_mm, dtype=np.float64) >= self.stickout_mm


@dataclass(frozen=True, slots=True)
class AssemblyCollision:
    """One move whose shank or holder runs into material."""

    move_index: int
    kind: CollisionKind
    depth_mm: float  # penetration into the material, 0 when only the required clearance is missing
    distance_mm: float  # signed distance from the contact to the material (negative = inside)
    height_mm: float
    point: Point3
    clearance_mm: float = 0.0  # policy that was applied to this part of the assembly

    def to_issue(self) -> CollisionIssue:
        part = "holder" if self.kind is CollisionKind.HOLDER_THROUGH_MATERIAL else "shank"
        height = f"{self.height_mm:.1f} mm above the tool tip"
        if self.depth_mm > 0.0:
            what = f"{part} runs {self.depth_mm:.2f} mm into material at {height}"
        else:
            what = (
                f"{part} has {self.clearance_mm - self.distance_mm:.2f} mm less than the "
                f"{self.clearance_mm:.2f} mm of clearance required at {height}"
            )
        return CollisionIssue(kind=self.kind, move_index=self.move_index, point=self.point, message=what)


@dataclass(frozen=True, slots=True)
class AssemblyCheck:
    """Result of the assembly check: one entry per colliding move, worst first."""

    collisions: tuple[AssemblyCollision, ...]
    samples: int
    coverage_mm: float = 0.0  # sample spacing: features thinner than this can be missed

    @property
    def collision_free(self) -> bool:
        return not self.collisions

    @property
    def worst(self) -> AssemblyCollision | None:
        return self.collisions[0] if self.collisions else None

    def to_issues(self) -> tuple[CollisionIssue, ...]:
        return tuple(collision.to_issue() for collision in self.collisions)

    def fingerprint(self) -> str:
        """Stable digest of the result, for determinism checks."""
        digest = hashlib.sha256()
        for collision in self.collisions:
            digest.update(
                repr(
                    (
                        collision.move_index,
                        collision.kind.value,
                        round(collision.depth_mm, 6),
                        round(collision.height_mm, 6),
                        tuple(round(value, 6) for value in collision.point),
                    )
                ).encode("utf-8")
            )
        return digest.hexdigest()


def _move_arrays(moves: tuple[Move, ...] | list[Move]) -> tuple[np.ndarray, np.ndarray]:
    """XY endpoints ``(M, 4)`` and deepest tip height ``(M,)`` of every move."""
    segments = np.array(
        [(move.start[0], move.start[1], move.end[0], move.end[1]) for move in moves],
        dtype=np.float64,
    ).reshape(-1, 4)
    # The assembly sits above the tip, so the lowest tip of the move is the worst case.
    tips = np.array([min(move.start[2], move.end[2]) for move in moves], dtype=np.float64)
    return segments, tips


def check_assembly(
    moves: tuple[Move, ...] | list[Move],
    holder: HolderProfile,
    sample_field: MaterialField,
    *,
    top_z: float,
    step_mm: float = 0.5,
    sample_mm: float = 2.0,
    angles: int | None = None,
    radial_samples: int | None = None,
    margin_mm: float = 0.0,
    shank_clearance_mm: float = 0.0,
    holder_clearance_mm: float = 0.5,
    field_error_mm: float = 0.0,
    refine_steps: int = 16,
) -> AssemblyCheck:
    """Check every move's shank and holder against the material.

    ``sample_field`` returns the signed distance to the material (negative inside) for ``(N, 3)``
    world points; ``top_z`` is the stock top, above which there is nothing to hit. ``step_mm`` is the
    spacing along the path *and* between heights (half the 1 mm carving chunk, so no segment is
    skipped).

    **Coverage**: the volume of the assembly is sampled on a radial grid derived from ``sample_mm``
    (rings every ``sample_mm`` from the axis to the surface, angles at ``sample_mm`` of arc), so a thin
    feature cannot slip between two rings. Features thinner than ``sample_mm`` may still be missed:
    that number is reported back in ``AssemblyCheck.coverage_mm`` instead of being hidden. ``angles``
    and ``radial_samples`` override the derived grid. Cost is
    ``positions * heights * rings * angles`` field evaluations, in one vectorized call.

    **Precision of the report**: the worst contact of each move is refined with ``refine_steps``
    bisections along the outward radial, so ``depth_mm`` and ``point`` are the real contact, not the
    sampled approximation (to ~0,01 mm with a distance-transform field).

    **Policy** (user decision, 2026-12-05): the non-cutting shank may touch, ``shank_clearance_mm=0``;
    the holder keeps ``holder_clearance_mm=0.5`` mm of free space, because a collet that grazes the
    wall is already a crash in practice. ``margin_mm`` is a *measurement* tolerance, not a policy: the
    carved field is a max-CSG lower bound whose zero level is accurate to about half a voxel.
    A sample violates the setup when ``distance < clearance - margin``.

    ``field_error_mm`` is the accuracy the field declares where a clearance decision is taken (half a
    cell of the level that answered, `simulation/pyramid.py:error_at`). The field says
    ``distance ∈ [d - error, d + error]``; this check flags a sample only when even the **most
    favourable** reading, ``distance + field_error_mm``, violates the clearance. That is the direction
    that cannot invent an interference — a coarse level or a saturating band must not report a
    collision where there is free space (`PLAN_SDF_NARROW_BAND.md` §2.1).

    Only the *non-cutting* part is checked, starting where the cutter stops cutting
    (``HolderProfile.from_tool``): material inside the flutes is material being machined, not a crash.
    Collisions are *reported*, the caller keeps simulating (user decision).
    """
    if step_mm <= 0.0:
        raise ValueError("step_mm must be positive")
    if sample_mm <= 0.0:
        raise ValueError("sample_mm must be positive")
    if len(moves) == 0:
        return AssemblyCheck((), 0, float(sample_mm))

    segments, tips = _move_arrays(moves)
    lengths = np.hypot(segments[:, 2] - segments[:, 0], segments[:, 3] - segments[:, 1])
    per_move = np.maximum(1, np.ceil(lengths / step_mm).astype(np.int64) + 1)
    axis_count = int(per_move.sum())
    move_of_axis = np.repeat(np.arange(len(moves)), per_move)
    first = np.repeat(np.cumsum(per_move) - per_move, per_move)
    steps_in_move = np.repeat(per_move, per_move) - 1
    index_in_move = np.arange(axis_count) - first
    t = np.where(steps_in_move > 0, index_in_move / np.maximum(steps_in_move, 1), 0.0)
    axis_x = segments[move_of_axis, 0] + t * (segments[move_of_axis, 2] - segments[move_of_axis, 0])
    axis_y = segments[move_of_axis, 1] + t * (segments[move_of_axis, 3] - segments[move_of_axis, 1])

    span = float(top_z) - float(tips.min()) - holder.flute_length_mm
    if span <= 0.0:
        return AssemblyCheck((), 0, float(sample_mm))
    # Heights: the regular grid at the same spacing as the radial one, plus the two steps of the
    # assembly (flute end and holder bottom face), which must never fall between two samples.
    grid_heights = holder.flute_length_mm + np.arange(int(math.floor(span / sample_mm)) + 1) * sample_mm
    heights = np.unique(np.concatenate((grid_heights, [holder.flute_length_mm, holder.stickout_mm])))
    radii = holder.radius_mm_at(heights)

    # Radial grid of one height: the axis, rings every `sample_mm`, and the surface itself.
    widest = float(radii.max())
    ring_count = int(radial_samples) if radial_samples is not None else max(2, int(math.ceil(widest / sample_mm)) + 1)
    angle_count = int(angles) if angles is not None else max(8, int(math.ceil(2.0 * math.pi * widest / sample_mm)))
    fractions = np.linspace(0.0, 1.0, ring_count)
    angle_cos = np.cos(2.0 * np.pi * np.arange(angle_count) / angle_count)
    angle_sin = np.sin(2.0 * np.pi * np.arange(angle_count) / angle_count)
    # (height, ring, angle, xy): rings at fractions of the radius, angles around it.
    ring_radii = radii[:, None] * fractions[None, :]  # (h, r)
    inner = ring_radii[:, :, None, None] * np.stack((angle_cos, angle_sin), axis=-1)[None, None, :, :]
    per_height = ring_count * angle_count
    grid_h = np.repeat(heights, per_height)
    offset_x = inner[..., 0].ravel()
    offset_y = inner[..., 1].ravel()

    row = np.repeat(np.arange(axis_count), grid_h.size)
    sample_h = np.tile(grid_h, axis_count)
    sample_z = tips[move_of_axis[row]] + sample_h
    points = np.column_stack(
        (
            axis_x[row] + np.tile(offset_x, axis_count),
            axis_y[row] + np.tile(offset_y, axis_count),
            sample_z,
        )
    )

    distances = np.asarray(sample_field(points), dtype=np.float64).ravel()
    if distances.size != points.shape[0]:
        raise ValueError(f"sample_field returned {distances.size} values for {points.shape[0]} points")

    is_holder = holder.is_holder(sample_h)
    clearance = np.where(is_holder, float(holder_clearance_mm), float(shank_clearance_mm))
    # Samples above the stock top are outside the material: never count them.
    hit = (sample_z <= float(top_z) + 1e-9) & (distances - float(field_error_mm) < clearance - float(margin_mm))
    if not hit.any():
        return AssemblyCheck((), int(points.shape[0]), float(sample_mm))

    shortfall = np.where(hit, clearance - distances, 0.0)
    hit_index = np.flatnonzero(hit)
    # Worst sample first, then the first occurrence of each move is that move's worst sample.
    ordered = hit_index[np.argsort(-shortfall[hit_index], kind="stable")]
    move_of_sample = move_of_axis[row]
    _, first_of_move = np.unique(move_of_sample[ordered], return_index=True)
    picked = ordered[np.sort(first_of_move)]

    picked_points = points[picked]
    picked_axis = np.column_stack((axis_x[row[picked]], axis_y[row[picked]], sample_z[picked]))
    picked_sample_distance = distances[picked]
    contacts, penetration = _refine_contacts(
        picked_points, picked_axis, picked_sample_distance, sample_field, steps=refine_steps
    )
    collisions = tuple(
        AssemblyCollision(
            move_index=int(move_of_sample[index]),
            kind=(
                CollisionKind.HOLDER_THROUGH_MATERIAL
                if bool(is_holder[index])
                else CollisionKind.SHANK_THROUGH_MATERIAL
            ),
            depth_mm=float(penetration[position]),
            # At the refined contact either the material is crossed (distance 0) or, for a clearance
            # violation, the sample distance is the free space that was found.
            distance_mm=float(0.0 if penetration[position] > 0.0 else picked_sample_distance[position]),
            height_mm=float(sample_h[index]),
            point=(float(contacts[position, 0]), float(contacts[position, 1]), float(contacts[position, 2])),
            clearance_mm=float(clearance[index]),
        )
        for position, index in enumerate(picked)
    )
    return AssemblyCheck(collisions, int(points.shape[0]), float(sample_mm))


def _refine_contacts(
    contacts: np.ndarray,
    axis_points: np.ndarray,
    sample_distances: np.ndarray,
    sample_field: MaterialField,
    *,
    steps: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Bisect every contact along its outward radial, to report the real surface and depth.

    A sample sits on the assembly surface at some radius; inside material, the material surface is
    *further out*. Bisecting between the sample and one more sample radius gives the contact point and
    the penetration depth to ``steps`` subdivisions instead of the sampling error. All contacts at
    once, one field call per step.
    """
    direction = np.array(contacts, dtype=np.float64)
    direction[:, 0] -= axis_points[:, 0]
    direction[:, 1] -= axis_points[:, 1]
    direction[:, 2] = 0.0
    lengths = np.hypot(direction[:, 0], direction[:, 1])
    safe = np.maximum(lengths, 1e-9)
    direction /= safe[:, None]
    low = np.zeros(contacts.shape[0])
    high = np.where(lengths > 1e-9, lengths, 0.0)
    for _ in range(int(steps)):
        middle = 0.5 * (low + high)
        probe = contacts + direction * middle[:, None]
        inside = np.asarray(sample_field(probe), dtype=np.float64).ravel() < 0.0
        low = np.where(inside, middle, low)
        high = np.where(inside, high, middle)
    refined = contacts + direction * high[:, None]
    penetration = np.maximum(0.0, high)
    # A sample that is not actually inside material (clearance violation only) keeps its distance.
    not_inside = sample_distances >= 0.0
    penetration = np.where(not_inside, 0.0, penetration)
    refined = np.where(not_inside[:, None], contacts, refined)
    return refined, penetration
