"""CPU-side checks for the GPU heightfield view (no GL context needed)."""

from __future__ import annotations

import numpy as np

from antcam_rc4.ui.gpu_heightfield_viewer import static_grid_vertices


def test_static_grid_vertices_cover_each_cell_with_two_triangles() -> None:
    ny, nx = 4, 5
    data = static_grid_vertices(ny, nx)
    assert data.shape == (2 * (nx - 1) * (ny - 1) * 3, 2)
    assert data.dtype == np.float32
    assert data[:, 0].min() == 0 and data[:, 0].max() == nx - 1
    assert data[:, 1].min() == 0 and data[:, 1].max() == ny - 1
    assert len(data) % 3 == 0
    # The first two triangles (vertices 0..5) are the 2x2 block at (0,0): (0,0),(1,0),(1,1),(0,0),(1,1),(0,1).
    assert data[:6].tolist() == [[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]]
