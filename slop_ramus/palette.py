"""Colour helpers for painting against the user's theme.

Qt palettes come in light and dark flavours, and a colour that reads well on
one is unreadable on the other: ``QPalette::Dark`` is a dark grey in a light
theme but nearly black in a dark one. Anything that needs a softer text colour
therefore computes it from the palette, with the WCAG contrast ratio as the
guard rail, instead of naming a role and hoping.
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

# WCAG AA for normal-size text.
MIN_CONTRAST = 4.5


def relative_luminance(color: QColor) -> float:
    """WCAG relative luminance of ``color`` (0 = black, 1 = white)."""

    def channel(value: float) -> float:
        srgb = value / 255.0
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * channel(color.red())
        + 0.7152 * channel(color.green())
        + 0.0722 * channel(color.blue())
    )


def contrast_ratio(first: QColor, second: QColor) -> float:
    """Contrast ratio between two colours (1 = identical, 21 = black/white)."""
    a, b = relative_luminance(first), relative_luminance(second)
    lighter, darker = max(a, b), min(a, b)
    return (lighter + 0.05) / (darker + 0.05)


def blend(first: QColor, second: QColor, amount: float) -> QColor:
    """Mix ``amount`` (0..1) of ``second`` into ``first``, alpha preserved."""
    return QColor(
        round(first.red() + (second.red() - first.red()) * amount),
        round(first.green() + (second.green() - first.green()) * amount),
        round(first.blue() + (second.blue() - first.blue()) * amount),
    )


def background_color(palette: QPalette) -> QColor:
    return palette.color(QPalette.ColorRole.Window)


def muted_text_color(palette: QPalette) -> QColor:
    """A de-emphasised text colour that still meets AA contrast.

    Blends the normal text colour into the background as far as the contrast
    budget allows, so hints look secondary in both light and dark themes
    without becoming unreadable.
    """
    background = background_color(palette)
    text = palette.color(QPalette.ColorRole.WindowText)
    for step in (0.45, 0.35, 0.25, 0.15, 0.0):
        candidate = blend(text, background, step)
        if contrast_ratio(candidate, background) >= MIN_CONTRAST:
            return candidate
    return text


def drawer_stylesheet(palette: QPalette) -> str:
    """Stylesheet for the settings drawer, readable in any theme.

    The background is set explicitly, so the text colour must be explicit too:
    a stylesheet-ed parent otherwise leaves child labels and check boxes on the
    style's default (black) foreground, which is invisible on a dark drawer.
    """
    background = background_color(palette)
    text = palette.color(QPalette.ColorRole.WindowText)
    border = palette.color(QPalette.ColorRole.Mid)
    muted = muted_text_color(palette)
    return (
        "QFrame#settingsDrawer {"
        f" background-color: {background.name()};"
        f" border-left: 1px solid {border.name()}; }}"
        "QFrame#settingsDrawer QLabel,"
        " QFrame#settingsDrawer QCheckBox {"
        f" color: {text.name()}; }}"
        "QFrame#settingsDrawer QLabel[role=\"hint\"] {"
        f" color: {muted.name()}; }}"
    )
