"""DFD levels draw processes as ellipses; IDEF0 levels are unchanged."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from slop_ramus.core.enums import DiagramType, PortSide
from slop_ramus.render import paint_sheet, sheet_metrics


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


def test_dfd_process_is_a_rounded_rectangle(qapp) -> None:
    image = _render("dfd")
    top = int(sheet_metrics(800.0, 555.0).client_y) + 100
    left = 100

    def near(x0: int, y0: int, radius: int = 2) -> bool:
        return any(
            _edge(image, x, y)
            for x in range(x0 - radius, x0 + radius + 1)
            for y in range(y0 - radius, y0 + radius + 1)
        )

    # DFDFunction.paint rounds with a 20px radius: the exact corner is bare,
    # the edges are drawn.
    assert not near(left, top, 1), "corner is rounded away"
    assert near(left, top + 60), "left edge should be drawn"
    assert near(left + 80, top), "top edge should be drawn"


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
    top = int(sheet_metrics(800.0, 555.0).client_y) + 100
    # DFDFunction.paint: the leaf stroke runs from (x+15, y) to (x, y+15).
    xs = [
        (x, y)
        for x in range(100, 118)
        for y in range(top, top + 18)
        if abs((x - 100) + (y - top) - 15) <= 2
    ]
    leaf_ink = sum(1 for x, y in xs if _edge(leaf, x, y))
    parent_ink = sum(1 for x, y in xs if _edge(parent, x, y))
    assert leaf_ink > parent_ink, (leaf_ink, parent_ink)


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




def test_externals_draw_the_inner_top_left_rules(qapp) -> None:
    """dfd/visual/External.paint: a second rule 2px inside top and left."""
    from slop_ramus.render import paint_sheet

    doc = {
        "decomposition_type": "dfd",
        "activities": [
            {
                "name": "Customer", "x": 100.0, "y": 100.0, "width": 160.0,
                "height": 90.0, "node_number": "E",
                "function_type": "external_reference",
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

    # Client area starts below the title block (sheet height 400 -> 48px).
    top = 48 + 100
    assert _edge(image, 102, top + 40), "missing the inner vertical rule"
    assert _edge(image, 180, top + 2), "missing the inner horizontal rule"
    assert not _edge(image, 108, top + 40), "the rule must sit only 2px in"


def test_idef0_border_strips_are_directional(qapp, monkeypatch) -> None:
    """A sector starts left/top/bottom and ends right on an IDEF0 level."""
    from PySide6.QtWidgets import QMessageBox

    from slop_ramus.core.geometry import Point
    from slop_ramus.editor import EditorWindow

    monkeypatch.setattr(
        QMessageBox, "critical", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    )
    win = EditorWindow()
    try:
        canvas = win.canvas
        diag = win.active_diagram()
        from slop_ramus.render import sheet_metrics

        client_h = sheet_metrics(diag.width, diag.height).client_h
        right = Point(diag.width - 5, client_h / 2)

        assert canvas._border_strip_at(Point(5, 100)) is PortSide.LEFT
        assert canvas._border_strip_at(right) is None, "cannot start at the right"
        assert canvas._border_strip_at(right, ending=True) is PortSide.RIGHT
        assert canvas._border_strip_at(Point(5, 100), ending=True) is None

        # A DFD level allows every strip in both directions.
        diag.decomposition_type = DiagramType.DFD
        assert canvas._border_strip_at(right) is PortSide.RIGHT
        assert canvas._border_strip_at(Point(5, 100), ending=True) is PortSide.LEFT
    finally:
        win.mcp.stop()


def test_arrow_placement_highlights_the_face_it_would_use(qapp, monkeypatch) -> None:
    """IDEF0Object.paintTringle: a trapezoid over the face under the cursor.

    The drag state is set directly instead of replaying synthetic mouse moves:
    event delivery depends on which widget grabbed the mouse earlier in the
    suite, which made this flaky.
    """
    from PySide6.QtWidgets import QMessageBox

    from slop_ramus.core.enums import PortSide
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
        win.resize(1000, 700)
        win.show()
        qapp.processEvents()
        diag = win.active_diagram()
        box = ActivityBox("p1", "1", "One", FRectangle(100, 100, 200, 160))
        diag.add_activity(box)
        win.modelChanged.emit()
        qapp.processEvents()

        canvas = win.canvas
        win.set_mode("arrow")
        canvas._mode_src = (box.id, PortSide.LEFT, Point(100.0, 180.0))

        def sample() -> tuple[int, int, int]:
            point = canvas.map_to_widget(115.0, 180.0)
            image = canvas.grab().toImage()
            pixel = image.pixelColor(int(point.x()), int(point.y()))
            return (pixel.red(), pixel.green(), pixel.blue())

        canvas._arrow_cur = Point(600.0, 500.0)  # over empty canvas
        away = sample()

        canvas._arrow_cur = Point(112.0, 180.0)  # over the left face
        lit = sample()

        assert away != lit, (
            "the face under the cursor should be washed with the hotspot colour"
        )
        assert away == (255, 255, 255), "the canvas should be cream there"
    finally:
        win.set_mode("select")
        win.mcp.stop()
