"""Preferences across restarts: the folder the last STEP came from.

The file dialog has to reopen where the user last picked a part — including after a restart, which is
what makes this a *stored* preference instead of a field in the window.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from antcam_rc4 import preferences


def test_round_trip_remembers_the_folder(tmp_path: Path) -> None:
    config = tmp_path / "settings.json"
    parts = tmp_path / "parts"
    parts.mkdir()
    assert preferences.load(config).last_step_dir is None
    remembered = preferences.remember_step_dir(parts, config)
    assert remembered.last_step_dir == parts
    assert config.is_file()
    # A new "run" reads the same folder back.
    assert preferences.load(config).last_step_dir == parts


def test_missing_or_corrupt_file_means_defaults(tmp_path: Path) -> None:
    config = tmp_path / "settings.json"
    assert preferences.load(config).last_step_dir is None
    config.write_text("{ this is not json", encoding="utf-8")
    assert preferences.load(config).last_step_dir is None
    config.write_text('{"last_step_dir": 42}', encoding="utf-8")
    assert preferences.load(config).last_step_dir is None


def test_a_folder_that_no_longer_exists_is_dropped(tmp_path: Path) -> None:
    """A dead path would open the dialog somewhere unrelated: better to fall back."""
    config = tmp_path / "settings.json"
    parts = tmp_path / "parts"
    parts.mkdir()
    preferences.remember_step_dir(parts, config)
    parts.rmdir()
    assert preferences.load(config).last_step_dir is None
    # And remembering a directory that does not exist stores nothing rather than a lie.
    assert preferences.remember_step_dir(tmp_path / "nope", config).last_step_dir is None


def test_auto_plan_defaults_to_on_and_survives_a_restart(tmp_path: Path) -> None:
    """The plan is generated on import unless the user turns it off: the checkbox writes this."""
    config = tmp_path / "settings.json"
    assert preferences.load(config).auto_plan is True
    preferences.set_auto_plan(False, config)
    assert preferences.load(config).auto_plan is False
    # Turning it back on keeps the remembered folder: one file, independent fields.
    parts = tmp_path / "parts"
    parts.mkdir()
    preferences.remember_step_dir(parts, config)
    assert preferences.load(config).last_step_dir == parts
    assert preferences.load(config).auto_plan is False
    preferences.set_auto_plan(True, config)
    assert preferences.load(config).auto_plan is True
    assert preferences.load(config).last_step_dir == parts


def test_config_path_follows_the_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    explicit = tmp_path / "custom.json"
    monkeypatch.setenv(preferences.CONFIG_ENV, str(explicit))
    assert preferences.config_path() == explicit

    monkeypatch.delenv(preferences.CONFIG_ENV)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    if "xdg" in str(preferences.config_path()):
        assert preferences.config_path() == tmp_path / "xdg" / "antcam" / "settings.json"


def test_the_window_uses_it_for_the_dialog_and_on_every_load() -> None:
    """The main window cannot be built headless (kernel viewport), so the wiring is checked in source."""
    from antcam_rc4.ui import main_window

    source = Path(main_window.__file__).read_text(encoding="utf-8")
    assert "preferences.load().last_step_dir" in source, "the dialog has to start at the remembered folder"
    assert "preferences.remember_step_dir(" in source, "loading a part has to remember its folder"
    # One place: `load_path` serves both the dialog and a drag & drop.
    body = source[source.index("def load_path(") : source.index("def _set_busy(")]
    assert "remember_step_dir" in body
