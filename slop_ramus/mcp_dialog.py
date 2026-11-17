"""MCP server control dialog for the editor.

Nothing listens until the user explicitly enables the server here. Every
enable mints a fresh bearer token; the copied configuration contains the real
URL and token for the current session only (never saved to disk).
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from slop_ramus.mcp import settings as mcp_settings

if TYPE_CHECKING:
    from slop_ramus.mcp.live import LiveMcpServer


class McpDialog(QDialog):
    """Enable/disable the live MCP server and copy its client config."""

    def __init__(self, server: LiveMcpServer, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.server = server
        self.setWindowTitle("MCP server")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Expose the model open in this window to an MCP-capable client "
            "(over loopback HTTP). Nothing listens until you enable it.\n\n"
            "Read-only is the default. Write access lets the client edit the "
            "document; those edits appear here immediately and are undoable.",
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        saved = mcp_settings.load()

        form = QFormLayout()
        self.port = QSpinBox(self)
        self.port.setRange(0, 65535)
        self.port.setValue(mcp_settings.resolve_port(saved))
        self.port.setSpecialValueText("automatic")
        self.port.setToolTip(
            "0 picks a free port automatically. The value is remembered, so "
            "an agent's URL keeps working."
        )
        form.addRow("Port:", self.port)
        self.writes = QCheckBox("Allow edits (read/write)", self)
        self.writes.setChecked(saved.allow_writes)
        form.addRow("Access:", self.writes)
        self.autostart = QCheckBox("Start automatically when the editor opens", self)
        self.autostart.setChecked(saved.autostart)
        self.autostart.setToolTip(
            "Keeps the listener up on every launch so a saved client "
            "configuration never has to change."
        )
        self.autostart.toggled.connect(
            lambda checked: mcp_settings.set_autostart(bool(checked))
        )
        form.addRow("", self.autostart)
        layout.addLayout(form)

        self.token_state = QLabel("", self)
        self.token_state.setWordWrap(True)
        self.token_state.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.token_state)

        self.status = QLabel("Disabled", self)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)

        self.config_box = QPlainTextEdit(self)
        self.config_box.setReadOnly(True)
        self.config_box.setFixedHeight(120)
        self.config_box.setPlaceholderText(
            "Client configuration appears here once the server is running."
        )
        layout.addWidget(self.config_box)

        buttons = QHBoxLayout()
        self.toggle = QPushButton("Enable", self)
        self.toggle.clicked.connect(self._toggle)
        buttons.addWidget(self.toggle)
        self.copy = QPushButton("Copy configuration", self)
        self.copy.clicked.connect(self._copy)
        self.copy.setEnabled(False)
        buttons.addWidget(self.copy)
        self.rotate = QPushButton("New token…", self)
        self.rotate.setToolTip(
            "Issue a different persistent token (existing client "
            "configurations stop working)"
        )
        self.rotate.clicked.connect(self._rotate)
        buttons.addWidget(self.rotate)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        self.server.changed.connect(self._refresh)
        self._refresh()

    # -- actions -------------------------------------------------------

    def _toggle(self) -> None:
        try:
            if self.server.running:
                self.server.stop()
            else:
                self.server.start(int(self.port.value()), self.writes.isChecked())
        except Exception as error:  # noqa: BLE001 - surfaced in the dialog
            QMessageBox.critical(self, "MCP server", f"Could not start: {error}")
        self._refresh()

    def _rotate(self) -> None:
        answer = QMessageBox.question(
            self,
            "New token",
            "Issue a new token? Existing agent configurations will stop "
            "working until you paste the new one.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.server.rotate_token()
        self.copy.setText("Copy configuration")
        self._refresh()

    def _copy(self) -> None:
        config = self.server.configuration()
        if not config:
            return
        QGuiApplication.clipboard().setText(config)
        self.copy.setText("Copied")

    # -- refresh -------------------------------------------------------

    def _refresh(self) -> None:
        running = self.server.running
        self.status.setText(self.server.status or "Disabled")
        self.toggle.setText("Disable" if running else "Enable")
        self.port.setEnabled(not running)
        self.writes.setEnabled(not running)
        self.copy.setEnabled(running)
        self.config_box.setPlainText(self.server.configuration())
        origin = mcp_settings.token_origin()
        path = self.server.settings_path
        if origin == "env":
            self.token_state.setText(
                "Token: constant, taken from RAMUS_MCP_TOKEN (nothing written "
                "to disk)."
            )
        elif origin == "file":
            self.token_state.setText(
                f"Token: constant, saved in {path} — the same client "
                "configuration works after a restart."
            )
        elif mcp_settings.config_dir_writable():
            self.token_state.setText(
                f"Token: not created yet — the first Enable saves one to "
                f"{path}, so it stays constant from then on."
            )
        else:
            self.token_state.setText(
                f"Token: session only (cannot write {path}). Set "
                "RAMUS_MCP_TOKEN to keep it constant."
            )
        if running:
            self.writes.setChecked(self.server.allow_writes)

    def closeEvent(self, event: object) -> None:
        with contextlib.suppress(RuntimeError, TypeError):
            self.server.changed.disconnect(self._refresh)
        super().closeEvent(event)  # type: ignore[arg-type]
