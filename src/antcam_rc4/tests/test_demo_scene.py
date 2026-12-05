"""What a demo key means to a viewer, and the regression for the stock that never went back.

The collision demo brings its own stock (80x80x40 with a rib standing in the middle). The viewer used
to rebuild the scene *only* in that branch, so switching from the collision demo to a normal job kept
the collision block on screen. `scene_for_demo` is now the single place that decides a scene, and the
viewer applies it for every key.
"""

from __future__ import annotations

import pytest

from antcam_rc4.simulation.demo import (
    collision_demo,
    demo_jobs,
    demo_session,
    scene_for_demo,
)


def test_every_demo_has_a_scene_with_its_own_stock() -> None:
    collision = collision_demo()
    keys = [job.key for job in demo_jobs()] + [collision.key]
    stocks: dict[str, tuple[float, float, float]] = {}
    for key in keys:
        scene = scene_for_demo(key)
        assert scene.key == key
        assert scene.moves, f"{key} has no path"
        stocks[key] = (scene.stock.width_x, scene.stock.width_y, scene.stock.height_z)
    # The collision demo is the only one with its own, larger block (and a holder to track).
    assert scene_for_demo(collision.key).holder is not None
    assert scene_for_demo(collision.key).stock == collision.stock
    for key in keys:
        if key != collision.key:
            assert scene_for_demo(key).holder is None
            assert scene_for_demo(key).stock != collision.stock


def test_switching_back_from_the_collision_demo_returns_the_job_stock() -> None:
    """The regression: the scene is decided per key, so there is no sticky stock."""
    collision = collision_demo()
    for job in demo_jobs():
        # collision -> job -> collision -> job: each call must be independent of the previous one.
        for _ in range(2):
            assert scene_for_demo(collision.key).stock == collision.stock
            scene = scene_for_demo(job.key)
            assert scene.stock != collision.stock
            assert scene.stock == demo_session(demo_key=job.key, backend_name="heightfield")[0]


def test_collision_scene_keeps_the_finer_resolution() -> None:
    """The collision block is 17 M voxels at 0,25 mm: the scene asks for at least that step."""
    collision = collision_demo()
    coarse = scene_for_demo(collision.key, base_resolution_mm=0.05)
    fine = scene_for_demo(collision.key, base_resolution_mm=1.0)
    assert coarse.resolution_mm == pytest.approx(collision.resolution_mm)
    assert fine.resolution_mm == pytest.approx(1.0)
    # Normal jobs inherit the caller's resolution.
    job_key = demo_jobs()[0].key
    assert scene_for_demo(job_key, base_resolution_mm=0.3).resolution_mm is None
