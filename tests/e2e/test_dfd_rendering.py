"""DFD levels draw processes as ellipses; IDEF0 levels are unchanged."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from slop_ramus.core.enums import DiagramType, PortSide
from slop_ramus.render import ellipse_point, paint_sheet


@pytest.fixture
def qapp(headless_env: str):
    inst = QApplication.instance()
    if inst is not None and not isinstance(inst, QApplication):
        pytest.skip("a plain QGuiApplication blocks widget creation")
    yield inst if inst is not None else QApplication([])


def _render(diagram_type: str, *, decomposed: bool = False) -> QImage:
    from PySide6.QtCore import QRectF

    doc = {
        "decomposition_type": diagram_type,
        "activities": [
            {
                "name": "Validate order",
                "x": 100.0, "y": 100.0, "width": 200.0, "height": 120.0,
                "node_number": "1",
                "function_type": "process",
                "decomposition_id": "child" if decomposed else None,
            }
        ],
        "arrows": [],
    }
    image = QImage(800, 555, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        paint_sheet(painter, doc, 800, 555)
    finally:
        painter.end()
    _ = QRectF  # keep the import local to match the renderer's style
    return image


def _edge(image: QImage, x: int, y: int) -> bool:
    return image.pixelColor(x, y).red() < 128


def test_ellipse_point_sits_on_the_outline(qapp) -> None:
    from PySide6.QtCore import QRectF

    rect = QRectF(100.0, 50.0, 200.0, 100.0)
    left = ellipse_point(rect, PortSide.LEFT, 0.5)
    top = ellipse_point(rect, PortSide.TOP, 0.5)
    assert (left.x(), left.y()) == pytest.approx((100.0, 100.0))
    assert (top.x(), top.y()) == pytest.approx((200.0, 50.0))


def test_dfd_process_is_drawn_as_an_ellipse(qapp) -> None:
    image = _render("dfd")
    # client area offset: 555/5*TOP_FRACTION ~ 66.6
    top, left = 100 + 67, 100
    # The bounding-box corner is outside the ellipse, the mid-left edge is on it.
    assert not _edge(image, left + 3, top + 3), "corner should be empty for an ellipse"
    assert _edge(image, left, top + 60), "left arc should be drawn"


def test_idef0_process_is_still_a_rectangle(qapp) -> None:
    image = _render("idef0")
    top, left = 100 + 67, 100
    # Sample the corner *border*: one pixel inside is white box interior.
    corner_ink = any(
        _edge(image, x, y)
        for x in range(left - 1, left + 2)
        for y in range(top - 1, top + 2)
    )
    assert corner_ink, "corner border should be drawn for a rectangle"


def test_leaf_process_carries_the_diagonal(qapp) -> None:
    leaf = _render("dfd", decomposed=False)
    parent = _render("dfd", decomposed=True)
    box = (100, 100, 200, 120)
    # Sample the upper-left diagonal region the leaf stroke occupies.
    xs = [(x, y) for x in range(box[0] + 20, box[0] + 70, 2)
          for y in range(box[1] + 70, box[1] + 100, 2)]
    leaf_ink = sum(1 for x, y in xs if _edge(leaf, x, y))
    parent_ink = sum(1 for x, y in xs if _edge(parent, x, y))
    assert leaf_ink > parent_ink, (leaf_ink, parent_ink)


def test_click_inside_the_ellipse_hits_but_the_corner_does_not(qapp, monkeypatch) -> None:
    """Hit-testing follows the shape, so a corner click misses the process."""
    from PySide6.QtWidgets import QMessageBox

    from slop_ramus.core.geometry import FRectangle, Point
    from slop_ramus.core.metamodel import ActivityBox
    from slop_ramus.editor import EditorWindow

    monkeypatch.setattr(
        QMessageBox, "critical", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    )
    win = EditorWindow()
    try:
        diag = win.active_diagram()
        diag.decomposition_type = DiagramType.DFD
        diag.add_activity(
            ActivityBox("p1", "1", "Validate order", FRectangle(100, 100, 200, 120))
        )
        win.modelChanged.emit()

        canvas = win.canvas
        assert canvas._activity_at(Point(200.0, 160.0)) is not None, "centre should hit"
        assert canvas._activity_at(Point(105.0, 105.0)) is None, "corner is outside the ellipse"
    finally:
        win.mcp.stop()


def test_arc_point_lies_on_the_ellipse(qapp) -> None:
    """Arrows meet the arc at the drop position, not the face centre."""
    from slop_ramus.core.geometry import FRectangle, Point
    from slop_ramus.editor import ellipse_arc_point

    b = FRectangle(100.0, 100.0, 200.0, 120.0)
    cx, cy, rx, ry = 200.0, 160.0, 100.0, 60.0
    for side, drop in (
        (PortSide.LEFT, Point(0.0, 130.0)),
        (PortSide.RIGHT, Point(400.0, 190.0)),
        (PortSide.TOP, Point(150.0, 0.0)),
        (PortSide.BOTTOM, Point(260.0, 400.0)),
    ):
        p = ellipse_arc_point(b, side, drop)
        nx = (p.x - cx) / rx
        ny = (p.y - cy) / ry
        assert abs(nx * nx + ny * ny - 1.0) < 1e-6, (side, p)
        # The along-side coordinate follows the drop, so it is not the
        # cardinal point of the bounding box.
        if side in (PortSide.LEFT, PortSide.RIGHT):
            assert p.y != cy
        else:
            assert p.x != cx


def test_arrow_attaches_on_the_arc_of_a_dfd_process(qapp, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    from slop_ramus.core.geometry import FRectangle, Point
    from slop_ramus.core.metamodel import ActivityBox
    from slop_ramus.editor import EditorWindow

    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok),
    )
    win = EditorWindow()
    try:
        diag = win.active_diagram()
        diag.decomposition_type = DiagramType.DFD
        diag.add_activity(
            ActivityBox("p1", "1", "Validate order", FRectangle(100, 100, 200, 120))
        )
        canvas = win.canvas
        box = diag.activities[0]

        point = canvas._attach_point(box, PortSide.RIGHT, Point(400.0, 200.0))

        nx = (point.x - 200.0) / 100.0
        ny = (point.y - 160.0) / 60.0
        assert abs(nx * nx + ny * ny - 1.0) < 1e-6, "attachment is off the arc"
        assert point.y == pytest.approx(200.0), "drop position should be kept"
        assert point.x == pytest.approx(274.54, abs=0.1)
    finally:
        win.mcp.stop()


def test_dfd_flow_enters_any_side_without_icom_flipping(qapp, monkeypatch) -> None:
    """On a DFD level a flow may enter the target's RIGHT side.

    IDEF0 would flip the arrow around ("RIGHT means output"), which is wrong
    for a data flow: Ramus creates the sector from the two clicked pins.
    """
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from slop_ramus.core.geometry import FRectangle, Point
    from slop_ramus.core.metamodel import ActivityBox
    from slop_ramus.editor import EditorWindow

    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok),
    )
    win = EditorWindow()
    try:
        diag = win.active_diagram()
        diag.decomposition_type = DiagramType.DFD
        diag.add_activity(ActivityBox("p1", "1", "One", FRectangle(100, 100, 200, 120)))
        diag.add_activity(ActivityBox("p2", "2", "Two", FRectangle(450, 100, 200, 120)))
        win.modelChanged.emit()
        canvas = win.canvas
        win.set_mode("arrow")

        # Leave One's right arc, then drop on Two's right arc.
        start = canvas._attach_point(diag.activities[0], PortSide.RIGHT, Point(320.0, 200.0))
        target = canvas._attach_point(diag.activities[1], PortSide.RIGHT, Point(680.0, 200.0))
        for point in (start, target):
            widget = canvas.map_to_widget(point.x, point.y)
            QTest.mouseClick(
                canvas,
                Qt.MouseButton.LeftButton,
                pos=QPoint(int(widget.x()), int(widget.y())),
            )
            QApplication.processEvents()

        seg = diag.segments[-1]
        assert seg.start_port.side is PortSide.RIGHT
        assert seg.end_port.side is PortSide.RIGHT, "the flow was flipped by ICOM logic"
        assert seg.start_port.activity_id == "p1"
        assert seg.end_port.activity_id == "p2"
    finally:
        win.set_mode("select")
        win.mcp.stop()


def test_dfds_roles_are_rounded_rectangles(qapp) -> None:
    """DFDSRole.paint draws a rounded rectangle; plain DFDS functions do not."""
    from slop_ramus.render import paint_sheet

    def render(notation: str, function_type: str) -> QImage:
        doc = {
            "decomposition_type": notation,
            "activities": [
                {
                    "name": "R", "x": 100.0, "y": 100.0, "width": 160.0,
                    "height": 90.0, "node_number": "R1",
                    "function_type": function_type,
                }
            ],
            "arrows": [],
        }
        image = QImage(800, 400, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0xFFFFFFFF)
        painter = QPainter(image)
        try:
            paint_sheet(painter, doc, 800, 400)
        finally:
            painter.end()
        return image

    role_dfds = render("dfds", "dfds_role")
    role_idef0 = render("idef0", "dfds_role")
    differences = [
        (x, y)
        for x in range(800)
        for y in range(400)
        if role_dfds.pixelColor(x, y) != role_idef0.pixelColor(x, y)
    ]
    assert differences, "a DFDS role should differ from a square box"
    # Only the corners change.
    xs = [p[0] for p in differences]
    assert min(xs) >= 100 and max(xs) <= 261, "rounding leaked beyond the corners"

    # A non-role function is unaffected by the notation.
    assert render("dfds", "process") == render("idef0", "process")


def test_external_references_stay_plain_rectangles(qapp) -> None:
    """DFDObject extends IDEF0Object with no overrides - no double rule.

    An earlier version drew a second rule along the top/left edges, which the
    original never does.
    """
    from slop_ramus.render import paint_sheet

    def render(notation: str, function_type: str) -> QImage:
        doc = {
            "decomposition_type": notation,
            "activities": [
                {
                    "name": "Customer", "x": 100.0, "y": 100.0, "width": 160.0,
                    "height": 90.0, "node_number": "E",
                    "function_type": function_type,
                }
            ],
            "arrows": [],
        }
        image = QImage(800, 400, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0xFFFFFFFF)
        painter = QPainter(image)
        try:
            paint_sheet(painter, doc, 800, 400)
        finally:
            painter.end()
        return image

    external = render("dfd", "external_reference")
    plain_box = render("idef0", "process")
    assert external == plain_box, "an external should look like a plain box"
