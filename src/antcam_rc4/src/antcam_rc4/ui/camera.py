"""Small Z-up orbit camera for the RC4 mesh viewer."""

from __future__ import annotations

import math

from PySide6.QtGui import QMatrix4x4, QVector3D

__all__ = ["OrbitCamera"]


class OrbitCamera:
    """Target-based orbit camera with pan, zoom and fit-to-bounds."""

    def __init__(self) -> None:
        self.target = QVector3D(0.0, 0.0, 0.0)
        self.distance = 200.0
        self.yaw_deg = -45.0
        self.pitch_deg = 28.0
        self.fov_deg = 45.0
        self.radius = 100.0

    def fit(
        self,
        bbox_min: tuple[float, float, float],
        bbox_max: tuple[float, float, float],
        aspect: float,
    ) -> None:
        """Frame the given bounding box, preserving the current orbit angles."""
        center = QVector3D(
            (bbox_min[0] + bbox_max[0]) * 0.5,
            (bbox_min[1] + bbox_max[1]) * 0.5,
            (bbox_min[2] + bbox_max[2]) * 0.5,
        )
        sx = max(bbox_max[0] - bbox_min[0], 1e-6)
        sy = max(bbox_max[1] - bbox_min[1], 1e-6)
        sz = max(bbox_max[2] - bbox_min[2], 1e-6)
        self.target = center
        self.radius = max(math.sqrt(sx * sx + sy * sy + sz * sz) * 0.5, 1e-3)

        vertical = math.radians(self.fov_deg)
        horizontal = 2.0 * math.atan(math.tan(vertical * 0.5) * max(aspect, 1e-6))
        limiting = min(vertical, horizontal)
        self.distance = self.radius / max(math.sin(limiting * 0.5), 1e-6) * 1.15

    def eye(self) -> QVector3D:
        yaw = math.radians(self.yaw_deg)
        pitch = math.radians(self.pitch_deg)
        return (
            self.target
            + QVector3D(
                math.cos(pitch) * math.cos(yaw),
                math.cos(pitch) * math.sin(yaw),
                math.sin(pitch),
            )
            * self.distance
        )

    def view_matrix(self) -> QMatrix4x4:
        matrix = QMatrix4x4()
        matrix.lookAt(self.eye(), self.target, QVector3D(0.0, 0.0, 1.0))
        return matrix

    def projection_matrix(self, aspect: float) -> QMatrix4x4:
        aspect = max(aspect, 1e-6)
        near = max(self.distance - self.radius * 2.5, self.radius * 0.001, 1e-4)
        far = max(self.distance + self.radius * 5.0, near + 1.0)
        matrix = QMatrix4x4()
        matrix.perspective(self.fov_deg, aspect, near, far)
        return matrix

    def view_projection(self, aspect: float) -> QMatrix4x4:
        return self.projection_matrix(aspect) * self.view_matrix()

    def orbit(self, dx: float, dy: float) -> None:
        self.yaw_deg = (self.yaw_deg - dx * 0.4) % 360.0
        self.pitch_deg = max(-89.0, min(89.0, self.pitch_deg + dy * 0.4))

    def pan(self, dx: float, dy: float, width: int, height: int) -> None:
        del width  # kept in the signature for callers that mirror mouse events
        forward = (self.target - self.eye()).normalized()
        right = QVector3D.crossProduct(forward, QVector3D(0.0, 0.0, 1.0))
        if right.lengthSquared() < 1e-9:
            right = QVector3D(1.0, 0.0, 0.0)
        right.normalize()
        up = QVector3D.crossProduct(right, forward).normalized()
        scale = 2.0 * self.distance * math.tan(math.radians(self.fov_deg) * 0.5) / max(height, 1)
        self.target -= right * (dx * scale)
        self.target += up * (dy * scale)

    def zoom(self, factor: float) -> None:
        lower = max(self.radius * 0.02, 1e-4)
        upper = max(self.radius * 200.0, lower * 10.0)
        self.distance = max(lower, min(upper, self.distance * factor))
