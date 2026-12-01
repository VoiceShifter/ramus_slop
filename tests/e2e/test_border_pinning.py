"""Dragging a border arrow keeps its border end on the edge."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from slop_ramus.core.decomposition import PART_SPACE
from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port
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
    yield win
    win.mcp.stop()


def _top_border_arrow(window) -> ArrowSegment:
    diag = window.active_diagram()
    diag.add_activity(ActivityBox("a1", "A1", "One", FRectangle(240, 140, 180, 90)))
    seg = ArrowSegment(
        "s1",
        "st1",
        "Control",
        Port(PortSide.TOP, ConnectionType.BORDER),
        Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="a1"),
        points=[Point(330.0, PART_SPACE), Point(330.0, 140.0)],
        text="Control",
        text_bounds=FRectangle(340.0, 60.0, 60.0, 16.0),
    )
    diag.add_segment(seg)
    window.modelChanged.emit()
    QApplication.processEvents()
    return seg


def test_dragging_a_border_arrow_cannot_detach_its_border_end(
    qapp, window
) -> None:
    seg = _top_border_arrow(window)
    canvas = window.canvas

    # Grab the shaft well below the border and drag it 40 px to the right.
    start = canvas.map_to_widget(330.0, 90.0)
    end = canvas.map_to_widget(370.0, 90.0)
    QTest.mousePress(
        canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(start.x()), int(start.y()))
    )
    QTest.mouseMove(canvas, QPoint(int(end.x()), int(end.y())))
    QTest.mouseRelease(
        canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(end.x()), int(end.y()))
    )
    QApplication.processEvents()

    assert seg.points[0].y == pytest.approx(PART_SPACE), "the border end left the edge"
    assert seg.points[0].x != 330.0, "the end should still slide along the edge"


def test_border_ends_are_drawn_to_the_frame(qapp) -> None:
    """A pinned border end is drawn out to the edge, not 7 px short.

    Ramus stores border pins PART_SPACE inside the edge, so an arrow that has
    been moved sits 7 px short of the frame while an untouched one (pinned at
    the edge itself) touches it - they looked different for no reason.
    """
    from PySide6.QtGui import QImage, QPainter

    from slop_ramus.render import paint_sheet, sheet_metrics

    width, height = 800.0, 555.0
    metrics = sheet_metrics(width, height)
    client_bottom = metrics.client_y + metrics.client_h
    doc = {
        "activities": [],
        "arrows": [
            {
                "name": "moved",
                "points": [[300.0, client_bottom - 7.0], [300.0, 300.0]],
                "start_type": "border",
                "start_side": "bottom",
                "end_type": "activity",
                "end_side": "bottom",
            },
            {
                "name": "untouched",
                "points": [[500.0, client_bottom], [500.0, 300.0]],
                "start_type": "border",
                "start_side": "bottom",
                "end_type": "activity",
                "end_side": "bottom",
            },
        ],
    }
    image = QImage(int(width), int(height), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        paint_sheet(painter, doc, width, height)
    finally:
        painter.end()

    edge = int(client_bottom)
    for column in (300, 500):
        assert image.pixelColor(column, edge).red() < 128, (
            f"arrow at x={column} stops short of the bottom frame"
        )
