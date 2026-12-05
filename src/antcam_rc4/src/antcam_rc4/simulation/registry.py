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


register_backend("heightfield", _heightfield_factory)


__all__ = [
    "BackendFactory",
    "available_backends",
    "create_backend",
    "register_backend",
]
