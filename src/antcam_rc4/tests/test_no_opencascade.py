"""Guard for ADR-001: the application runs on the in-tree kernel only, never on OpenCascade."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_opencascade_is_not_a_dependency() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared = [
        *project["dependencies"],
        *(dep for deps in project.get("optional-dependencies", {}).values() for dep in deps),
    ]
    assert not [dep for dep in declared if "ocp" in dep.lower() or "cadquery" in dep.lower()]


def test_importing_the_application_does_not_load_opencascade() -> None:
    code = (
        "import sys, pkgutil, importlib, antcam_rc4\n"
        "for m in pkgutil.walk_packages(antcam_rc4.__path__, 'antcam_rc4.'):\n"
        "    if m.name.endswith('__main__'):\n"
        "        continue\n"
        "    importlib.import_module(m.name)\n"
        "from antcam_rc4.part import analyze_part\n"
        f"analyze_part({str(ROOT / 'tests' / 'data' / 'step' / 'flange.step')!r})\n"
        "loaded = sorted(n for n in sys.modules if n == 'OCP' or n.startswith(('OCP.', 'cadquery')))\n"
        "print(','.join(loaded))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={"QT_QPA_PLATFORM": "offscreen", "PATH": ""},
    )
    assert result.stdout.strip() == ""
