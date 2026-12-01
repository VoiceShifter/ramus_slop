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


# ---------------------------------------------------------------------------
# The decompose prompt (Ramus' context master dialog)
# ---------------------------------------------------------------------------


def _stub_decompose(monkeypatch, chosen: DiagramType, accept: bool = True,
                    title: str = "") -> dict:
    """Replace the modal prompt with a scripted answer."""
    from PySide6.QtWidgets import QDialog

    seen: dict = {}

    class _Scripted:
        def __init__(self, parent, activity, level_label) -> None:
            # The dialog is seeded from the box, so record what it would show.
            seen["seeded"] = activity.decomposition_type
            seen["label"] = level_label
            self.activity = activity

        def exec(self) -> int:
            return int(
                QDialog.DialogCode.Accepted if accept else QDialog.DialogCode.Rejected
            )

        def decomposition_type(self) -> DiagramType:
            return chosen

        def title(self) -> str:
            return title

    monkeypatch.setattr("slop_ramus.editor.DecomposeDialog", _Scripted, raising=True)
    return seen


def test_decompose_dialog_is_seeded_from_the_box(qapp) -> None:
    from slop_ramus.dialogs import DecomposeDialog

    box = ActivityBox(
        "a1", "A1", "One", FRectangle(100, 100, 160, 80),
        decomposition_type=DiagramType.DFDS,
    )
    dialog = DecomposeDialog(None, box, "A1 level")
    try:
        assert dialog.decomposition_type() is DiagramType.DFDS
        assert dialog.title() == "One"
    finally:
        dialog.deleteLater()


def test_the_decompose_prompt_answers_enter(qapp) -> None:
    """Return must accept the prompt: a focused combo used to swallow it."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from slop_ramus.dialogs import DecomposeDialog

    box = ActivityBox("a1", "A1", "One", FRectangle(100, 100, 160, 80))
    dialog = DecomposeDialog(None, box, "A1 level")
    try:
        dialog.show()
        assert dialog.focusWidget() is dialog._title_edit
        QTest.keyClick(dialog, Qt.Key.Key_Return)
        assert dialog.result() == DecomposeDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()


def test_decompose_prompt_creates_the_level_as_chosen(window, monkeypatch) -> None:
    diag = window.active_diagram()
    diag.add_activity(ActivityBox("a1", "A1", "One", FRectangle(100, 100, 160, 80)))
    window.modelChanged.emit()
    window.select("a1")
    seen = _stub_decompose(monkeypatch, DiagramType.DFD, title="Detail level")

    window.decompose_selected()

    box = diag.find_activity("a1")
    assert box is not None and box.decomposition_id is not None
    child = diag.find_diagram(box.decomposition_id)
    assert child is not None
    assert child.decomposition_type is DiagramType.DFD
    assert box.decomposition_type is DiagramType.DFD
    assert child.title == "Detail level"
    assert seen["seeded"] is DiagramType.IDEF0, "the prompt is seeded from the box"


def test_cancelling_the_prompt_creates_nothing(window, monkeypatch) -> None:
    diag = window.active_diagram()
    diag.add_activity(ActivityBox("a1", "A1", "One", FRectangle(100, 100, 160, 80)))
    window.modelChanged.emit()
    window.select("a1")
    _stub_decompose(monkeypatch, DiagramType.DFD, accept=False)

    window.decompose_selected()

    box = diag.find_activity("a1")
    assert box is not None
    assert box.decomposition_id is None
    assert diag.child_diagrams == []


def test_the_notation_choice_is_one_undo_step(window, monkeypatch) -> None:
    diag = window.active_diagram()
    diag.add_activity(ActivityBox("a1", "A1", "One", FRectangle(100, 100, 160, 80)))
    window.modelChanged.emit()
    window.select("a1")
    _stub_decompose(monkeypatch, DiagramType.DFDS)

    window.decompose_selected()
    box = diag.find_activity("a1")
    assert box is not None and box.decomposition_type is DiagramType.DFDS

    window.undo()

    assert diag.child_diagrams == []
    restored = diag.find_activity("a1")
    assert restored is not None
    assert restored.decomposition_id is None
    assert restored.decomposition_type is DiagramType.IDEF0, (
        "undo must restore the notation the box had before the prompt"
    )
