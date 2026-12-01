"""Persisted editor settings: view options and new-arrow defaults."""

from __future__ import annotations

import json
from pathlib import Path

from slop_ramus import app_settings


def test_defaults_are_used_without_a_file(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("RAMUS_CONFIG_DIR", str(tmp_path / "cfg"))

    settings = app_settings.load()

    assert settings.autoscale_blocks is False
    assert settings.line_width == 1.0
    assert settings.snap is True
    assert settings.new_arrow_transparent is False
    assert settings.new_arrow_alignment == "left"
    assert settings.new_arrow_font_size == 8


def test_round_trip(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("RAMUS_CONFIG_DIR", str(tmp_path / "cfg"))
    wanted = app_settings.EditorSettings(
        autoscale_blocks=True,
        line_width=2.5,
        snap=False,
        new_arrow_transparent=True,
        new_arrow_alignment="center",
        new_arrow_font_size=11,
    )

    app_settings.save(wanted)

    assert app_settings.load() == wanted


def test_values_are_clamped_and_invalid_alignment_falls_back(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("RAMUS_CONFIG_DIR", str(tmp_path / "cfg"))
    path = app_settings.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "line_width": 99.0,
                "new_arrow_font_size": 1,
                "new_arrow_alignment": "diagonal",
            }
        ),
        encoding="utf-8",
    )

    settings = app_settings.load()

    assert settings.line_width == app_settings.MAX_LINE_WIDTH
    assert settings.new_arrow_font_size == app_settings.MIN_FONT_SIZE
    assert settings.new_arrow_alignment == "left"


def test_corrupt_file_does_not_break_startup(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("RAMUS_CONFIG_DIR", str(tmp_path / "cfg"))
    path = app_settings.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")

    assert app_settings.load() == app_settings.EditorSettings()


def test_unwritable_directory_is_not_an_error(tmp_path, monkeypatch) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("RAMUS_CONFIG_DIR", str(blocker / "nested"))

    app_settings.save(app_settings.EditorSettings())  # must not raise


def test_settings_live_in_the_app_directory(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("RAMUS_CONFIG_DIR", str(tmp_path / "cfg"))

    assert app_settings.settings_path() == (
        Path(tmp_path) / "cfg" / app_settings.SETTINGS_FILE
    )
