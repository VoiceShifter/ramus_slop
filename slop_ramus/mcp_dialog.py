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

        form = QFormLayout()
        self.port = QSpinBox(self)
        self.port.setRange(0, 65535)
        self.port.setValue(8765)
        self.port.setSpecialValueText("automatic")
        self.port.setToolTip("0 picks a free port automatically")
        form.addRow("Port:", self.port)
        self.writes = QCheckBox("Allow edits (read/write)", self)
        form.addRow("Access:", self.writes)
        layout.addLayout(form)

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
        if running:
            self.writes.setChecked(self.server.allow_writes)

    def closeEvent(self, event: object) -> None:
        with contextlib.suppress(RuntimeError, TypeError):
            self.server.changed.disconnect(self._refresh)
        super().closeEvent(event)  # type: ignore[arg-type]
