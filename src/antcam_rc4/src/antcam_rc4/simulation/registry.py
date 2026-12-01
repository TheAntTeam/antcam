"""Backend registry for pluggable material representations."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from antcam_rc4.simulation.contracts import SimulationBackend, StockBounds

BackendFactory = Callable[[StockBounds, Mapping[str, Any]], SimulationBackend]

_FACTORIES: dict[str, BackendFactory] = {}


def register_backend(name: str, factory: BackendFactory) -> None:
    if not name:
        raise ValueError("backend name must not be empty")
    _FACTORIES[name] = factory


def available_backends() -> tuple[str, ...]:
    return tuple(sorted(_FACTORIES))


def create_backend(
    name: str,
    bounds: StockBounds,
    config: Mapping[str, Any] | None = None,
) -> SimulationBackend:
    factory = _FACTORIES.get(name)
    if factory is None:
        raise ValueError(f"unknown simulation backend: {name!r}; available: {available_backends()}")
    return factory(bounds, config or {})


def _heightfield_factory(bounds: StockBounds, config: Mapping[str, Any]) -> SimulationBackend:
    from antcam_rc4.simulation.backends.heightfield import HeightfieldBackend

    return HeightfieldBackend.from_config(bounds, dict(config))


def _prism_mesh_factory(bounds: StockBounds, config: Mapping[str, Any]) -> SimulationBackend:
    from antcam_rc4.simulation.backends.prism_mesh import PrismMeshBackend
    from antcam_rc4.simulation.feature_mesh import FeatureMeshSettings

    graph = config.get("graph")
    if graph is None:
        raise ValueError("prism_mesh backend requires a FeatureGraph in config['graph']")
    raw_settings = config.get("settings")
    settings = raw_settings
    if settings is None:
        settings = FeatureMeshSettings()
    elif isinstance(settings, Mapping):
        settings = FeatureMeshSettings(**dict(settings))
    return PrismMeshBackend.from_feature_graph(graph, bounds, settings)


def _smooth_columns_factory(bounds: StockBounds, config: Mapping[str, Any]) -> SimulationBackend:
    from antcam_rc4.simulation.backends.smooth_columns import SmoothColumnsBackend, SmoothColumnsSettings

    moves = config.get("moves")
    tool = config.get("tool")
    if moves is None or tool is None:
        raise ValueError("smooth_columns backend requires config['moves'] and config['tool']")
    raw_settings = config.get("settings")
    settings = raw_settings
    if settings is None:
        settings = SmoothColumnsSettings()
    elif isinstance(settings, Mapping):
        settings = SmoothColumnsSettings(**dict(settings))
    return SmoothColumnsBackend.from_moves(bounds, moves, tool, settings)


register_backend("heightfield", _heightfield_factory)
register_backend("prism_mesh", _prism_mesh_factory)
register_backend("smooth_columns", _smooth_columns_factory)


__all__ = [
    "BackendFactory",
    "available_backends",
    "create_backend",
    "register_backend",
]
