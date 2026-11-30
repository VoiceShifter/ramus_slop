"""The model tree panel: every level in one place, click to open.

The canvas navigates a level at a time, so the tree has to stay in step with
drill-down/go-up and with structural edits (decompose, undo).
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from slop_ramus.core.geometry import FRectangle
from slop_ramus.core.metamodel import ActivityBox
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
        QMessageBox, "critical", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    )
    win = EditorWindow()
    win.resize(1200, 800)
    win.show()
    qapp.processEvents()
    diag = win.active_diagram()
    diag.add_activity(ActivityBox("a1", "A1", "Receive Order", FRectangle(120, 120, 170, 90)))
    diag.add_activity(ActivityBox("a2", "A2", "Ship Order", FRectangle(430, 120, 170, 90)))
    win.modelChanged.emit()
    qapp.processEvents()
    yield win
    win.mcp.stop()


def rows(win) -> list[tuple[str, int]]:
    """(label, depth) for every row, in display order."""
    tree = win.model_tree
    out: list[tuple[str, int]] = []
    for item in tree.iter_items():
        depth = 0
        parent = item.parent()
        while parent is not None:
            depth += 1
            parent = parent.parent()
        out.append((item.text(0), depth))
    return out


def item_for(win, diagram_id: str):
    from PySide6.QtCore import Qt as _Qt

    for item in win.model_tree.iter_items():
        if item.data(0, _Qt.ItemDataRole.UserRole) == diagram_id:
            return item
    return None


def decompose(win, activity_id: str) -> str:
    """Decompose an activity and return the new diagram's id."""
    win.select(activity_id)
    win.decompose_selected()
    QApplication.processEvents()
    box = win.active_diagram().find_activity(activity_id)
    assert box is not None and box.decomposition_id is not None
    return box.decomposition_id


def test_tree_lists_the_root_level(window) -> None:
    assert rows(window) == [("A0   Model", 0)]


def test_decompose_adds_a_nested_row(window) -> None:
    decompose(window, "a1")

    listed = rows(window)
    assert len(listed) == 2
    assert listed[0] == ("A0   Model", 0)
    assert listed[1][1] == 1, "the new level must be nested under the root"
    assert listed[1][0].startswith("A1"), listed[1][0]
    assert "Receive Order" in listed[1][0], "row should name its activity"


def test_clicking_a_row_opens_that_level(window) -> None:
    child = decompose(window, "a1")
    window.go_up()

    item = item_for(window, child)
    assert item is not None
    window.model_tree._activate_item(item)

    assert window.active_diagram().id == child
    assert len(window._crumbs) == 2, "breadcrumbs must follow the tree"


def test_tree_selection_follows_drill_down_and_up(window) -> None:
    child = decompose(window, "a1")

    # Decomposing creates the level but leaves you on the parent.
    assert window.active_diagram().id == window.root_diagram().id
    assert window.model_tree.currentItem().data(
        0, Qt.ItemDataRole.UserRole
    ) == window.root_diagram().id

    window.select("a1")
    window.drill_down()
    QApplication.processEvents()
    assert window.active_diagram().id == child
    assert window.model_tree.currentItem().data(
        0, Qt.ItemDataRole.UserRole
    ) == child

    window.go_up()
    assert window.model_tree.currentItem().data(
        0, Qt.ItemDataRole.UserRole
    ) == window.root_diagram().id


def test_three_levels_nest_and_open_with_the_full_path(window) -> None:
    child = decompose(window, "a1")

    # Put a box in the child and decompose it: A0 -> A1 -> A11.
    window.open_diagram(child)
    inner = window.active_diagram()
    inner.add_activity(ActivityBox("b1", "A11", "Check stock", FRectangle(150, 150, 170, 90)))
    window.modelChanged.emit()
    grandchild = decompose(window, "b1")

    listed = rows(window)
    assert [depth for _label, depth in listed] == [0, 1, 2], listed

    window.open_diagram(grandchild)
    assert [d.node_index for d in window._crumbs] == ["A0", "A1", "A11"]


def test_undo_removes_the_row(window) -> None:
    decompose(window, "a1")
    assert len(rows(window)) == 2

    window.undo()
    QApplication.processEvents()

    assert rows(window) == [("A0   Model", 0)]


def test_toggle_action_hides_and_shows_the_dock(window) -> None:
    assert window._tree_dock.isVisible()

    window._tree_action.setChecked(False)
    QApplication.processEvents()
    assert not window._tree_dock.isVisible()

    window._tree_action.setChecked(True)
    QApplication.processEvents()
    assert window._tree_dock.isVisible()


def test_closing_the_dock_unchecks_the_action(window) -> None:
    window._tree_dock.hide()
    QApplication.processEvents()

    assert window._tree_action.isChecked() is False
