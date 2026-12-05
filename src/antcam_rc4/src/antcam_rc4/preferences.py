"""Preferences that survive a restart, kept out of the UI (and out of Qt).

The only one today is **the folder the last STEP file was taken from**: the file dialog must reopen
there, not in the home directory. It is a tiny JSON document in the platform's config directory, so a
portable install can point `ANTCAM_CONFIG` at its own file and a test can point it at a temporary one.

Deliberately small and forgiving: a missing, unreadable or corrupt file is *not* an error — the product
falls back to the defaults and rewrites the file on the next save. A remembered directory that no longer
exists is dropped when it is read, so the dialog never opens on a dead path.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, replace
from pathlib import Path

__all__ = ["Preferences", "config_path", "load", "remember_step_dir", "save", "set_auto_plan"]

#: Environment variable that overrides the location of the settings file.
CONFIG_ENV = "ANTCAM_CONFIG"


def config_path() -> Path:
    """Where the settings live: the platform's config directory, unless ``ANTCAM_CONFIG`` says otherwise."""
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return base / "antcam" / "settings.json"


@dataclass(frozen=True, slots=True)
class Preferences:
    """What the product remembers between runs."""

    last_step_dir: Path | None = None
    #: Generate the toolpath as soon as a STEP is imported. On by default: the CAM tab is never empty,
    #: and the checkbox in that tab is the explicit switch.
    auto_plan: bool = True

    def to_dict(self) -> dict[str, object]:
        return {
            "last_step_dir": None if self.last_step_dir is None else str(self.last_step_dir),
            "auto_plan": self.auto_plan,
        }


def load(path: Path | None = None) -> Preferences:
    """Read the settings; anything wrong with the file means "defaults"."""
    source = Path(path) if path is not None else config_path()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Preferences()
    if not isinstance(payload, dict):
        return Preferences()
    auto_plan = payload.get("auto_plan")
    auto = auto_plan if isinstance(auto_plan, bool) else True
    remembered = payload.get("last_step_dir")
    if not isinstance(remembered, str) or not remembered:
        return Preferences(auto_plan=auto)
    directory = Path(remembered).expanduser()
    # The folder may have been moved or deleted since: a dead path is worse than no path, it makes the
    # dialog open somewhere unrelated.
    if not directory.is_dir():
        return Preferences(auto_plan=auto)
    return Preferences(last_step_dir=directory, auto_plan=auto)


def save(preferences: Preferences, path: Path | None = None) -> Path:
    """Write the settings, creating the directory; returns the file written."""
    target = Path(path) if path is not None else config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(preferences.to_dict(), indent=2) + "\n", encoding="utf-8")
    return target


def remember_step_dir(directory: Path | str, path: Path | None = None) -> Preferences:
    """Remember ``directory`` as the folder STEP files come from."""
    resolved = Path(directory).expanduser()
    preferences = replace(load(path), last_step_dir=resolved if resolved.is_dir() else None)
    save(preferences, path)
    return preferences


def set_auto_plan(enabled: bool, path: Path | None = None) -> Preferences:
    """Turn the automatic plan on import on or off; the CAM tab's checkbox calls this."""
    preferences = replace(load(path), auto_plan=bool(enabled))
    save(preferences, path)
    return preferences
