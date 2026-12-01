"""Entry point for the AntCAM RC4 STEP viewer."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

from antcam_rc4 import __version__
from antcam_rc4.ui.main_window import MainWindow


def _configure_gl() -> None:
    """Request a core OpenGL 3.3 context before creating QApplication."""
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    fmt.setSamples(4)
    QSurfaceFormat.setDefaultFormat(fmt)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="antcam-rc4", description="AntCAM RC4 STEP viewer")
    parser.add_argument("step_file", nargs="?", type=Path, help="optional STEP file to open at startup")
    parser.add_argument("--version", action="version", version=f"AntCAM RC4 {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _configure_gl()

    app = QApplication(sys.argv[:1])
    app.setApplicationName("AntCAM RC4")
    app.setOrganizationName("The Ant Team")
    app.setApplicationVersion(__version__)
    app.setStyleSheet(_DARK_STYLE)

    window = MainWindow()
    window.show()
    if args.step_file is not None:
        window.load_path(args.step_file)
    return app.exec()


_DARK_STYLE = """
QMainWindow, QWidget {
    background: #11141a;
    color: #d8deea;
    font-size: 13px;
}
QMenuBar {
    background: #171b23;
    color: #d8deea;
}
QMenuBar::item:selected, QMenu::item:selected {
    background: #2b3444;
}
QMenu {
    background: #171b23;
    border: 1px solid #2b3444;
}
QToolBar {
    background: #171b23;
    border: none;
    spacing: 6px;
    padding: 4px;
}
QToolButton {
    background: #222936;
    border: 1px solid #2b3444;
    border-radius: 5px;
    padding: 6px 10px;
}
QToolButton:hover {
    background: #2b3444;
}
QTreeWidget {
    background: #151922;
    alternate-background-color: #191e29;
    border: 1px solid #273040;
    border-radius: 6px;
    selection-background-color: #31527a;
}
QHeaderView::section {
    background: #1d2430;
    border: none;
    padding: 5px;
}
QLabel#placeholder {
    color: #7f899b;
    font-size: 16px;
    line-height: 1.6;
}
QLabel#panelTitle {
    color: #eef3fb;
    font-size: 17px;
    font-weight: 600;
    padding-bottom: 8px;
}
QLabel#hint {
    color: #7f899b;
    font-size: 11px;
}
QStatusBar {
    background: #171b23;
    color: #9aa5b8;
}
QProgressBar {
    background: #222936;
    border: 1px solid #2b3444;
    border-radius: 4px;
    max-height: 12px;
}
QProgressBar::chunk {
    background: #4f8bd6;
    border-radius: 3px;
}
"""


if __name__ == "__main__":
    raise SystemExit(main())
