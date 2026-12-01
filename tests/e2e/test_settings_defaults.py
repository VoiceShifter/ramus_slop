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


# ---------------------------------------------------------------------------
# Apply to this diagram
# ---------------------------------------------------------------------------


def _add_three_arrows(window) -> list:
    """Three arrows with deliberately different label styling."""
    from slop_ramus.core.enums import ConnectionType, PortSide
    from slop_ramus.core.geometry import Point
    from slop_ramus.core.metamodel import Port

    diag = window.active_diagram()
    segments = []
    for i in range(3):
        seg = ArrowSegment(
            f"sx{i}",
            f"stx{i}",
            f"Flow {i}",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a2"),
            points=[Point(260.0, 130.0 + i * 20), Point(420.0, 130.0 + i * 20)],
            text=f"Flow {i}",
            text_bounds=FRectangle(280.0, 115.0 + i * 20, 80.0, 16.0),
            transparent_label=(i == 0),
            text_alignment="left" if i < 2 else "right",
            font_size=8 + i,
        )
        diag.add_segment(seg)
        segments.append(seg)
    window.modelChanged.emit()
    return segments


def _style(seg) -> tuple:
    return (seg.transparent_label, seg.text_alignment, seg.font_size)


def test_apply_label_style_to_all_arrows_is_one_undo_step(window) -> None:
    segments = _add_three_arrows(window)
    window.set_new_arrow_transparent(True)
    window.set_new_arrow_alignment("center")
    window.set_new_arrow_font_size(10)

    window._apply_label_button.click()
    QApplication.processEvents()

    assert [_style(s) for s in segments] == [(True, "center", 10)] * 3

    window.undo()
    QApplication.processEvents()

    assert [_style(s) for s in segments] == [
        (True, "left", 8),
        (False, "left", 9),
        (False, "right", 10),
    ]


def test_apply_label_style_reports_when_nothing_changes(window) -> None:
    _add_three_arrows(window)
    window.set_new_arrow_transparent(True)
    window.set_new_arrow_alignment("center")
    window.set_new_arrow_font_size(10)

    assert window.apply_label_style_to_all() == 3
    # Nothing left to change: no extra undo step is pushed.
    assert window.apply_label_style_to_all() == 0


def test_apply_label_style_only_touches_the_open_level(window) -> None:
    segments = _add_three_arrows(window)
    window.select("a1")
    window.decompose_selected()
    child_id = window.active_diagram().find_activity("a1").decomposition_id
    assert child_id is not None
    window.open_diagram(child_id)  # decomposing leaves you on the parent

    child = window.active_diagram()
    child.add_activity(ActivityBox("c1", "A11", "Inner", FRectangle(120, 120, 160, 80)))
    window.modelChanged.emit()

    window.set_new_arrow_transparent(True)
    window.set_new_arrow_alignment("right")
    window.set_new_arrow_font_size(9)
    window._apply_label_button.click()
    QApplication.processEvents()

    # The parent's arrows are untouched because we are on the child level.
    assert [_style(s) for s in segments] == [
        (True, "left", 8),
        (False, "left", 9),
        (False, "right", 10),
    ]


def test_fit_all_boxes_grows_overflowing_boxes_and_undoes(window) -> None:
    from slop_ramus.core.geometry import FRectangle as Rect
    from slop_ramus.core.metamodel import ActivityBox as Box

    diag = window.active_diagram()
    cramped = Box("tight", "A9", "A very long activity name", Rect(600, 400, 80, 30))
    diag.add_activity(cramped)
    window.modelChanged.emit()
    assert cramped.bounds.width == 80.0 and cramped.bounds.height == 30.0

    window._apply_fit_button.click()
    QApplication.processEvents()

    assert cramped.bounds.height > 30.0

    window.undo()
    QApplication.processEvents()
    assert (cramped.bounds.width, cramped.bounds.height) == (80.0, 30.0)


def test_fit_all_boxes_ignores_the_autofit_toggle(window) -> None:
    """Explicit reformat works even with auto-fit switched off."""
    from slop_ramus.core.geometry import FRectangle as Rect
    from slop_ramus.core.metamodel import ActivityBox as Box

    window.set_autoscale_blocks(False)
    cramped = Box("tight2", "A8", "Another long activity name", Rect(600, 300, 80, 30))
    window.active_diagram().add_activity(cramped)
    window.modelChanged.emit()

    assert window.fit_all_boxes_now() == 1
    assert cramped.bounds.height > 30.0
