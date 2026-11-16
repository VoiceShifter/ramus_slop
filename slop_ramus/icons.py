"""Bundled toolbar icons (Breeze theme, LGPL-3.0-or-later).

The SVGs live next to this module in ``slop_ramus/icons/`` so the toolbar
renders identically regardless of the system icon theme. See
``slop_ramus/icons/README.md`` for provenance and licensing.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QIcon

ICON_DIR = Path(__file__).resolve().parent / "icons"

# Toolbar action name -> bundled icon file stem.
TOOLBAR_ICONS: dict[str, str] = {
    "new": "document-new",
    "open": "document-open",
    "save": "document-save",
    "undo": "edit-undo",
    "redo": "edit-redo",
    "select": "view-refresh",
    "box": "document-new",
    "arrow": "go-down",
    "zoom_in": "zoom-in",
    "zoom_out": "zoom-out",
    "fit": "zoom-fit-best",
    "go_up": "go-up",
    "drill_down": "go-down",
    "diagnostics": "tools-wizard",
    "settings": "zoom-fit-best",
}


def icon(name: str) -> QIcon | None:
    """Return the bundled QIcon for a toolbar action, or None if missing."""
    stem = TOOLBAR_ICONS.get(name, name)
    path = ICON_DIR / f"{stem}.svg"
    if not path.is_file():
        return None
    return QIcon(str(path))
