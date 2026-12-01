"""Modal pop-up property dialogs for the IDEF0 editor (PySide6).

Ported from the original Ramus pop-up editors, opened by double-clicking an
element (MovingArea.editActive):
  - FunctionOptionsDialog -> ActivityPropertiesDialog (name, node number,
    background / foreground color; the original also edits font, type and
    owner, which the core metamodel does not store)
  - ArrowOptionstDialog   -> ArrowPropertiesDialog (label text, visibility,
    tilda squiggle, color, line style, font, label bounds)

Only fields the core metamodel actually stores are editable. Each dialog is
modal and reports its collected values via ``values()``; the editor turns an
accepted result into a single undoable command.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from slop_ramus.core.enums import DiagramType, FunctionType, TunnelType
from slop_ramus.core.geometry import FRectangle
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment
from slop_ramus.core.visual_geometry import LINE_STYLES
from slop_ramus.render import (
    BOX_FONT_FAMILY,
    effective_label_bounds,
)

# The default label bounds used when a segment has none (matches the
# editor canvas' EditorCanvas._label_bounds default).
DEFAULT_LABEL_W = 80.0
DEFAULT_LABEL_H = 16.0

# Tunnel brackets, in the original's notation: HARD is square, SOFT rounded
# (SIMPLE_SOFT is the variant that does not propagate control attributes).
TUNNEL_LABELS: dict[TunnelType, str] = {
    TunnelType.NONE: "None",
    TunnelType.HARD: "Hard  [ ]",
    TunnelType.SOFT: "Soft  ( )",
    TunnelType.SIMPLE_SOFT: "Soft local  ( )",
}


class _ColorButton(QPushButton):
    """Button showing a color swatch; clicking opens the color picker."""

    def __init__(self, initial: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(str(initial))
        self.setFixedHeight(28)
        self._update_swatch()
        self.clicked.connect(self._pick)

    def _update_swatch(self) -> None:
        self.setText(self._color.name().upper())
        text_color = "#FFFFFF" if self._color.lightness() < 128 else "#000000"
        self.setStyleSheet(
            f"background-color: {self._color.name()}; color: {text_color};"
        )

    def _pick(self) -> None:
        color = QColorDialog.getColor(self._color, self, "Select color")
        if color.isValid():
            self._color = color
            self._update_swatch()

    def color_name(self) -> str:
        return self._color.name()


class ActivityPropertiesDialog(QDialog):
    """Pop-up editor for an activity box (original FunctionOptionsDialog)."""

    def __init__(self, parent: QWidget | None, activity: ActivityBox) -> None:
        super().__init__(parent)
        self.setWindowTitle("Activity Properties")
        self.setModal(True)
        self._activity = activity

        self._name_edit = QPlainTextEdit(self)
        self._name_edit.setPlainText(activity.name)
        self._name_edit.setTabChangesFocus(True)
        self._name_edit.setFixedHeight(72)

        self._node_edit = QLineEdit(self)
        self._node_edit.setText(activity.node_number)

        self._bg_button = _ColorButton(activity.background_color, self)
        self._fg_button = _ColorButton(activity.foreground_color, self)
        colors = QWidget(self)
        colors_layout = QHBoxLayout(colors)
        colors_layout.setContentsMargins(0, 0, 0, 0)
        colors_layout.addWidget(self._bg_button)
        colors_layout.addWidget(QLabel("Text:", colors))
        colors_layout.addWidget(self._fg_button)
        colors_layout.addStretch(1)

        # Font controls (the original's FunctionOptionsDialog Font tab).
        self._font_combo = QComboBox(self)
        families = QFontDatabase.families()
        if not families:
            families = [BOX_FONT_FAMILY]
        self._font_combo.addItems(families)
        if activity.font_name in families:
            self._font_combo.setCurrentText(activity.font_name)
        else:
            self._font_combo.insertItem(0, activity.font_name)
            self._font_combo.setCurrentIndex(0)

        self._font_size_spin = QSpinBox(self)
        self._font_size_spin.setRange(6, 72)
        self._font_size_spin.setValue(int(activity.font_size))

        self._bold_check = QCheckBox("Bold", self)
        self._italic_check = QCheckBox("Italic", self)
        style = str(activity.font_style).lower()
        self._bold_check.setChecked("bold" in style)
        self._italic_check.setChecked("italic" in style)

        font_row = QWidget(self)
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        font_layout.addWidget(self._font_combo, 2)
        font_layout.addWidget(self._font_size_spin)
        font_layout.addWidget(self._bold_check)
        font_layout.addWidget(self._italic_check)

        # Function type (Ramus' F_TYPE / FunctionType component).
        self._type_combo = QComboBox(self)
        for function_type in FunctionType:
            self._type_combo.addItem(function_type.label, int(function_type))
        self._type_combo.setCurrentIndex(
            max(0, self._type_combo.findData(int(activity.function_type)))
        )

        # Notation of this function's decomposition (Ramus keeps it per
        # function: DIAGRAM_TYPE_IDEF0 / _DFD / _DFDS).
        self._decomp_combo = QComboBox(self)
        for diagram_type in DiagramType:
            self._decomp_combo.addItem(diagram_type.label, diagram_type.name.lower())
        self._decomp_combo.setCurrentIndex(
            max(
                0,
                self._decomp_combo.findData(
                    activity.decomposition_type.name.lower()
                ),
            )
        )

        form = QFormLayout()
        form.addRow("Name:", self._name_edit)
        form.addRow("Node number:", self._node_edit)
        form.addRow("Function type:", self._type_combo)
        form.addRow("Shows as level:", self._decomp_combo)
        form.addRow("Background:", colors)
        form.addRow("Font:", font_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self._name_edit.setFocus()

    def values(self) -> dict[str, Any]:
        """Collected property values (applied by the caller on accept)."""
        bold = self._bold_check.isChecked()
        italic = self._italic_check.isChecked()
        if bold and italic:
            font_style = "bold_italic"
        elif bold:
            font_style = "bold"
        elif italic:
            font_style = "italic"
        else:
            font_style = "plain"
        return {
            "name": self._name_edit.toPlainText(),
            "node_number": self._node_edit.text(),
            "function_type": FunctionType(self._type_combo.currentData()),
            "decomposition_type": DiagramType.from_str(
                str(self._decomp_combo.currentData())
            ),
            "background_color": self._bg_button.color_name(),
            "foreground_color": self._fg_button.color_name(),
            "font_name": self._font_combo.currentText(),
            "font_size": self._font_size_spin.value(),
            "font_style": font_style,
        }


class DecomposeDialog(QDialog):
    """Ask what a new level should be, before it exists.

    Ramus asks the same question through ``ContextMasterDialog``: it carries
    the three notation radios, is seeded with a diagram type, and its answer is
    applied with ``function.setDecompositionType(...)`` right before the level
    is created. ``MovingArea.down`` only shows that dialog while the function
    has no children, which is why an existing level's notation cannot be
    changed there - our Diagram > Level notation menu is the extension that can.
    """

    def __init__(
        self, parent: QWidget | None, activity: ActivityBox, level_label: str
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Decompose")
        self.setModal(True)
        self._activity = activity

        prompt = QLabel(
            f"Create the decomposition of \u201c{activity.name}\u201d as:", self
        )
        prompt.setWordWrap(True)

        self._type_combo = QComboBox(self)
        for diagram_type in DiagramType:
            self._type_combo.addItem(diagram_type.label, diagram_type.name.lower())
        # Seeded with the notation recorded on the box, because that is what
        # the new level inherits. Ramus seeds its dialog from the level being
        # viewed; the two agree unless the box was changed on purpose.
        self._type_combo.setCurrentIndex(
            max(0, self._type_combo.findData(activity.decomposition_type.name.lower()))
        )

        self._title_edit = QLineEdit(self)
        self._title_edit.setText(activity.name)
        self._title_edit.setPlaceholderText(level_label)

        hint = QLabel(
            "IDEF0 levels get FIPS 183 / ICOM checks; DFD and DFDS levels do "
            "not. The notation can also be changed later from "
            "Diagram > Level notation.",
            self,
        )
        hint.setWordWrap(True)
        hint.setProperty("role", "hint")

        form = QFormLayout()
        form.addRow("Shows as level:", self._type_combo)
        form.addRow("Level title:", self._title_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(prompt)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(buttons)
        # The title field, not the combo: a focused QComboBox swallows Return to
        # open its popup, so the dialog could not be accepted from the keyboard.
        self._title_edit.setFocus()
        self._title_edit.selectAll()

    def decomposition_type(self) -> DiagramType:
        return DiagramType.from_str(str(self._type_combo.currentData()))

    def title(self) -> str:
        """The child level's title, or '' to let decompose_activity decide."""
        return self._title_edit.text().strip()


class ArrowPropertiesDialog(QDialog):
    """Pop-up editor for an arrow and its label (original ArrowOptionstDialog)."""

    def __init__(self, parent: QWidget | None, segment: ArrowSegment) -> None:
        super().__init__(parent)
        self.setWindowTitle("Arrow Properties")
        self.setModal(True)
        self._segment = segment

        self._text_edit = QPlainTextEdit(self)
        self._text_edit.setPlainText(segment.text or segment.stream_name)
        self._text_edit.setTabChangesFocus(True)
        self._text_edit.setFixedHeight(52)

        self._show_text_check = QCheckBox("Show label", self)
        self._show_text_check.setChecked(segment.show_text)

        # Ramus' ALTERNATIVE_TEXT: an optional label that replaces the sector
        # name wherever it is non-empty.
        self._alt_edit = QLineEdit(self)
        self._alt_edit.setPlaceholderText("(uses the sector name)")
        self._alt_edit.setText(segment.alternative_text)

        # Ramus' TEXT_ALIGMENT and TRANSPARENT.
        self._align_combo = QComboBox(self)
        for key, text in (
            ("left", "Left"),
            ("center", "Centre"),
            ("right", "Right"),
        ):
            self._align_combo.addItem(text, key)
        self._align_combo.setCurrentIndex(
            max(0, self._align_combo.findData(str(segment.text_alignment).lower()))
        )
        self._transparent_check = QCheckBox("Transparent background", self)
        self._transparent_check.setChecked(bool(segment.transparent_label))

        self._show_tilda_check = QCheckBox("Show tilda", self)
        self._show_tilda_check.setChecked(segment.show_tilda)
        self._tilda_pos_spin = QDoubleSpinBox(self)
        self._tilda_pos_spin.setRange(0.0, 1.0)
        self._tilda_pos_spin.setSingleStep(0.05)
        self._tilda_pos_spin.setDecimals(2)
        self._tilda_pos_spin.setValue(float(segment.tilda_pos))
        tilda_row = QWidget(self)
        tilda_layout = QHBoxLayout(tilda_row)
        tilda_layout.setContentsMargins(0, 0, 0, 0)
        tilda_layout.addWidget(self._show_tilda_check)
        tilda_layout.addWidget(QLabel("Position:", tilda_row))
        tilda_layout.addWidget(self._tilda_pos_spin)
        tilda_layout.addStretch(1)

        # Tunnel brackets. The original edits one end at a time
        # (ArrowTunnelDialog acts on the selected pin); an arrow can carry a
        # bracket at either end, so offer both ends here.
        tunnel_row = QWidget(self)
        tunnel_layout = QHBoxLayout(tunnel_row)
        tunnel_layout.setContentsMargins(0, 0, 0, 0)
        self._tunnel_combos: dict[str, QComboBox] = {}
        for key, label, current in (
            ("start_tunnel", "Start:", segment.start_tunnel),
            ("end_tunnel", "End:", segment.end_tunnel),
        ):
            combo = QComboBox(self)
            for tunnel, text in TUNNEL_LABELS.items():
                combo.addItem(text, int(tunnel))
            combo.setCurrentIndex(max(0, combo.findData(int(current))))
            tunnel_layout.addWidget(QLabel(label, tunnel_row))
            tunnel_layout.addWidget(combo)
            self._tunnel_combos[key] = combo
        tunnel_layout.addStretch(1)

        self._color_button = _ColorButton(segment.color, self)

        self._style_combo = QComboBox(self)
        for index in sorted(LINE_STYLES):
            self._style_combo.addItem(f"{index}: {LINE_STYLES[index].description}")
        current_style = min(max(int(segment.stroke_style), 0), max(LINE_STYLES))
        self._style_combo.setCurrentIndex(current_style)

        # Font controls (the original's ArrowOptionstDialog Font tab).
        seg_style_str = str(segment.font_style).lower()
        self._font_combo = QComboBox(self)
        families = QFontDatabase.families()
        if not families:
            families = [BOX_FONT_FAMILY]
        self._font_combo.addItems(families)
        if segment.font_name in families:
            self._font_combo.setCurrentText(segment.font_name)
        else:
            self._font_combo.insertItem(0, segment.font_name)
            self._font_combo.setCurrentIndex(0)

        self._font_size_spin = QSpinBox(self)
        self._font_size_spin.setRange(6, 72)
        self._font_size_spin.setValue(int(segment.font_size))

        self._bold_check = QCheckBox("Bold", self)
        self._italic_check = QCheckBox("Italic", self)
        self._bold_check.setChecked("bold" in seg_style_str)
        self._italic_check.setChecked("italic" in seg_style_str)

        font_row = QWidget(self)
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        font_layout.addWidget(self._font_combo, 2)
        font_layout.addWidget(self._font_size_spin)
        font_layout.addWidget(self._bold_check)
        font_layout.addWidget(self._italic_check)

        # Label bounds: prefill with the effective bounds the renderer uses
        # (stored bounds with the height grown to fit the wrapped text, or
        # the measured extent of an unclipped label) so the fields match
        # what is actually on screen.
        if segment.text_bounds is not None:
            tx, ty, tw, th = (
                segment.text_bounds.x,
                segment.text_bounds.y,
                segment.text_bounds.width,
                segment.text_bounds.height,
            )
        elif segment.points:
            tx = segment.points[0].x + 4.0
            ty = segment.points[0].y - 16.0
            tw, th = 0.0, DEFAULT_LABEL_H
        else:
            tx, ty, tw, th = 4.0, -16.0, 0.0, DEFAULT_LABEL_H
        from slop_ramus.render import qfont

        seg_font = qfont(
            segment.font_name,
            int(segment.font_size),
            bold="bold" in seg_style_str,
            italic="italic" in seg_style_str,
        )
        fm = QFontMetrics(seg_font)
        flags = int(
            Qt.AlignmentFlag.AlignLeft
            | Qt.AlignmentFlag.AlignTop
            | Qt.TextFlag.TextWordWrap
        )
        ex, ey, ew, eh = effective_label_bounds(
            fm, segment.text or segment.stream_name or "", tx, ty, tw, th, flags
        )
        first = FRectangle(ex, ey, ew, eh)
        self._prefill_bounds = first
        self._bounds_spins: dict[str, QDoubleSpinBox] = {}
        bounds_row = QWidget(self)
        bounds_layout = QHBoxLayout(bounds_row)
        bounds_layout.setContentsMargins(0, 0, 0, 0)
        for label, value in (
            ("X", first.x),
            ("Y", first.y),
            ("Width", first.width),
            ("Height", first.height),
        ):
            spin = QDoubleSpinBox(self)
            spin.setRange(-10000.0, 10000.0)
            spin.setDecimals(1)
            spin.setSingleStep(1.0)
            spin.setValue(float(value))
            bounds_layout.addWidget(QLabel(f"{label}:", bounds_row))
            bounds_layout.addWidget(spin)
            self._bounds_spins[label] = spin
        bounds_layout.addStretch(1)

        label_row = QWidget(self)
        label_layout = QHBoxLayout(label_row)
        label_layout.setContentsMargins(0, 0, 0, 0)
        label_layout.addWidget(self._align_combo)
        label_layout.addWidget(self._transparent_check)
        label_layout.addStretch(1)

        form = QFormLayout()
        form.addRow("Label text:", self._text_edit)
        form.addRow("Alternative text:", self._alt_edit)
        form.addRow("", self._show_text_check)
        form.addRow("Alignment:", label_row)
        form.addRow("Tilda:", tilda_row)
        form.addRow("Tunnel:", tunnel_row)
        form.addRow("Color:", self._color_button)
        form.addRow("Line style:", self._style_combo)
        form.addRow("Font:", font_row)
        form.addRow("Label bounds:", bounds_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self._text_edit.setFocus()

    def _bounds_values(self) -> FRectangle:
        return FRectangle(
            self._bounds_spins["X"].value(),
            self._bounds_spins["Y"].value(),
            self._bounds_spins["Width"].value(),
            self._bounds_spins["Height"].value(),
        )

    def values(self) -> dict[str, Any]:
        """Collected property values (applied by the caller on accept)."""
        new_bounds = self._bounds_values()
        if new_bounds == self._prefill_bounds:
            # Bounds untouched: keep exactly what was there before (stored
            # bounds, or none at all for an unclipped label).
            text_bounds = self._segment.text_bounds
        else:
            text_bounds = new_bounds
        bold = self._bold_check.isChecked()
        italic = self._italic_check.isChecked()
        if bold and italic:
            font_style = "bold_italic"
        elif bold:
            font_style = "bold"
        elif italic:
            font_style = "italic"
        else:
            font_style = "plain"
        return {
            "text": self._text_edit.toPlainText(),
            "stream_name": self._text_edit.toPlainText(),
            "show_text": self._show_text_check.isChecked(),
            "show_tilda": self._show_tilda_check.isChecked(),
            "tilda_pos": self._tilda_pos_spin.value(),
            "start_tunnel": TunnelType(
                self._tunnel_combos["start_tunnel"].currentData()
            ),
            "end_tunnel": TunnelType(self._tunnel_combos["end_tunnel"].currentData()),
            "color": self._color_button.color_name(),
            "stroke_style": self._style_combo.currentIndex(),
            "text_bounds": text_bounds,
            "font_name": self._font_combo.currentText(),
            "font_size": self._font_size_spin.value(),
            "font_style": font_style,
            "alternative_text": self._alt_edit.text(),
            "text_alignment": str(self._align_combo.currentData()),
            "transparent_label": self._transparent_check.isChecked(),
        }
