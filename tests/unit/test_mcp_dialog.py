"""Tests for the MCP control dialog (``slop_ramus.mcp_dialog``).

The audit found this module — 197 lines, the editor's only MCP surface — was
imported by no test at all. It stays off the network here: the server stub
records calls instead of listening, so these are pure dialog-logic tests.

Nothing listens until the user explicitly enables the server, so the default
state must be "disabled" and enabling must be the only path that starts it.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from slop_ramus.mcp.live import LiveMcpServer  # noqa: E402
from slop_ramus.mcp_dialog import McpDialog  # noqa: E402

if TYPE_CHECKING:  # importing the real editor would drag in the whole GUI
    from slop_ramus.editor import EditorWindow


class _StubEditor(QObject):
    """Minimal editor stand-in: LiveMcpServer only needs this signal."""

    modelChanged = Signal()


@pytest.fixture
def qapp():
    inst = QApplication.instance()
    yield inst if inst is not None else QApplication([])


@pytest.fixture
def editor(qapp) -> _StubEditor:
    """Held strongly: LiveMcpServer keeps only a weakref to its editor."""
    return _StubEditor()


@pytest.fixture
def server(editor: _StubEditor) -> LiveMcpServer:
    """The server reads ``modelChanged`` and the document through the editor."""
    return LiveMcpServer(cast("EditorWindow", editor))


def test_dialog_starts_disabled(qapp, server) -> None:
    """Opening the dialog must not start a listener."""
    dialog = McpDialog(server)
    try:
        assert not server.running
        assert dialog.toggle.text() == "Enable"
        assert dialog.copy.isEnabled() is False
        assert dialog.port.isEnabled() is True
        assert "Enable" in dialog.toggle.text()
    finally:
        dialog.close()


def test_enable_calls_server_start(qapp, server, monkeypatch) -> None:
    """The Enable button starts the server on the chosen port."""
    started: list[tuple[int, bool]] = []
    monkeypatch.setattr(
        server, "start", lambda port, writes: started.append((port, writes))
    )
    monkeypatch.setattr(type(server), "running", property(lambda self: False))

    dialog = McpDialog(server)
    try:
        dialog.port.setValue(8421)
        dialog.writes.setChecked(False)
        dialog.toggle.click()
        assert started == [(8421, False)]
    finally:
        dialog.close()


def test_toggle_stops_when_running(qapp, server, monkeypatch) -> None:
    """With the server running, the same button stops it."""
    stopped: list[bool] = []
    monkeypatch.setattr(server, "stop", lambda: stopped.append(True))
    monkeypatch.setattr(type(server), "running", property(lambda self: True))

    dialog = McpDialog(server)
    try:
        assert dialog.toggle.text() == "Disable"
        dialog.toggle.click()
        assert stopped == [True]
    finally:
        dialog.close()


def test_rotate_requires_confirmation(qapp, server, monkeypatch) -> None:
    """Rotating a token asks first; declining changes nothing."""
    rotated: list[bool] = []
    monkeypatch.setattr(server, "rotate_token", lambda: rotated.append(True))
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.No),
    )

    dialog = McpDialog(server)
    try:
        dialog.rotate.click()
        assert rotated == []
    finally:
        dialog.close()


def test_rotate_on_confirmation(qapp, server, monkeypatch) -> None:
    """Accepting the prompt rotates the token."""
    rotated: list[bool] = []
    monkeypatch.setattr(server, "rotate_token", lambda: rotated.append(True))
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes),
    )

    dialog = McpDialog(server)
    try:
        dialog.rotate.click()
        assert rotated == [True]
    finally:
        dialog.close()
