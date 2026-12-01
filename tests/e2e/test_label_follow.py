"""Straight arrows drag their label along; bent arrows do not."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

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
    diag = win.active_diagram()
    diag.add_activity(ActivityBox("a1", "A1", "One", FRectangle(100, 100, 160, 80)))
    diag.add_activity(ActivityBox("a2", "A2", "Two", FRectangle(420, 100, 160, 80)))
    win.modelChanged.emit()
    qapp.processEvents()
    yield win
    win.mcp.stop()


def _straight(window) -> ArrowSegment:
    """A single-run arrow between the two boxes with a stored label box."""
    seg = ArrowSegment(
        "s1",
        "st1",
        "Flow",
        Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1"),
        Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a2"),
        points=[Point(260.0, 140.0), Point(420.0, 140.0)],
        text="Flow",
        text_bounds=FRectangle(300.0, 112.0, 70.0, 16.0),
    )
    window.active_diagram().add_segment(seg)
    window.modelChanged.emit()
    QApplication.processEvents()
    return seg


def _bent(window) -> ArrowSegment:
    seg = ArrowSegment(
        "s2",
        "st2",
        "Bent",
        Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1"),
        Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a2"),
        points=[
            Point(260.0, 170.0),
            Point(340.0, 170.0),
            Point(340.0, 240.0),
            Point(420.0, 240.0),
        ],
        text="Bent",
        text_bounds=FRectangle(300.0, 250.0, 70.0, 16.0),
    )
    window.active_diagram().add_segment(seg)
    window.modelChanged.emit()
    QApplication.processEvents()
    return seg


def _drag_shaft(canvas, logical_from: tuple[float, float], dy: float) -> None:
    start = canvas.map_to_widget(*logical_from)
    end = canvas.map_to_widget(logical_from[0], logical_from[1] + dy)
    QTest.mousePress(
        canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(start.x()), int(start.y()))
    )
    QTest.mouseMove(canvas, QPoint(int(end.x()), int(end.y())))
    QTest.mouseRelease(
        canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(end.x()), int(end.y()))
    )
    QApplication.processEvents()


def test_straight_arrow_label_follows_the_shaft(qapp, window) -> None:
    """Moving a straight arrow 15 px down moves its label 15 px down."""
    seg = _straight(window)
    before_label = seg.text_bounds
    assert before_label is not None

    _drag_shaft(window.canvas, (340.0, 140.0), 15.0)

    moved = seg.text_bounds
    assert moved is not None
    shaft_dy = seg.points[0].y - 140.0
    assert shaft_dy == pytest.approx(15.0, abs=1.0)
    assert moved.y - before_label.y == pytest.approx(shaft_dy, abs=0.5)
    assert moved.x == pytest.approx(before_label.x, abs=0.5)

    window.undo()
    QApplication.processEvents()
    restored = seg.text_bounds
    assert restored is not None
    assert (restored.x, restored.y) == (before_label.x, before_label.y)


def test_bent_arrow_label_stays_put(qapp, window) -> None:
    """With a break the label keeps its position; owners place it there."""
    seg = _bent(window)
    before = seg.text_bounds
    assert before is not None

    _drag_shaft(window.canvas, (300.0, 170.0), 20.0)

    after = seg.text_bounds
    assert after is not None
    assert (after.x, after.y) == (before.x, before.y)
