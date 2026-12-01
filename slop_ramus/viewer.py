"""Minimal read-only IDEF0 diagram viewer (PySide6).

Usage:
    python -m slop_ramus.viewer [model_path]

Opens any of the three model formats produced/consumed by this package:
  - MCP document JSON (the document shape the live server edits)
  - Legacy Ramus .rsf ZIP archives (via slop_ramus.persistence.load_rsf)
  - Native .idef0.json files (via slop_ramus.persistence.load_json)

Click an activity box or arrow to inspect its properties in the side panel.
"""

from __future__ import annotations

import json
import logging
import math
import sys
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QAction, QColor, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import Diagram
from slop_ramus.persistence import load_json, load_rsf
from slop_ramus.render import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    SHEET_BG,
    _to_float,
    client_offset,
    paint_scene,
    render_doc,
)

log = logging.getLogger(__name__)

HIGHLIGHT_COLOR = "#0066CC"
HIT_TOLERANCE = 6.0  # logical units for arrow shaft hit-testing


# ---------------------------------------------------------------------------
# Model loading (all three formats -> viewer document dict)
# ---------------------------------------------------------------------------


def load_document(path: str) -> dict[str, Any]:
    """Load any supported model format into the viewer document dict."""
    try:
        with open(path, "rb") as f:
            head = f.read(2)
    except OSError as e:
        raise ValueError(f"Cannot read {path}: {e}") from e

    if head == b"PK":  # ZIP magic: legacy Ramus .rsf archive
        return _diagram_to_doc(_default_view(load_rsf(path)))

    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"{path}: not a valid model file ({e})") from e

    if not isinstance(data, dict):
        # The file parsed; its *content* is not a model, which ValueError
        # describes better than TypeError.
        raise ValueError(f"{path}: not a valid model file")  # noqa: TRY004

    if "model" in data or "schema_version" in data:
        # native .idef0.json (open the A0 working view like the original)
        return _diagram_to_doc(_default_view(load_json(path)))
    if "activities" in data or "arrows" in data:
        return data  # MCP document JSON
    raise ValueError(f"{path}: unrecognized model format")


def _default_view(diagram: Diagram) -> Diagram:
    """Return the diagram to open by default: the top level (context).

    The original Ramus opens the context (A-0) first, like opening a
    document and seeing the title page before the contents."""
    return diagram


def _diagram_to_doc(diagram: Diagram) -> dict[str, Any]:
    """Map a core metamodel Diagram to the viewer document format."""
    activities = []
    for a in diagram.activities:
        b = a.bounds
        activities.append(
            {
                "name": a.name,
                "node_number": a.node_number,
                "decomposition_id": a.decomposition_id,
                "x": b.x,
                "y": b.y,
                "width": b.width,
                "height": b.height,
                "background_color": a.background_color,
                "foreground_color": a.foreground_color,
                "font_name": a.font_name,
                "font_size": a.font_size,
                "font_style": a.font_style,
            }
        )
    arrows = []
    for s in diagram.segments:
        tb = s.text_bounds
        first = s.points[0] if s.points else None
        arrows.append(
            {
                "name": s.text or s.stream_name,
                "points": [p.to_list() for p in s.points],
                "end_type": s.end_port.connection_type.name.lower(),
                "start_tunnel": s.start_port.tunnel_type.name.lower(),
                "end_tunnel": s.end_port.tunnel_type.name.lower(),
                "start_side": s.start_port.side.name.lower(),
                "end_side": s.end_port.side.name.lower(),
                "color": s.color,
                "show_text": s.show_text,
                "show_tilda": s.show_tilda,
                "tilda_pos": s.tilda_pos,
                "font_name": s.font_name,
                "font_size": s.font_size,
                "font_style": s.font_style,
                "text_x": tb.x if tb is not None else (first.x if first else 150.0),
                "text_y": (
                    tb.y if tb is not None else ((first.y - 16.0) if first else 90.0)
                ),
                "text_width": tb.width if tb is not None else 0.0,
                "text_height": tb.height if tb is not None else 16.0,
            }
        )
    return {
        "model_name": diagram.title or diagram.node_index or "Model",
        "activities": activities,
        "arrows": arrows,
        "expected_boundary_streams": None,
    }


def _dist_to_segment(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    """Euclidean distance from point (px, py) to segment (x1,y1)-(x2,y2)."""
    dx, dy = x2 - x1, y2 - y1
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


# ---------------------------------------------------------------------------
# Canvas widget
# ---------------------------------------------------------------------------


class DiagramCanvas(QWidget):
    """Renders the document on a logical CANVAS_WIDTH x CANVAS_HEIGHT sheet,
    scaled and centered to fit the widget. Left-click selects elements."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._doc: dict[str, Any] | None = None
        self._selection: tuple[str, int] | None = None
        self.on_selection_changed: (
            Callable[[tuple[str, int] | None], None] | None
        ) = None
        self.setMinimumSize(400, 300)

    def set_document(self, doc: dict[str, Any]) -> None:
        self._doc = doc
        self._selection = None
        self.update()

    def document(self) -> dict[str, Any] | None:
        return self._doc

    def selection(self) -> tuple[str, int] | None:
        return self._selection

    def _sheet_size(self) -> tuple[float, float]:
        """Sheet width/height: the document's own size, else the default."""
        doc = self._doc or {}
        w = _to_float(doc.get("width", CANVAS_WIDTH), "width")
        h = _to_float(doc.get("height", CANVAS_HEIGHT), "height")
        return (w if w > 0 else CANVAS_WIDTH, h if h > 0 else CANVAS_HEIGHT)

    def _fit(self) -> tuple[float, float, float]:
        """Return (scale, offset_x, offset_y) mapping sheet to widget coords."""
        sw, sh = self._sheet_size()
        scale = min(self.width() / sw, self.height() / sh)
        ox = (self.width() - sw * scale) / 2.0
        oy = (self.height() - sh * scale) / 2.0
        return scale, ox, oy

    def map_to_widget(self, x: float, y: float) -> QPointF:
        """Map logical *client-area* coordinates to widget pixel coordinates."""
        scale, ox, oy = self._fit()
        sw, sh = self._sheet_size()
        return QPointF(ox + x * scale, oy + (y + client_offset(sw, sh)) * scale)

    def _to_logical(self, pos: QPointF) -> Point:
        """Map widget pixels to logical *client-area* coordinates."""
        scale, ox, oy = self._fit()
        sw, sh = self._sheet_size()
        return Point(
            round((pos.x() - ox) / scale, 9),
            round((pos.y() - oy) / scale - client_offset(sw, sh), 9),
        )

    def paintEvent(self, _event: QPaintEvent) -> None:
        if self._doc is None:
            return
        painter = QPainter(self)
        # The original fills the whole moving area with the sheet cream,
        # not just the sheet itself.
        painter.fillRect(0, 0, self.width(), self.height(), QColor(SHEET_BG))
        scale, ox, oy = self._fit()
        painter.translate(ox, oy)
        painter.scale(scale, scale)
        sw, sh = self._sheet_size()
        paint_scene(painter, self._doc, sw, sh)
        dy = client_offset(sw, sh)

        if self._selection is not None:
            kind, idx = self._selection
            pen = QPen(
                QColor(HIGHLIGHT_COLOR), 2.0 / scale, Qt.PenStyle.DashLine
            )
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if kind == "activity":
                acts = self._doc.get("activities", [])
                if 0 <= idx < len(acts):
                    a = acts[idx]
                    painter.drawRect(
                        QRectF(
                            _to_float(a.get("x", 100.0), "x"),
                            _to_float(a.get("y", 100.0), "y") + dy,
                            _to_float(a.get("width", 160.0), "width"),
                            _to_float(a.get("height", 80.0), "height"),
                        )
                    )
            else:
                arrs = self._doc.get("arrows", [])
                if 0 <= idx < len(arrs):
                    pts = arrs[idx].get("points") or []
                    for i in range(len(pts) - 1):
                        painter.drawLine(
                            QPointF(pts[i][0], pts[i][1] + dy),
                            QPointF(pts[i + 1][0], pts[i + 1][1] + dy),
                        )
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._doc is None or event.button() != Qt.MouseButton.LeftButton:
            return
        sel = self._hit_test(self._to_logical(event.position()))
        self._selection = sel
        self.update()
        if self.on_selection_changed is not None:
            self.on_selection_changed(sel)

    def _hit_test(self, p: Point) -> tuple[str, int] | None:
        """Return ('activity'|'arrow', index) of the element at logical point p."""
        assert self._doc is not None
        acts = self._doc.get("activities", [])
        for idx in range(len(acts) - 1, -1, -1):
            a = acts[idx]
            rect = FRectangle(
                x=_to_float(a.get("x", 100.0), "x"),
                y=_to_float(a.get("y", 100.0), "y"),
                width=_to_float(a.get("width", 160.0), "width"),
                height=_to_float(a.get("height", 80.0), "height"),
            )
            if rect.contains_point(p):
                return ("activity", idx)

        best: tuple[str, int] | None = None
        best_dist = HIT_TOLERANCE
        for idx, arr in enumerate(self._doc.get("arrows", [])):
            pts = arr.get("points") or []
            for i in range(len(pts) - 1):
                d = _dist_to_segment(
                    p.x,
                    p.y,
                    _to_float(pts[i][0], "points"),
                    _to_float(pts[i][1], "points"),
                    _to_float(pts[i + 1][0], "points"),
                    _to_float(pts[i + 1][1], "points"),
                )
                if d <= best_dist:
                    best_dist = d
                    best = ("arrow", idx)
        return best


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------


class ViewerWindow(QMainWindow):
    """Main viewer window: canvas + properties panel + File menu."""

    def __init__(self, path: str | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Slop Ramus Viewer")
        self.resize(1020, 700)

        self._doc: dict[str, Any] | None = None
        self._path: str | None = None

        self.canvas = DiagramCanvas()
        self.canvas.on_selection_changed = self._show_selection

        self.properties = QPlainTextEdit()
        self.properties.setReadOnly(True)
        panel = QWidget()
        panel.setFixedWidth(280)
        panel_layout = QVBoxLayout(panel)
        panel_layout.addWidget(QLabel("Properties"))
        panel_layout.addWidget(self.properties)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(panel)
        self.setCentralWidget(central)

        self.statusBar().showMessage("Open a model file (Ctrl+O)")

        file_menu = self.menuBar().addMenu("&File")

        open_action = QAction("&Open…", self)
        open_action.setShortcut("Ctrl+O")
        open_action.triggered.connect(self._open_dialog)
        file_menu.addAction(open_action)

        png_action = QAction("Export &PNG…", self)
        png_action.triggered.connect(lambda: self._export_dialog("png"))
        file_menu.addAction(png_action)

        svg_action = QAction("Export &SVG…", self)
        svg_action.triggered.connect(lambda: self._export_dialog("svg"))
        file_menu.addAction(svg_action)

        file_menu.addSeparator()
        quit_action = QAction("&Quit", self)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        if path:
            self.load_path(path)

    def load_path(self, path: str) -> bool:
        """Load a model file into the viewer. Returns False on failure."""
        try:
            doc = load_document(path)
        except Exception as e:
            log.exception("failed to open %s", path)
            QMessageBox.critical(self, "Open error", f"Failed to open {path}:\n{e}")
            return False
        self._doc = doc
        self._path = path
        self.canvas.set_document(doc)
        self.properties.setPlainText("")
        n_acts = len(doc.get("activities", []))
        n_arrows = len(doc.get("arrows", []))
        self.statusBar().showMessage(
            f"{path}: {n_acts} activities, {n_arrows} arrows"
        )
        self.setWindowTitle(
            f"{doc.get('model_name', 'Model')} — Slop Ramus Viewer"
        )
        return True

    def export_png(self, path: str) -> bool:
        """Export the loaded model to a PNG file. Returns False on failure."""
        return self._export("png", path)

    def export_svg(self, path: str) -> bool:
        """Export the loaded model to an SVG file. Returns False on failure."""
        return self._export("svg", path)

    def _export(self, fmt: str, path: str) -> bool:
        if self._doc is None:
            QMessageBox.warning(self, "Nothing to export", "Open a model first.")
            return False
        try:
            png_path = path if fmt in ("png", "both") else None
            svg_path = path if fmt in ("svg", "both") else None
            render_doc(self._doc, fmt, png_path, svg_path, CANVAS_WIDTH, CANVAS_HEIGHT)
        except Exception as e:  # noqa: BLE001 - shown to the user, not swallowed
            QMessageBox.critical(self, "Export error", f"Failed to export {path}:\n{e}")
            return False
        self.statusBar().showMessage(f"Exported {path}")
        return True

    def _open_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open model", "", "IDEF0 models (*.rsf *.json);;All files (*)"
        )
        if path:
            self.load_path(path)

    def _export_dialog(self, fmt: str) -> None:
        suggested = ""
        if self._path:
            suggested = str(
                __import__("pathlib").Path(self._path).with_suffix(f".{fmt}")
            )
        path, _ = QFileDialog.getSaveFileName(
            self, f"Export {fmt.upper()}", suggested, f"{fmt.upper()} (*.{fmt})"
        )
        if path:
            self._export(fmt, path)

    def _show_selection(self, sel: tuple[str, int] | None) -> None:
        if sel is None or self._doc is None:
            self.properties.setPlainText("")
            return
        kind, idx = sel
        key = "activities" if kind == "activity" else "arrows"
        elements = self._doc.get(key, [])
        if not (0 <= idx < len(elements)):
            self.properties.setPlainText("")
            return
        element = elements[idx]
        self.properties.setPlainText(
            json.dumps(element, indent=2, ensure_ascii=False)
        )
        self.statusBar().showMessage(f"Selected {kind}: {element.get('name', '')}")


def main(argv: list[str] | None = None) -> int:
    """Entry point for ``python -m slop_ramus.viewer [model_path]``."""
    from slop_ramus.logs import configure as configure_logging

    configure_logging()
    argv = sys.argv[1:] if argv is None else argv
    app = QApplication.instance()
    if app is None:
        app = QApplication(argv or ["slop_ramus.viewer"])
    win = ViewerWindow(argv[0] if argv else None)
    win.show()
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(main())
