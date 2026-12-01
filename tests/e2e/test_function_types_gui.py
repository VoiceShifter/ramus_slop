"""Function types in the editor: dialog, undo, decomposition guard, drawing."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QMessageBox

from slop_ramus.core.enums import FunctionType
from slop_ramus.core.geometry import FRectangle
from slop_ramus.core.metamodel import ActivityBox
from slop_ramus.dialogs import ActivityPropertiesDialog
from slop_ramus.editor import ActivityPropertiesCommand, EditorWindow
from slop_ramus.render import paint_sheet, sheet_metrics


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
    diag.add_activity(ActivityBox("a1", "A1", "Plan", FRectangle(120, 120, 170, 90)))
    diag.add_activity(
        ActivityBox(
            "a2",
            "A2",
            "Legacy system",
            FRectangle(430, 120, 170, 90),
            function_type=FunctionType.EXTERNAL_REFERENCE,
        )
    )
    win.modelChanged.emit()
    qapp.processEvents()
    yield win
    win.mcp.stop()


# --------------------------------------------------------------------------
# Dialog
# --------------------------------------------------------------------------


def test_dialog_offers_every_type_and_shows_the_current_one(qapp) -> None:
    box = ActivityBox(
        "a", "A1", "One", FRectangle(0, 0, 10, 10),
        function_type=FunctionType.DATA_STORE,
    )

    dialog = ActivityPropertiesDialog(None, box)

    listed = [
        dialog._type_combo.itemData(i)
        for i in range(dialog._type_combo.count())
    ]
    assert listed == [int(t) for t in FunctionType]
    assert dialog._type_combo.currentData() == int(FunctionType.DATA_STORE)
    assert dialog.values()["function_type"] is FunctionType.DATA_STORE


def test_dialog_selection_round_trips_into_values(qapp) -> None:
    box = ActivityBox("a", "A1", "One", FRectangle(0, 0, 10, 10))
    dialog = ActivityPropertiesDialog(None, box)

    dialog._type_combo.setCurrentIndex(
        dialog._type_combo.findData(int(FunctionType.EXTERNAL_REFERENCE))
    )

    assert dialog.values()["function_type"] is FunctionType.EXTERNAL_REFERENCE


# --------------------------------------------------------------------------
# Undo
# --------------------------------------------------------------------------


def test_type_change_is_one_undo_step(qapp, window) -> None:
    box = window.active_diagram().find_activity("a1")
    assert box is not None
    old = {f: getattr(box, f) for f in ActivityPropertiesCommand.FIELDS}
    new = dict(old)
    new["function_type"] = FunctionType.DATA_STORE

    window.push_command(ActivityPropertiesCommand(box, old, new))
    assert box.function_type is FunctionType.DATA_STORE

    window.undo()
    assert box.function_type is FunctionType.PROCESS

    window.redo()
    assert box.function_type is FunctionType.DATA_STORE


# --------------------------------------------------------------------------
# Decomposition guard
# --------------------------------------------------------------------------


def test_data_store_is_never_decomposed(window) -> None:
    window.select("a2")  # the external reference

    window.decompose_selected()
    QApplication.processEvents()

    box = window.active_diagram().find_activity("a2")
    assert box is not None
    assert box.decomposition_id is None
    assert len(window.root_diagram().child_diagrams) == 0
    assert "never decomposed" in window.statusBar().currentMessage()


def test_process_still_decomposes(window) -> None:
    window.select("a1")

    window.decompose_selected()
    QApplication.processEvents()

    box = window.active_diagram().find_activity("a1")
    assert box is not None and box.decomposition_id is not None
    assert len(window.root_diagram().child_diagrams) == 1


# --------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------


def _sheet(boxes: list[dict]) -> QImage:
    width, height = 800.0, 555.0
    image = QImage(int(width), int(height), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        paint_sheet(painter, {"activities": boxes, "arrows": []}, width, height)
    finally:
        painter.end()
    return image


def _box(**overrides) -> dict:
    box = {
        "name": "Box",
        "node_number": "A1",
        "x": 100.0,
        "y": 100.0,
        "width": 160.0,
        "height": 80.0,
    }
    box.update(overrides)
    return box


def _ink(image: QImage, x: float, y: float) -> bool:
    dy = sheet_metrics(800.0, 555.0).client_y
    return image.pixelColor(int(x), int(y + dy)).red() < 128


def test_process_boxes_have_no_extra_rules(qapp) -> None:
    image = _sheet([_box(function_type="process")])

    assert _ink(image, 100.0, 140.0), "the box outline itself must be there"
    assert not _ink(image, 102.0, 140.0), "plain boxes have no inner rule"


def test_external_reference_is_a_plain_rectangle(qapp) -> None:
    """DFDObject extends IDEF0Object with no overrides.

    There is no External class in Ramus, so there are no inner rules: the
    earlier version of this test asserted a double rule that the original
    never draws.
    """
    image = _sheet([_box(function_type="external_reference")])

    assert _ink(image, 100.0, 140.0), "missing the left edge"
    assert _ink(image, 160.0, 100.0), "missing the top edge"
    assert not _ink(image, 102.0, 140.0), "no inner vertical rule"
    assert not _ink(image, 160.0, 102.0), "no inner horizontal rule"


def test_data_store_draws_a_vertical_divider(qapp) -> None:
    """dfd/visual/DataStore.paint: one divider, no inner corner rules."""
    from PySide6.QtGui import QFontMetrics

    from slop_ramus.render import BOX_FONT_FAMILY, NODE_FONT_SIZE, qfont

    code_width = QFontMetrics(
        qfont(BOX_FONT_FAMILY, NODE_FONT_SIZE)
    ).horizontalAdvance("A1")
    divider = max(20.0, code_width + 1.0)

    image = _sheet([_box(function_type="data_store")])

    assert _ink(image, 100.0 + divider, 140.0), "missing the divider"
    assert not _ink(image, 160.0, 102.0), "a data store has no inner top rule"

    # The column exists to hold the node code: DataStore.paint draws it there,
    # left-aligned and vertically centred, not in the bottom-right corner.
    column_ink = [
        (dx, dy)
        for dx in range(2, int(divider) - 1)
        for dy in range(80)
        if _ink(image, 100.0 + dx, 120.0 + dy)
    ]
    assert column_ink, "the node code is missing from the left column"
    corner_ink = [
        (dx, dy)
        for dx in range(int(160.0) - 12, int(160.0))
        for dy in range(70, 80)
        if _ink(image, 100.0 + dx, 120.0 + dy)
    ]
    assert not corner_ink, "the code is still drawn in the bottom-right corner"
