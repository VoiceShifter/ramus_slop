"""A launch without a project asks for the notation inside the window.

Ramus asks this in ``NewProjectDialog`` before the first sheet exists and
makes the answer the base function's decomposition type. We used to open a
blank IDEF0 frame instead, which made the choice for the user. The question
now fills the canvas area itself, and the sheet takes that area back once
it is answered - no modal over the editor.
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from slop_ramus import editor
from slop_ramus.core.enums import DiagramType
from slop_ramus.editor import EditorWindow
from slop_ramus.startup import NotationChooser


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


def test_the_screen_offers_a_button_per_notation(qapp) -> None:
    chooser = NotationChooser()
    try:
        assert list(chooser.buttons) == list(DiagramType)
        assert [b.text() for b in chooser.buttons.values()] == [
            diagram_type.label for diagram_type in DiagramType
        ]
    finally:
        chooser.deleteLater()


def test_a_click_reports_the_pick(qapp) -> None:
    chooser = NotationChooser()
    picked: list[DiagramType] = []
    chooser.chosen.connect(picked.append)
    try:
        chooser.buttons[DiagramType.DFDS].click()
    finally:
        chooser.deleteLater()

    assert picked == [DiagramType.DFDS]


def test_the_window_opens_on_the_screen_not_on_a_sheet(window) -> None:
    window.show_notation_choice()

    assert window._middle.currentWidget() is window._startup
    assert not window.canvas.isVisible(), "nothing is drawn before the pick"


def test_picking_in_the_window_draws_the_sheet(window) -> None:
    window.show_notation_choice()

    window._startup.buttons[DiagramType.DFD].click()

    assert window._middle.currentWidget() is window.canvas
    diag = window.active_diagram()
    assert diag.decomposition_type is DiagramType.DFD
    assert diag.activities == [], "the choice only decides the notation"
    assert window._notation_actions[DiagramType.DFD].isChecked()
    assert all(action.isVisible() for action in window._dfd_actions), (
        "the DFD-only tools follow the sheet"
    )
    assert not window.undo_stack.can_undo, "choosing at start-up is not an edit"


def test_starting_in_idef0_keeps_the_dfd_tools_hidden(window) -> None:
    window.show_notation_choice()

    window._startup.buttons[DiagramType.IDEF0].click()

    assert window.active_diagram().decomposition_type is DiagramType.IDEF0
    assert not any(action.isVisible() for action in window._dfd_actions)


def _fake_main(monkeypatch) -> dict[str, Any]:
    """Stub the window and the app so main() can be driven without a GUI."""
    seen: dict[str, Any] = {"built": [], "calls": []}

    class _FakeWindow:
        def __init__(self, path: Any = None) -> None:
            seen["built"].append(path)

        def show_notation_choice(self) -> None:
            seen["calls"].append("choose")

        def showMaximized(self) -> None:
            seen["calls"].append("maximized")

    class _FakeApp:
        @staticmethod
        def instance() -> _FakeApp:
            return _FakeApp()

        def exec(self) -> int:
            return 0

    monkeypatch.setattr(editor, "QApplication", _FakeApp)
    monkeypatch.setattr(editor, "EditorWindow", _FakeWindow)
    return seen


def test_main_shows_the_window_on_the_screen(monkeypatch) -> None:
    seen = _fake_main(monkeypatch)

    assert editor.main([]) == 0

    assert seen["built"] == [None], "the window exists before the choice"
    assert seen["calls"] == ["choose", "maximized"]


def test_main_opens_a_given_model_without_choosing(monkeypatch) -> None:
    seen = _fake_main(monkeypatch)

    assert editor.main(["model.rsf"]) == 0

    assert seen["built"] == ["model.rsf"]
    assert seen["calls"] == ["maximized"], "only a start without a path asks"
