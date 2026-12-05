"""Engagement and rest material measured on the SDF material field (plan step C3).

These are the two verification metrics the SDF engine was still missing, with the same meaning as
the `heightfield` backend so the two can be compared (ADR-002) and so the SDF can become a backend
in step C4:

- **engagement**: what the cutter has in front of it at a given position — the fraction of the tool
  disc that sits in material, plus how deep that material is above the tip. It is measured *before*
  the move removes material, like `SimulationRunner` does.
- **rest material**: the material still above a target plane after machining, split into connected
  regions with volume and maximum excess. Regions come from `skimage.measure.label`
  (6-connectivity), fully vectorized — no per-cell Python objects (AGENTS.md).

Both work on the same `SdfGrid` the carve writes: `rest_state` reads the voxels directly (no
resampling, so the volume is exact to the voxel), `engagement_at` samples the trilinear field
(sub-voxel positions, same field the renderer and the collision check use).

Number sources: the tool radius and the axial engagement come from the tool profile and the move
being evaluated; `step_mm` only sets the sampling density of the polar grid / the vertical columns.
"""

from __future__ import annotations

import math

import numpy as np
from skimage import measure

from antcam_rc4.simulation.banded import BAND, SOLID, BandedGrid
from antcam_rc4.simulation.contracts import EngagementSample, RestRegion, RestState, ToolProfile
from antcam_rc4.simulation.sdf3d import GridLike, ValueGridLike

__all__ = ["engagement_at", "rest_state"]


def engagement_at(
    grid: GridLike,
    tool: ToolProfile,
    point: tuple[float, float, float],
    *,
    step_mm: float | None = None,
    angles: int = 16,
    tolerance_mm: float = 0.0,
) -> EngagementSample:
    """Material in front of the cutter at ``point`` (tool tip), from the material field.

    The tool disc is sampled on a polar grid (equal-area cells, so the fraction needs no weights)
    and each column is probed from the tip up to the stock top: a column counts as engaged when it
    has material above the tip, which is what the flutes will bite. ``tolerance_mm`` ignores
    material shallower than the grid noise (the field's zero level is accurate to about a voxel).
    """
    if angles < 3:
        raise ValueError("need at least 3 angles")
    if step_mm is not None and step_mm <= 0.0:
        raise ValueError("step_mm must be positive")
    step = float(step_mm) if step_mm is not None else grid.resolution_mm
    radius = float(tool.footprint_radius_mm())
    top_z = float(grid.bounds.top_z)
    span = top_z - float(point[2])
    if span <= 0.0 or radius <= 0.0:
        return EngagementSample(
            point=point,
            radial_fraction=0.0,
            axial_engagement_mm=0.0,
            mean_material_height_mm=0.0,
            material_area_mm2=0.0,
        )

    ring_count = max(1, int(math.ceil(radius / step)))
    radii = (np.arange(ring_count) + 0.5) * radius / ring_count
    theta = 2.0 * np.pi * np.arange(angles) / angles
    column_x = point[0] + (radii[:, None] * np.cos(theta)[None, :]).ravel()
    column_y = point[1] + (radii[:, None] * np.sin(theta)[None, :]).ravel()
    # Heights are cell centres above the tip: sampling exactly at the tip lands on the cutting
    # plane, where the interpolated field sits halfway across the jump between material and air.
    heights = (np.arange(max(1, int(math.ceil(span / step)))) + 0.5) * step
    columns = column_x.size

    points = np.column_stack(
        (
            np.repeat(column_x, heights.size),
            np.repeat(column_y, heights.size),
            float(point[2]) + np.tile(heights, columns),
        )
    )
    material = (np.asarray(grid.sample(points), dtype=np.float64) < -float(tolerance_mm)).reshape(columns, heights.size)

    engaged = material.any(axis=1)
    if not engaged.any():
        return EngagementSample(
            point=point,
            radial_fraction=0.0,
            axial_engagement_mm=0.0,
            mean_material_height_mm=0.0,
            material_area_mm2=0.0,
        )
    top_of_material = np.where(material, heights[None, :], 0.0).max(axis=1)[engaged]
    area = float(engaged.mean()) * math.pi * radius * radius
    return EngagementSample(
        point=point,
        radial_fraction=float(engaged.mean()),
        axial_engagement_mm=float(top_of_material.max()),
        mean_material_height_mm=float(top_of_material.mean()),
        material_area_mm2=area,
    )


def rest_state(
    grid: ValueGridLike,
    *,
    target_z_mm: float,
    tolerance_mm: float = 0.0,
    connectivity: int = 1,
) -> RestState:
    """Material left above ``target_z_mm``, with connected regions, volume and maximum excess.

    Same contract as the heightfield backend but measured on the 3-D field, so vertical walls count
    with their real volume. ``tolerance_mm`` ignores a skin of material right above the target plane
    (the field's zero level is accurate to about a voxel).
    """
    values = grid.values
    heights = grid.z - float(target_z_mm)
    mask = (values < -float(tolerance_mm)) & (heights[None, None, :] > 0.0)
    cell_volume = grid.resolution_mm**3
    cells = int(mask.sum())
    if cells == 0:
        return RestState(target_z_mm=float(target_z_mm), excess_volume_mm3=0.0, metadata=(("cell_count", 0),))

    labels = measure.label(mask, connectivity=connectivity)
    region_count = int(labels.max())
    index = np.nonzero(mask)
    label_of_cell = labels[index]
    x = grid.x[index[0]]
    y = grid.y[index[1]]
    z = grid.z[index[2]]
    excess = z - float(target_z_mm)

    cell_count = np.bincount(label_of_cell, minlength=region_count + 1).astype(np.int64)
    label_min_x = _per_region(np.minimum, x, label_of_cell, region_count)
    label_max_x = _per_region(np.maximum, x, label_of_cell, region_count)
    label_min_y = _per_region(np.minimum, y, label_of_cell, region_count)
    label_max_y = _per_region(np.maximum, y, label_of_cell, region_count)
    label_min_z = _per_region(np.minimum, z, label_of_cell, region_count)
    label_max_z = _per_region(np.maximum, z, label_of_cell, region_count)
    label_excess = _per_region(np.maximum, excess, label_of_cell, region_count)

    half = grid.resolution_mm * 0.5
    volume = cell_count * cell_volume
    order = np.argsort(-volume[1:], kind="stable") + 1
    regions = tuple(
        RestRegion(
            bbox_min=(
                float(label_min_x[label] - half),
                float(label_min_y[label] - half),
                float(label_min_z[label] - half),
            ),
            bbox_max=(
                float(label_max_x[label] + half),
                float(label_max_y[label] + half),
                float(label_max_z[label] + half),
            ),
            volume_mm3=float(volume[label]),
            max_excess_mm=float(label_excess[label]),
            metadata=(("cells", int(cell_count[label])),),
        )
        for label in order
    )
    return RestState(
        target_z_mm=float(target_z_mm),
        excess_volume_mm3=float(volume[1:].sum()),
        regions=regions,
        warnings=("rest material remains above target",) if regions else (),
        metadata=(("cell_count", cells),),
    )


def rest_state_bricked(
    grid: BandedGrid,
    *,
    target_z_mm: float,
    tolerance_mm: float = 0.0,
    connectivity: int = 1,
) -> RestState:
    """``rest_state`` without materializing the field: same contract, memory O(bricks) — plan point 2.

    The dense version needs a material mask over every cell (1 byte each) plus one int per cell for the
    labels. Here the mask lives on the **brick lattice** (8³ cells per entry, so 512× cheaper) and the
    per-region numbers — volume, bounding box, excess — are summed from exact cells: every cell of a
    solid brick inside the stock is material, and only the band bricks need their values read.

    What changes for the caller: regions are *connected through a brick*, so two pieces of rest
    material closer than one brick (0,4 mm at 0,05 mm) are reported as one. Volumes are exact, bounding
    boxes are exact to the cell, and this is the granularity a rest map is read at.
    """
    from scipy import ndimage

    resolution = float(grid.resolution_mm)
    block = grid.block
    origin = np.asarray(grid.min_corner, dtype=np.float64)
    shape = np.array([grid.nx, grid.ny, grid.nz], dtype=np.int64)
    cell_volume = resolution**3

    # Cell index ranges of the stock box and of "centre strictly above the target plane".
    bounds = grid.bounds
    stock_low = np.ceil((np.array([bounds.min_x, bounds.min_y, bounds.bottom_z]) - origin) / resolution - 0.5).astype(
        np.int64
    )
    stock_high = np.floor((np.array([bounds.max_x, bounds.max_y, bounds.top_z]) - origin) / resolution - 0.5).astype(
        np.int64
    )
    first_above_plane = int(np.floor((float(target_z_mm) - origin[2]) / resolution - 0.5) + 1)

    brick_count = int(grid.state.size)
    counts = np.zeros(brick_count, dtype=np.int64)
    low = np.full((brick_count, 3), 0, dtype=np.int32)
    high = np.full((brick_count, 3), -1, dtype=np.int32)

    coords = np.stack(np.unravel_index(np.arange(brick_count), grid.state.shape), axis=-1).astype(np.int64)
    starts = coords * block
    stops = np.minimum(starts + block, shape)

    # Solid bricks: whole cells inside the stock, above the plane. No values are read.
    solid = np.flatnonzero(grid.state.reshape(-1) == SOLID)
    if solid.size:
        first = np.maximum(starts[solid], np.maximum(stock_low, 0))
        first[:, 2] = np.maximum(first[:, 2], first_above_plane)
        last = np.minimum(stops[solid] - 1, stock_high)
        extent = np.maximum(last - first + 1, 0)
        counts[solid] = extent.prod(axis=1)
        filled = counts[solid] > 0
        low[solid[filled]] = first[filled]
        high[solid[filled]] = last[filled]

    # Band bricks: only the cells that are material above the plane.
    band = np.flatnonzero(grid.state.reshape(-1) == BAND)
    offsets = np.stack(np.unravel_index(np.arange(block**3), (block, block, block)), axis=-1).astype(np.int64)
    for start in range(0, band.size, 2048):
        chunk = band[start : start + 2048]
        cells = starts[chunk][:, None, :] + offsets[None, :, :]
        values = np.asarray(grid.brick_values(chunk), dtype=np.float64)
        inside_grid = np.all(cells < shape, axis=2)
        above = cells[:, :, 2] >= first_above_plane
        in_stock = np.all((cells >= stock_low) & (cells <= stock_high), axis=2)
        material = (values < -float(tolerance_mm)) & inside_grid & above & in_stock
        counts[chunk] = material.sum(axis=1)
        for axis in range(3):
            selected = np.where(material, cells[:, :, axis], np.iinfo(np.int32).max)
            low[chunk, axis] = selected.min(axis=1)
            selected = np.where(material, cells[:, :, axis], -1)
            high[chunk, axis] = selected.max(axis=1)
        empty = counts[chunk] == 0
        low[chunk[empty]] = 0
        high[chunk[empty]] = -1
    del offsets

    cells_total = int(counts.sum())
    if cells_total == 0:
        return RestState(target_z_mm=float(target_z_mm), excess_volume_mm3=0.0, metadata=(("cell_count", 0),))

    occupied = (counts > 0).reshape(grid.state.shape)
    labels, region_count = ndimage.label(occupied, structure=ndimage.generate_binary_structure(3, connectivity))

    keep = occupied.reshape(-1)
    region_ids = labels.reshape(-1)[keep]
    cell_counts = np.bincount(region_ids, weights=counts[keep], minlength=region_count + 1).astype(np.int64)
    region_min = np.full((region_count + 1, 3), np.inf)
    region_max = np.full((region_count + 1, 3), -np.inf)
    region_excess = np.full(region_count + 1, -np.inf)
    for axis in range(3):
        np.minimum.at(region_min[:, axis], region_ids, low[keep, axis].astype(np.float64))
        np.maximum.at(region_max[:, axis], region_ids, high[keep, axis].astype(np.float64))
    np.maximum.at(
        region_excess,
        region_ids,
        origin[2] + (high[keep, 2].astype(np.float64) + 0.5) * resolution - float(target_z_mm),
    )

    volume = cell_counts * cell_volume
    order = np.argsort(-volume[1:], kind="stable") + 1
    regions = tuple(
        RestRegion(
            bbox_min=(
                float(origin[0] + region_min[label, 0] * resolution),
                float(origin[1] + region_min[label, 1] * resolution),
                float(origin[2] + region_min[label, 2] * resolution),
            ),
            bbox_max=(
                float(origin[0] + (region_max[label, 0] + 1.0) * resolution),
                float(origin[1] + (region_max[label, 1] + 1.0) * resolution),
                float(origin[2] + (region_max[label, 2] + 1.0) * resolution),
            ),
            volume_mm3=float(volume[label]),
            max_excess_mm=float(region_excess[label]),
            metadata=(("cells", int(cell_counts[label])),),
        )
        for label in order
    )
    return RestState(
        target_z_mm=float(target_z_mm),
        excess_volume_mm3=float(volume[1:].sum()),
        regions=regions,
        warnings=("rest material remains above target",) if regions else (),
        metadata=(("cell_count", cells_total), ("bricks", int(keep.sum()))),
    )


def _per_region(reduce, values: np.ndarray, labels: np.ndarray, region_count: int) -> np.ndarray:
    """``reduce`` (min/max) of ``values`` per label, indexable by label (0 unused)."""
    result = np.full(region_count + 1, np.inf if reduce is np.minimum else -np.inf)
    reduce.at(result, labels, values)
    return result
