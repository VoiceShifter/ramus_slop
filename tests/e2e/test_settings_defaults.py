"""Settings drawer: persisted view options and defaults for new arrows."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from slop_ramus import app_settings
from slop_ramus.core.geometry import FRectangle
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment
from slop_ramus.editor import EditorWindow


@pytest.fixture
def qapp(headless_env: str):
    inst = QApplication.instance()
    if inst is not None and not isinstance(inst, QApplication):
        pytest.skip("a plain QGuiApplication blocks widget creation")
    yield inst if inst is not None else QApplication([])


@pytest.fixture
def window(qapp, monkeypatch):
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok),
    )
    win = EditorWindow()
    win.resize(1100, 760)
    win.show()
    qapp.processEvents()
    diag = win.active_diagram()
    diag.add_activity(ActivityBox("a1", "A1", "One", FRectangle(100, 100, 160, 80)))
    diag.add_activity(ActivityBox("a2", "A2", "Two", FRectangle(420, 100, 160, 80)))
    diag.add_activity(ActivityBox("a3", "A3", "Three", FRectangle(420, 300, 160, 80)))
    win.modelChanged.emit()
    qapp.processEvents()
    yield win
    win.mcp.stop()


def _draw_arrow(
    win, from_xy: tuple[float, float] = (260.0, 140.0), to_xy: tuple[float, float] = (420.0, 140.0)
) -> ArrowSegment:
    """Draw an arrow the way a user does, in two clicks."""
    canvas = win.canvas
    win.set_mode("arrow")
    src = canvas.map_to_widget(*from_xy)
    dst = canvas.map_to_widget(*to_xy)
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(src.x()), int(src.y())))
    QApplication.processEvents()
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(dst.x()), int(dst.y())))
    QApplication.processEvents()
    win.set_mode("select")
    return win.active_diagram().segments[-1]


def test_drawer_shows_the_persisted_defaults(window) -> None:
    window.set_new_arrow_transparent(True)
    window.set_new_arrow_alignment("right")
    window.set_new_arrow_font_size(12)
    QApplication.processEvents()

    assert window._new_arrow_transparent_check.isChecked()
    assert window._new_arrow_align_combo.currentData() == "right"
    assert window._new_arrow_size_spin.value() == 12


def test_drawer_changes_are_persisted(window) -> None:
    window._new_arrow_transparent_check.setChecked(True)
    window._new_arrow_align_combo.setCurrentIndex(
        window._new_arrow_align_combo.findData("center")
    )
    window._new_arrow_size_spin.setValue(10)
    QApplication.processEvents()

    stored = app_settings.load()
    assert stored.new_arrow_transparent is True
    assert stored.new_arrow_alignment == "center"
    assert stored.new_arrow_font_size == 10


def test_drawer_reflects_a_file_written_before_startup(window) -> None:
    """The drawer is seeded from disk, not from hardcoded values."""
    saved = app_settings.EditorSettings(
        autoscale_blocks=True,
        line_width=3.0,
        new_arrow_transparent=True,
        new_arrow_alignment="center",
        new_arrow_font_size=14,
    )
    app_settings.save(saved)

    fresh = EditorWindow()
    try:
        assert fresh.line_width == 3.0
        assert fresh.autoscale_blocks is True
        assert fresh._autoscale_check.isChecked() is True
        assert fresh._line_width_spin.value() == 3.0
        assert fresh._new_arrow_transparent_check.isChecked() is True
        assert fresh._new_arrow_align_combo.currentData() == "center"
        assert fresh._new_arrow_size_spin.value() == 14
    finally:
        fresh.mcp.stop()


def test_new_arrow_uses_the_defaults(window) -> None:
    window.set_new_arrow_transparent(True)
    window.set_new_arrow_alignment("center")
    window.set_new_arrow_font_size(11)

    seg = _draw_arrow(window)

    assert seg is not None
    assert seg.transparent_label is True
    assert seg.text_alignment == "center"
    assert seg.font_size == 11


def test_changing_defaults_leaves_existing_arrows_alone(window) -> None:
    window.set_new_arrow_transparent(False)
    first = _draw_arrow(window)

    window.set_new_arrow_transparent(True)
    # Two -> Three: a fresh route, so this is not a junction onto the first.
    second = _draw_arrow(window, from_xy=(580.0, 140.0), to_xy=(420.0, 340.0))

    assert first.transparent_label is False
    assert second.transparent_label is True


def test_view_settings_persist_too(window) -> None:
    window.set_line_width(2.0)
    window.set_autoscale_blocks(True)
    window._toggle_snap(False)

    stored = app_settings.load()
    assert stored.line_width == 2.0
    assert stored.autoscale_blocks is True
    assert stored.snap is False
