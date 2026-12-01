"""Tests of the experimental simulation prototypes (``antcam_rc4.simulation.experimental``)."""

from __future__ import annotations

import pytest


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/experimental/" in item.nodeid:
            item.add_marker(pytest.mark.experimental)
