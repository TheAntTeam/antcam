"""Architecture guards: core/UI separation and the experimental boundary."""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "antcam_rc4"


def _imports(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def _modules(exclude: tuple[str, ...] = ()) -> list[Path]:
    return [
        path
        for path in sorted(PACKAGE.rglob("*.py"))
        if not any(path.relative_to(PACKAGE).as_posix().startswith(prefix) for prefix in exclude)
    ]


def test_core_never_imports_qt_or_ui() -> None:
    offenders = {
        path.relative_to(PACKAGE).as_posix(): sorted(
            name for name in _imports(path) if name.startswith(("PySide6", "antcam_rc4.ui"))
        )
        for path in _modules(exclude=("ui/", "__main__.py"))
    }
    assert {path: names for path, names in offenders.items() if names} == {}


def test_product_code_does_not_use_experimental_simulation() -> None:
    offenders = {
        path.relative_to(PACKAGE).as_posix()
        for path in _modules(exclude=("simulation/experimental/",))
        if any(name.startswith("antcam_rc4.simulation.experimental") for name in _imports(path))
    }
    assert offenders == set()
