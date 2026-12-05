"""Experimental simulation prototypes (not part of the product API, see ADR-002).

Kept for reference and for the reports in ``docs/reports/simulation/``. Nothing outside this
package and its tests/tools may import from here. Importing the package registers the
``prism_mesh`` and ``smooth_columns`` backends.

These prototypes use per-column Python objects (Shapely polygons, tuples) and therefore violate
the vectorized/GPU rule in AGENTS.md: they are not part of the product path.
"""

from collections.abc import Mapping
from typing import Any

from antcam_rc4.simulation.contracts import SimulationBackend, StockBounds
from antcam_rc4.simulation.registry import register_backend


def _prism_mesh_factory(bounds: StockBounds, config: Mapping[str, Any]) -> SimulationBackend:
    from antcam_rc4.simulation.experimental.feature_mesh import FeatureMeshSettings
    from antcam_rc4.simulation.experimental.prism_mesh import PrismMeshBackend

    graph = config.get("graph")
    if graph is None:
        raise ValueError("prism_mesh backend requires a FeatureGraph in config['graph']")
    settings = config.get("settings")
    if settings is None:
        settings = FeatureMeshSettings()
    elif isinstance(settings, Mapping):
        settings = FeatureMeshSettings(**dict(settings))
    return PrismMeshBackend.from_feature_graph(graph, bounds, settings)


register_backend("prism_mesh", _prism_mesh_factory)
