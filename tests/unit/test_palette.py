"""Theme-aware colours: hints must stay readable on light and dark palettes."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

from slop_ramus.palette import (
    MIN_CONTRAST,
    background_color,
    contrast_ratio,
    drawer_stylesheet,
    muted_text_color,
    relative_luminance,
)


def _palette(window: str, text: str, mid: str = "#888888") -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(window))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(text))
    palette.setColor(QPalette.ColorRole.Mid, QColor(mid))
    palette.setColor(QPalette.ColorRole.Base, QColor(window))
    palette.setColor(QPalette.ColorRole.Text, QColor(text))
    return palette


LIGHT = _palette("#faf9f8", "#000000")
DARK = _palette("#2b2b2b", "#e6e6e6", "#555555")


def test_black_on_white_is_the_maximum_ratio() -> None:
    assert contrast_ratio(QColor("#000000"), QColor("#ffffff")) == 21.0


def test_luminance_of_extremes() -> None:
    assert relative_luminance(QColor("#000000")) == 0.0
    assert relative_luminance(QColor("#ffffff")) == 1.0


def test_muted_text_is_readable_on_a_light_palette() -> None:
    muted = muted_text_color(LIGHT)
    assert contrast_ratio(muted, background_color(LIGHT)) >= MIN_CONTRAST


def test_muted_text_is_readable_on_a_dark_palette() -> None:
    muted = muted_text_color(DARK)
    ratio = contrast_ratio(muted, background_color(DARK))
    assert ratio >= MIN_CONTRAST, (muted.name(), ratio)


def test_muted_text_is_actually_softer_than_normal_text() -> None:
    """It must de-emphasise, not just be any readable colour."""
    normal = LIGHT.color(QPalette.ColorRole.WindowText)
    muted = muted_text_color(LIGHT)
    assert contrast_ratio(muted, background_color(LIGHT)) < contrast_ratio(
        normal, background_color(LIGHT)
    )


def test_drawer_stylesheet_sets_text_for_children() -> None:
    sheet = drawer_stylesheet(DARK)
    assert "#e6e6e6" in sheet, "child labels need an explicit text colour"
    assert "#2b2b2b" in sheet
    assert muted_text_color(DARK).name() in sheet


def test_drawer_stylesheet_never_uses_palette_dark_role() -> None:
    """QPalette::Dark is near-black in a dark theme - the original bug."""
    assert "palette(dark)" not in drawer_stylesheet(DARK)
    assert "palette(dark)" not in drawer_stylesheet(LIGHT)
