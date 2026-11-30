"""Bundled toolbar icons (Breeze theme, LGPL-3.0-or-later).

The SVGs live next to this module in ``slop_ramus/icons/`` so the toolbar
renders identically regardless of the system icon theme. See
``slop_ramus/icons/README.md`` for provenance and licensing.

Breeze SVGs paint with ``fill:currentColor`` plus a ``.ColorScheme-Text``
rule whose ``color`` is a fixed dark grey (``#232629``). On a dark UI theme
that renders dark-on-dark and the icons vanish. :func:`icon` therefore
re-colours the SVG to the *current palette's* text colour before rendering,
so the toolbar stays legible in both light and dark themes.
"""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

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
    "overlaps": "overlaps",
    "model_tree": "view-list-tree",
    "settings": "zoom-fit-best",
}

# Any `color:#rrggbb` inside the Breeze colour-scheme style block.
_COLOR_RULE = re.compile(r"color:\s*#[0-9a-fA-F]{6}")

_ICON_SIZES = (16, 22, 24, 32, 48)


def _palette_text_color() -> str:
    """Hex colour for icon strokes: the palette's text colour.

    Uses the active window-text colour, which is light on dark themes and
    dark on light themes - so icons always contrast with the toolbar.
    """
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance()
    if not isinstance(app, QGuiApplication):
        return "#232629"
    palette = app.palette()
    color = palette.color(QPalette.ColorRole.WindowText)
    # A disabled/odd palette can hand back something near-transparent.
    if color.alpha() == 0:
        color = palette.color(QPalette.ColorRole.ButtonText)
    return color.name()


def _svg_markup(path: Path, color: str) -> bytes:
    """Read a Breeze SVG and force its stroke colour to `color`."""
    text = path.read_text(encoding="utf-8")
    text = _COLOR_RULE.sub(f"color:{color}", text)
    # Some Breeze files use the attribute form instead of the CSS class.
    text = text.replace('fill="currentColor"', f'fill="{color}"')
    text = text.replace("fill:currentColor", f"fill:{color}")
    return text.encode("utf-8")


def icon(name: str, color: str | None = None) -> QIcon | None:
    """Return the bundled icon for a toolbar action, recoloured to the palette.

    Returns None when the icon file is missing (callers fall back to a
    standard style pixmap).
    """
    stem = TOOLBAR_ICONS.get(name, name)
    path = ICON_DIR / f"{stem}.svg"
    if not path.is_file():
        return None

    renderer = QSvgRenderer(QByteArray(_svg_markup(path, color or _palette_text_color())))
    if not renderer.isValid():
        return None

    result = QIcon()
    for size in _ICON_SIZES:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(painter)
        painter.end()
        result.addPixmap(pixmap)
    return result
