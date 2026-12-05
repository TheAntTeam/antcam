"""2-D sections of a tessellated body (plan M1).

The numbers come from the geometry the kernel already agreed on: the plate silhouette measured by the
feature recogniser (8 417 mm²), the boss outline (Ø32 → 804 mm²) and the through hole (Ø24 → 452 mm²).
A section is a measurement, so the test compares measurements, not a reimplementation of the algorithm.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from antcam_rc4.geometry import area_at, cross_section, load_step, silhouette
from antcam_rc4.geometry.section import SectionLoop

DATA = Path(__file__).parent / "data" / "step"


@pytest.fixture(scope="module")
def flange():
    return load_step(DATA / "flange.step")


def test_the_plate_section_is_the_recognised_silhouette(flange) -> None:
    """At the bottom the part is the plate: outline 8 417 mm² with the five holes punched in it."""
    loops = cross_section(flange.bodies[0], 0.0)
    assert loops, "the plate has a section"
    outer = [loop for loop in loops if not loop.is_hole]
    assert len(outer) == 1
    assert outer[0].area_mm2 == pytest.approx(8417.1, abs=1.0)
    assert outer[0].bbox == pytest.approx((-66.0, -32.0, 66.0, 32.0), abs=0.1)
    # Four Ø6 plate holes and the Ø24 bore, all islands of the outline.
    holes = sorted(loop.area_mm2 for loop in loops if loop.is_hole)
    assert len(holes) == 5
    assert holes[-1] == pytest.approx(452.4, abs=1.0), "the Ø24 bore"
    for area in holes[:4]:
        assert area == pytest.approx(28.3, abs=0.5), "a Ø6 hole"


def test_the_area_is_the_silhouette_minus_the_islands(flange) -> None:
    """`area_at` is what the planner asks: material at a level, holes already removed."""
    assert area_at(flange, 0.0) == pytest.approx(7851.7, abs=1.5)
    assert area_at(flange, 0.0) < sum(loop.area_mm2 for loop in cross_section(flange.bodies[0], 0.0))


def test_the_top_section_is_the_boss_ring(flange) -> None:
    """At the stock top only the boss remains: Ø32 outline with the Ø24 bore through it."""
    loops = cross_section(flange.bodies[0], 18.0)
    assert len(loops) == 2
    outer = next(loop for loop in loops if not loop.is_hole)
    island = next(loop for loop in loops if loop.is_hole)
    assert outer.area_mm2 == pytest.approx(804.2, abs=1.0), "Ø32 boss"
    assert island.area_mm2 == pytest.approx(452.4, abs=1.0), "Ø24 bore"
    assert area_at(flange, 18.0) == pytest.approx(351.8, abs=1.0)


def test_the_material_shrinks_going_up(flange) -> None:
    """The planner reads levels upwards; the material must not grow between them."""
    areas = [area_at(flange, z) for z in (0.0, 4.99, 5.0, 10.0, 14.0, 18.0)]
    assert all(later <= earlier + 1.0 for earlier, later in zip(areas[:-1], areas[1:], strict=True)), areas


def test_a_plane_that_misses_the_part_is_empty(flange) -> None:
    assert cross_section(flange.bodies[0], -5.0) == ()
    assert cross_section(flange.bodies[0], 25.0) == ()
    assert area_at(flange, -5.0) == 0.0


def test_loops_are_closed_and_oriented(flange) -> None:
    """No repeated first point, outer counter-clockwise, islands clockwise: the consumer never guesses."""
    for loop in cross_section(flange.bodies[0], 0.0):
        assert isinstance(loop, SectionLoop)
        assert len(loop.points) >= 3
        assert loop.points[0] != loop.points[-1], "closed means implicit, not repeated"
        assert loop.area_mm2 > 0.0
        assert loop.signed_area_mm2 == pytest.approx(-loop.area_mm2 if loop.is_hole else loop.area_mm2)
        assert loop.length_mm > 0.0


def test_other_parts_can_be_sectioned() -> None:
    """A second and a third shape: the section is not tuned on the flange."""
    for name, z in (("bottle_opener.step", 2.0), ("mounting_spider.step", 1.0)):
        model = load_step(DATA / name)
        loops = silhouette(model, z)
        assert loops, f"{name}: the plane at z={z} cuts it"
        assert area_at(model, z) > 0.0
        assert all(len(loop.points) >= 3 for loop in loops)
