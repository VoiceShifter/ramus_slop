"""Editor settings that outlive the window.

View options (auto-fit, arrow thickness, snapping) and the styling applied to
newly created arrows are stored in a small JSON file, so a restart no longer
resets them. Loading is forgiving: a missing, unreadable or malformed file
yields the defaults instead of failing to start the editor.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

APP_DIR_NAME = "slop_ramus"
SETTINGS_FILE = "editor.json"
ENV_DIR = "RAMUS_CONFIG_DIR"

ALIGNMENTS = ("left", "center", "right")
MIN_LINE_WIDTH, MAX_LINE_WIDTH = 0.5, 6.0
MIN_FONT_SIZE, MAX_FONT_SIZE = 6, 72


def config_dir() -> Path:
    """Directory holding the persisted editor settings."""
    explicit = os.environ.get(ENV_DIR)
    if explicit:
        return Path(explicit).expanduser()
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / APP_DIR_NAME


def settings_path() -> Path:
    return config_dir() / SETTINGS_FILE


@dataclass(slots=True)
class EditorSettings:
    """Everything the settings drawer remembers."""

    autoscale_blocks: bool = False
    line_width: float = 1.0
    snap: bool = True
    # Applied to arrows created on the canvas.
    new_arrow_transparent: bool = False
    new_arrow_alignment: str = "left"
    new_arrow_font_size: int = 8

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> EditorSettings:
        """Coerce whatever is on disk into usable values."""
        default = cls()
        if not isinstance(data, dict):
            return default

        def number(key: str, low: float, high: float, fallback: float) -> float:
            try:
                value = float(data[key])
            except (KeyError, TypeError, ValueError):
                return fallback
            return min(max(value, low), high)

        alignment = str(data.get("new_arrow_alignment", default.new_arrow_alignment))
        return cls(
            autoscale_blocks=bool(data.get("autoscale_blocks", default.autoscale_blocks)),
            line_width=number(
                "line_width", MIN_LINE_WIDTH, MAX_LINE_WIDTH, default.line_width
            ),
            snap=bool(data.get("snap", default.snap)),
            new_arrow_transparent=bool(
                data.get("new_arrow_transparent", default.new_arrow_transparent)
            ),
            new_arrow_alignment=(
                alignment.lower() if alignment.lower() in ALIGNMENTS else "left"
            ),
            new_arrow_font_size=int(
                number(
                    "new_arrow_font_size",
                    MIN_FONT_SIZE,
                    MAX_FONT_SIZE,
                    default.new_arrow_font_size,
                )
            ),
        )


def load() -> EditorSettings:
    """Read the settings, falling back to defaults for anything unusable."""
    try:
        raw = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return EditorSettings()
    return EditorSettings.from_dict(raw)


def save(settings: EditorSettings) -> None:
    """Persist the settings; a read-only home directory is not an error."""
    path = settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(settings.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        pass
