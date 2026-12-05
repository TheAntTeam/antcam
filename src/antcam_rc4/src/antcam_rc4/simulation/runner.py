"""Backend-agnostic simulation orchestration."""

from __future__ import annotations

from dataclasses import dataclass

from antcam_rc4.simulation.contracts import (
    EngagementReport,
    EngagementSample,
    Move,
    RemovalDelta,
    RestState,
    SimulationBackend,
    SimulationResult,
    ToolProfile,
)


@dataclass(frozen=True, slots=True)
class SimulationRunner:
    """Run moves through any material backend.

    The runner knows nothing about heightfields, prisms, voxels or meshes. It
    only calls the ``SimulationBackend`` contract.
    """

    collect_engagement: bool = True
    sample_engagement_each_move: bool = True

    def run(
        self,
        backend: SimulationBackend,
        moves: tuple[Move, ...] | list[Move],
        tool: ToolProfile,
        *,
        target_z_mm: float | None = None,
    ) -> SimulationResult:
        target = backend.bounds.bottom_z if target_z_mm is None else target_z_mm
        total_removed = 0.0
        total_changed = False
        cut_length = 0.0
        warnings: list[str] = []
        collisions = []
        samples: list[EngagementSample] = []
        for index, move in enumerate(moves):
            collisions.extend(backend.collision_checks(move, tool, index))
            if move.is_cutting:
                evaluate_engagement = self.collect_engagement and (
                    self.sample_engagement_each_move or index == len(moves) - 1
                )
                if evaluate_engagement:
                    # Sample before removing material: this is the engagement the
                    # cutter actually sees on entry/along the pass, not the empty
                    # state after the cut.
                    samples.append(backend.engagement_at(move.start, tool))
                delta: RemovalDelta = backend.apply_move(move, tool)
                total_removed += delta.removed_volume_mm3
                total_changed = total_changed or delta.changed
                cut_length += move.length_mm
                warnings.extend(delta.warnings)
        capabilities = backend.capabilities
        if capabilities.supports_rest_map:
            rest = backend.rest_state(target)
        else:
            rest = RestState(
                target_z_mm=target,
                excess_volume_mm3=0.0,
                warnings=(f"{capabilities.name}: rest map not available at this resolution",),
            )
        warnings.extend(rest.warnings)
        return SimulationResult(
            backend_name=backend.capabilities.name,
            stock=backend.bounds,
            removal=RemovalDelta(
                removed_volume_mm3=total_removed,
                changed=total_changed,
                warnings=tuple(dict.fromkeys(warnings)),
                metadata=(("move_count", len(moves)),),
            ),
            rest_state=rest,
            engagement=EngagementReport.from_samples(samples),
            collisions=tuple(collisions),
            move_count=len(moves),
            cut_length_mm=cut_length,
            warnings=tuple(dict.fromkeys(warnings)),
            fingerprint=backend.fingerprint(),
            snapshot=backend.snapshot() if capabilities.supports_snapshot else None,
        )


def simulate(
    backend: SimulationBackend,
    moves: tuple[Move, ...] | list[Move],
    tool: ToolProfile,
    *,
    target_z_mm: float | None = None,
    collect_engagement: bool = True,
) -> SimulationResult:
    return SimulationRunner(collect_engagement=collect_engagement).run(
        backend,
        moves,
        tool,
        target_z_mm=target_z_mm,
    )


__all__ = ["SimulationRunner", "simulate"]
