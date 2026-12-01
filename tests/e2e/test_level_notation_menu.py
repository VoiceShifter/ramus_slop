"""Diagram -> Level notation: the discoverable way to make a DFD level."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from slop_ramus.core.enums import DiagramType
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
        QMessageBox,
        "critical",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok),
    )
    win = EditorWindow()
    win.resize(1000, 700)
    win.show()
    qapp.processEvents()
    yield win
    win.mcp.stop()


def test_menu_switches_the_current_level_to_dfd(window) -> None:
    diag = window.active_diagram()
    assert diag.decomposition_type is DiagramType.IDEF0
    assert window._notation_actions[DiagramType.IDEF0].isChecked()

    window._notation_actions[DiagramType.DFD].trigger()

    assert window.active_diagram().decomposition_type is DiagramType.DFD
    assert window._notation_actions[DiagramType.DFD].isChecked()
    assert not window._notation_actions[DiagramType.IDEF0].isChecked()


def test_switch_is_one_undo_step(window) -> None:
    window._notation_actions[DiagramType.DFDS].trigger()
    assert window.active_diagram().decomposition_type is DiagramType.DFDS

    window.undo()

    assert window.active_diagram().decomposition_type is DiagramType.IDEF0


def test_child_level_switch_follows_the_parent_function(window) -> None:
    """The notation belongs to the decomposed function, not only the diagram."""
    diag = window.active_diagram()
    diag.add_activity(ActivityBox("a1", "A1", "One", FRectangle(100, 100, 160, 80)))
    window.modelChanged.emit()
    window.select("a1")
    window.decompose_selected()
    child_id = window.active_diagram().find_activity("a1").decomposition_id
    assert child_id is not None
    window.open_diagram(child_id)

    window._notation_actions[DiagramType.DFD].trigger()

    child = window.active_diagram()
    assert child.decomposition_type is DiagramType.DFD
    parent_box = window.root_diagram().find_activity("a1")
    assert parent_box is not None
    assert parent_box.decomposition_type is DiagramType.DFD, (
        "the parent function must record the notation of its level"
    )


def test_dfd_tools_appear_only_on_a_dfd_level(window) -> None:
    """IDEFPanel adds the External Reference and Data Store tools for DFD.

    They are the two box kinds a DFD has and an IDEF0 diagram does not, so the
    palette follows the notation of the level on screen.
    """
    assert [a.isVisible() for a in window._dfd_actions] == [False, False]

    window._notation_actions[DiagramType.DFD].trigger()
    assert [a.isVisible() for a in window._dfd_actions] == [True, True]

    window._notation_actions[DiagramType.IDEF0].trigger()
    assert [a.isVisible() for a in window._dfd_actions] == [False, False]


def test_dfd_tools_follow_the_level_when_navigating(window) -> None:
    diag = window.active_diagram()
    diag.add_activity(ActivityBox("a1", "A1", "One", FRectangle(100, 100, 160, 80)))
    window.modelChanged.emit()
    window.select("a1")
    window.decompose_selected()
    child_id = window.active_diagram().find_activity("a1").decomposition_id
    assert child_id is not None
    parent_box = window.root_diagram().find_activity("a1")
    assert parent_box is not None
    parent_box.decomposition_type = DiagramType.DFD

    window.open_diagram(child_id)
    assert [a.isVisible() for a in window._dfd_actions] == [True, True]

    window.go_up()
    assert [a.isVisible() for a in window._dfd_actions] == [False, False]
