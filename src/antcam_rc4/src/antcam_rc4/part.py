"""Part analysis service: STEP import through the kernel + feature recognition per body.

No Qt dependency: the UI runs :func:`analyze_part` in a worker thread, CLIs and tests call it directly.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from antcam_rc4.features.models import FeatureGraph, FeatureOptions
from antcam_rc4.features.recognizer import recognize_features
from antcam_rc4.geometry import PartModel, ProgressCallback, load_step

__all__ = ["PartAnalysis", "analyze_part"]


@dataclass(frozen=True, slots=True, eq=False)
class PartAnalysis:
    """Imported part plus the feature graph of every body (``None`` when not recognized)."""

    model: PartModel
    graphs: tuple[FeatureGraph | None, ...]
    feature_seconds: float
    feature_warnings: tuple[str, ...]

    @property
    def feature_count(self) -> int:
        return sum(len(graph.features) for graph in self.graphs if graph is not None)


def analyze_part(
    path: str | Path,
    *,
    progress: ProgressCallback | None = None,
    options: FeatureOptions | None = None,
) -> PartAnalysis:
    """Import ``path`` and recognize features on every closed body.

    Open bodies and bodies where recognition fails get ``None`` and a warning: the import itself
    is never lost because of feature recognition.
    """
    model = load_step(path, progress=progress)
    started = time.perf_counter()
    graphs: list[FeatureGraph | None] = []
    warnings: list[str] = []
    for body in model.bodies:
        if not body.closed:
            graphs.append(None)
            warnings.append(f"{body.name}: open body, features not recognized")
            continue
        try:
            graphs.append(recognize_features(body.brep, options=options, body_id=f"body{body.index}"))
        except Exception as exc:  # noqa: BLE001 - recognition must not lose the import
            graphs.append(None)
            warnings.append(f"{body.name}: feature recognition failed: {exc}")
    return PartAnalysis(model, tuple(graphs), time.perf_counter() - started, tuple(warnings))
