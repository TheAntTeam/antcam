"""Rendering of the experimental prism mesh (``PrismMeshSnapshot``)."""

from __future__ import annotations

import numpy as np

from antcam_rc4.simulation.experimental.mesh import Prism, PrismKind, PrismMeshSnapshot
from antcam_rc4.simulation.render import (
    Color,
    LineSegment,
    Point3,
    RenderMesh,
    add_triangle,
    base_triangles,
)


def _add_prism(
    positions: list[Point3],
    triangles: list[tuple[int, int, int]],
    prism: Prism,
) -> None:
    base = [(float(x), float(y)) for x, y in prism.base]
    if len(base) < 3:
        return
    for triangle in base_triangles(base):
        top = [(x, y, prism.z1) for x, y in triangle]
        bottom = [(x, y, prism.z0) for x, y in triangle]
        add_triangle(positions, triangles, (top[0], top[1], top[2]))
        add_triangle(positions, triangles, (bottom[0], bottom[2], bottom[1]))
    for index in range(len(base)):
        nxt = (index + 1) % len(base)
        a0 = (base[index][0], base[index][1], prism.z0)
        b0 = (base[nxt][0], base[nxt][1], prism.z0)
        b1 = (base[nxt][0], base[nxt][1], prism.z1)
        a1 = (base[index][0], base[index][1], prism.z1)
        add_triangle(positions, triangles, (a0, b0, b1))
        add_triangle(positions, triangles, (a0, b1, a1))


def prism_snapshot_to_mesh(
    snapshot: PrismMeshSnapshot,
    *,
    name: str = "stock",
    color: Color = (0.56, 0.65, 0.76, 1.0),
) -> RenderMesh:
    positions: list[Point3] = []
    triangles: list[tuple[int, int, int]] = []
    for layer in snapshot.layers:
        for prism in layer.prisms:
            _add_prism(positions, triangles, prism)
    return RenderMesh(
        name=name,
        vertices=np.asarray(positions, dtype=np.float32),
        triangles=np.asarray(triangles, dtype=np.int32),
        color=color,
        face_count=sum(len(layer.prisms) for layer in snapshot.layers),
    )


def prism_wireframe(snapshot: PrismMeshSnapshot) -> tuple[LineSegment, ...]:
    """Every prism edge, colored by cell kind, for geometry inspection."""
    colors = {
        PrismKind.QUAD: (0.20, 0.85, 0.40, 0.95),
        PrismKind.TRI: (1.00, 0.45, 0.15, 0.95),
        PrismKind.POLY: (0.20, 0.55, 1.00, 0.95),
    }
    lines: list[LineSegment] = []
    for layer in snapshot.layers:
        for prism in layer.prisms:
            base = [(float(x), float(y)) for x, y in prism.base]
            if len(base) < 3:
                continue
            color = colors.get(prism.kind, (1.0, 1.0, 1.0, 0.9))
            for index in range(len(base)):
                nxt = (index + 1) % len(base)
                ax, ay = base[index]
                bx, by = base[nxt]
                lines.append(LineSegment((ax, ay, prism.z0), (bx, by, prism.z0), color))
                lines.append(LineSegment((ax, ay, prism.z1), (bx, by, prism.z1), color))
                lines.append(LineSegment((ax, ay, prism.z0), (ax, ay, prism.z1), color))
    return tuple(lines)


__all__ = ["prism_snapshot_to_mesh", "prism_wireframe"]
