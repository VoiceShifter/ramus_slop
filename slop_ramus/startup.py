"""The start-up screen: the canvas area asks for the new model's notation.

Ramus asks the same question in NewProjectDialog (three radios, IDEF0
selected) before the first sheet exists. Asking it inside the window keeps
the answer in the area the sheet is about to be drawn in, instead of over it
as a modal that hides the tool.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from slop_ramus.core.enums import DiagramType

# The original's radios only say IDEF0 / DFD / DFDS, which means nothing to
# someone meeting the tool for the first time.
_NOTES = {
    DiagramType.IDEF0: "Process boxes with input, control, output and mechanism arrows.",
    DiagramType.DFD: "Rounded processes, external references and data stores.",
    DiagramType.DFDS: "Roles, and the flows between them.",
}


class NotationChooser(QWidget):
    """Fills the canvas area until the notation of the new model is picked."""

    chosen = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("notationChooser")

        column = QVBoxLayout(self)
        column.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.setSpacing(6)

        title = QLabel("New model", self)
        title_font = title.font()
        title_font.setPointSizeF(title_font.pointSizeF() * 1.8)
        title_font.setBold(True)
        title.setFont(title_font)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(title)

        prompt = QLabel("Choose the notation for the context diagram.", self)
        prompt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        prompt.setProperty("role", "hint")
        column.addWidget(prompt)
        column.addSpacing(22)

        self.buttons: dict[DiagramType, QPushButton] = {}
        for diagram_type in DiagramType:
            button = QPushButton(diagram_type.label, self)
            button.setMinimumSize(300, 54)
            button.clicked.connect(
                lambda _checked=False, kind=diagram_type: self.choose(kind)
            )
            column.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)

            note = QLabel(_NOTES[diagram_type], self)
            note.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            note.setProperty("role", "hint")
            column.addWidget(note, 0, Qt.AlignmentFlag.AlignHCenter)
            column.addSpacing(10)
            self.buttons[diagram_type] = button

        once = QLabel(
            "Decomposing a box asks for its level, so this only fixes the "
            "context sheet.",
            self,
        )
        once.setAlignment(Qt.AlignmentFlag.AlignCenter)
        once.setProperty("role", "hint")
        column.addSpacing(8)
        column.addWidget(once)

        self.buttons[DiagramType.IDEF0].setFocus()

    def choose(self, notation: DiagramType) -> None:
        """Report the pick; the window swaps this screen for the sheet."""
        self.chosen.emit(notation)
