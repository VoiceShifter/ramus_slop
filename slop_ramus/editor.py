"""IDEF0 diagram editor (PySide6) — editing counterpart to the read-only viewer.

Usage:
    python -m slop_ramus.editor [model_path]

Editing model is the core metamodel Diagram (hierarchical, ports, persistence).
Features (matching the tier1 GUI contracts, features 35-41):
  - Box authoring: add (double-click), move (drag), resize (8 handles),
    rename (double-click on box), delete (Del) with connected-arrow cleanup
  - Arrow drawing: press a port hotspot, release on another hotspot or the
    canvas border; routed by the core ManhattanRouter
  - Arrow manipulation (original PaintSector.Pin semantics): drag a shaft
    segment to slide it perpendicular (box-face attachments glide along
    their face and clamp at its edges, border attachments slide along the
    border); Ctrl+drag the shaft to insert a break point; drag an endpoint
    handle of the selected arrow to detach it and re-attach it to another
    box face or the border (the arrow re-routes through the ManhattanRouter)
  - Pop-up property editors (the original's FunctionOptionsDialog /
    ArrowOptionstDialog flow): double-click a box, arrow label, or arrow
    shaft to edit it in a modal dialog; OK applies all edits as one
    undoable command, Cancel leaves the model untouched
  - Undo/redo command stack (Ctrl+Z / Ctrl+Y)
  - 3 pt grid snapping (toggle)
  - Zoom (wheel / Ctrl+plus / Ctrl+minus / Ctrl+0 fit)
  - Hierarchy: decompose selected activity (Ctrl+D), drill down (Ctrl+Down),
    go to parent (Ctrl+Up), breadcrumbs in the status bar
  - Diagnostics (Ctrl+E): FIPS 183 box-count range, mandatory Control/Output,
    ICOM balance against the parent diagram
  - Save back to the loaded format: MCP document JSON, legacy .rsf ZIP,
    or native .idef0.json (full hierarchy)
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import re
import sys
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from slop_ramus.core.balance import validate_icom_balance
from slop_ramus.core.decomposition import (
    PART_SPACE,
    decompose_activity,
    sync_all_boundary_visuals,
    sync_boundary_visuals,
)
from slop_ramus.core.enums import (
    ConnectionType,
    CrosspointType,
    DiagramType,
    FunctionType,
    PortSide,
    TunnelType,
)
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import (
    ActivityBox,
    ArrowSegment,
    Crosspoint,
    Diagram,
    Port,
)
from slop_ramus.core.router import (
    ensure_manhattan,
    prune_collinear_points,
    route_arrow,
)
from slop_ramus.core.tunnels import effective_tunnel_type
from slop_ramus.dialogs import (
    ActivityPropertiesDialog,
    ArrowPropertiesDialog,
    DecomposeDialog,
)
from slop_ramus.logs import configure as configure_logging
from slop_ramus.model_tree import ModelTree
from slop_ramus.persistence import (
    load_json,
    load_rsf_with_archive,
    save_json,
    save_rsf,
)
from slop_ramus.render import (
    ARROW_FONT_SIZE,
    BOX_FONT_FAMILY,
    BOX_TEXT_MARGIN,
    SHEET_BG,
    client_offset,
    effective_label_bounds,
    paint_scene,
    qfont,
    sheet_metrics,
)
from slop_ramus.startup import NotationChooser
from slop_ramus.viewer import _default_view, _dist_to_segment

log = logging.getLogger(__name__)


def _sf(val: Any, default: float = 0.0) -> float:
    """Safe float conversion for external (doc-format / dialog) values."""
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _si(val: Any, default: int = 0) -> int:
    """Safe int conversion for external (doc-format / dialog) values."""
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


HIGHLIGHT_COLOR = "#0066CC"
OVERLAP_COLOR = "#D50000"  # red outline for colliding objects
HOTSPOT_COLOR = "#CC6600"
HIT_TOLERANCE = 6.0
HOTSPOT_RADIUS = 8.0
HANDLE_RADIUS = 6.0
ENDPOINT_GRAB_RADIUS = 10.0  # grab radius for arrow tip handles
GRID = 3.0
MIN_BOX_W = 60.0
MIN_BOX_H = 40.0
DEFAULT_BOX_W = 160.0
DEFAULT_BOX_H = 80.0
LABEL_MIN_W = 24.0  # minimum label bounds size (logical units)
LABEL_MIN_H = 12.0
# Width of the border strips where pressing spawns an arrow directly from
# the diagram boundary (no mode change), like the original's BORDER_WIDTH.
BORDER_STRIP = 20.0
# How far a detached arrow end retracts from the block it was attached to.
# Long enough to clear the block's port hotspots (so you can still spawn new
# arrows from them) without flying off to the sheet edge.
DETACH_STUB_LENGTH = 30.0
# Dominance-diagonal (staircase) placement for new boxes, like the original.
# Slot n sits at (STAIR_X0 + n*STAIR_DX, STAIR_Y0 + n*STAIR_DY) with the
# STAIR_BOX_W x STAIR_BOX_H size. Steps exceed the box size so consecutive
# boxes never overlap and their output/input ports always have a routing
# channel (FIPS 183 dominance diagonal). Constants are snap-aligned.
STAIR_X0 = 102.0
STAIR_Y0 = 42.0
STAIR_DX = 150.0
STAIR_DY = 80.0
STAIR_BOX_W = 120.0
STAIR_BOX_H = 60.0
MODES = ("select", "box", "arrow")


# ---------------------------------------------------------------------------
# Format conversion: MCP document JSON <-> core Diagram
# ---------------------------------------------------------------------------


def doc_to_diagram(doc: dict[str, Any], diagram_id: str = "d_root") -> Diagram:
    """Map an MCP document JSON dict to a core Diagram (single level)."""
    diag = Diagram(
        id=diagram_id,
        title=str(doc.get("model_name", "Model")),
        node_index="A0",
        width=_sf(doc.get("width"), 1100.0),
        height=_sf(doc.get("height"), 800.0),
    )
    for i, a in enumerate(doc.get("activities", [])):
        diag.add_activity(
            ActivityBox(
                id=f"a{i + 1}",
                node_number=f"A{i + 1}",
                name=str(a.get("name", f"Activity {i + 1}")),
                bounds=FRectangle(
                    x=_sf(a.get("x"), 100.0),
                    y=_sf(a.get("y"), 100.0),
                    width=_sf(a.get("width"), DEFAULT_BOX_W),
                    height=_sf(a.get("height"), DEFAULT_BOX_H),
                ),
                background_color=str(a.get("background_color", "#FFFFFF")),
                foreground_color=str(a.get("foreground_color", "#000000")),
                font_name=str(a.get("font_name", "Arial")),
                font_size=_si(a.get("font_size"), 12),
                font_style=str(a.get("font_style", "plain")),
                decomposition_type=DiagramType.from_str(
                    a.get("decomposition_type", "idef0")
                ),
                function_type=FunctionType.from_str(a.get("function_type", 1)),
            )
        )
    for i, arr in enumerate(doc.get("arrows", [])):
        name = str(arr.get("name", f"Arrow {i + 1}"))
        points = [
            Point(_sf(p[0]), _sf(p[1])) for p in arr.get("points", [])
        ]
        start_port = _doc_endpoint_to_port(arr.get("source"), diag)
        end_port = _doc_endpoint_to_port(arr.get("target"), diag)
        text_bounds = None
        if "text_x" in arr and _sf(arr.get("text_width"), 0.0) > 0.0:
            text_bounds = FRectangle(
                x=_sf(arr.get("text_x"), 150.0),
                y=_sf(arr.get("text_y"), 90.0),
                width=_sf(arr.get("text_width"), 80.0),
                height=_sf(arr.get("text_height"), 16.0),
            )
        diag.add_segment(
            ArrowSegment(
                id=f"s{i + 1}",
                stream_id=f"st{i + 1}",
                stream_name=name,
                start_port=start_port,
                end_port=end_port,
                points=points,
                text=name,
                text_bounds=text_bounds,
                show_text=bool(arr.get("show_text", True)),
                show_tilda=bool(arr.get("show_tilda", False)),
                tilda_pos=_sf(arr.get("tilda_pos"), 0.5),
                color=str(arr.get("color", "#000000")),
                font_name=str(arr.get("font_name", "Arial")),
                font_size=_si(arr.get("font_size"), 8),
                font_style=str(arr.get("font_style", "plain")),
                alternative_text=str(arr.get("alternative_text", "")),
                text_alignment=str(arr.get("text_alignment", "left")),
                transparent_label=bool(arr.get("transparent_label", False)),
            )
        )
    return diag


def _doc_endpoint_to_port(ep: Any, diag: Diagram) -> Port:
    """Convert a document endpoint descriptor to a core Port."""
    if not isinstance(ep, dict):
        return Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER)
    side = PortSide.from_str(str(ep.get("side", "left")))
    if "activity_index" in ep:
        idx = _si(ep.get("activity_index"))
        if 0 <= idx < len(diag.activities):
            return Port(
                side=side,
                connection_type=ConnectionType.FUNCTION,
                activity_id=diag.activities[idx].id,
            )
    elif "activity_name" in ep:
        for a in diag.activities:
            if a.name == ep["activity_name"]:
                return Port(
                    side=side,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id=a.id,
                )
    return Port(side=side, connection_type=ConnectionType.BORDER)


def _side_name(side: PortSide) -> str:
    """Geometric side name used by the document format (left/right/top/bottom)."""
    return side.name.lower()


def _port_to_doc_endpoint(port: Port, diag: Diagram) -> dict[str, Any]:
    """Convert a core Port to a document endpoint descriptor."""
    if port.connection_type == ConnectionType.FUNCTION and port.activity_id:
        for i, a in enumerate(diag.activities):
            if a.id == port.activity_id:
                return {
                    "type": "activity",
                    "activity_index": i,
                    "side": _side_name(port.side),
                }
    return {"type": "border", "side": _side_name(port.side)}


def diagram_to_doc(
    diag: Diagram, expected: Any = None, line_width: float | None = None
) -> dict[str, Any]:
    """Map a core Diagram to the MCP document JSON format (single level).

    ``line_width`` is carried in the document so the renderer (and any
    export) draws arrows at the thickness the user chose.
    """
    activities = []
    for a in diag.activities:
        b = a.bounds
        activities.append(
            {
                "name": a.name,
                "node_number": a.node_number,
                "x": b.x,
                "y": b.y,
                "width": b.width,
                "height": b.height,
                "background_color": a.background_color,
                "foreground_color": a.foreground_color,
                "font_name": a.font_name,
                "font_size": a.font_size,
                "font_style": a.font_style,
                # Ramus' F_TYPE: what the box represents. Process rows are
                # drawn as ordinary IDEF0 boxes; external reference and data
                # store get their own outline and are never decomposed.
                "function_type": a.function_type.name.lower(),
                "decomposition_type": a.decomposition_type.name.lower(),
                "decomposition_id": a.decomposition_id,
            }
        )
    arrows = []
    for s in diag.segments:
        first = s.points[0] if s.points else None
        arrows.append(
            {
                "name": s.text or s.stream_name,
                "source": _port_to_doc_endpoint(s.start_port, diag),
                "target": _port_to_doc_endpoint(s.end_port, diag),
                "points": [p.to_list() for p in s.points],
                "start_type": s.start_port.connection_type.name.lower(),
                "end_type": s.end_port.connection_type.name.lower(),
                # Tunnel brackets are per end; the renderer needs the type
                # and the face it sits on to orient the brackets.
                "start_tunnel": s.start_port.tunnel_type.name.lower(),
                "end_tunnel": s.end_port.tunnel_type.name.lower(),
                # The stored field is not what Ramus draws: real files store 0
                # (= HARD) as the ordinary default. The renderer brackets an
                # end based on these.
                "start_tunnel_drawn": effective_tunnel_type(
                    diag, s, True
                ).name.lower(),
                "end_tunnel_drawn": effective_tunnel_type(
                    diag, s, False
                ).name.lower(),
                "start_side": _side_name(s.start_port.side),
                "end_side": _side_name(s.end_port.side),
                "color": s.color,
                "show_text": s.show_text,
                "show_tilda": s.show_tilda,
                "tilda_pos": s.tilda_pos,
                "font_name": s.font_name,
                "font_size": s.font_size,
                "font_style": s.font_style,
                "alternative_text": s.alternative_text,
                "text_alignment": s.text_alignment,
                "transparent_label": s.transparent_label,
                "text_x": (
                    s.text_bounds.x
                    if s.text_bounds is not None
                    else (first.x if first else 150.0)
                ),
                "text_y": (
                    s.text_bounds.y
                    if s.text_bounds is not None
                    else ((first.y - 16.0) if first else 90.0)
                ),
                "text_width": (
                    s.text_bounds.width if s.text_bounds is not None else 0.0
                ),
                "text_height": (
                    s.text_bounds.height if s.text_bounds is not None else 16.0
                ),
            }
        )
    doc: dict[str, Any] = {
        "decomposition_type": diag.decomposition_type.name.lower(),
        "model_name": diag.title or diag.node_index or "Model",
        "activities": activities,
        "arrows": arrows,
        "expected_boundary_streams": expected,
    }
    if line_width is not None:
        doc["line_width"] = float(line_width)
    return doc


# ---------------------------------------------------------------------------
# GUI helper contracts (ported from the tier1 feature 35-41 reference specs)
# ---------------------------------------------------------------------------


def snap_to_grid(value: float, grid: float = GRID) -> float:
    """Snap value to the nearest multiple of grid (default 3 pt)."""
    return round(value / grid) * grid


def _box_text_font(box: ActivityBox) -> QFont:
    """The font the box's name is set in (pixel size = logical units)."""
    return qfont(
        str(box.font_name),
        int(box.font_size),
        bold="bold" in str(box.font_style).lower(),
        italic="italic" in str(box.font_style).lower(),
    )


def text_min_width(box: ActivityBox) -> float:
    """Narrowest width that can hold the name: the longest word + margins."""
    fm = QFontMetrics(_box_text_font(box))
    longest = max(box.name.split(), key=len, default="")
    if not longest:
        return 2.0 * BOX_TEXT_MARGIN
    return float(fm.horizontalAdvance(longest)) + 2.0 * BOX_TEXT_MARGIN


def text_height_at(box: ActivityBox, width: float) -> float:
    """Height the box needs for its name wrapped at the given width.

    Measured at that exact width: computing it at the longest-word width
    while the box stayed wider wrapped the text into more lines and left
    dead space under it in every grown box.
    """
    fm = QFontMetrics(_box_text_font(box))
    wrap_flags = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
    text_h = fm.boundingRect(
        QRectF(
            0.0,
            0.0,
            max(1.0, width - 2.0 * BOX_TEXT_MARGIN),
            100000.0,
        ).toRect(),
        wrap_flags,
        box.name,
    ).height()
    # The interior is height - 2*margin; the renderer falls back to the full
    # interior when the node-code strip is too tight, so no strip is added.
    return float(text_h) + 2.0 * BOX_TEXT_MARGIN + 1.0


def fit_box_to_text(box: ActivityBox) -> FRectangle:
    """Bounds grown so the box name fits at the box's own font size.

    Only ever grows (never shrinks) and keeps the top-left corner, so the
    layout the user arranged is preserved. The height is measured at the
    final width, so a wide box grows only as tall as the text needs there.
    """
    width = max(box.bounds.width, text_min_width(box))
    height = max(box.bounds.height, text_height_at(box, width))
    return FRectangle(box.bounds.x, box.bounds.y, width, height)


def _face_at_point(
    p: Point, bounds: FRectangle, leg: Point | None
) -> PortSide | None:
    """The box face a point sits on; corners resolve by the leg's axis.

    Original files can end an arrow on a different edge than the border
    metadata claims (e.g. an endpoint on the TOP edge with a LEFT port
    side), so the geometry decides, not the metadata.

    At a CORNER the face is the one PERPENDICULAR to the leg: an arrow
    exiting rightward from the top-right corner is on the RIGHT face
    (it can slide vertically), not the TOP face (which would pin it
    during a vertical slide and insert an unwanted elbow).
    """
    tol = 1e-6
    leg_horizontal = leg is not None and math.isclose(leg.y, p.y, abs_tol=tol)
    on_top = (
        math.isclose(p.y, bounds.top, abs_tol=tol)
        and bounds.left - tol <= p.x <= bounds.right + tol
    )
    on_bottom = (
        math.isclose(p.y, bounds.bottom, abs_tol=tol)
        and bounds.left - tol <= p.x <= bounds.right + tol
    )
    on_left = (
        math.isclose(p.x, bounds.left, abs_tol=tol)
        and bounds.top - tol <= p.y <= bounds.bottom + tol
    )
    on_right = (
        math.isclose(p.x, bounds.right, abs_tol=tol)
        and bounds.top - tol <= p.y <= bounds.bottom + tol
    )
    # Corner resolution: a horizontal leg (arrow exits sideways) means a
    # VERTICAL face; a vertical leg means a HORIZONTAL face. The old code
    # returned TOP at the top-right corner even when the leg went right,
    # pinning the endpoint during vertical slides.
    if on_top and on_right:
        return PortSide.RIGHT if leg_horizontal else PortSide.TOP
    if on_top and on_left:
        return PortSide.LEFT if leg_horizontal else PortSide.TOP
    if on_bottom and on_right:
        return PortSide.RIGHT if leg_horizontal else PortSide.BOTTOM
    if on_bottom and on_left:
        return PortSide.LEFT if leg_horizontal else PortSide.BOTTOM
    # Single-edge cases (no ambiguity)
    if on_top:
        return PortSide.TOP
    if on_bottom:
        return PortSide.BOTTOM
    if on_left:
        return PortSide.LEFT
    if on_right:
        return PortSide.RIGHT
    return None


def _face_fraction(value: float, origin: float, extent: float) -> float:
    """Position of ``value`` along a face, as a fraction of that face."""
    if extent <= 0.0:
        return 0.5
    return max(0.0, min(1.0, (value - origin) / extent))


def reattach_points_for_bounds(
    seg: ArrowSegment,
    activity_id: str,
    old_bounds: FRectangle,
    new_bounds: FRectangle,
) -> list[Point]:
    """A copy of seg.points with the activity-attached endpoints carried
    from the old bounds onto the new bounds.

    The face is detected geometrically from the OLD bounds (which edge the
    endpoint lies on), the pin keeps its FRACTIONAL position along that face,
    and the adjacent leg keeps its original axis. Any knock-on diagonal is
    repaired with ensure_manhattan, so the polyline is always strictly
    orthogonal. Endpoints that still sit on the new face are left untouched.

    The fraction is what ``IDEF0Object.setAddedSectorPosWC`` preserves:
    ``t = newTop + newHeight * (y - oldTop) / oldHeight``. Clamping the
    absolute old coordinate instead collapsed every pin onto whichever edge
    the box moved past - moving a block up past its inputs piled them all
    onto the bottom face.
    """
    pts = [Point(p.x, p.y) for p in seg.points]
    if not pts:
        return pts
    moved = False
    for port, idx, nbr in (
        (seg.start_port, 0, 1 if len(pts) > 1 else None),
        (seg.end_port, len(pts) - 1, len(pts) - 2 if len(pts) > 1 else None),
    ):
        if port.connection_type != ConnectionType.FUNCTION:
            continue
        if port.activity_id != activity_id:
            continue
        old = pts[idx]
        leg = pts[nbr] if nbr is not None else None
        face = _face_at_point(old, old_bounds, leg)
        if face is None:
            face = port.side  # detached point: trust the metadata
        if face in (PortSide.LEFT, PortSide.RIGHT):
            x = new_bounds.left if face == PortSide.LEFT else new_bounds.right
            frac = _face_fraction(old.y, old_bounds.top, old_bounds.height)
            new_pt = Point(x, new_bounds.top + frac * new_bounds.height)
        else:
            y = new_bounds.top if face == PortSide.TOP else new_bounds.bottom
            frac = _face_fraction(old.x, old_bounds.left, old_bounds.width)
            new_pt = Point(new_bounds.left + frac * new_bounds.width, y)
        if math.isclose(new_pt.x, old.x, abs_tol=1e-6) and math.isclose(
            new_pt.y, old.y, abs_tol=1e-6
        ):
            continue  # still on the face: nothing to move
        pts[idx] = new_pt
        moved = True
        if nbr is None:
            continue
        # Keep the last leg on its original axis so the approach direction
        # is preserved; ensure_manhattan repairs the leg beyond the neighbor.
        if leg is not None and math.isclose(leg.x, old.x, abs_tol=1e-6):
            pts[nbr] = Point(new_pt.x, pts[nbr].y)  # vertical leg stays vertical
        elif leg is not None and math.isclose(leg.y, old.y, abs_tol=1e-6):
            pts[nbr] = Point(pts[nbr].x, new_pt.y)  # horizontal stays horizontal
    if moved:
        pts = ensure_manhattan(pts)
        pts = prune_collinear_points(pts)
    return pts


def clamp_box_dimensions(
    w: float, h: float, min_w: float = MIN_BOX_W, min_h: float = MIN_BOX_H
) -> tuple[float, float]:
    """Clamp activity box resizing to IDEF0 minimum dimensions."""
    return max(w, min_w), max(h, min_h)


def compute_resize_handles(b: FRectangle) -> dict[str, Point]:
    """Coordinates of all 8 standard perimeter resize handles."""
    return {
        "NW": Point(b.x, b.y),
        "N": Point(b.x + b.width / 2.0, b.y),
        "NE": Point(b.right, b.y),
        "E": Point(b.right, b.y + b.height / 2.0),
        "SE": Point(b.right, b.bottom),
        "S": Point(b.x + b.width / 2.0, b.bottom),
        "SW": Point(b.x, b.bottom),
        "W": Point(b.x, b.y + b.height / 2.0),
    }


def _side_trapezoid(b: FRectangle, side: PortSide) -> list[Point]:
    """The trapezoid Ramus fills over a face (IDEF0Object.getTrianglePath).

    ``min`` is half the box's shorter side, so the inner edge sits a quarter
    of the shorter side in from the outer one.
    """
    inset = min(b.width, b.height) / 2.0
    if side is PortSide.LEFT:
        return [
            Point(b.left, b.top),
            Point(b.left, b.bottom),
            Point(b.left + inset, b.bottom - inset),
            Point(b.left + inset, b.top + inset),
        ]
    if side is PortSide.TOP:
        return [
            Point(b.left, b.top),
            Point(b.right, b.top),
            Point(b.right - inset, b.top + inset),
            Point(b.left + inset, b.top + inset),
        ]
    if side is PortSide.BOTTOM:
        return [
            Point(b.left, b.bottom),
            Point(b.right, b.bottom),
            Point(b.right - inset, b.bottom - inset),
            Point(b.left + inset, b.bottom - inset),
        ]
    return [
        Point(b.right, b.top),
        Point(b.right, b.bottom),
        Point(b.right - inset, b.bottom - inset),
        Point(b.right - inset, b.top + inset),
    ]


def compute_port_hotspots(b: FRectangle) -> dict[PortSide, Point]:
    """Center coordinates of the 4 ICOM port connection faces."""
    return {
        PortSide.RIGHT: Point(b.right, b.y + b.height / 2.0),
        PortSide.BOTTOM: Point(b.x + b.width / 2.0, b.bottom),
        PortSide.LEFT: Point(b.x, b.y + b.height / 2.0),
        PortSide.TOP: Point(b.x + b.width / 2.0, b.y),
    }


def project_onto_face(p: Point, b: FRectangle, side: PortSide) -> Point:
    """Project a point onto the given face of a box, clamped to the face.

    In the original Ramus, the arrow's attachment point is wherever you
    drop it along the face — not the face centre. Every creation path here
    used compute_port_hotspots (the centre), so arrows were always glued to
    the middle of the box and couldn't be positioned to avoid obstacles.
    """
    if side == PortSide.TOP:
        return Point(min(max(p.x, b.left), b.right), b.top)
    if side == PortSide.BOTTOM:
        return Point(min(max(p.x, b.left), b.right), b.bottom)
    if side == PortSide.LEFT:
        return Point(b.left, min(max(p.y, b.top), b.bottom))
    return Point(b.right, min(max(p.y, b.top), b.bottom))


def find_nearest_port_hotspot(
    pt: Point, b: FRectangle, max_radius: float = HOTSPOT_RADIUS
) -> tuple[PortSide, Point] | None:
    """Closest port hotspot within max_radius, or None."""
    hotspots = compute_port_hotspots(b)
    best_side: PortSide | None = None
    best_dist = float("inf")
    best_pt = Point(0.0, 0.0)
    for side, hpt in hotspots.items():
        d = pt.distance_to(hpt)
        if d < best_dist:
            best_dist = d
            best_side = side
            best_pt = hpt
    if best_dist <= max_radius and best_side is not None:
        return best_side, best_pt
    return None


# ---------------------------------------------------------------------------
# Command pattern (ported from the tier1 feature 40 reference spec)
# ---------------------------------------------------------------------------


class GUICommand:
    """Abstract undoable command."""

    def execute(self) -> None:
        pass

    def undo(self) -> None:
        pass

    def redo(self) -> None:
        self.execute()


class CompositeCommand(GUICommand):
    """Apply several commands as ONE undo step (no partial undo)."""

    def __init__(self, commands: list[GUICommand]) -> None:
        self.commands = list(commands)

    def execute(self) -> None:
        for cmd in self.commands:
            cmd.execute()

    def undo(self) -> None:
        for cmd in reversed(self.commands):
            cmd.undo()

    def redo(self) -> None:
        for cmd in self.commands:
            cmd.redo()


class AddBoxCommand(GUICommand):
    def __init__(self, diag: Diagram, box: ActivityBox) -> None:
        self.diag = diag
        self.box = box

    def execute(self) -> None:
        self.diag.add_activity(self.box)

    def undo(self) -> None:
        self.diag.remove_activity(self.box.id)


class MoveBoxCommand(GUICommand):
    """Move a box; connected arrows ride along (their endpoints re-attach to
    the new faces and the adjacent legs stretch), and undo restores both."""

    def __init__(
        self, diag: Diagram, box: ActivityBox, new_x: float, new_y: float
    ) -> None:
        self.box = box
        self.old = (box.bounds.x, box.bounds.y)
        self.new = (new_x, new_y)
        self.segments = diag.activity_segments(box.id)
        self.old_points = {
            s.id: [Point(p.x, p.y) for p in s.points] for s in self.segments
        }

    def execute(self) -> None:
        b = self.box.bounds
        old_bounds = FRectangle(self.old[0], self.old[1], b.width, b.height)
        new_bounds = FRectangle(self.new[0], self.new[1], b.width, b.height)
        self.box.bounds = new_bounds
        for seg in self.segments:
            seg.points = reattach_points_for_bounds(
                seg, self.box.id, old_bounds, new_bounds
            )

    def undo(self) -> None:
        b = self.box.bounds
        self.box.bounds = FRectangle(self.old[0], self.old[1], b.width, b.height)
        for seg in self.segments:
            old = self.old_points.get(seg.id)
            if old is not None:
                seg.points = [Point(p.x, p.y) for p in old]


class ResizeBoxCommand(GUICommand):
    """Resize a box; connected arrows ride along, and undo restores both."""

    def __init__(self, diag: Diagram, box: ActivityBox, new_bounds: FRectangle) -> None:
        self.box = box
        self.old = box.bounds
        self.new = new_bounds
        self.segments = diag.activity_segments(box.id)
        self.old_points = {
            s.id: [Point(p.x, p.y) for p in s.points] for s in self.segments
        }

    def execute(self) -> None:
        self.box.bounds = self.new
        for seg in self.segments:
            seg.points = reattach_points_for_bounds(
                seg, self.box.id, self.old, self.new
            )

    def undo(self) -> None:
        self.box.bounds = self.old
        for seg in self.segments:
            old = self.old_points.get(seg.id)
            if old is not None:
                seg.points = [Point(p.x, p.y) for p in old]


class DeleteActivityCommand(GUICommand):
    """Deletes an activity box together with its connected arrow segments."""

    def __init__(self, diag: Diagram, box: ActivityBox) -> None:
        self.diag = diag
        self.box = box
        self.segments = list(diag.activity_segments(box.id))

    def execute(self) -> None:
        for seg in self.segments:
            self.diag.remove_segment(seg.id)
        self.diag.remove_activity(self.box.id)

    def undo(self) -> None:
        self.diag.add_activity(self.box)
        for seg in self.segments:
            self.diag.add_segment(seg)


class AddArrowCommand(GUICommand):
    def __init__(self, diag: Diagram, segment: ArrowSegment) -> None:
        self.diag = diag
        self.segment = segment

    def execute(self) -> None:
        self.diag.add_segment(self.segment)

    def undo(self) -> None:
        self.diag.remove_segment(self.segment.id)


class DeleteArrowCommand(GUICommand):
    def __init__(self, diag: Diagram, segment: ArrowSegment) -> None:
        self.diag = diag
        self.segment = segment

    def execute(self) -> None:
        self.diag.remove_segment(self.segment.id)

    def undo(self) -> None:
        self.diag.add_segment(self.segment)


class LabelBoundsCommand(GUICommand):
    """Move or resize an arrow label's bounds rect (one undoable change)."""

    def __init__(self, segment: ArrowSegment, new_bounds: FRectangle) -> None:
        self.segment = segment
        self.old = segment.text_bounds
        self.new = new_bounds

    def execute(self) -> None:
        self.segment.text_bounds = self.new

    def undo(self) -> None:
        self.segment.text_bounds = self.old


def straight_arrow_label_delta(
    old_points: list[Point], new_points: list[Point]
) -> tuple[float, float] | None:
    """How far a straight arrow moved, or None when it is not straight.

    Ramus moves the label together with the arrow while the arrow has no
    breaks; once it is bent the label stays where the user put it. "Straight"
    means two points that both shifted by the same vector.
    """
    if len(old_points) != 2 or len(new_points) != 2:
        return None
    delta_x = new_points[0].x - old_points[0].x
    delta_y = new_points[0].y - old_points[0].y
    if math.isclose(delta_x, 0.0) and math.isclose(delta_y, 0.0):
        return None
    for old, new in zip(old_points, new_points, strict=True):
        if not (
            math.isclose(new.x - old.x, delta_x)
            and math.isclose(new.y - old.y, delta_y)
        ):
            return None
    return (delta_x, delta_y)


class ArrowPointsCommand(GUICommand):
    """Replace an arrow's polyline (move a waypoint / add a break).

    ``label_delta`` translates the label by the same vector; it is passed for
    straight arrows, whose label follows the shaft.
    """

    def __init__(
        self,
        segment: ArrowSegment,
        new_points: list[Point],
        label_delta: tuple[float, float] | None = None,
    ) -> None:
        self.segment = segment
        self.old = list(segment.points)
        self.new = list(new_points)
        self.old_bounds = segment.text_bounds
        self.label_delta = label_delta
        if label_delta is not None and segment.text_bounds is not None:
            bounds = segment.text_bounds
            self.new_bounds = FRectangle(
                bounds.x + label_delta[0],
                bounds.y + label_delta[1],
                bounds.width,
                bounds.height,
            )
        else:
            self.new_bounds = self.old_bounds

    def execute(self) -> None:
        self.segment.points = list(self.new)
        if self.label_delta is not None:
            self.segment.text_bounds = self.new_bounds

    def undo(self) -> None:
        self.segment.points = list(self.old)
        if self.label_delta is not None:
            self.segment.text_bounds = self.old_bounds


class ArrowReattachCommand(GUICommand):
    """Re-attach one end of an arrow to a new port and re-route its polyline.

    When the old end sat on a junction crosspoint, the segment is removed
    from that crosspoint's connection list (and restored on undo)."""

    def __init__(
        self,
        segment: ArrowSegment,
        old_start: Port,
        old_end: Port,
        old_points: list[Point],
        new_start: Port,
        new_end: Port,
        new_points: list[Point],
        old_crosspoint: Crosspoint | None = None,
        old_cp_is_in: bool = False,
    ) -> None:
        self.segment = segment
        self.old = (old_start, old_end, list(old_points))
        self.new = (new_start, new_end, list(new_points))
        self.old_crosspoint = old_crosspoint
        self.old_cp_is_in = old_cp_is_in

    def _apply(self, start_port: Port, end_port: Port, points: list[Point]) -> None:
        self.segment.start_port = start_port
        self.segment.end_port = end_port
        self.segment.points = list(points)

    def _unlink_crosspoint(self) -> None:
        if self.old_crosspoint is None:
            return
        ids = (
            self.old_crosspoint.in_segment_ids
            if self.old_cp_is_in
            else self.old_crosspoint.out_segment_ids
        )
        if self.segment.id in ids:
            ids.remove(self.segment.id)

    def _relink_crosspoint(self) -> None:
        if self.old_crosspoint is None:
            return
        ids = (
            self.old_crosspoint.in_segment_ids
            if self.old_cp_is_in
            else self.old_crosspoint.out_segment_ids
        )
        if self.segment.id not in ids:
            ids.append(self.segment.id)

    def execute(self) -> None:
        self._unlink_crosspoint()
        start_port, end_port, points = self.new
        self._apply(start_port, end_port, points)

    def undo(self) -> None:
        start_port, end_port, points = self.old
        self._apply(start_port, end_port, points)
        self._relink_crosspoint()


class ActivityPropertiesCommand(GUICommand):
    """Apply a batch of activity property edits as one undo step."""

    FIELDS = (
        "name",
        "node_number",
        "background_color",
        "foreground_color",
        "font_name",
        "font_size",
        "font_style",
        "function_type",
        "decomposition_type",
        "status",
        "owner_id",
    )

    def __init__(
        self, box: ActivityBox, old_values: dict[str, Any], new_values: dict[str, Any]
    ) -> None:
        self.box = box
        self.old = {f: old_values[f] for f in self.FIELDS}
        self.new = {f: new_values[f] for f in self.FIELDS}

    def _apply(self, values: dict[str, Any]) -> None:
        self.box.name = values["name"]
        self.box.node_number = values["node_number"]
        self.box.background_color = values["background_color"]
        self.box.foreground_color = values["foreground_color"]
        self.box.font_name = values["font_name"]
        self.box.font_size = values["font_size"]
        self.box.font_style = values["font_style"]
        self.box.function_type = values["function_type"]
        self.box.decomposition_type = values["decomposition_type"]
        self.box.status = values["status"]
        self.box.owner_id = values["owner_id"]

    def execute(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class ArrowPropertiesCommand(GUICommand):
    """Apply a batch of arrow property edits as one undo step."""

    FIELDS = (
        "text",
        "stream_name",
        "show_text",
        "show_tilda",
        "tilda_pos",
        "start_tunnel",
        "end_tunnel",
        "color",
        "stroke_style",
        "text_bounds",
        "font_name",
        "font_size",
        "font_style",
        "alternative_text",
        "text_alignment",
        "transparent_label",
    )

    def __init__(
        self,
        segment: ArrowSegment,
        old_values: dict[str, Any],
        new_values: dict[str, Any],
    ) -> None:
        self.segment = segment
        self.old = {f: old_values[f] for f in self.FIELDS}
        self.new = {f: new_values[f] for f in self.FIELDS}

    def _apply(self, values: dict[str, Any]) -> None:
        self.segment.text = values["text"]
        self.segment.stream_name = values["stream_name"]
        self.segment.show_text = values["show_text"]
        self.segment.show_tilda = values["show_tilda"]
        self.segment.tilda_pos = values["tilda_pos"]
        self.segment.start_tunnel = values["start_tunnel"]
        self.segment.end_tunnel = values["end_tunnel"]
        self.segment.color = values["color"]
        self.segment.stroke_style = values["stroke_style"]
        self.segment.text_bounds = values["text_bounds"]
        self.segment.font_name = values["font_name"]
        self.segment.font_size = values["font_size"]
        self.segment.font_style = values["font_style"]
        self.segment.alternative_text = values["alternative_text"]
        self.segment.text_alignment = values["text_alignment"]
        self.segment.transparent_label = values["transparent_label"]

    def execute(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class AutoscaleBlocksCommand(GUICommand):
    """Grow a set of activity boxes so their names fit at their font size;
    connected arrows ride along, and undo restores both."""

    def __init__(self, diag: Diagram, boxes: list[ActivityBox]) -> None:
        self.diag = diag
        self.boxes = list(boxes)
        self.old = [b.bounds for b in self.boxes]
        self.new = [fit_box_to_text(b) for b in self.boxes]
        self.segment_snapshots: list[tuple[ArrowSegment, list[Point]]] = []
        seen: set[str] = set()
        for b in self.boxes:
            for seg in diag.activity_segments(b.id):
                if seg.id not in seen:
                    seen.add(seg.id)
                    self.segment_snapshots.append(
                        (seg, [Point(p.x, p.y) for p in seg.points])
                    )

    def execute(self) -> None:
        for box, bounds in zip(self.boxes, self.new, strict=True):
            box.bounds = bounds
        for box, old_b, new_b in zip(self.boxes, self.old, self.new, strict=True):
            for seg in self.diag.activity_segments(box.id):
                seg.points = reattach_points_for_bounds(
                    seg, box.id, old_b, new_b
                )

    def undo(self) -> None:
        for box, bounds in zip(self.boxes, self.old, strict=True):
            box.bounds = bounds
        for seg, old in self.segment_snapshots:
            seg.points = [Point(p.x, p.y) for p in old]


def _project_onto_segment(p: Point, a: Point, b: Point) -> Point:
    """Closest point to p on the segment a-b."""
    dx, dy = b.x - a.x, b.y - a.y
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        return Point(a.x, a.y)
    t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / length_sq
    t = max(0.0, min(1.0, t))
    return Point(a.x + t * dx, a.y + t * dy)


def split_polyline_at(
    points: list[Point], at: Point, tol: float = HIT_TOLERANCE
) -> tuple[list[Point], list[Point]] | None:
    """Split a polyline at a point lying on one of its segments.

    Returns (first_half, second_half) where both share the split point, or
    None when `at` is not on the polyline (legacy PaintSector.splitSector).
    """
    for i in range(len(points) - 1):
        a, b = points[i], points[i + 1]
        if _dist_to_segment(at.x, at.y, a.x, a.y, b.x, b.y) > tol:
            continue
        split = _project_onto_segment(at, a, b)
        first = [Point(p.x, p.y) for p in points[: i + 1]] + [split]
        second = [Point(split.x, split.y)] + [
            Point(p.x, p.y) for p in points[i + 1 :]
        ]
        return first, second
    return None


def _travel_side(points: list[Point], at_end: bool) -> PortSide:
    """Side implied by the direction of travel at one end of a polyline."""
    if len(points) < 2:
        return PortSide.LEFT if at_end else PortSide.RIGHT
    a, b = (points[-2], points[-1]) if at_end else (points[0], points[1])
    if abs(b.x - a.x) >= abs(b.y - a.y):
        return PortSide.RIGHT if b.x >= a.x else PortSide.LEFT
    return PortSide.BOTTOM if b.y >= a.y else PortSide.TOP


class DetachEndpointCommand(GUICommand):
    """Detach one or both arrow ends from their activity box.

    The detached end does NOT jump to the sheet edge: it retracts along its
    own leg by DETACH_STUB_LENGTH, so the arrow simply becomes shorter and
    ends just outside the block - far enough to clear the block's port
    hotspots (so new arrows can still be spawned from them).

    The port becomes BORDER (the metamodel has no unattached ports); its side
    records which way the dangling end faces, so the flow direction and the
    arrowhead stay correct. Undoable.
    """

    def __init__(self, diag: Diagram, seg: ArrowSegment, which: str) -> None:
        self.diag = diag
        self.seg = seg
        self.which = which  # "start" | "end" | "both"
        self.old_start = seg.start_port
        self.old_end = seg.end_port
        self.old_points = list(seg.points)
        self.new_start, self.new_end, self.new_points = self._detached()

    @staticmethod
    def _axis_step(dx: float, dy: float, length: float) -> tuple[float, float, PortSide]:
        """Unit step along the dominant axis, plus the side it points at."""
        if abs(dx) >= abs(dy):
            sign = 1.0 if dx >= 0 else -1.0
            return (sign * length, 0.0, PortSide.RIGHT if sign > 0 else PortSide.LEFT)
        sign = 1.0 if dy >= 0 else -1.0
        return (0.0, sign * length, PortSide.BOTTOM if sign > 0 else PortSide.TOP)

    def _retract_start(self, pts: list[Point]) -> Port:
        p0, p1 = pts[0], pts[1]
        dx, dy = p1.x - p0.x, p1.y - p0.y
        leg = abs(dx) + abs(dy)
        step = min(DETACH_STUB_LENGTH, max(leg - 1.0, 0.0))
        # The arrow leaves p0 towards p1, so retracting moves p0 forwards.
        sx, sy, side = self._axis_step(dx, dy, step)
        pts[0] = Point(p0.x + sx, p0.y + sy)
        # The dangling start faces backwards, away from the arrow body.
        return Port(side=side.opposite, connection_type=ConnectionType.BORDER)

    def _retract_end(self, pts: list[Point]) -> Port:
        pn, prev = pts[-1], pts[-2]
        dx, dy = pn.x - prev.x, pn.y - prev.y
        leg = abs(dx) + abs(dy)
        step = min(DETACH_STUB_LENGTH, max(leg - 1.0, 0.0))
        # The arrow arrives at pn travelling (dx, dy), so retracting moves it
        # backwards along that direction.
        sx, sy, side = self._axis_step(dx, dy, step)
        pts[-1] = Point(pn.x - sx, pn.y - sy)
        # The dangling end faces forwards, the way the arrow was travelling.
        return Port(side=side, connection_type=ConnectionType.BORDER)

    def _detached(self) -> tuple[Port, Port, list[Point]]:
        pts = [Point(p.x, p.y) for p in self.old_points]
        start, end = self.old_start, self.old_end
        if len(pts) < 2:
            return start, end, pts
        if (
            self.which in ("start", "both")
            and start.connection_type == ConnectionType.FUNCTION
        ):
            start = self._retract_start(pts)
        if (
            self.which in ("end", "both")
            and end.connection_type == ConnectionType.FUNCTION
        ):
            end = self._retract_end(pts)
        return start, end, prune_collinear_points(pts)

    def execute(self) -> None:
        self.seg.start_port = self.new_start
        self.seg.end_port = self.new_end
        self.seg.points = list(self.new_points)

    def undo(self) -> None:
        self.seg.start_port = self.old_start
        self.seg.end_port = self.old_end
        self.seg.points = list(self.old_points)


class CreateJunctionCommand(GUICommand):
    """Join two arrows at a junction (crosspoint) on a shaft.

    Mirrors the original's SectorRefactor.createMiss "point on another
    sector" path: the target shaft is split at the drop point, a crosspoint
    is created there, the second half becomes a new segment, and the moving
    arrow's endpoint is rewired to the junction. A crosspoint with two
    incoming segments is a join (ONE_OUT); two outgoing is a fork (ONE_IN).
    """

    def __init__(
        self,
        diag: Diagram,
        moving_seg: ArrowSegment,
        moving_end: str,
        target_seg: ArrowSegment,
        at: Point,
        new_seg_id: str,
        cp_id: str,
        add_moving: bool = False,
    ) -> None:
        self.diag = diag
        self.moving_seg = moving_seg
        self.moving_end = moving_end
        self.target_seg = target_seg
        self.at = Point(at.x, at.y)
        self.new_seg_id = new_seg_id
        self.cp_id = cp_id
        self.add_moving = add_moving

        self.old_moving_points = [Point(p.x, p.y) for p in moving_seg.points]
        self.old_moving_start = moving_seg.start_port
        self.old_moving_end = moving_seg.end_port
        self.old_target_points = [Point(p.x, p.y) for p in target_seg.points]
        self.old_target_end = target_seg.end_port
        self.split = split_polyline_at(target_seg.points, self.at)
        self.second_half: ArrowSegment | None = None
        self.crosspoint: Crosspoint | None = None

    def execute(self) -> None:
        if self.split is None:
            return
        first, second = self.split
        cp = Crosspoint(id=self.cp_id, type=CrosspointType.ONE_IN)
        self.crosspoint = cp

        # The target's first half now ends at the junction (flows IN).
        self.target_seg.points = first
        self.target_seg.end_port = Port(
            side=_travel_side(first, at_end=True),
            connection_type=ConnectionType.SPOT,
            crosspoint_id=cp.id,
        )

        # The second half leaves the junction (flows OUT). It keeps the
        # target's stream and styling but carries no label of its own.
        second_seg = ArrowSegment(
            id=self.new_seg_id,
            stream_id=self.target_seg.stream_id,
            stream_name=self.target_seg.stream_name,
            start_port=Port(
                side=_travel_side(second, at_end=False),
                connection_type=ConnectionType.SPOT,
                crosspoint_id=cp.id,
            ),
            end_port=self.old_target_end,
            points=second,
            show_text=False,
            text=self.target_seg.text,
            text_bounds=None,
            show_tilda=self.target_seg.show_tilda,
            tilda_pos=self.target_seg.tilda_pos,
            stroke_style=self.target_seg.stroke_style,
            color=self.target_seg.color,
            font_name=self.target_seg.font_name,
            font_size=self.target_seg.font_size,
            font_style=self.target_seg.font_style,
        )
        self.second_half = second_seg
        self.diag.add_segment(second_seg)
        cp.in_segment_ids.append(self.target_seg.id)
        cp.out_segment_ids.append(second_seg.id)

        # Rewire the moving arrow's end onto the junction.
        pts = [Point(p.x, p.y) for p in self.moving_seg.points]
        if self.moving_end == "end":
            if pts:
                pts[-1] = Point(self.at.x, self.at.y)
            pts = ensure_manhattan(pts)
            self.moving_seg.end_port = Port(
                side=_travel_side(pts, at_end=True),
                connection_type=ConnectionType.SPOT,
                crosspoint_id=cp.id,
            )
            cp.in_segment_ids.append(self.moving_seg.id)
        else:
            if pts:
                pts[0] = Point(self.at.x, self.at.y)
            pts = ensure_manhattan(pts)
            self.moving_seg.start_port = Port(
                side=_travel_side(pts, at_end=False),
                connection_type=ConnectionType.SPOT,
                crosspoint_id=cp.id,
            )
            cp.out_segment_ids.append(self.moving_seg.id)
        self.moving_seg.points = prune_collinear_points(pts)

        if self.add_moving:
            self.diag.add_segment(self.moving_seg)

        cp.type = (
            CrosspointType.ONE_OUT
            if len(cp.in_segment_ids) > 1
            else CrosspointType.ONE_IN
        )
        self.diag.add_crosspoint(cp)

    def undo(self) -> None:
        if self.crosspoint is not None:
            self.diag.remove_crosspoint(self.crosspoint.id)
        if self.add_moving and self.diag.find_segment(self.moving_seg.id):
            self.diag.remove_segment(self.moving_seg.id)
        if self.second_half is not None:
            self.diag.remove_segment(self.second_half.id)
        self.target_seg.points = [
            Point(p.x, p.y) for p in self.old_target_points
        ]
        self.target_seg.end_port = self.old_target_end
        self.moving_seg.points = [
            Point(p.x, p.y) for p in self.old_moving_points
        ]
        self.moving_seg.start_port = self.old_moving_start
        self.moving_seg.end_port = self.old_moving_end


class UndecomposeCommand(GUICommand):
    """Remove a level, keeping its parent box (Ramus' "delete level")."""

    def __init__(self, parent: Diagram, child: Diagram, box: ActivityBox) -> None:
        self.parent = parent
        self.child = child
        self.box = box

    def execute(self) -> None:
        if self.child in self.parent.child_diagrams:
            self.parent.child_diagrams.remove(self.child)
        self.box.decomposition_id = None

    def undo(self) -> None:
        if self.child not in self.parent.child_diagrams:
            self.parent.child_diagrams.append(self.child)
        self.box.decomposition_id = self.child.id


class SetLevelTypeCommand(GUICommand):
    """Change the notation of a level (IDEF0 / DFD / DFDS) as one undo step."""

    def __init__(self, diagram: Diagram, box: ActivityBox | None, value: Any) -> None:
        self.diagram = diagram
        self.box = box
        self.old_diagram = diagram.decomposition_type
        self.old_box = box.decomposition_type if box is not None else None
        self.new = value

    def execute(self) -> None:
        self.diagram.decomposition_type = self.new
        if self.box is not None:
            self.box.decomposition_type = self.new

    def undo(self) -> None:
        self.diagram.decomposition_type = self.old_diagram
        if self.box is not None and self.old_box is not None:
            self.box.decomposition_type = self.old_box


class DecomposeCommand(GUICommand):
    """Link a new level to its function, and record the level's notation.

    The notation belongs to the decomposed function (Ramus applies it with
    ``function.setDecompositionType`` just before the level is created), so it
    is part of this command: one undo removes the level *and* restores the
    notation the box had before the prompt.
    """

    def __init__(
        self,
        parent: Diagram,
        child: Diagram,
        box: ActivityBox,
        decomposition_type: DiagramType | None = None,
    ) -> None:
        self.parent = parent
        self.child = child
        self.box = box
        self.old_type = box.decomposition_type
        self.old_child_type = child.decomposition_type
        self.new_type = decomposition_type or box.decomposition_type

    def execute(self) -> None:
        self.box.decomposition_type = self.new_type
        self.child.decomposition_type = self.new_type
        self.parent.add_child_diagram(self.child)
        self.box.decomposition_id = self.child.id

    def undo(self) -> None:
        self.parent.child_diagrams = [
            c for c in self.parent.child_diagrams if c.id != self.child.id
        ]
        self.box.decomposition_id = None
        self.box.decomposition_type = self.old_type
        self.child.decomposition_type = self.old_child_type


class GUIUndoStack:
    """Command history with undo/redo stacks."""

    def __init__(self) -> None:
        self._undo_stack: list[GUICommand] = []
        self._redo_stack: list[GUICommand] = []

    def push(self, cmd: GUICommand) -> None:
        cmd.execute()
        self._undo_stack.append(cmd)
        self._redo_stack.clear()

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        cmd = self._undo_stack.pop()
        cmd.undo()
        self._redo_stack.append(cmd)
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        cmd = self._redo_stack.pop()
        cmd.redo()
        self._undo_stack.append(cmd)
        return True

    @property
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0


# ---------------------------------------------------------------------------
# Diagnostics (ported from the tier1 feature 41 reference spec)
# ---------------------------------------------------------------------------


class DiagnosticReport:
    def __init__(self, issues: list[dict[str, Any]]) -> None:
        self.issues = issues

    @property
    def is_valid(self) -> bool:
        return not any(i["severity"] == "ERROR" for i in self.issues)

    @property
    def errors(self) -> list[dict[str, Any]]:
        return [i for i in self.issues if i["severity"] == "ERROR"]

    @property
    def warnings(self) -> list[dict[str, Any]]:
        return [i for i in self.issues if i["severity"] == "WARNING"]


class DiagnosticEngine:
    """Evaluates FIPS 183 and ICOM diagnostic rules on diagrams."""

    @staticmethod
    def validate(
        diagram: Diagram, parent_diagram: Diagram | None = None
    ) -> DiagnosticReport:
        issues: list[dict[str, Any]] = []

        # FIPS 183 and ICOM are IDEF0 rules: a DFD/DFDS level has no ICOM
        # sides and no 3-6 box rule, so validating it that way produced
        # nothing but false alarms. Report the fact instead.
        if diagram.decomposition_type is not DiagramType.IDEF0:
            issues.append(
                {
                    "code": "NOT_IDEF0_LEVEL",
                    "severity": "INFO",
                    "message": (
                        f"{diagram.decomposition_type.label} level: FIPS 183 and "
                        "ICOM rules do not apply"
                    ),
                }
            )
            return DiagnosticReport(issues)

        if diagram.node_index != "A-0":
            count = len(diagram.activities)
            if count < 3 or count > 6:
                issues.append(
                    {
                        "code": "FIPS183_BOX_COUNT_RANGE",
                        "severity": "WARNING",
                        "message": f"Activity count {count} is outside FIPS 183 "
                        "recommended range (3-6)",
                    }
                )

        for box in diagram.activities:
            has_ctrl = any(
                s.end_port.activity_id == box.id
                and s.end_port.side == PortSide.TOP
                for s in diagram.segments
            )
            has_out = any(
                s.start_port.activity_id == box.id
                and s.start_port.side == PortSide.RIGHT
                for s in diagram.segments
            )
            if not has_ctrl:
                issues.append(
                    {
                        "code": "ICOM_CONTROL_MISSING",
                        "severity": "ERROR",
                        "message": f"Activity {box.id} lacks mandatory "
                        "Control (Top) input arrow",
                        "activity_id": box.id,
                    }
                )
            if not has_out:
                issues.append(
                    {
                        "code": "ICOM_OUTPUT_MISSING",
                        "severity": "ERROR",
                        "message": f"Activity {box.id} lacks mandatory "
                        "Output (Right) arrow",
                        "activity_id": box.id,
                    }
                )

        if parent_diagram is not None:
            rep = validate_icom_balance(parent_diagram, diagram)
            if not rep.is_balanced:
                issues.append(
                    {
                        "code": "ICOM_BALANCE_MISMATCH",
                        "severity": "ERROR",
                        "message": "Child decomposition does not match parent "
                        "ICOM streams",
                        "missing": rep.missing_on_decomposition,
                        "phantom": rep.phantom_on_decomposition,
                    }
                )

        return DiagnosticReport(issues)


# ---------------------------------------------------------------------------
# Editor canvas
# ---------------------------------------------------------------------------

_HANDLE_ANCHORS: dict[str, str] = {
    "NW": "SE",
    "N": "S",
    "NE": "SW",
    "E": "W",
    "SE": "NW",
    "S": "N",
    "SW": "NE",
    "W": "E",
}


class EditorCanvas(QWidget):
    """Interactive canvas over the active core Diagram.

    Interaction states: idle | move | resize | arrow | label_move |
    label_resize | waypoint_drag | shaft_drag (Ctrl+drag inserts a break) |
    shaft_move (default drag slides the grabbed segment) | endpoint_drag
    (drag a tip handle of the selected arrow to re-attach it) | border_arrow.
    Changes are applied on mouse release by pushing commands onto the
    window's undo stack; drags show a ghost preview.
    """

    def __init__(self, window: EditorWindow, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._win = window
        self.setMinimumSize(400, 300)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._state = "idle"
        self._move: tuple[str, float, float, float, float] | None = None
        self._resize: tuple[str, str, FRectangle, float, float] | None = None
        self._arrow_src: tuple[str, PortSide, Point] | None = None
        # Sticky arrow source: a plain click on a port hotspot starts arrow
        # drawing and the next click completes it (the original's
        # START_POINT_ADDING -> END_POINT_ADDING flow).
        self._pending_arrow: tuple[str, PortSide, Point] | None = None
        self._arrow_cur: Point = Point(0.0, 0.0)
        self._ghost_bounds: FRectangle | None = None
        self._label_move: tuple[str, FRectangle, float, float] | None = None
        self._label_resize: tuple[str, FRectangle] | None = None
        self._ghost_label: FRectangle | None = None
        self._mode_src: tuple[str, PortSide, Point] | None = None
        # Arrow shaft manipulation and border-strip arrow spawning
        self._waypoint_drag: tuple[str, int] | None = None
        self._shaft_drag: tuple[str, int, Point] | None = None
        self._shaft_move: tuple[str, int, Point] | None = None
        self._endpoint: tuple[str, str] | None = None
        self._ghost_points: list[Point] | None = None
        self._ghost_segments: list[list[Point]] | None = None
        self._border_src: PortSide | None = None
        self._hover_strip: PortSide | None = None
        self._panning: bool = False
        self._pan_start: tuple[float, float] | None = None
        self._space_held: bool = False
        # Pre-rendered sheet. Repainting the whole diagram on every mouse-move
        # during a drag costs O(boxes + arrows) per frame: at 60 boxes and 120
        # arrows that measured 25 ms/frame (40 fps), which felt laggy. The
        # sheet only changes when the document, zoom, pan or viewport does, so
        # it is rendered once into an image and blitted; the interactive
        # overlays are drawn on top.
        self._backdrop: Any = None
        self._backdrop_key: tuple[Any, ...] | None = None

    # -- coordinate mapping ------------------------------------------------

    def _fit(self) -> tuple[float, float, float]:
        diag = self._win.active_diagram()
        w, h = diag.width, diag.height
        scale = min(self.width() / w, self.height() / h) * self._win.zoom
        ox = (self.width() - w * scale) / 2.0 - self._win._pan_x
        oy = (self.height() - h * scale) / 2.0 - self._win._pan_y
        return scale, ox, oy

    def _client_offset(self) -> float:
        diag = self._win.active_diagram()
        return client_offset(diag.width, diag.height)

    def map_to_widget(self, x: float, y: float) -> QPointF:
        """Map logical *client-area* coordinates to widget pixels."""
        scale, ox, oy = self._fit()
        return QPointF(ox + x * scale, oy + (y + self._client_offset()) * scale)

    def _to_logical(self, pos: QPointF) -> Point:
        """Map widget pixels to logical *client-area* coordinates."""
        scale, ox, oy = self._fit()
        # Round to 9 decimals: the widget<->logical transform introduces
        # float representation noise that would otherwise leak into the model.
        return Point(
            round((pos.x() - ox) / scale, 9),
            round((pos.y() - oy) / scale - self._client_offset(), 9),
        )

    # -- hit testing -------------------------------------------------------

    def _activity_at(self, p: Point) -> ActivityBox | None:
        diag = self._win.active_diagram()
        for box in reversed(diag.activities):
            # Every shape keeps a rectangular hit area: Ramus' DFDFunction is
            # a rounded rectangle but does not override MovingFunction.contain.
            if box.bounds.contains_point(p):
                return box
        return None

    def _segment_at(self, p: Point) -> ArrowSegment | None:
        diag = self._win.active_diagram()
        best: ArrowSegment | None = None
        best_dist = HIT_TOLERANCE
        for seg in diag.segments:
            for i in range(len(seg.points) - 1):
                d = _dist_to_segment(
                    p.x,
                    p.y,
                    seg.points[i].x,
                    seg.points[i].y,
                    seg.points[i + 1].x,
                    seg.points[i + 1].y,
                )
                if d <= best_dist:
                    best_dist = d
                    best = seg
        return best

    def _attach_point(self, box: ActivityBox, side: PortSide, p: Point) -> Point:
        """Where an arrow meets ``box``, clamped to the given face.

        Every shape Ramus draws (box, rounded box, external, data store) keeps
        a rectangular port model: ``IDEF0Object.getX/getY`` return the
        rectangle edge and ``DFDFunction`` does not override them.
        """
        return project_onto_face(p, box.bounds, side)

    def _attachment_triangle(
        self, p: Point
    ) -> tuple[ActivityBox, PortSide] | None:
        """The box and the side the cursor would attach to, for the highlight.

        Ramus fills a trapezoid over the half of the box nearest the cursor
        (``IDEF0Object.getTrianglePath``) while an arrow is being placed. Our
        editor showed only four hotspot dots, so which face a drag would use
        was guesswork.
        """
        diag = self._win.active_diagram()
        for box in reversed(diag.activities):
            if not box.bounds.contains_point(p):
                continue
            found = find_nearest_port_hotspot(p, box.bounds, float("inf"))
            if found is not None:
                return box, found[0]
        return None

    def _hotspot_at(self, p: Point) -> tuple[ActivityBox, PortSide, Point] | None:
        diag = self._win.active_diagram()
        best: tuple[ActivityBox, PortSide, Point] | None = None
        best_dist = HOTSPOT_RADIUS
        for box in diag.activities:
            found = find_nearest_port_hotspot(p, box.bounds, best_dist)
            if found is not None:
                side, hpt = found
                d = p.distance_to(hpt)
                if d <= best_dist:
                    best_dist = d
                    best = (box, side, self._attach_point(box, side, p))
        return best

    def _handle_at(self, p: Point, bounds: FRectangle) -> str | None:
        handles = compute_resize_handles(bounds)
        for key, hpt in handles.items():
            if p.distance_to(hpt) <= HANDLE_RADIUS:
                return key
        return None

    def _label_bounds(self, seg: ArrowSegment) -> FRectangle:
        """The label's effective bounds: what the renderer actually draws.

        Stored bounds with the height grown to fit the wrapped text (or the
        measured extent of an unclipped label), so the sizing marks always
        enclose the rendered label - not the stale stored height.
        """
        first = seg.points[0] if seg.points else Point(0.0, 0.0)
        if seg.text_bounds is not None:
            tx = seg.text_bounds.x
            ty = seg.text_bounds.y
            tw = seg.text_bounds.width
            th = seg.text_bounds.height
        else:
            tx, ty, tw, th = first.x + 4.0, first.y - 16.0, 0.0, 16.0
        seg_font = qfont(
            seg.font_name,
            int(seg.font_size),
            bold="bold" in str(seg.font_style).lower(),
            italic="italic" in str(seg.font_style).lower(),
        )
        fm = QFontMetrics(seg_font)
        flags = int(
            Qt.AlignmentFlag.AlignLeft
            | Qt.AlignmentFlag.AlignTop
            | Qt.TextFlag.TextWordWrap
        )
        x, y, w, h = effective_label_bounds(
            fm, seg.text or seg.stream_name or "", tx, ty, tw, th, flags
        )
        return FRectangle(x, y, w, h)

    def _label_at(self, p: Point) -> ArrowSegment | None:
        """Return the segment whose label rect contains point p."""
        diag = self._win.active_diagram()
        for seg in reversed(diag.segments):
            if (
                seg.show_text
                and (seg.text or seg.stream_name)
                and self._label_bounds(seg).contains_point(p)
            ):
                return seg
        return None

    def _label_handle_at(self, p: Point, bounds: FRectangle) -> bool:
        """True if p grabs the label's bottom-right resize handle."""
        return p.distance_to(Point(bounds.right, bounds.bottom)) <= HANDLE_RADIUS

    def _border_strip_at(
        self, p: Point, ending: bool = False
    ) -> PortSide | None:
        """The border strip containing p, if any (arrow spawn zones).

        Ramus (MovingArea.getBorderType) makes the strips directional on an
        IDEF0 level: a sector may START only from the left/top/bottom border
        (inputs, controls, mechanisms come in) and END only at the right one
        (outputs leave). DFD and DFDS levels allow every strip in both
        directions.
        """
        diag = self._win.active_diagram()
        client_h = sheet_metrics(diag.width, diag.height).client_h
        strip: PortSide | None = None
        if p.x <= BORDER_STRIP:
            strip = PortSide.LEFT
        elif p.y <= BORDER_STRIP:
            strip = PortSide.TOP
        elif p.y >= client_h - BORDER_STRIP:
            strip = PortSide.BOTTOM
        elif p.x >= diag.width - BORDER_STRIP:
            strip = PortSide.RIGHT
        if strip is None:
            return None
        if diag.decomposition_type is not DiagramType.IDEF0:
            return strip
        if ending and strip is PortSide.RIGHT:
            return strip
        if not ending and strip in (PortSide.LEFT, PortSide.TOP, PortSide.BOTTOM):
            return strip
        return None

    def _waypoint_at(self, p: Point, seg: ArrowSegment) -> int | None:
        """Index of an interior waypoint of seg near p, if any."""
        for i in range(1, len(seg.points) - 1):
            if p.distance_to(seg.points[i]) <= HANDLE_RADIUS:
                return i
        return None

    def _shaft_segment_at(self, p: Point, seg: ArrowSegment) -> int | None:
        """Index i such that p lies on the segment points[i]..points[i+1]."""
        for i in range(len(seg.points) - 1):
            d = _dist_to_segment(
                p.x, p.y,
                seg.points[i].x, seg.points[i].y,
                seg.points[i + 1].x, seg.points[i + 1].y,
            )
            if d <= HIT_TOLERANCE:
                return i
        return None

    def _endpoint_at(self, p: Point, seg: ArrowSegment) -> str | None:
        """'start' or 'end' when p grabs one of the segment's tip handles."""
        if not seg.points:
            return None
        if p.distance_to(seg.points[0]) <= ENDPOINT_GRAB_RADIUS:
            return "start"
        if p.distance_to(seg.points[-1]) <= ENDPOINT_GRAB_RADIUS:
            return "end"
        return None

    def _grab_shaft(self, seg: ArrowSegment, p: Point, event: Any) -> None:
        """Start manipulating an arrow shaft at point p.

        Priority is the user's: an interior waypoint drags; Ctrl+drag inserts
        a break; a plain drag slides the grabbed segment. Near the polyline's
        endpoints (within HOTSPOT_RADIUS), the port hotspot / endpoint drag
        takes over instead - so you can still draw a new arrow from a port
        that already has one attached. Shift bypasses the endpoint checks:
        the shaft is always grabbed, giving a reliable escape hatch from
        the tip handle when it overlaps the shaft.
        """
        shift_held = bool(
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        )
        if seg.points and not shift_held:
            if p.distance_to(seg.points[0]) < HOTSPOT_RADIUS:
                return
            if p.distance_to(seg.points[-1]) < HOTSPOT_RADIUS:
                return
        self._win.select(seg.id)
        wp = self._waypoint_at(p, seg)
        if wp is not None:
            self._state = "waypoint_drag"
            self._waypoint_drag = (seg.id, wp)
            return
        si = self._shaft_segment_at(p, seg)
        if si is None:
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            # Ctrl+drag: insert a break point and drag it
            self._state = "shaft_drag"
            snap_p = p
            if self._win.snap_enabled:
                snap_p = Point(snap_to_grid(p.x), snap_to_grid(p.y))
            self._shaft_drag = (seg.id, si + 1, snap_p)
            self._ghost_points = self._ghost_arrow_points(seg, si + 1, p)
        else:
            # Plain drag: slide the grabbed segment
            self._state = "shaft_move"
            self._shaft_move = (seg.id, si, p)
            self._ghost_points = self._slide_segment(seg, si, p, p)
        self.update()

    def _pin_border_ends(
        self, seg: ArrowSegment, points: list[Point]
    ) -> list[Point]:
        """Keep a border-attached end on its edge while the arrow moves."""
        from slop_ramus.core.borders import pinned_border_points

        diag = self._win.active_diagram()
        client_h = sheet_metrics(diag.width, diag.height).client_h
        # Keep the end's own inset: snapping it to PART_SPACE moved ends that
        # sat on the frame 7 px inwards, which looked like the arrow had
        # shortened - and it stopped the label from following.
        return pinned_border_points(
            seg, points, diag.width, client_h, originals=seg.points
        )

    def _slide_segment(
        self, seg: ArrowSegment, idx: int, press: Point, at: Point
    ) -> list[Point]:
        """Copy of seg.points with segment idx slid perpendicular to its run.

        The user's drag always wins: an attachment that can glide along its
        face (or the border) does so and clamps at the face edges; an
        attachment whose face is PERPENDICULAR to the movement stays pinned
        and gets an elbow inserted, so the segment still moves where the user
        dragged it instead of the edit being refused.
        """
        orig = seg.points
        if len(orig) < 2 or not (0 <= idx <= len(orig) - 2):
            return list(orig)
        a, b = orig[idx], orig[idx + 1]
        if math.isclose(a.y, b.y, abs_tol=1e-6):
            axis = "y"
            base = a.y
            delta = at.y - press.y
        elif math.isclose(a.x, b.x, abs_tol=1e-6):
            axis = "x"
            base = a.x
            delta = at.x - press.x
        else:
            return list(orig)
        if self._win.snap_enabled:
            delta = snap_to_grid(delta)
        target = base + delta

        diag = self._win.active_diagram()
        client_h = sheet_metrics(diag.width, diag.height).client_h

        def face_slide_range(pt_idx: int) -> tuple[float, float] | None:
            """Clamp range when the attachment can glide; None = pinned.

            The face is detected GEOMETRICALLY from the endpoint's position
            on the box (via _face_at_point), not from the port metadata —
            original files can end an arrow on a different edge than the
            border metadata claims (e.g. endpoint on the TOP face with a
            LEFT port side), and trusting the metadata pinned the endpoint
            and inserted an elbow back to the face centre.
            """
            if pt_idx == 0:
                port = seg.start_port
            elif pt_idx == len(orig) - 1:
                port = seg.end_port
            else:
                return None
            if port.connection_type == ConnectionType.FUNCTION:
                box = (
                    diag.find_activity(port.activity_id)
                    if port.activity_id
                    else None
                )
                if box is None:
                    return None
                fb = box.bounds
                leg = orig[pt_idx + 1] if pt_idx + 1 < len(orig) else (
                    orig[pt_idx - 1] if pt_idx > 0 else None
                )
                face = _face_at_point(orig[pt_idx], fb, leg)
                if face is None:
                    face = port.side  # detached: fall back to metadata
                if face in (PortSide.LEFT, PortSide.RIGHT):
                    return (fb.top, fb.bottom) if axis == "y" else None
                return (fb.left, fb.right) if axis == "x" else None
            if port.connection_type == ConnectionType.BORDER:
                if port.side in (PortSide.LEFT, PortSide.RIGHT):
                    return (0.0, client_h) if axis == "y" else None
                return (0.0, diag.width) if axis == "x" else None
            return None

        lo, hi = -math.inf, math.inf
        pinned: set[int] = set()
        for pt_idx in (idx, idx + 1):
            rng = face_slide_range(pt_idx)
            if rng is None:
                # Either an interior point (free) or a perpendicular face:
                # only pin when it really is a port endpoint.
                is_port = pt_idx == 0 or pt_idx == len(orig) - 1
                if is_port:
                    pinned.add(pt_idx)
                continue
            lo, hi = max(lo, rng[0]), min(hi, rng[1])
        if lo > hi:
            lo, hi = hi, lo
        target = max(lo, min(hi, target))
        if math.isclose(target, base, abs_tol=1e-9):
            return list(orig)

        # Build the new polyline: the grabbed segment moves to `target`;
        # pinned port endpoints keep their position and gain an elbow.
        pts: list[Point] = []
        for j, pt in enumerate(orig):
            if j == idx:
                if j in pinned:
                    pts.append(Point(pt.x, pt.y))  # keep the port anchor
                    pts.append(
                        Point(pt.x, target) if axis == "y" else Point(target, pt.y)
                    )
                else:
                    pts.append(
                        Point(pt.x, target) if axis == "y" else Point(target, pt.y)
                    )
            elif j == idx + 1:
                if j in pinned:
                    pts.append(
                        Point(pt.x, target) if axis == "y" else Point(target, pt.y)
                    )
                    pts.append(Point(pt.x, pt.y))  # keep the port anchor
                else:
                    pts.append(
                        Point(pt.x, target) if axis == "y" else Point(target, pt.y)
                    )
            else:
                pts.append(Point(pt.x, pt.y))
        return prune_collinear_points(pts)

    def _drop_target_at(
        self, p: Point, ending: bool = True
    ) -> tuple[ActivityBox | None, PortSide, Point] | None:
        """Attachment target under point p: (box or None, side, point).

        Priority: explicit port hotspot > box body (nearest face) > border
        strip. None when p hovers free canvas.
        """
        hotspot = self._hotspot_at(p)
        if hotspot is not None:
            box, side, hpt = hotspot
            return box, side, hpt
        box = self._activity_at(p)
        if box is not None:
            found = find_nearest_port_hotspot(p, box.bounds, float("inf"))
            if found is not None:
                side, _ = found
                # Attach where the user actually dropped, not the face centre
                # (the original Ramus lets you position the arrow entry point
                # anywhere along the face).
                return box, side, self._attach_point(box, side, p)
        strip = self._border_strip_at(p, ending=ending)
        if strip is not None:
            diag = self._win.active_diagram()
            client_h = sheet_metrics(diag.width, diag.height).client_h
            if strip == PortSide.LEFT:
                return None, strip, Point(PART_SPACE, min(max(p.y, 0.0), client_h))
            if strip == PortSide.RIGHT:
                return (
                    None,
                    strip,
                    Point(diag.width - PART_SPACE, min(max(p.y, 0.0), client_h)),
                )
            if strip == PortSide.TOP:
                return (
                    None,
                    strip,
                    Point(min(max(p.x, 0.0), diag.width), PART_SPACE),
                )
            return (
                None,
                strip,
                Point(min(max(p.x, 0.0), diag.width), client_h - PART_SPACE),
            )
        return None

    def _ghost_arrow_points(
        self, seg: ArrowSegment, drag_index: int, at: Point
    ) -> list[Point]:
        """seg's polyline with point[drag_index] moved to `at`, re-orthogonalized."""
        snap = self._win.snap_enabled
        nx, ny = at.x, at.y
        if snap:
            nx, ny = snap_to_grid(nx), snap_to_grid(ny)
        pts = [
            Point(pt.x, pt.y) if j != drag_index else Point(nx, ny)
            for j, pt in enumerate(seg.points)
        ]
        pts = ensure_manhattan(pts)
        pts = prune_collinear_points(pts)
        return pts

    def _port_box(self, diag: Diagram, port: Port) -> ActivityBox | None:
        """The activity box a FUNCTION port is attached to, else None."""
        if (
            port.connection_type != ConnectionType.FUNCTION
            or not port.activity_id
        ):
            return None
        return diag.find_activity(port.activity_id)

    def _junction_target_at(
        self, p: Point, exclude_segment_ids: tuple[str, ...] = ()
    ) -> tuple[ArrowSegment, Point] | None:
        """The arrow shaft under p and the point on it, if any.

        Dropping an arrow end onto another arrow's shaft creates a junction
        (crosspoint) there, like the original's "point on another sector".
        """
        diag = self._win.active_diagram()
        best: tuple[ArrowSegment, Point] | None = None
        best_dist = HIT_TOLERANCE
        for seg in diag.segments:
            if seg.id in exclude_segment_ids or len(seg.points) < 2:
                continue
            for i in range(len(seg.points) - 1):
                a, b = seg.points[i], seg.points[i + 1]
                d = _dist_to_segment(p.x, p.y, a.x, a.y, b.x, b.y)
                if d <= best_dist:
                    best_dist = d
                    best = (seg, _project_onto_segment(p, a, b))
        return best

    def _endpoint_ghost(self, p: Point) -> list[Point] | None:
        """Live preview polyline while dragging an arrow endpoint."""
        if self._endpoint is None:
            return None
        seg_id, which = self._endpoint
        seg = self._win.active_diagram().find_segment(seg_id)
        if seg is None or not seg.points:
            return None
        fixed_pt = seg.points[-1] if which == "start" else seg.points[0]
        fixed_port = seg.end_port if which == "start" else seg.start_port

        tgt = self._drop_target_at(p)
        if tgt is None:
            # Free space: simple orthogonal preview to the cursor itself.
            return ensure_manhattan(
                [Point(fixed_pt.x, fixed_pt.y), Point(p.x, p.y)]
            )
        tgt_box, tgt_side, tgt_pt = tgt
        dragged_port = (
            Port(
                side=tgt_side,
                connection_type=ConnectionType.FUNCTION,
                activity_id=tgt_box.id,
            )
            if tgt_box is not None
            else Port(side=tgt_side, connection_type=ConnectionType.BORDER)
        )
        if which == "start":
            start_port, end_port = dragged_port, fixed_port
            start_pt, end_pt = tgt_pt, fixed_pt
        else:
            start_port, end_port = fixed_port, dragged_port
            start_pt, end_pt = fixed_pt, tgt_pt
        diag = self._win.active_diagram()
        start_box = self._port_box(diag, start_port)
        end_box = self._port_box(diag, end_port)
        obstacles = [
            b.bounds for b in diag.activities if b not in (start_box, end_box)
        ]
        try:
            return route_arrow(
                start_port=start_port,
                end_port=end_port,
                start_box=start_box,
                end_box=end_box,
                obstacles=obstacles or None,
                start_point=start_pt,
                end_point=end_pt,
                diagram_width=diag.width,
                diagram_height=diag.height,
            )
        except Exception:  # any routing failure falls back
            log.debug('router failed; using a plain elbow', exc_info=True)
            return ensure_manhattan([start_pt, end_pt])

    def _finish_endpoint_drag(self, p: Point) -> None:
        """Complete an endpoint drag: re-attach the dragged end at the drop
        target (box face or diagram border) and re-route the whole arrow
        (legacy changeSector + regeneratePoints semantics).

        Releasing on empty space cancels: the arrow snaps back unchanged.
        """
        if self._endpoint is None:
            return
        seg_id, which = self._endpoint
        diag = self._win.active_diagram()
        seg = diag.find_segment(seg_id)
        if seg is None or not seg.points:
            return

        # START_POINT_CHANGING follows the start rule, END_POINT_CHANGING the
        # end rule (MovingArea.getBorderType), so the strip depends on which
        # tip is being dragged.
        tgt = self._drop_target_at(p, ending=(which == "end"))
        if tgt is None:
            # Released on another arrow's shaft? Join the two at a junction
            # (the original's "point on another sector" path).
            junction = self._junction_target_at(p, (seg.id,))
            if junction is not None:
                target_seg, at = junction
                self._win.push_command(
                    CreateJunctionCommand(
                        diag,
                        seg,
                        which,
                        target_seg,
                        at,
                        new_seg_id=f"s{self._win.next_id()}",
                        cp_id=f"cp{self._win.next_id()}",
                    )
                )
            return  # otherwise: released on empty space, snap back
        tgt_box, tgt_side, tgt_pt = tgt

        old_port = seg.start_port if which == "start" else seg.end_port
        fixed_port = seg.end_port if which == "start" else seg.start_port
        fixed_pt = seg.points[-1] if which == "start" else seg.points[0]

        if tgt_box is not None:
            new_port = Port(
                side=tgt_side,
                connection_type=ConnectionType.FUNCTION,
                activity_id=tgt_box.id,
            )
        else:
            new_port = Port(
                side=tgt_side,
                connection_type=ConnectionType.BORDER,
                tunnel_type=old_port.tunnel_type
                if old_port.connection_type == ConnectionType.BORDER
                else TunnelType.NONE,
            )
        if new_port == old_port:
            return  # dropped back on the same attachment: nothing to do

        if which == "start":
            start_port, end_port = new_port, fixed_port
            start_pt, end_pt = tgt_pt, fixed_pt
        else:
            start_port, end_port = fixed_port, new_port
            start_pt, end_pt = fixed_pt, tgt_pt

        start_box = self._port_box(diag, start_port)
        end_box = self._port_box(diag, end_port)
        obstacles = [
            b.bounds for b in diag.activities if b not in (start_box, end_box)
        ]
        try:
            points = route_arrow(
                start_port=start_port,
                end_port=end_port,
                start_box=start_box,
                end_box=end_box,
                obstacles=obstacles or None,
                start_point=start_pt,
                end_point=end_pt,
                diagram_width=diag.width,
                diagram_height=diag.height,
            )
        except Exception:  # any routing failure falls back
            log.debug('re-route failed; using a plain elbow', exc_info=True)
            points = ensure_manhattan([start_pt, end_pt])

        old_crosspoint = None
        if old_port.connection_type == ConnectionType.SPOT and old_port.crosspoint_id:
            old_crosspoint = diag.find_crosspoint(old_port.crosspoint_id)
        self._win.push_command(
            ArrowReattachCommand(
                seg,
                seg.start_port,
                seg.end_port,
                seg.points,
                start_port,
                end_port,
                points,
                old_crosspoint=old_crosspoint,
                old_cp_is_in=(which == "end"),
            )
        )

    # -- painting ----------------------------------------------------------

    def _overlay_rect(self) -> QRect | None:
        """Widget-space bounds of everything the interactive overlays paint.

        Used to damage only the region a drag actually changes, so a mouse-move
        does not repaint (and re-blit) the whole sheet.
        """
        diag = self._win.active_diagram()
        dy = client_offset(diag.width, diag.height)
        spans: list[tuple[float, float, float, float]] = []

        def add_box(b: Any) -> None:
            spans.append((b.x, b.y + dy, b.width, b.height))

        def add_points(points: Any, pad: float = 0.0) -> None:
            xs = [pt.x for pt in points]
            ys = [pt.y for pt in points]
            if not xs:
                return
            spans.append(
                (
                    min(xs) - pad,
                    min(ys) + dy - pad,
                    max(xs) - min(xs) + 2 * pad,
                    max(ys) - min(ys) + 2 * pad,
                )
            )

        if self._ghost_bounds is not None:
            add_box(self._ghost_bounds)
        if self._ghost_label is not None:
            add_box(self._ghost_label)
        if self._ghost_segments:
            add_points([pt for seg in self._ghost_segments for pt in seg], 6.0)
        if self._ghost_points:
            add_points(self._ghost_points, 6.0)

        # Selection chrome: the highlight, resize handles and port hotspots.
        sel = self._win.selected_id()
        if sel is not None:
            box = diag.find_activity(sel)
            if box is not None:
                add_points(
                    [
                        Point(box.bounds.x, box.bounds.y),
                        Point(box.bounds.right, box.bounds.bottom),
                    ],
                    HANDLE_RADIUS + 2.0,
                )
            else:
                seg = diag.find_segment(sel)
                if seg is not None:
                    add_points(seg.points, HANDLE_RADIUS + 2.0)
                    if seg.show_text and (seg.text or seg.stream_name):
                        add_box(self._label_bounds(seg))

        # The attachment trapezoid is painted inside the target box, so that
        # box belongs to the damage - otherwise a moving highlight smears.
        if (
            self._mode_src is not None
            or self._pending_arrow is not None
            or self._state in ("arrow", "border_arrow", "endpoint_drag")
        ):
            hint = self._attachment_triangle(self._arrow_cur)
            if hint is not None:
                add_box(hint[0].bounds)

        if self._state == "idle" and self._hover_strip is not None:
            client_h = sheet_metrics(diag.width, diag.height).client_h
            if self._hover_strip == PortSide.LEFT:
                spans.append((0.0, dy, BORDER_STRIP, client_h))
            elif self._hover_strip == PortSide.TOP:
                spans.append((0.0, dy, diag.width, BORDER_STRIP))
            elif self._hover_strip == PortSide.BOTTOM:
                spans.append((0.0, dy + client_h - BORDER_STRIP, diag.width, BORDER_STRIP))
            else:
                spans.append((diag.width - BORDER_STRIP, dy, BORDER_STRIP, client_h))

        preview_start: Point | None = None
        if self._state == "arrow" and self._arrow_src is not None:
            preview_start = self._arrow_src[2]
        elif self._pending_arrow is not None:
            preview_start = self._pending_arrow[2]
        elif self._mode_src is not None:
            preview_start = self._mode_src[2]
        if preview_start is not None:
            add_points([preview_start, self._arrow_cur], 6.0)

        if not spans:
            return None
        scale, ox, oy = self._fit()
        x0 = min(s[0] for s in spans)
        y0 = min(s[1] for s in spans)
        x1 = max(s[0] + s[2] for s in spans)
        y1 = max(s[1] + s[3] for s in spans)
        pad = 4.0 / scale
        return QRect(
            int(ox + (x0 - pad) * scale) - 1,
            int(oy + (y0 - pad) * scale) - 1,
            int((x1 - x0 + 2 * pad) * scale) + 2,
            int((y1 - y0 + 2 * pad) * scale) + 2,
        ).intersected(self.rect())

    def _update_overlays(self, before: QRect | None) -> None:
        """Repaint only the overlay region that changed (whole widget if unknown)."""
        after = self._overlay_rect()
        if before is None or after is None:
            self.update()
            return
        self.update(before.united(after))

    def _sheet_backdrop(self) -> Any:
        """The sheet (frame, boxes, arrows) rendered once into an image.

        Re-rendered only when the document revision, the visible diagram, the
        viewport, the zoom/pan or the line width changes - i.e. never during a
        drag, which is what keeps dragging responsive.
        """
        diag = self._win.active_diagram()
        scale, ox, oy = self._fit()
        key = (
            self._win.content_revision,
            id(diag),
            self.width(),
            self.height(),
            round(scale, 6),
            round(ox, 3),
            round(oy, 3),
            float(self._win.line_width),
        )
        if self._backdrop is not None and self._backdrop_key == key:
            return self._backdrop

        from PySide6.QtGui import QImage

        # Render at the device pixel ratio, otherwise the sheet is resampled
        # and looks soft on a scaled (HiDPI) display.
        dpr = float(self.devicePixelRatioF()) or 1.0
        image = QImage(
            int(self.width() * dpr),
            int(self.height() * dpr),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.setDevicePixelRatio(dpr)
        image.fill(QColor(SHEET_BG))
        painter = QPainter(image)
        try:
            painter.translate(ox, oy)
            painter.scale(scale, scale)
            paint_scene(
                painter,
                diagram_to_doc(diag, line_width=self._win.line_width),
                diag.width,
                diag.height,
            )
        finally:
            painter.end()
        self._backdrop = image
        self._backdrop_key = key
        return image

    def paintEvent(self, event: QPaintEvent) -> None:
        diag = self._win.active_diagram()
        painter = QPainter(self)
        # Blit the cached sheet, then draw the interactive overlays in sheet
        # coordinates on top of it. Only the damaged region is touched: on a
        # HiDPI display the backdrop is easily 20 MB, and blitting all of it
        # per frame costs more than drawing a small diagram from scratch.
        painter.setClipRect(event.rect())
        painter.drawImage(QPointF(0.0, 0.0), self._sheet_backdrop())
        scale, ox, oy = self._fit()
        painter.translate(ox, oy)
        painter.scale(scale, scale)
        dy = client_offset(diag.width, diag.height)

        # Overlap outlines: every object that collides with another gets a
        # solid red frame, drawn under the selection so the two never fight.
        report = self._win.overlap_report()
        if report is not None and not report.is_clean:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for pair in report.pairs:
                for target in (pair.first, pair.second):
                    b = target.bounds
                    painter.setPen(
                        QPen(QColor(OVERLAP_COLOR), 2.0 / scale, Qt.PenStyle.SolidLine)
                    )
                    painter.drawRect(
                        QRectF(b.x, b.y + dy, b.width, b.height)
                    )
            # Mark the shared area with a translucent wash so the actual
            # collision rectangle is obvious, not just its two parents.
            painter.setPen(Qt.PenStyle.NoPen)
            for pair in report.pairs:
                o = pair.overlap
                painter.fillRect(
                    QRectF(o.x, o.y + dy, o.width, o.height),
                    QColor(OVERLAP_COLOR + "40"),
                )
            painter.setBrush(Qt.BrushStyle.NoBrush)

        # Selection highlight
        sel = self._win.selected_id()
        if sel is not None:
            box = diag.find_activity(sel)
            pen = QPen(
                QColor(HIGHLIGHT_COLOR), 2.0 / scale, Qt.PenStyle.DashLine
            )
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if box is not None:
                painter.drawRect(
                    QRectF(
                        box.bounds.x, box.bounds.y + dy,
                        box.bounds.width, box.bounds.height,
                    )
                )
                # Resize handles
                painter.setBrush(QColor(HIGHLIGHT_COLOR))
                for hpt in compute_resize_handles(box.bounds).values():
                    r = HANDLE_RADIUS / scale
                    painter.drawRect(
                        QRectF(hpt.x - r / 2, hpt.y + dy - r / 2, r, r)
                    )
                painter.setBrush(Qt.BrushStyle.NoBrush)
                # Port hotspots
                painter.setPen(QPen(QColor(HOTSPOT_COLOR)))
                painter.setBrush(QColor(HOTSPOT_COLOR))
                for hpt in compute_port_hotspots(box.bounds).values():
                    painter.drawEllipse(
                        QPointF(hpt.x, hpt.y + dy),
                        HOTSPOT_RADIUS / scale / 2,
                        HOTSPOT_RADIUS / scale / 2,
                    )
                painter.setBrush(Qt.BrushStyle.NoBrush)
            else:
                seg = diag.find_segment(sel)
                if seg is not None:
                    painter.setPen(pen)
                    for i in range(len(seg.points) - 1):
                        painter.drawLine(
                            QPointF(seg.points[i].x, seg.points[i].y + dy),
                            QPointF(seg.points[i + 1].x, seg.points[i + 1].y + dy),
                        )
                    # Tip and waypoint handles: drag a tip handle to detach
                    # and re-attach that end; drag an interior waypoint
                    # handle to bend the shaft there.
                    for i, hpt in enumerate(seg.points):
                        if i in (0, len(seg.points) - 1):
                            size = 8.0 / scale
                            color = QColor(HOTSPOT_COLOR)
                        else:
                            size = 6.0 / scale
                            color = QColor(HIGHLIGHT_COLOR)
                        painter.fillRect(
                            QRectF(
                                hpt.x - size / 2.0,
                                hpt.y + dy - size / 2.0,
                                size,
                                size,
                            ),
                            color,
                        )
                    # Label bounds + resize handle (move/resize the label
                    # like the original's text editing, just cleaner).
                    if seg.show_text and (seg.text or seg.stream_name):
                        lb = self._label_bounds(seg)
                        painter.setPen(
                            QPen(
                                QColor(HIGHLIGHT_COLOR),
                                1.0 / scale,
                                Qt.PenStyle.DashLine,
                            )
                        )
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.drawRect(
                            QRectF(lb.x, lb.y + dy, lb.width, lb.height)
                        )
                        painter.setBrush(QColor(HIGHLIGHT_COLOR))
                        r = HANDLE_RADIUS / scale
                        painter.drawRect(
                            QRectF(lb.right - r / 2, lb.bottom + dy - r / 2, r, r)
                        )
                        painter.setBrush(Qt.BrushStyle.NoBrush)

        # Ghost preview while dragging
        if self._ghost_bounds is not None:
            g = self._ghost_bounds
            painter.setPen(
                QPen(QColor(HIGHLIGHT_COLOR), 1.5 / scale, Qt.PenStyle.DotLine)
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(g.x, g.y + dy, g.width, g.height))

        # Connected arrows ride along with the box ghost
        if self._ghost_segments is not None:
            painter.setPen(
                QPen(QColor(HIGHLIGHT_COLOR), 2.0 / scale, Qt.PenStyle.DashLine)
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for gpts in self._ghost_segments:
                for i in range(len(gpts) - 1):
                    painter.drawLine(
                        QPointF(gpts[i].x, gpts[i].y + dy),
                        QPointF(gpts[i + 1].x, gpts[i + 1].y + dy),
                    )

        # Attachment highlight: the trapezoid Ramus fills over the face an
        # arrow would use (IDEF0Object.paintTringle / getTrianglePath).
        if (
            self._mode_src is not None
            or self._pending_arrow is not None
            or self._state in ("arrow", "border_arrow", "endpoint_drag")
        ):
            target = self._attachment_triangle(self._arrow_cur)
            if target is not None:
                box, side = target
                tri = _side_trapezoid(box.bounds, side)
                painter.setPen(
                    QPen(
                        QColor(HOTSPOT_COLOR),
                        1.0 / scale,
                        Qt.PenStyle.SolidLine,
                    )
                )
                wash = QColor(HOTSPOT_COLOR)
                wash.setAlpha(0x40)  # 25% - "#CC660040" would parse as #AARRGGBB
                painter.setBrush(wash)
                painter.drawPolygon(
                    QPolygonF([QPointF(pt.x, pt.y + dy) for pt in tri])
                )
                painter.setBrush(Qt.BrushStyle.NoBrush)

        # Hovered border strip highlight (arrow spawn zones)
        if self._state == "idle" and self._hover_strip is not None:
            # Strips live in the CLIENT area only (below the header, above
            # the footer) - offset by the header height like all overlays.
            client_h = sheet_metrics(diag.width, diag.height).client_h
            strip = self._hover_strip
            if strip == PortSide.LEFT:
                strip_rect = QRectF(0.0, dy, BORDER_STRIP, client_h)
            elif strip == PortSide.TOP:
                strip_rect = QRectF(0.0, dy, diag.width, BORDER_STRIP)
            elif strip == PortSide.BOTTOM:
                strip_rect = QRectF(
                    0.0, dy + client_h - BORDER_STRIP, diag.width, BORDER_STRIP
                )
            else:
                strip_rect = QRectF(
                    diag.width - BORDER_STRIP, dy, BORDER_STRIP, client_h
                )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(HOTSPOT_COLOR))
            painter.setOpacity(0.12)
            painter.drawRect(strip_rect)
            painter.setOpacity(1.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)

        # Ghost polyline while dragging a waypoint / inserting a break
        if self._ghost_points is not None:
            painter.setPen(
                QPen(QColor(HIGHLIGHT_COLOR), 2.0 / scale, Qt.PenStyle.DashLine)
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for i in range(len(self._ghost_points) - 1):
                painter.drawLine(
                    QPointF(self._ghost_points[i].x, self._ghost_points[i].y + dy),
                    QPointF(
                        self._ghost_points[i + 1].x,
                        self._ghost_points[i + 1].y + dy,
                    ),
                )

        # Ghost label while dragging the label bounds
        if self._ghost_label is not None:
            gl = self._ghost_label
            painter.setPen(
                QPen(QColor(HIGHLIGHT_COLOR), 1.5 / scale, Qt.PenStyle.DotLine)
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(gl.x, gl.y + dy, gl.width, gl.height))

        # Arrow drawing preview (hotspot drag, the two-click Arrow tool,
        # or a border-strip spawn)
        preview_start: Point | None = None
        if self._state == "arrow" and self._arrow_src is not None:
            preview_start = self._arrow_src[2]
        elif self._pending_arrow is not None:
            preview_start = self._pending_arrow[2]
        elif self._mode_src is not None:
            preview_start = self._mode_src[2]
        elif self._state == "border_arrow" and self._border_src is not None:
            preview_start = self._border_point(
                self._border_src,
                self._arrow_cur,
                self._win.active_diagram(),
            )
        if preview_start is not None:
            painter.setPen(
                QPen(QColor(HOTSPOT_COLOR), 1.5 / scale, Qt.PenStyle.DashLine)
            )
            painter.drawLine(
                QPointF(preview_start.x, preview_start.y + dy),
                QPointF(self._arrow_cur.x, self._arrow_cur.y + dy),
            )
        painter.end()

    # -- interaction ---------------------------------------------------------

    def _build_context_menu(self, p: Point) -> tuple[Any, dict[str, Any]]:
        """Build the right-click menu for point p (separated for testing).

        Returns (menu, actions) where actions maps a stable key to its
        QAction, so callers can dispatch without relying on labels.
        """
        from PySide6.QtWidgets import QMenu

        diag = self._win.active_diagram()
        seg = self._segment_at(p)
        if seg is not None:
            self._win.select(seg.id)
        else:
            sel = self._win.selected_id()
            seg = diag.find_segment(sel) if sel else None

        menu = QMenu(self)
        acts: dict[str, Any] = {}
        if seg is not None:
            start_attached = (
                seg.start_port.connection_type == ConnectionType.FUNCTION
            )
            end_attached = (
                seg.end_port.connection_type == ConnectionType.FUNCTION
            )
            acts["detach_start"] = menu.addAction("Detach Start from Block")
            acts["detach_start"].setEnabled(start_attached)
            acts["detach_end"] = menu.addAction("Detach End from Block")
            acts["detach_end"].setEnabled(end_attached)
            acts["detach_both"] = menu.addAction("Detach Both Ends")
            acts["detach_both"].setEnabled(start_attached or end_attached)
            menu.addSeparator()
            acts["delete"] = menu.addAction("Delete Arrow")
            return menu, acts

        box = self._activity_at(p)
        if box is not None:
            self._win.select(box.id)
            acts["edit"] = menu.addAction("Edit Block…")
            menu.addSeparator()
            acts["delete"] = menu.addAction("Delete Block")
            return menu, acts

        acts["add"] = menu.addAction("Add Block Here")
        return menu, acts

    def _show_context_menu(self, event: Any) -> None:
        """Right-click menu: detach an arrow's ends, or delete it.

        This is the discoverable way to detach an arrow from a block (the
        drag-the-tip-handle gesture exists but is easy to miss).
        """
        p = self._to_logical(event.position())
        menu, acts = self._build_context_menu(p)
        chosen = menu.exec(event.globalPosition().toPoint())
        if chosen is None:
            return
        if chosen is acts.get("detach_start"):
            self._win.detach_endpoint("start")
        elif chosen is acts.get("detach_end"):
            self._win.detach_endpoint("end")
        elif chosen is acts.get("detach_both"):
            self._win.detach_endpoint("both")
        elif chosen is acts.get("delete"):
            self._win.delete_selected()
        elif chosen is acts.get("edit"):
            self._win.edit_selected()
        elif chosen is acts.get("add"):
            self._win.add_box_at(p.x, p.y)

    def _cancel_interactions(self) -> None:
        """Abort any in-progress drag or arrow-mode source."""
        self._state = "idle"
        self._move = None
        self._resize = None
        self._arrow_src = None
        self._pending_arrow = None
        self._label_move = None
        self._label_resize = None
        self._ghost_bounds = None
        self._ghost_label = None
        self._ghost_points = None
        self._mode_src = None
        self._border_src = None
        self._waypoint_drag = None
        self._shaft_drag = None
        self._shaft_move = None
        self._endpoint = None
        self._ghost_segments = None
        self._panning = False
        self._pan_start = None
        self.update()

    def _mode_arrow_click(self, p: Point) -> None:
        """Two-click arrow tool: click the source box, then target or border."""
        diag = self._win.active_diagram()
        box = self._activity_at(p)
        if self._mode_src is None:
            if box is not None:
                found = find_nearest_port_hotspot(p, box.bounds, float("inf"))
                if found is not None:
                    side, _hpt = found
                    self._mode_src = (box.id, side, self._attach_point(box, side, p))
                    self._arrow_cur = p
                    self._win.select(box.id)
                    self.update()
            return
        src_id, src_side, src_pt = self._mode_src
        self._mode_src = None
        src_box = diag.find_activity(src_id)
        if src_box is None:
            return
        if box is not None and box.id != src_id:
            found = find_nearest_port_hotspot(p, box.bounds, float("inf"))
            if found is None:
                return
            tgt_side, _ = found
            self._create_arrow(src_box, src_side, src_pt, box, tgt_side, p)
        else:
            self._create_arrow(src_box, src_side, src_pt, None, None, p)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # Middle-click or space+click starts a canvas pan at any zoom level.
        if event.button() == Qt.MouseButton.MiddleButton or (
            event.button() == Qt.MouseButton.LeftButton and self._space_held
        ):
            self._panning = True
            self._pan_start = (event.position().x(), event.position().y())
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel_interactions()
            self._show_context_menu(event)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        p = self._to_logical(event.position())

        # A sticky arrow is waiting for its destination: this click completes
        # it (the original's END_POINT_ADDING). Clicking empty space cancels
        # instead of silently creating a border arrow.
        if self._pending_arrow is not None:
            src = self._pending_arrow
            self._pending_arrow = None
            if (
                self._drop_target_at(p) is not None
                or self._junction_target_at(p, (src[0],)) is not None
            ):
                self._finish_arrow(p, src)
            self.update()
            return

        # Drawing-tool modes take over the canvas.
        mode = self._win.mode
        if mode == "box":
            self._win.add_box_at(p.x, p.y)
            return
        if mode == "arrow":
            self._mode_arrow_click(p)
            return

        # Shift+drag ALWAYS grabs the shaft — it can never enter the
        # endpoint re-attach mode, so there is a reliable escape hatch when
        # the tip handle overlaps the shaft the user is aiming at.
        shift_held = bool(
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        )

        # 0. Tip handle of the SELECTED arrow -> endpoint re-attach drag
        #    (skipped when Shift is held)
        sel = self._win.selected_id()
        if sel is not None and not shift_held:
            sel_seg = self._win.active_diagram().find_segment(sel)
            if sel_seg is not None:
                which = self._endpoint_at(p, sel_seg)
                if which is not None:
                    self._state = "endpoint_drag"
                    self._endpoint = (sel_seg.id, which)
                    self._arrow_cur = p
                    self.update()
                    return

        # 3b. Arrow shaft -> select and grab it. This runs BEFORE the label
        #     test: labels usually sit on top of their own line, and the user
        #     aiming at the line must get the line, not the label. Near the
        #     polyline's endpoints (within HOTSPOT_RADIUS), the port hotspot /
        #     endpoint drag takes over instead - so you can still draw a new
        #     arrow from a port that already has one attached. Shift bypasses
        #     the endpoint proximity check: the shaft is always grabbed.
        seg = self._segment_at(p)
        if seg is not None and seg.points:
            near_start = p.distance_to(seg.points[0]) < HOTSPOT_RADIUS
            near_end = p.distance_to(seg.points[-1]) < HOTSPOT_RADIUS
            if shift_held or (not near_start and not near_end):
                self._grab_shaft(seg, p, event)
                return


        # 1. Port hotspot on any box -> start arrow drawing
        hotspot = self._hotspot_at(p)
        if hotspot is not None:
            box, side, hpt = hotspot
            self._state = "arrow"
            self._arrow_src = (box.id, side, hpt)
            self._arrow_cur = p
            self.update()
            return

        # 1b. Label resize handle on the selected arrow's label
        if sel is not None:
            seg = self._win.active_diagram().find_segment(sel)
            if seg is not None and seg.show_text and (seg.text or seg.stream_name):
                lb = self._label_bounds(seg)
                if self._label_handle_at(p, lb):
                    self._state = "label_resize"
                    self._label_resize = (seg.id, lb)
                    return

        # 2. Resize handle on the selected box
        if sel is not None:
            box = self._win.active_diagram().find_activity(sel)
            if box is not None:
                handle = self._handle_at(p, box.bounds)
                if handle is not None:
                    self._state = "resize"
                    min_w, min_h = self._resize_minimums(box)
                    self._resize = (box.id, handle, box.bounds, min_w, min_h)
                    return

        # 3. Activity body -> select and prepare move
        box = self._activity_at(p)
        if box is not None:
            self._win.select(box.id)
            self._state = "move"
            self._move = (box.id, box.bounds.x, box.bounds.y, p.x, p.y)
            return

        # 3c. Arrow label -> select the arrow and prepare a label drag
        lbl = self._label_at(p)
        if lbl is not None:
            self._win.select(lbl.id)
            self._state = "label_move"
            self._label_move = (lbl.id, self._label_bounds(lbl), p.x, p.y)
            return

        # 4. Border strip -> spawn an arrow from the boundary directly
        #     (no mode change), like the original's border zones. This is the
        #     START of a sector, so Romaus' direction rule applies.
        strip = self._border_strip_at(p)
        if strip is not None:
            self._state = "border_arrow"
            self._border_src = strip
            self._arrow_cur = p
            self.update()
            return

        # 5. Empty space -> deselect
        self._win.select(None)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning and self._pan_start is not None:
            dx = event.position().x() - self._pan_start[0]
            dy = event.position().y() - self._pan_start[1]
            self._pan_start = (event.position().x(), event.position().y())
            self._win.pan_by(dx, dy)
            return
        p = self._to_logical(event.position())
        snap = self._win.snap_enabled
        # Region the overlays cover before this move, so only the part that
        # actually changes gets repainted (and re-blitted).
        before = self._overlay_rect()
        if self._pending_arrow is not None:
            # Sticky arrow: the preview line follows the cursor until the
            # next click picks the destination.
            self._arrow_cur = p
            self._update_overlays(before)
            return
        if self._mode_src is not None:
            # Arrow tool: track the cursor for the preview line.
            self._arrow_cur = p
            self._update_overlays(before)
            return
        if self._state == "idle":
            # Track the hovered border strip for its highlight.
            strip = self._border_strip_at(p)
            if strip != self._hover_strip:
                self._hover_strip = strip
                self._update_overlays(before)
            return
        if self._state == "move" and self._move is not None:
            box_id, ox, oy, px, py = self._move
            nx = ox + (p.x - px)
            ny = oy + (p.y - py)
            if snap:
                nx, ny = snap_to_grid(nx), snap_to_grid(ny)
            box = self._win.active_diagram().find_activity(box_id)
            if box is not None:
                ghost = FRectangle(nx, ny, box.bounds.width, box.bounds.height)
                self._ghost_bounds = ghost
                diag = self._win.active_diagram()
                self._ghost_segments = [
                    reattach_points_for_bounds(seg, box.id, box.bounds, ghost)
                    for seg in diag.activity_segments(box.id)
                ]
        elif self._state == "resize" and self._resize is not None:
            box_id, handle, orig, min_w, min_h = self._resize
            ghost = self._resized_bounds(handle, orig, p, snap, min_w, min_h)
            box = self._win.active_diagram().find_activity(box_id)
            if box is not None and self._win.autoscale_blocks:
                # The height floor depends on the width being dragged to:
                # the text wraps differently at different widths.
                needed_h = text_height_at(box, ghost.width)
                if ghost.height < needed_h:
                    if handle in ("N", "NW", "NE"):
                        ghost = FRectangle(
                            ghost.x,
                            ghost.bottom - needed_h,
                            ghost.width,
                            needed_h,
                        )
                    else:
                        ghost = FRectangle(
                            ghost.x, ghost.y, ghost.width, needed_h
                        )
            self._ghost_bounds = ghost
            if box is not None:
                diag = self._win.active_diagram()
                self._ghost_segments = [
                    reattach_points_for_bounds(seg, box.id, orig, ghost)
                    for seg in diag.activity_segments(box.id)
                ]
        elif self._state == "label_move" and self._label_move is not None:
            seg_id, orig, px, py = self._label_move
            nx = orig.x + (p.x - px)
            ny = orig.y + (p.y - py)
            if snap:
                nx, ny = snap_to_grid(nx), snap_to_grid(ny)
            self._ghost_label = FRectangle(nx, ny, orig.width, orig.height)
        elif self._state == "label_resize" and self._label_resize is not None:
            seg_id, orig = self._label_resize
            w = snap_to_grid(max(p.x - orig.x, LABEL_MIN_W))
            h = snap_to_grid(max(p.y - orig.y, LABEL_MIN_H))
            self._ghost_label = FRectangle(orig.x, orig.y, w, h)
        elif self._state == "arrow" or self._state == "border_arrow":
            self._arrow_cur = p
        elif self._state == "endpoint_drag" and self._endpoint is not None:
            self._arrow_cur = p
            self._ghost_points = self._endpoint_ghost(p)
        elif self._state == "shaft_move" and self._shaft_move is not None:
            seg_id, idx, press_pt = self._shaft_move
            seg = self._win.active_diagram().find_segment(seg_id)
            if seg is not None:
                self._ghost_points = self._pin_border_ends(
                    seg, self._slide_segment(seg, idx, press_pt, p)
                )
        elif self._state == "waypoint_drag" and self._waypoint_drag is not None:
            seg_id, idx = self._waypoint_drag
            seg = self._win.active_diagram().find_segment(seg_id)
            if seg is not None:
                self._ghost_points = self._ghost_arrow_points(seg, idx, p)
        elif self._state == "shaft_drag" and self._shaft_drag is not None:
            seg_id, idx, _ = self._shaft_drag
            seg = self._win.active_diagram().find_segment(seg_id)
            if seg is not None:
                pts = list(seg.points)
                if idx < len(pts):
                    pts = pts[:idx] + [Point(0.0, 0.0)] + pts[idx:]
                else:
                    pts = pts + [Point(0.0, 0.0)]
                ghost_seg = ArrowSegment(
                    id=seg.id, stream_id=seg.stream_id, stream_name=seg.stream_name,
                    start_port=seg.start_port, end_port=seg.end_port, points=pts,
                )
                self._ghost_points = self._ghost_arrow_points(ghost_seg, idx, p)
        self._update_overlays(before)

    def _resize_minimums(self, box: ActivityBox) -> tuple[float, float]:
        """Smallest size a box may be dragged to.

        With auto-fit on, the minimum is whatever holds the name at the box's
        own font size - so shrinking a box can never force the text to shrink
        again.
        """
        if not self._win.autoscale_blocks:
            return MIN_BOX_W, MIN_BOX_H
        # The width floor is the longest word; the height floor depends on
        # the width being dragged to and is applied dynamically in the
        # resize branch of mouseMoveEvent.
        return max(MIN_BOX_W, text_min_width(box)), MIN_BOX_H

    def _resized_bounds(
        self,
        handle: str,
        orig: FRectangle,
        p: Point,
        snap: bool,
        min_w: float = MIN_BOX_W,
        min_h: float = MIN_BOX_H,
    ) -> FRectangle:
        """New bounds when dragging `handle` to point p (anchor corner fixed)."""
        anchor_key = _HANDLE_ANCHORS[handle]
        handles = compute_resize_handles(orig)
        anchor = handles[anchor_key]
        px, py = p.x, p.y
        if snap:
            px, py = snap_to_grid(px), snap_to_grid(py)
        left = min(anchor.x, px)
        top = min(anchor.y, py)
        right = max(anchor.x, px)
        bottom = max(anchor.y, py)
        w, h = clamp_box_dimensions(
            right - left, bottom - top, min_w=min_w, min_h=min_h
        )
        # Grow away from the fixed anchor edge when clamping to minimums
        if anchor.x == left:
            right = left + w
        else:
            left = right - w
        if anchor.y == top:
            bottom = top + h
        else:
            top = bottom - h
        return FRectangle(left, top, right - left, bottom - top)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._panning and event.button() in (
            Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton
        ):
            self._panning = False
            self._pan_start = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        p = self._to_logical(event.position())
        state = self._state
        self._state = "idle"

        if state == "move" and self._move is not None and self._ghost_bounds:
            box_id, _, _, _, _ = self._move
            diag = self._win.active_diagram()
            box = diag.find_activity(box_id)
            g = self._ghost_bounds
            if box is not None and (g.x, g.y) != (box.bounds.x, box.bounds.y):
                self._win.push_command(MoveBoxCommand(diag, box, g.x, g.y))
        elif state == "resize" and self._resize is not None and self._ghost_bounds:
            box_id = self._resize[0]
            diag = self._win.active_diagram()
            box = diag.find_activity(box_id)
            g = self._ghost_bounds
            if box is not None and g != box.bounds:
                self._win.push_command(ResizeBoxCommand(diag, box, g))
        elif state == "arrow" and self._arrow_src is not None:
            # A click without dragging starts a STICKY arrow: the preview
            # follows the mouse and the next click completes it, like the
            # original's START_POINT_ADDING -> END_POINT_ADDING. A drag
            # completes immediately, as before. (Creating an arrow on a
            # zero-length click produced a degenerate one-point segment.)
            if p.distance_to(self._arrow_src[2]) < 3.0:
                self._pending_arrow = self._arrow_src
                self._arrow_cur = p
            else:
                self._finish_arrow(p)
        elif state == "label_move" and self._label_move is not None and self._ghost_label is not None:
            seg_id, orig, _, _ = self._label_move
            seg = self._win.active_diagram().find_segment(seg_id)
            g = self._ghost_label
            if seg is not None and (g.x, g.y) != (orig.x, orig.y):
                self._win.push_command(LabelBoundsCommand(seg, g))
        elif state == "label_resize" and self._label_resize is not None and self._ghost_label is not None:
            seg_id, orig = self._label_resize
            seg = self._win.active_diagram().find_segment(seg_id)
            g = self._ghost_label
            if seg is not None and (g.width, g.height) != (orig.width, orig.height):
                self._win.push_command(LabelBoundsCommand(seg, g))
        elif state == "waypoint_drag" and self._waypoint_drag is not None and self._ghost_points is not None:
            seg_id, _ = self._waypoint_drag
            seg = self._win.active_diagram().find_segment(seg_id)
            if seg is not None:
                committed = self._pin_border_ends(seg, self._ghost_points)
                if committed != list(seg.points):
                    self._win.push_command(ArrowPointsCommand(seg, committed))
        elif state == "shaft_drag" and self._shaft_drag is not None and self._ghost_points is not None:
            seg_id, _, inserted = self._shaft_drag
            seg = self._win.active_diagram().find_segment(seg_id)
            if seg is not None:
                moved_away = any(
                    not math.isclose(gp.x, inserted.x, abs_tol=1e-6)
                    or not math.isclose(gp.y, inserted.y, abs_tol=1e-6)
                    for gp in self._ghost_points
                )
                if moved_away and self._ghost_points != list(seg.points):
                    self._win.push_command(
                        ArrowPointsCommand(seg, self._ghost_points)
                    )
        elif state == "shaft_move" and self._shaft_move is not None and self._ghost_points is not None:
            seg_id, _, _ = self._shaft_move
            seg = self._win.active_diagram().find_segment(seg_id)
            if seg is not None:
                committed = self._pin_border_ends(seg, self._ghost_points)
                if committed != list(seg.points):
                    self._win.push_command(
                        ArrowPointsCommand(
                            seg,
                            committed,
                            # A straight arrow drags its label along.
                            straight_arrow_label_delta(list(seg.points), committed),
                        )
                    )
        elif state == "endpoint_drag" and self._endpoint is not None:
            self._finish_endpoint_drag(p)
        elif state == "border_arrow" and self._border_src is not None:
            self._create_border_arrow(self._border_src, p)

        self._move = None
        self._resize = None
        self._arrow_src = None
        self._label_move = None
        self._label_resize = None
        self._ghost_bounds = None
        self._ghost_label = None
        self._waypoint_drag = None
        self._shaft_drag = None
        self._shaft_move = None
        self._endpoint = None
        self._ghost_points = None
        self._ghost_segments = None
        self._border_src = None
        self.update()

    def _finish_arrow(
        self, p: Point, src: tuple[str, PortSide, Point] | None = None
    ) -> None:
        """Complete arrow drawing with IDEF0 direction semantics.

        ``src`` defaults to the current drag source; the sticky click-click
        flow passes it explicitly.
        """
        source = src if src is not None else self._arrow_src
        if source is None:
            return
        src_id, src_side, src_pt = source
        diag = self._win.active_diagram()
        src_box = diag.find_activity(src_id)
        if src_box is None:
            return

        # Release target: a port hotspot (explicit side choice), or anywhere
        # on another box body (connects to its nearest side) - like the
        # original; anything else lands on the semantically matching border.
        target = self._hotspot_at(p)
        if target is not None and target[0].id != src_id:
            tgt_box, tgt_side, _ = target
        else:
            tgt_box = self._activity_at(p)
            if tgt_box is not None and tgt_box.id != src_id:
                found = find_nearest_port_hotspot(p, tgt_box.bounds, float("inf"))
                tgt_side = found[0] if found is not None else None
            else:
                tgt_box, tgt_side = None, None
        self._create_arrow(src_box, src_side, src_pt, tgt_box, tgt_side, p)

    def _create_arrow(
        self,
        src_box: ActivityBox,
        src_side: PortSide,
        src_pt: Point,
        tgt_box: ActivityBox | None,
        tgt_side: PortSide | None,
        release: Point,
    ) -> None:
        """Create an arrow with strict IDEF0 ICOM direction semantics.

        The grabbed side decides the direction, exactly like the original:
          - RIGHT is an output: the arrow LEAVES the box (towards another box
            or the RIGHT border);
          - LEFT / TOP / BOTTOM are input / control / mechanism: the arrow
            ENTERS the box, coming from another box or from the matching
            border (inputs from the left, controls from the top, mechanisms
            from the bottom).
        """
        diag = self._win.active_diagram()
        # ``src_pt`` is already the attachment point (the caller resolved it
        # through _attach_point, which clamps to the box face).
        # Recomputing the face centre here silently undid that.

        # DFD has no ICOM sides: a flow may leave and enter any side, and the
        # drag decides the direction. Ramus creates the sector with the two
        # clicked pins (DFDFunctionEllipse.mouseClicked), not by flipping the
        # arrow around a RIGHT-means-output rule.
        if diag.decomposition_type is DiagramType.DFD:
            self._create_dfd_arrow(
                src_box, src_side, src_pt, tgt_box, tgt_side, release
            )
            return

        if tgt_box is not None:
            assert tgt_side is not None
            # Attach where the user released, not the face centre — the
            # original Ramus positions the arrow entry anywhere along the
            # face, so arrows can be routed to avoid other boxes.
            tgt_pt = self._attach_point(tgt_box, tgt_side, release)
            if src_side == PortSide.RIGHT:
                # Output: source -> target (arrowhead lands on the target).
                start_port = Port(
                    side=src_side,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id=src_box.id,
                )
                end_port = Port(
                    side=tgt_side,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id=tgt_box.id,
                )
                start_box: ActivityBox | None = src_box
                end_box: ActivityBox | None = tgt_box
                start_pt, end_pt = src_pt, tgt_pt
            else:
                # Input/control/mechanism: target -> source (arrowhead lands
                # on the source box - the arrow enters it).
                start_port = Port(
                    side=tgt_side,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id=tgt_box.id,
                )
                end_port = Port(
                    side=src_side,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id=src_box.id,
                )
                start_box = tgt_box
                end_box = src_box
                start_pt, end_pt = tgt_pt, src_pt
        else:
            # Released on another arrow's shaft? Join the new arrow to it at
            # a junction instead of running to the border.
            junction = self._junction_target_at(release)
            if junction is not None:
                target_seg, at = junction
                if src_side == PortSide.RIGHT:
                    # Output: the arrow LEAVES the box and ends at the
                    # junction (a junction takes no arrowhead, like the
                    # original).
                    start_port = Port(
                        side=src_side,
                        connection_type=ConnectionType.FUNCTION,
                        activity_id=src_box.id,
                    )
                    end_port = Port(
                        side=PortSide.LEFT,
                        connection_type=ConnectionType.SPOT,
                    )
                    moving_end = "end"
                else:
                    # Input/control/mechanism: the arrow ENTERS the box, so
                    # it starts at the junction and its arrowhead lands on
                    # the box face that was grabbed.
                    start_port = Port(
                        side=PortSide.LEFT,
                        connection_type=ConnectionType.SPOT,
                    )
                    end_port = Port(
                        side=src_side,
                        connection_type=ConnectionType.FUNCTION,
                        activity_id=src_box.id,
                    )
                    moving_end = "start"
                # Inherit the joined arrow's stream and styling: the new
                # segment is part of the same flow, so it carries the same
                # name, colour, stroke and font (the original's
                # SectorRefactor.createNewSector copies the stream and the
                # visual attributes from the sector it connects to).
                # The polyline must run from the junction to the box when the
                # box is the destination (moving_end="start"), and from the
                # box to the junction when it is the source. Building it the
                # wrong way round left the box port as the FIRST point, which
                # the junction command then overwrote with the junction point
                # — producing a degenerate there-and-back zigzag.
                #
                # Route it with the Manhattan router rather than a naive L:
                # the junction can sit below the target face, and a plain L
                # then approaches a TOP face from underneath (arrowhead
                # pointing up out of the box). The router goes around and
                # approaches from the correct side.
                start_pt = at if moving_end == "start" else src_pt
                end_pt = src_pt if moving_end == "start" else at
                try:
                    ordered = route_arrow(
                        start_port=start_port,
                        end_port=end_port,
                        start_box=src_box if moving_end == "end" else None,
                        end_box=src_box if moving_end == "start" else None,
                        start_point=start_pt,
                        end_point=end_pt,
                        diagram_width=diag.width,
                        diagram_height=diag.height,
                    )
                except Exception:  # any routing failure falls back
                    log.debug('junction re-route failed; using a plain elbow', exc_info=True)
                    ordered = ensure_manhattan([start_pt, end_pt])
                new_seg = ArrowSegment(
                    id=f"s{self._win.next_id()}",
                    stream_id=target_seg.stream_id,
                    stream_name=target_seg.stream_name,
                    start_port=start_port,
                    end_port=end_port,
                    points=ordered,
                    text=target_seg.text,
                    show_text=False,  # the joined arrow keeps the label
                    show_tilda=target_seg.show_tilda,
                    tilda_pos=target_seg.tilda_pos,
                    stroke_style=target_seg.stroke_style,
                    color=target_seg.color,
                    font_name=target_seg.font_name,
                    font_size=target_seg.font_size,
                    font_style=target_seg.font_style,
                )
                self._win.push_command(
                    CreateJunctionCommand(
                        diag,
                        new_seg,
                        moving_end,
                        target_seg,
                        at,
                        new_seg_id=f"s{self._win.next_id()}",
                        cp_id=f"cp{self._win.next_id()}",
                        add_moving=True,
                    )
                )
                return

            # Border end on the semantically matching side, aligned with the
            # box port (strict IDEF0 placement: inputs from the left border,
            # outputs to the right, controls from the top, mechanisms from
            # the bottom).
            if src_side == PortSide.RIGHT:
                start_port = Port(
                    side=src_side,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id=src_box.id,
                )
                end_port = Port(side=src_side, connection_type=ConnectionType.BORDER)
                start_box = src_box
                end_box = None
                start_pt = src_pt
                end_pt = self._border_point(src_side, src_pt, diag)
            else:
                start_port = Port(
                    side=src_side, connection_type=ConnectionType.BORDER
                )
                end_port = Port(
                    side=src_side,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id=src_box.id,
                )
                start_box = None
                end_box = src_box
                start_pt = self._border_point(src_side, src_pt, diag)
                end_pt = src_pt

        self._spawn_segment(
            diag, start_port, end_port, start_box, end_box, start_pt, end_pt
        )

    def _create_dfd_arrow(
        self,
        src_box: ActivityBox,
        src_side: PortSide,
        src_pt: Point,
        tgt_box: ActivityBox | None,
        tgt_side: PortSide | None,
        release: Point,
    ) -> None:
        """Create a DFD flow: from the grabbed side to the released side.

        Ramus' DFD sectors are plain data flows - the direction is the order
        of the two clicks, and either end may sit on any side of the box.
        """
        diag = self._win.active_diagram()
        if tgt_box is not None and tgt_side is not None:
            self._spawn_segment(
                diag,
                Port(
                    side=src_side,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id=src_box.id,
                ),
                Port(
                    side=tgt_side,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id=tgt_box.id,
                ),
                src_box,
                tgt_box,
                src_pt,
                self._attach_point(tgt_box, tgt_side, release),
            )
            return

        # Released on the sheet border: end the flow on the strip that was
        # released over, not on the IDEF0-matching one.
        strip = self._border_strip_at(release, ending=True)
        if strip is None:
            return
        self._spawn_segment(
            diag,
            Port(
                side=src_side,
                connection_type=ConnectionType.FUNCTION,
                activity_id=src_box.id,
            ),
            Port(side=strip, connection_type=ConnectionType.BORDER),
            src_box,
            None,
            src_pt,
            self._border_point(strip, release, diag),
        )

    def _spawn_segment(
        self,
        diag: Diagram,
        start_port: Port,
        end_port: Port,
        start_box: ActivityBox | None,
        end_box: ActivityBox | None,
        start_pt: Point,
        end_pt: Point,
    ) -> None:
        """Route and push a new arrow segment (shared by all creation paths)."""
        obstacles = [
            b.bounds
            for b in diag.activities
            if b.id not in (getattr(start_box, "id", None), getattr(end_box, "id", None))
        ]
        try:
            points = route_arrow(
                start_port=start_port,
                end_port=end_port,
                start_box=start_box,
                end_box=end_box,
                obstacles=obstacles or None,
                start_point=start_pt,
                end_point=end_pt,
                diagram_width=diag.width,
                diagram_height=diag.height,
            )
        except Exception:  # any routing failure falls back
            log.debug('route failed; using a right-angle polyline', exc_info=True)
            if math.isclose(start_pt.x, end_pt.x, abs_tol=1e-6) or math.isclose(
                start_pt.y, end_pt.y, abs_tol=1e-6
            ):
                points = [start_pt, end_pt]
            else:
                points = [start_pt, Point(end_pt.x, start_pt.y), end_pt]

        # A zero-length polyline is never a real arrow (a stray click used to
        # create one); drop it rather than polluting the model.
        if len(points) < 2 or all(
            math.isclose(points[0].x, pt.x, abs_tol=1e-6)
            and math.isclose(points[0].y, pt.y, abs_tol=1e-6)
            for pt in points[1:]
        ):
            return

        name = f"Arrow {self._win.next_id()}"
        # Size the label bounds to its text so the label is not clipped,
        # and place them where they do not overlap any box; the user can
        # move/resize them afterwards via the label handles.
        from PySide6.QtGui import QFontMetrics

        from slop_ramus.render import default_label_rect

        fm = QFontMetrics(qfont(BOX_FONT_FAMILY, ARROW_FONT_SIZE))
        label_w = float(fm.horizontalAdvance(name)) + 8.0
        label_h = float(fm.height()) + 4.0
        lb = default_label_rect(
            [[pt.x, pt.y] for pt in points],
            label_w,
            label_h,
            [b.bounds for b in diag.activities],
        )
        text_bounds = FRectangle(*lb)
        segment = ArrowSegment(
            id=f"s{self._win.next_id()}",
            stream_id=f"st{self._win.next_id()}",
            stream_name=name,
            start_port=start_port,
            end_port=end_port,
            points=list(points),
            text=name,
            text_bounds=text_bounds,
            **self._win.new_arrow_defaults(),
        )
        self._win.push_command(AddArrowCommand(diag, segment))

    def _create_border_arrow(self, side: PortSide, p: Point) -> None:
        """Create an arrow spawned by pressing in a border strip.

        LEFT/TOP/BOTTOM strips produce arrows coming FROM that border INTO the
        released box (input/control/mechanism); the RIGHT strip produces an
        output FROM the box TO the right border. No mode change needed -
        exactly like the original's border zones.
        """
        diag = self._win.active_diagram()
        # Release target: a port hotspot (explicit side choice), or anywhere
        # on a box body (connects to its nearest side) - like the original.
        target = self._hotspot_at(p)
        if target is not None:
            tgt_box, tgt_side, _ = target
        else:
            tgt_box = self._activity_at(p)
            if tgt_box is None:
                return  # released not on a box: cancel
            found = find_nearest_port_hotspot(p, tgt_box.bounds, float("inf"))
            if found is None:
                return
            tgt_side = found[0]
        tgt_pt = self._attach_point(tgt_box, tgt_side, p)
        if side == PortSide.RIGHT:
            self._spawn_segment(
                diag,
                Port(side=tgt_side, connection_type=ConnectionType.FUNCTION, activity_id=tgt_box.id),
                Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
                tgt_box,
                None,
                tgt_pt,
                self._border_point(PortSide.RIGHT, tgt_pt, diag),
            )
        else:
            self._spawn_segment(
                diag,
                Port(side=side, connection_type=ConnectionType.BORDER),
                Port(side=tgt_side, connection_type=ConnectionType.FUNCTION, activity_id=tgt_box.id),
                None,
                tgt_box,
                self._border_point(side, tgt_pt, diag),
                tgt_pt,
            )

    def _border_point(self, side: PortSide, ref: Point, diag: Diagram) -> Point:
        """Border stub point on `side`, aligned with the box port `ref`."""
        client_h = sheet_metrics(diag.width, diag.height).client_h
        if side == PortSide.LEFT:
            return Point(PART_SPACE, ref.y)
        if side == PortSide.RIGHT:
            return Point(diag.width - PART_SPACE, ref.y)
        if side == PortSide.TOP:
            return Point(ref.x, PART_SPACE)
        return Point(ref.x, client_h - PART_SPACE)

    def wheelEvent(self, event: Any) -> None:
        if event.angleDelta().y() > 0:
            self._win.zoom_in()
        else:
            self._win.zoom_out()

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key.Key_Delete:
            self._win.delete_selected()
        elif event.key() == Qt.Key.Key_Escape:
            self._cancel_interactions()
        else:
            super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        p = self._to_logical(event.position())
        # Double-click opens the pop-up properties editor, like the
        # original's editActive (double-click a function or a sector).
        box = self._activity_at(p)
        if box is not None:
            self._win.select(box.id)
            self._win.edit_selected()
            return
        lbl = self._label_at(p)
        if lbl is not None:
            self._win.select(lbl.id)
            self._win.edit_selected()
            return
        seg = self._segment_at(p)
        if seg is not None:
            self._win.select(seg.id)
            self._win.edit_selected()
            return
        if self._win.mode == "select":
            self._win.add_box_at(p.x, p.y)


# ---------------------------------------------------------------------------
# Editor window
# ---------------------------------------------------------------------------


class EditorWindow(QMainWindow):
    """Main editor window: canvas + properties panel + menus + undo stack.

    Signals:
        modelChanged      the document changed (edit, undo, redo, load)
        selectionChanged  the selected element changed
    These drive the live MCP server's revision counter and change feed.
    """

    modelChanged = Signal()
    selectionChanged = Signal()

    def __init__(self, path: str | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Slop Ramus Editor")
        self.resize(1180, 760)

        from slop_ramus import app_settings

        self._settings = app_settings.load()
        self._root: Diagram = Diagram("d_root", "Model", node_index="A0")
        self._crumbs: list[Diagram] = [self._root]
        self._selected_id: str | None = None
        self._zoom = 1.0
        self._snap = self._settings.snap
        self._show_overlaps = False
        self._overlap_report: Any = None
        self._mode = "select"
        self._mode_actions: dict[str, QAction] = {}
        self._id_seq = 0
        self._path: str | None = None
        self._fmt: str | None = None
        self._expected: Any = None
        self._dirty = False
        self._rsf_archive = None
        self._line_width = self._settings.line_width
        self._autoscale_blocks = self._settings.autoscale_blocks
        self._new_arrow_transparent = self._settings.new_arrow_transparent
        self._new_arrow_alignment = self._settings.new_arrow_alignment
        self._new_arrow_font_size = self._settings.new_arrow_font_size
        self._settings_open = False
        self._settings_drawer: QFrame | None = None
        self._settings_anim: QPropertyAnimation | None = None
        self.undo_stack = GUIUndoStack()

        self.canvas = EditorCanvas(self)
        self.properties = QPlainTextEdit()
        self.properties.setReadOnly(True)
        panel = QWidget()
        panel.setFixedWidth(280)
        panel_layout = QVBoxLayout(panel)
        panel_layout.addWidget(QLabel("Properties / Diagnostics"))
        panel_layout.addWidget(self.properties)

        central = QWidget()
        layout = QHBoxLayout(central)
        # The middle is a stack: the sheet, or - until the notation is
        # picked at launch - the screen that asks for it.
        self._startup = NotationChooser(central)
        self._startup.chosen.connect(self.start_model)
        self._middle = QStackedWidget(central)
        self._middle.addWidget(self.canvas)
        self._middle.addWidget(self._startup)
        layout.addWidget(self._middle, 1)
        layout.addWidget(panel)
        self.setCentralWidget(central)
        self._build_settings_drawer(central)

        # Model tree: every level in one panel, dockable and toggleable.
        from slop_ramus.icons import icon as bundled_icon

        self.model_tree = ModelTree(self)
        self._tree_dock = QDockWidget("Model", self)
        self._tree_dock.setObjectName("modelTreeDock")
        self._tree_dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._tree_dock.setWidget(self.model_tree)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._tree_dock)
        self._tree_action = QAction("Model &Tree", self)
        self._tree_action.setShortcut("Ctrl+Shift+M")
        self._tree_action.setCheckable(True)
        self._tree_action.setChecked(True)
        self._tree_action.setToolTip("Model tree (Ctrl+Shift+M)")
        self._tree_action.setStatusTip("Model tree (Ctrl+Shift+M)")
        tree_icon = bundled_icon("model_tree")
        if tree_icon is not None:
            self._tree_action.setIcon(tree_icon)
        self._tree_action.toggled.connect(self._tree_dock.setVisible)
        self._tree_dock.visibilityChanged.connect(self._tree_action.setChecked)
        self.model_tree.diagramActivated.connect(self.open_diagram)
        self.model_tree.rebuild()

        # Space key tracking for pan: use an application-level event
        # filter so space works regardless of which child has focus.

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        # Live MCP server. With "start automatically" saved it comes up with
        # the window, so an agent's client configuration never has to change.
        from slop_ramus.mcp.live import LiveMcpServer
        from slop_ramus.mcp.settings import load as load_mcp_settings

        self.mcp = LiveMcpServer(self)
        if load_mcp_settings().autostart:
            QTimer.singleShot(0, self._autostart_mcp)
        # Keep the overlap outlines live: recompute whenever the model edits.
        self.modelChanged.connect(self._refresh_overlaps)
        self.modelChanged.connect(self.model_tree.rebuild)
        # Bumped on every document change so the canvas can reuse its
        # pre-rendered sheet until something actually changes.
        self._content_revision = 0
        self.modelChanged.connect(self._bump_content_revision)

        self._build_toolbar()
        self._build_menus()
        self._update_status()
        if path:
            self.load_path(path)

    # -- model access --------------------------------------------------------

    def active_diagram(self) -> Diagram:
        return self._crumbs[-1]

    def selected_id(self) -> str | None:
        return self._selected_id

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def snap_enabled(self) -> bool:
        return self._snap

    @property
    def mode(self) -> str:
        """Active drawing-tool mode: 'select' | 'box' | 'arrow'."""
        return self._mode

    def set_mode(self, mode: str) -> None:
        """Switch the drawing-tool mode and sync the toolbar buttons."""
        if mode not in MODES or mode == self._mode:
            return
        self._mode = mode
        self.canvas._cancel_interactions()
        for name, act in self._mode_actions.items():
            act.setChecked(name == mode)
        self._update_status()

    def next_id(self) -> int:
        self._id_seq += 1
        return self._id_seq

    def _sync_id_seq(self) -> None:
        """Bump the id counter past any a<N>/s<N>/st<N> ids in the loaded model
        so newly created elements never collide."""
        seq = 0
        for d in self._root.all_diagrams():
            for a in d.activities:
                m = re.fullmatch(r"a(\d+)", a.id)
                if m:
                    seq = max(seq, int(m.group(1)))
            for s in d.segments:
                m = re.fullmatch(r"s(\d+)", s.id)
                if m:
                    seq = max(seq, int(m.group(1)))
                m = re.fullmatch(r"st(\d+)", s.stream_id)
                if m:
                    seq = max(seq, int(m.group(1)))
        self._id_seq = seq

    def select(self, item_id: str | None) -> None:
        self._selected_id = item_id
        self._show_selection()
        self.canvas.update()

        self.selectionChanged.emit()
    def push_command(self, cmd: GUICommand) -> None:
        self.undo_stack.push(cmd)
        self._dirty = True
        self._show_selection()
        self.canvas.update()
        self._update_status()
        self.modelChanged.emit()

    # -- file loading / saving ------------------------------------------------

    def load_path(self, path: str) -> bool:
        """Load any supported format into the editor (replaces current model)."""
        rsf_archive = None
        try:
            with open(path, "rb") as f:
                head = f.read(2)
            if head == b"PK":
                # Keep the loaded archive: saving updates it in place, so the
                # original file's structure (qualifiers, attributes, user
                # files...) survives and the result opens in original Ramus.
                diagram, rsf_archive = load_rsf_with_archive(path)
                fmt = "rsf"
            else:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError("not a JSON object")
                if "model" in data or "schema_version" in data:
                    diagram = load_json(path)
                    fmt = "idef0"
                elif "activities" in data or "arrows" in data:
                    self._expected = data.get("expected_boundary_streams")
                    diagram = doc_to_diagram(data)
                    fmt = "doc"
                else:
                    raise ValueError("unrecognized model format")
        except Exception as e:
            log.exception("failed to open %s", path)
            QMessageBox.critical(self, "Open error", f"Failed to open {path}:\n{e}")
            return False

        self._rsf_archive = rsf_archive

        self._root = diagram
        # A decomposition keeps whatever visuals it had when it was created
        # (the original only copies them in addLevel), so a file saved before
        # its arrows were recoloured would still show black stubs. Sync them
        # from the parent diagrams on load so the colours actually show.
        sync_all_boundary_visuals(diagram)
        # Open the A0 working view by default (a single-box root is the A-0
        # context; the original opens its decomposition).
        view = _default_view(diagram)
        self._crumbs = [diagram] if view is diagram else [diagram, view]
        self.model_tree.rebuild()
        self._path = path
        self._fmt = fmt
        self._selected_id = None
        self.undo_stack = GUIUndoStack()
        self._dirty = False
        self._sync_id_seq()
        self.properties.setPlainText("")
        self._update_title()
        self._update_status()
        self.canvas.update()
        return True

    def save(self) -> bool:
        """Save back to the loaded path and format."""
        if self._path is None or self._fmt is None:
            return self.save_as()
        return self._save_to(self._path, self._fmt)

    def save_as(self) -> bool:
        path, selected = QFileDialog.getSaveFileName(
            self,
            "Save model as",
            self._path or "",
            "IDEF0 JSON (*.idef0.json);;Ramus archive (*.rsf);;"
            "MCP document (*.rsf *.json)",
        )
        if not path:
            return False
        if "idef0" in (selected or ""):
            fmt = "idef0"
        elif "Ramus" in (selected or ""):
            fmt = "rsf"
        else:
            fmt = "doc"
        if fmt == "doc" and self._root.child_diagrams:
            QMessageBox.warning(
                self,
                "Hierarchy not saved",
                "The MCP document format stores a single diagram level. "
                "Child decompositions will not be saved; use .idef0.json "
                "or .rsf for full hierarchy.",
            )
        return bool(self._save_to(path, fmt))

    def _save_to(self, path: str, fmt: str) -> bool:
        try:
            if fmt == "rsf":
                save_rsf(self._root, path, original_archive=self._rsf_archive)
            elif fmt == "idef0":
                save_json(self._root, path)
            else:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(
                        diagram_to_doc(self._root, self._expected),
                        f,
                        indent=2,
                        ensure_ascii=False,
                    )
        except OSError as e:
            log.exception("failed to save %s", path)
            QMessageBox.critical(self, "Save error", f"Failed to save {path}:\n{e}")
            return False
        except Exception as e:
            log.exception("failed to save %s", path)
            QMessageBox.critical(self, "Save error", f"Failed to save {path}:\n{e}")
            return False
        self._path = path
        self._fmt = fmt
        self._dirty = False
        self._update_title()
        self._update_status()
        return True

    # -- editing actions --------------------------------------------------------

    def add_box_at(self, x: float, y: float) -> None:
        """Add an activity box centered near (x, y)."""
        diag = self.active_diagram()
        if not self.can_add_box(diag):
            self._refuse_box_add()
            return
        if self._snap:
            x, y = snap_to_grid(x), snap_to_grid(y)
        box = ActivityBox(
            id=f"a{self.next_id()}",
            node_number=str(len(diag.activities) + 1),
            name=f"Activity {len(diag.activities) + 1}",
            bounds=FRectangle(
                x - DEFAULT_BOX_W / 2.0,
                y - DEFAULT_BOX_H / 2.0,
                DEFAULT_BOX_W,
                DEFAULT_BOX_H,
            ),
        )
        self.push_command(AddBoxCommand(diag, box))
        if self._autoscale_blocks:
            self.apply_autoscale()
        self.select(box.id)

    def edit_selected(self) -> None:
        """Open the pop-up properties editor for the selected box or arrow.

        The original opens FunctionOptionsDialog on a double-clicked function
        and ArrowOptionstDialog on a double-clicked sector (MovingArea.
        editActive); this is the same flow: a modal dialog, and one undoable
        command carrying all the edits when the user presses OK.
        """
        diag = self.active_diagram()
        sel = self._selected_id
        if sel is None:
            return
        box = diag.find_activity(sel)
        if box is not None:
            old = {
                "name": box.name,
                "node_number": box.node_number,
                "background_color": box.background_color,
                "foreground_color": box.foreground_color,
                "font_name": box.font_name,
                "font_size": box.font_size,
                "font_style": box.font_style,
                "function_type": box.function_type,
                "decomposition_type": box.decomposition_type,
                "status": box.status,
                "owner_id": box.owner_id,
            }
            dlg = ActivityPropertiesDialog(self, box)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                new = dlg.values()
                if any(new[k] != old[k] for k in old):
                    self.push_command(ActivityPropertiesCommand(box, old, new))
                    if self._autoscale_blocks:
                        self.apply_autoscale()
            return
        seg = diag.find_segment(sel)
        if seg is not None:
            old = {
                "text": seg.text,
                "stream_name": seg.stream_name,
                "show_text": seg.show_text,
                "show_tilda": seg.show_tilda,
                "tilda_pos": seg.tilda_pos,
                "start_tunnel": seg.start_tunnel,
                "end_tunnel": seg.end_tunnel,
                "color": seg.color,
                "stroke_style": seg.stroke_style,
                "text_bounds": seg.text_bounds,
                "font_name": seg.font_name,
                "font_size": seg.font_size,
                "font_style": seg.font_style,
                "alternative_text": seg.alternative_text,
                "text_alignment": seg.text_alignment,
                "transparent_label": seg.transparent_label,
            }
            dlg = ArrowPropertiesDialog(self, seg)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                new = dlg.values()
                if any(new[k] != old[k] for k in old):
                    self.push_command(ArrowPropertiesCommand(seg, old, new))
                    if (
                        seg.color != old["color"]
                        or seg.stroke_style != old["stroke_style"]
                        or seg.font_name != old["font_name"]
                        or seg.font_size != old["font_size"]
                        or seg.font_style != old["font_style"]
                    ):
                        self._restyle_decomposition_stubs(diag, seg)

    def _restyle_decomposition_stubs(self, diag: Diagram, seg: ArrowSegment) -> None:
        """Push an arrow's new visuals onto its decomposition's boundary stub."""
        for box in diag.activities:
            if box.decomposition_id is None:
                continue
            if box.id not in (
                seg.start_port.activity_id,
                seg.end_port.activity_id,
            ):
                continue
            child = diag.find_diagram(box.decomposition_id)
            if child is not None:
                sync_boundary_visuals(diag, child, box.id)

    def rename_selected(self, new_name: str | None = None) -> None:
        """Quick-rename: set the selected element's name directly.

        With no name given, opens the full properties editor instead
        (edit_selected).
        """
        if new_name is None:
            self.edit_selected()
            return
        diag = self.active_diagram()
        sel = self._selected_id
        if sel is None:
            return
        box = diag.find_activity(sel)
        seg = diag.find_segment(sel) if box is None else None
        if box is None and seg is None:
            return
        if not new_name:
            return
        if box is not None:
            box.name = new_name
        else:
            assert seg is not None
            seg.text = new_name
            seg.stream_name = new_name
        self._dirty = True
        if box is not None and self._autoscale_blocks:
            self.apply_autoscale()
        self._show_selection()
        self.canvas.update()

    def detach_endpoint(self, which: str) -> None:
        """Detach an arrow end from its activity box.

        The end becomes a boundary (BORDER) port on the nearest diagram edge,
        which is the only way an IDEF0 arrow can exist without a box: the
        metamodel has no unattached ports. `which` is "start", "end", or
        "both". Undoable.
        """
        diag = self.active_diagram()
        sel = self._selected_id
        if sel is None:
            return
        seg = diag.find_segment(sel)
        if seg is None:
            return
        targets = (
            ("start", "end") if which == "both" else (which,)
        )
        attached = [
            w
            for w in targets
            if (
                seg.start_port if w == "start" else seg.end_port
            ).connection_type
            == ConnectionType.FUNCTION
        ]
        if not attached:
            self.statusBar().showMessage(
                "Detach: that end is not attached to a block"
            )
            return
        self.push_command(DetachEndpointCommand(diag, seg, which))
        self.statusBar().showMessage(
            f"Detached {', '.join(attached)} end(s) of '{seg.text or seg.stream_name}'"
        )

    def delete_selected(self) -> None:
        """Delete the selected activity (with connected arrows) or arrow."""
        diag = self.active_diagram()
        sel = self._selected_id
        if sel is None:
            return
        box = diag.find_activity(sel)
        if box is not None:
            self.push_command(DeleteActivityCommand(diag, box))
        else:
            seg = diag.find_segment(sel)
            if seg is not None:
                self.push_command(DeleteArrowCommand(diag, seg))
        self.select(None)

    def undo(self) -> None:
        if self.undo_stack.undo():
            self._dirty = True
            self._show_selection()
            self.canvas.update()
            self._update_status()
            self.modelChanged.emit()

    def redo(self) -> None:
        if self.undo_stack.redo():
            self._dirty = True
            self._show_selection()
            self.canvas.update()
            self._update_status()
            self.modelChanged.emit()

    # -- hierarchy ------------------------------------------------------------

    def decompose_selected(self) -> None:
        """Decompose the selected activity into a child diagram with stubs.

        A function can only be decomposed once (the original refuses a
        second attempt with "function is locked"). Asking again syncs the
        existing child's boundary arrows from the parent instead of adding
        a duplicate child diagram.
        """
        diag = self.active_diagram()
        sel = self._selected_id
        if sel is None:
            return
        box = diag.find_activity(sel)
        if box is None:
            return
        if not box.can_decompose:
            # MovingArea.addLevel returns early for the non-process rows:
            # an external reference or a data store has no decomposition.
            self.statusBar().showMessage(
                f"{box.function_type.label} rows are never decomposed.",
                4000,
            )
            return
        if box.decomposition_id is not None:
            child = diag.find_diagram(box.decomposition_id)
            if child is not None:
                sync_boundary_visuals(diag, child, box.id)
                self.canvas.update()
                self._update_status()
                return
        # Ramus asks before the level exists (MovingArea.down -> the context
        # master dialog, whose answer is function.setDecompositionType); the
        # prompt is seeded from the box so the common case is one Enter.
        dlg = DecomposeDialog(self, box, f"A{len(diag.activities)} level")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        title = dlg.title()
        child = decompose_activity(diag, box.id, child_title=title or None)
        self.push_command(
            DecomposeCommand(diag, child, box, dlg.decomposition_type())
        )

    def drill_down(self) -> None:
        """Open the decomposition of the selected activity."""
        diag = self.active_diagram()
        sel = self._selected_id
        if sel is None:
            return
        box = diag.find_activity(sel)
        if box is None or box.decomposition_id is None:
            return
        child = diag.find_diagram(box.decomposition_id)
        if child is None:
            return
        self._crumbs.append(child)
        self.model_tree.sync_active()
        self._selected_id = None
        self.properties.setPlainText("")
        self.canvas.update()
        self._update_status()

    def can_add_box(self, diag: Diagram) -> bool:
        """Ramus' canAddOnContext: an IDEF0 context takes no second box.

        MovingArea.canAddOnContext allows any box while the level is DFD or
        DFDS, and on the base (context) function it refuses once one of the
        existing boxes is a *process* - the context is a single function box.
        Externals/data stores are still allowed while none is a process.
        """
        if diag is not self._root:
            return True
        if diag.decomposition_type is not DiagramType.IDEF0:
            return True
        # Our root doubles as the working level for a single-level model, so
        # only the genuine context case is refused: exactly one process box.
        return not (
            len(diag.activities) == 1
            and diag.activities[0].function_type.is_process
        )

    def _refuse_box_add(self) -> None:
        self.statusBar().showMessage(
            "An IDEF0 context holds a single function box; switch the level to "
            "DFD (Diagram > Level notation) or edit a decomposition level.",
            6000,
        )

    def set_level_type(self, value: DiagramType) -> None:
        """Draw the level on screen as IDEF0, DFD or DFDS (one undo step).

        The notation belongs to the decomposed function, so it is set on the
        parent activity as well; the root level carries its own.
        """
        diag = self.active_diagram()
        box = None
        if diag.parent_activity_id:
            for candidate in self._root.all_diagrams():
                found = candidate.find_activity(str(diag.parent_activity_id))
                if found is not None:
                    box = found
                    break
        if diag.decomposition_type is value and (
            box is None or box.decomposition_type is value
        ):
            return
        self.push_command(SetLevelTypeCommand(diag, box, value))
        self._sync_notation_actions()

    def _sync_level_types(self) -> None:
        """Copy each parent function's notation onto its child level.

        Ramus reads ``activeFunction.getDecompositionType()`` at paint time, so
        the type is always the function's. Our Diagram keeps a copy made when
        the level was created, which went stale as soon as the dialog changed
        the box afterwards.
        """
        diagrams = self._root.all_diagrams()
        for diag in diagrams:
            if not diag.parent_activity_id:
                continue
            for candidate in diagrams:
                box = candidate.find_activity(str(diag.parent_activity_id))
                if box is not None:
                    if diag.decomposition_type is not box.decomposition_type:
                        diag.decomposition_type = box.decomposition_type
                    break

    def _sync_notation_actions(self) -> None:
        """Check the notation action that matches the level on screen.

        Also shows the DFD-only tools, as ``IDEFPanel`` does for a DFD level -
        they are the two box kinds a DFD has and an IDEF0 diagram does not.
        """
        current = self.active_diagram().decomposition_type
        action = self._notation_actions.get(current)
        if action is not None:
            action.setChecked(True)
        dfd_tools = getattr(self, "_dfd_actions", None)
        if dfd_tools:
            for tool in dfd_tools:
                tool.setVisible(current is DiagramType.DFD)

    def open_diagram(self, diagram_id: str) -> None:
        """Show the level with this id (the model tree drives this)."""
        path = self._path_to(self._root, diagram_id)
        if path is None:
            return
        self._crumbs = path
        self._selected_id = None
        self.properties.setPlainText("")
        self.canvas.update()
        self._update_status()
        self.model_tree.sync_active()

    @staticmethod
    def _path_to(diagram: Diagram, diagram_id: str) -> list[Diagram] | None:
        """Breadcrumb path from ``diagram`` down to ``diagram_id``."""
        if diagram.id == diagram_id:
            return [diagram]
        for child in diagram.child_diagrams:
            sub = EditorWindow._path_to(child, diagram_id)
            if sub is not None:
                return [diagram, *sub]
        return None

    def root_diagram(self) -> Diagram:
        return self._root

    def go_up(self) -> None:
        """Navigate to the parent diagram."""
        if len(self._crumbs) > 1:
            self._crumbs.pop()
            self.model_tree.sync_active()
            self._selected_id = None
            self.properties.setPlainText("")
            self.canvas.update()
            self._update_status()

    # -- diagnostics -------------------------------------------------------------

    def run_diagnostics(self) -> None:
        """Validate the active diagram and show issues in the side panel."""
        diag = self.active_diagram()
        parent = self._crumbs[-2] if len(self._crumbs) > 1 else None
        report = DiagnosticEngine.validate(diag, parent)
        lines: list[str] = []
        if report.is_valid and not report.warnings:
            lines.append("No issues found.")
        for issue in report.issues:
            lines.append(
                f"[{issue['severity']}] {issue['code']}: {issue['message']}"
            )
        self.properties.setPlainText("\n".join(lines))

    # -- zoom ------------------------------------------------------------------

    def zoom_in(self) -> None:
        self._zoom = min(self._zoom * 1.25, 8.0)
        self.canvas.update()
        self._update_status()

    def zoom_out(self) -> None:
        self._zoom = max(self._zoom / 1.25, 0.25)
        self.canvas.update()
        self._update_status()

    _pan_x: float = 0.0
    _pan_y: float = 0.0

    def pan_by(self, dx: float, dy: float) -> None:
        """Pan the canvas by (dx, dy) device pixels.

        Dragging right moves the content right (grab-and-drag semantics):
        the pan offset is subtracted from the letterbox origin in _fit().
        """
        self._pan_x -= dx
        self._pan_y -= dy
        self.canvas.update()

    def zoom_fit(self) -> None:
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self.canvas.update()
        self._update_status()

    # -- UI plumbing -----------------------------------------------------------

    def _show_selection(self) -> None:
        sel = self._selected_id
        if sel is None:
            return
        diag = self.active_diagram()
        box = diag.find_activity(sel)
        if box is not None:
            self.properties.setPlainText(
                json.dumps(
                    {
                        "kind": "activity",
                        "id": box.id,
                        "node_number": box.node_number,
                        "name": box.name,
                        "bounds": box.bounds.to_dict(),
                        "decomposition_id": box.decomposition_id,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return
        seg = diag.find_segment(sel)
        if seg is not None:
            self.properties.setPlainText(
                json.dumps(
                    {
                        "kind": "arrow",
                        "id": seg.id,
                        "name": seg.text or seg.stream_name,
                        "start_port": seg.start_port.to_dict(),
                        "end_port": seg.end_port.to_dict(),
                        "points": [p.to_list() for p in seg.points],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )

    def _update_title(self) -> None:
        name = self.active_diagram().title or "Model"
        dirty = " *" if self._dirty else ""
        self.setWindowTitle(f"{name}{dirty} — Slop Ramus Editor")

    def _update_status(self) -> None:
        self._sync_level_types()
        self._sync_notation_actions()
        diag = self.active_diagram()
        crumbs = " ▸ ".join(d.node_index or d.id for d in self._crumbs)
        sel = ""
        if self._selected_id is not None:
            box = diag.find_activity(self._selected_id)
            if box is not None:
                sel = f" | selected: {box.name}"
            else:
                seg = diag.find_segment(self._selected_id)
                if seg is not None:
                    sel = (
                        f" | selected: {seg.text or seg.stream_name}"
                        " (drag shaft: move | Ctrl+drag: break |"
                        " drag tip: re-attach)"
                    )
        self.statusBar().showMessage(
            f"{crumbs} | {len(diag.activities)} activities, "
            f"{len(diag.segments)} arrows{sel} | zoom {self._zoom:.0%}"
        )
        self._update_title()

    def _build_toolbar(self) -> None:
        """Main toolbar: file, undo/redo, drawing-tool modes, zoom, navigation.

        Icons come from the bundled Breeze set (``slop_ramus/icons/``) so the
        toolbar looks the same everywhere - see ``slop_ramus/icons.py``.
        """
        from PySide6.QtWidgets import QToolBar

        from slop_ramus.icons import icon as bundled_icon

        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        tb.setIconSize(QSize(22, 22))
        self.addToolBar(tb)

        def add(text: str, handler: Any, icon_name: str) -> QAction:
            act = QAction(text, self)
            ico = bundled_icon(icon_name)
            if ico is not None:
                act.setIcon(ico)
            act.setToolTip(text)
            act.setStatusTip(text)
            act.triggered.connect(handler)
            tb.addAction(act)
            return act

        add("New", self._new_model, "new")
        add("Open", self._open_dialog, "open")
        add("Save", lambda: self.save(), "save")
        tb.addSeparator()
        add("Undo", self.undo, "undo")
        add("Redo", self.redo, "redo")
        tb.addSeparator()

        group = QActionGroup(self)
        for mode_name, label in (
            ("select", "Select"),
            ("box", "Add Box"),
            ("arrow", "Draw Arrow"),
        ):
            act = QAction(label, self)
            ico = bundled_icon(mode_name)
            if ico is not None:
                act.setIcon(ico)
            act.setCheckable(True)
            act.setChecked(mode_name == self._mode)
            act.setToolTip(label)
            act.setStatusTip(label)
            act.triggered.connect(
                lambda checked, m=mode_name: self.set_mode(m)
            )
            group.addAction(act)
            tb.addAction(act)
            self._mode_actions[mode_name] = act
        tb.addSeparator()
        add("Zoom In", self.zoom_in, "zoom_in")
        add("Zoom Out", self.zoom_out, "zoom_out")
        add("Fit", self.zoom_fit, "fit")
        tb.addSeparator()
        add("Go Up", self.go_up, "go_up")
        add("Drill Down", self.drill_down, "drill_down")
        tb.addSeparator()
        add("Diagnostics", self.run_diagnostics, "diagnostics")
        tb.addAction(self._tree_action)
        tb.addSeparator()
        # IDEFPanel adds these two tools only while the active function's
        # decomposition type is DFD (EXTERNAL_REFERENCE_TOOL, DATA_STORE_TOOL).
        self._dfd_actions = [
            add(
                "Add External Reference",
                lambda: self.add_box_staircase(FunctionType.EXTERNAL_REFERENCE),
                "new",
            ),
            add(
                "Add Data Store",
                lambda: self.add_box_staircase(FunctionType.DATA_STORE),
                "new",
            ),
        ]

        # Settings button pinned to the rightmost end of the toolbar.
        spacer = QWidget(tb)
        spacer.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        tb.addWidget(spacer)
        self._overlap_action = QAction("Show overlaps", self)
        overlap_icon = bundled_icon("overlaps")
        if overlap_icon is not None:
            self._overlap_action.setIcon(overlap_icon)
        self._overlap_action.setCheckable(True)
        self._overlap_action.setToolTip(
            "Outline every object that overlaps another in red"
        )
        self._overlap_action.setStatusTip(
            "Outline every object that overlaps another in red"
        )
        self._overlap_action.toggled.connect(self.toggle_overlaps)
        tb.addAction(self._overlap_action)
        tb.addSeparator()
        add("MCP server", self.open_mcp_dialog, "diagnostics")
        add("Settings", self.toggle_settings_drawer, "settings")

    # -- overlap highlighting -------------------------------------------

    @property
    def show_overlaps(self) -> bool:
        return self._show_overlaps

    def overlap_report(self) -> Any:
        """Cached overlap report for the active level (None when disabled)."""
        return self._overlap_report if self._show_overlaps else None

    @property
    def content_revision(self) -> int:
        """Monotonic counter of document changes (for render caches)."""
        return self._content_revision

    def _bump_content_revision(self) -> None:
        self._content_revision += 1

    def _refresh_overlaps(self) -> None:
        """Recompute the active level's overlaps when highlighting is on."""
        if not self._show_overlaps:
            self._overlap_report = None
            return
        from slop_ramus.core.overlaps import find_overlaps

        self._overlap_report = find_overlaps(self.active_diagram())
        self.canvas.update()

    def toggle_overlaps(self, checked: bool | None = None) -> None:
        """Turn the red overlap outlines on or off (one toolbar toggle).

        Switching on always re-checks from scratch, so objects that stopped
        colliding while it was off are not shown stale.
        """
        self._show_overlaps = (
            not self._show_overlaps if checked is None else bool(checked)
        )
        if hasattr(self, "_overlap_action"):
            self._overlap_action.setChecked(self._show_overlaps)
        self._refresh_overlaps()
        if self._show_overlaps:
            report = self._overlap_report
            count = len(report.pairs) if report is not None else 0
            self.statusBar().showMessage(
                f"Overlaps: {count} overlapping pair(s)"
                if count
                else "Overlaps: none on this level"
            )
        else:
            self.canvas.update()
            self.statusBar().showMessage("Overlap highlighting off")

    def _autostart_mcp(self) -> None:
        """Bring the MCP listener up on launch when the setting is saved."""
        if self.mcp.running:
            return
        try:
            self.mcp.start_from_settings()
        except Exception as error:  # noqa: BLE001 - surfaced in the status bar
            self.mcp.status = f"MCP autostart failed: {error}"
            self.mcp.changed.emit()

    def open_mcp_dialog(self) -> None:
        """Open the MCP server control dialog (enable/disable + copy config)."""
        from slop_ramus.mcp_dialog import McpDialog

        dialog = McpDialog(self.mcp, self)
        dialog.exec()

    def _new_model(self) -> None:
        """Start an empty model (context diagram with no boxes yet)."""
        from PySide6.QtWidgets import QMessageBox

        if self._dirty:
            answer = QMessageBox.question(
                self,
                "Unsaved changes",
                "Discard unsaved changes and start a new model?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._root = Diagram("d_root", "Model", node_index="A0")
        self._crumbs = [self._root]
        self._path = None
        self._fmt = None
        self._rsf_archive = None
        self._selected_id = None
        self.undo_stack = GUIUndoStack()
        self._dirty = False
        self._id_seq = 0
        self.properties.setPlainText("")
        self._update_title()
        self._update_status()
        self.canvas.update()

    def start_model(self, notation: DiagramType) -> None:
        """Begin an empty model drawn in the notation picked at start-up."""
        self._new_model()
        self._root.decomposition_type = notation
        self._update_status()
        # The chooser gives the middle back: the sheet is what is drawn now.
        self._middle.setCurrentWidget(self.canvas)
        # Nothing was edited, but the canvas cache is keyed on this counter.
        self.modelChanged.emit()

    def show_notation_choice(self) -> None:
        """Fill the middle of the window with the start-up notation screen."""
        self._middle.setCurrentWidget(self._startup)

    # -- settings drawer -----------------------------------------------------

    def _build_settings_drawer(self, parent: QWidget) -> None:
        """Settings panel that slides in from the right edge of the canvas."""
        drawer = QFrame(parent)
        drawer.setObjectName("settingsDrawer")
        drawer.setFrameShape(QFrame.Shape.StyledPanel)
        from slop_ramus.palette import drawer_stylesheet

        # Background AND text colour are explicit: a stylesheet-ed parent
        # otherwise leaves child labels/check boxes on the style's default
        # foreground, which is black-on-black in a dark theme.
        drawer.setStyleSheet(drawer_stylesheet(self.palette()))
        drawer.setFixedWidth(300)

        layout = QVBoxLayout(drawer)
        layout.setContentsMargins(12, 12, 12, 12)
        title = QLabel("Settings", drawer)
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)

        self._autoscale_check = QCheckBox(
            "Auto-fit block size to text", drawer
        )
        self._autoscale_check.setChecked(self._autoscale_blocks)
        self._autoscale_check.toggled.connect(self.set_autoscale_blocks)
        layout.addWidget(self._autoscale_check)

        hint = QLabel(
            "When on, an activity box grows to fit its whole name at the set "
            "font size instead of the text shrinking to fit the box.",
            drawer,
        )
        hint.setWordWrap(True)
        hint.setProperty("role", "hint")
        layout.addWidget(hint)

        # Arrow stroke width: thicker lines are easier to grab while editing,
        # thinner ones look right in an export.
        layout.addSpacing(8)
        width_row = QWidget(drawer)
        width_layout = QHBoxLayout(width_row)
        width_layout.setContentsMargins(0, 0, 0, 0)
        width_layout.addWidget(QLabel("Arrow thickness:", width_row))
        self._line_width_spin = QDoubleSpinBox(width_row)
        self._line_width_spin.setRange(0.5, 6.0)
        self._line_width_spin.setSingleStep(0.5)
        self._line_width_spin.setDecimals(1)
        self._line_width_spin.setValue(self._line_width)
        self._line_width_spin.valueChanged.connect(self.set_line_width)
        width_layout.addWidget(self._line_width_spin)
        width_layout.addStretch(1)
        layout.addWidget(width_row)

        width_hint = QLabel(
            "Stroke width for every arrow. Raise it to make shafts easier to "
            "grab, lower it before exporting.",
            drawer,
        )
        width_hint.setWordWrap(True)
        width_hint.setProperty("role", "hint")
        layout.addWidget(width_hint)

        # Defaults for arrows drawn from now on. Each applies at creation
        # time, so existing arrows keep whatever the properties dialog set.
        layout.addSpacing(12)
        new_title = QLabel("New arrows", drawer)
        new_title.setStyleSheet("font-weight: bold;")
        layout.addWidget(new_title)

        self._new_arrow_transparent_check = QCheckBox(
            "Transparent label", drawer
        )
        self._new_arrow_transparent_check.setChecked(self._new_arrow_transparent)
        self._new_arrow_transparent_check.toggled.connect(
            self.set_new_arrow_transparent
        )
        layout.addWidget(self._new_arrow_transparent_check)

        align_row = QWidget(drawer)
        align_layout = QHBoxLayout(align_row)
        align_layout.setContentsMargins(0, 0, 0, 0)
        align_layout.addWidget(QLabel("Label alignment:", align_row))
        self._new_arrow_align_combo = QComboBox(align_row)
        for key, text in (
            ("left", "Left"),
            ("center", "Centre"),
            ("right", "Right"),
        ):
            self._new_arrow_align_combo.addItem(text, key)
        self._new_arrow_align_combo.setCurrentIndex(
            max(0, self._new_arrow_align_combo.findData(self._new_arrow_alignment))
        )
        self._new_arrow_align_combo.currentIndexChanged.connect(
            lambda _i: self.set_new_arrow_alignment(
                str(self._new_arrow_align_combo.currentData())
            )
        )
        align_layout.addWidget(self._new_arrow_align_combo)
        align_layout.addStretch(1)
        layout.addWidget(align_row)

        size_row = QWidget(drawer)
        size_layout = QHBoxLayout(size_row)
        size_layout.setContentsMargins(0, 0, 0, 0)
        size_layout.addWidget(QLabel("Label font size:", size_row))
        self._new_arrow_size_spin = QSpinBox(size_row)
        self._new_arrow_size_spin.setRange(6, 72)
        self._new_arrow_size_spin.setValue(self._new_arrow_font_size)
        self._new_arrow_size_spin.valueChanged.connect(
            self.set_new_arrow_font_size
        )
        size_layout.addWidget(self._new_arrow_size_spin)
        size_layout.addStretch(1)
        layout.addWidget(size_row)

        new_hint = QLabel(
            "Applied to arrows created from now on; existing arrows keep "
            "their own properties. Saved with the other settings.",
            drawer,
        )
        new_hint.setWordWrap(True)
        new_hint.setProperty("role", "hint")
        layout.addWidget(new_hint)

        # Reformat the level that is open, using the values above.
        layout.addSpacing(12)
        apply_title = QLabel("Apply to this diagram", drawer)
        apply_title.setStyleSheet("font-weight: bold;")
        layout.addWidget(apply_title)

        self._apply_label_button = QPushButton(
            "Label style to all arrows", drawer
        )
        self._apply_label_button.setToolTip(
            "Give every arrow on this level the transparent/alignment/font size "
            "set above, as one undo step"
        )
        self._apply_label_button.clicked.connect(self._apply_label_style_clicked)
        layout.addWidget(self._apply_label_button)

        self._apply_fit_button = QPushButton("Fit all boxes to text", drawer)
        self._apply_fit_button.setToolTip(
            "Grow every box that cannot hold its name at its font size, as one "
            "undo step"
        )
        self._apply_fit_button.clicked.connect(self._apply_fit_clicked)
        layout.addWidget(self._apply_fit_button)

        apply_hint = QLabel(
            "Reformats the level on screen only; each button is one undo step.",
            drawer,
        )
        apply_hint.setWordWrap(True)
        apply_hint.setProperty("role", "hint")
        layout.addWidget(apply_hint)

        layout.addStretch(1)

        drawer.hide()
        self._settings_drawer = drawer
        anim = QPropertyAnimation(drawer, b"pos", self)
        anim.setDuration(180)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._settings_anim = anim
        self._place_settings_drawer(open_=False)

    def _place_settings_drawer(self, open_: bool) -> None:
        if self._settings_drawer is None:
            return
        parent = self._settings_drawer.parentWidget()
        if parent is None:
            return
        width = self._settings_drawer.width()
        x = parent.width() - width if open_ else parent.width()
        self._settings_drawer.setGeometry(x, 0, width, parent.height())

    def toggle_settings_drawer(self) -> None:
        """Slide the settings drawer in from / out to the right edge."""
        if self._settings_drawer is None or self._settings_anim is None:
            return
        parent = self._settings_drawer.parentWidget()
        if parent is None:
            return
        self._settings_open = not self._settings_open
        width = self._settings_drawer.width()
        end_x = parent.width() - width if self._settings_open else parent.width()
        self._settings_drawer.show()
        self._settings_drawer.raise_()
        self._settings_anim.stop()
        self._settings_anim.setStartValue(self._settings_drawer.pos())
        self._settings_anim.setEndValue(QPoint(end_x, 0))
        self._settings_anim.start()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._place_settings_drawer(open_=self._settings_open)

    @property
    def line_width(self) -> float:
        """Arrow stroke width used when painting and exporting."""
        return self._line_width

    def set_line_width(self, width: float) -> None:
        """Set the arrow stroke width and repaint."""
        self._line_width = max(0.5, min(6.0, float(width)))
        self._sync_drawer_widget("_line_width_spin", self._line_width)
        self.canvas.update()
        self._persist_settings()

    # -- defaults for newly created arrows -------------------------------

    @property
    def new_arrow_transparent(self) -> bool:
        return self._new_arrow_transparent

    def set_new_arrow_transparent(self, enabled: bool) -> None:
        self._new_arrow_transparent = bool(enabled)
        self._sync_drawer_widget(
            "_new_arrow_transparent_check", self._new_arrow_transparent
        )
        self._persist_settings()

    @property
    def new_arrow_alignment(self) -> str:
        return self._new_arrow_alignment

    def set_new_arrow_alignment(self, alignment: str) -> None:
        value = str(alignment).lower()
        self._new_arrow_alignment = (
            value if value in ("left", "center", "right") else "left"
        )
        self._sync_drawer_widget(
            "_new_arrow_align_combo", self._new_arrow_alignment
        )
        self._persist_settings()

    @property
    def new_arrow_font_size(self) -> int:
        return self._new_arrow_font_size

    def set_new_arrow_font_size(self, size: int) -> None:
        self._new_arrow_font_size = max(6, min(72, int(size)))
        self._sync_drawer_widget(
            "_new_arrow_size_spin", self._new_arrow_font_size
        )
        self._persist_settings()

    def _sync_drawer_widget(self, name: str, value: Any) -> None:
        """Reflect a programmatic setting change in the drawer control.

        The widgets drive the setters, so writing back must not re-emit and
        loop; ``blockSignals`` keeps it one-way.
        """
        widget = getattr(self, name, None)
        if widget is None:
            return
        widget.blockSignals(True)
        try:
            if name == "_new_arrow_align_combo":
                widget.setCurrentIndex(max(0, widget.findData(value)))
            elif hasattr(widget, "setChecked"):
                widget.setChecked(bool(value))
            elif hasattr(widget, "setValue"):
                widget.setValue(value)
        finally:
            widget.blockSignals(False)

    def new_arrow_defaults(self) -> dict[str, Any]:
        """Label styling applied to arrows drawn on the canvas."""
        return {
            "transparent_label": self._new_arrow_transparent,
            "text_alignment": self._new_arrow_alignment,
            "font_size": self._new_arrow_font_size,
        }

    def _arrow_property_values(self, seg: ArrowSegment) -> dict[str, Any]:
        """Every property ArrowPropertiesCommand can change, as a snapshot."""
        return {f: getattr(seg, f) for f in ArrowPropertiesCommand.FIELDS}

    def apply_label_style_to_all(self) -> int:
        """Give every arrow in this level the "New arrows" label style.

        One undo step; arrows that already match are left alone. Returns how
        many arrows changed.
        """
        diag = self.active_diagram()
        style = self.new_arrow_defaults()
        commands: list[GUICommand] = []
        for seg in diag.segments:
            old = self._arrow_property_values(seg)
            new = dict(old)
            new.update(style)
            if any(new[key] != old[key] for key in old):
                commands.append(ArrowPropertiesCommand(seg, old, new))
        if commands:
            self.push_command(
                CompositeCommand(commands) if len(commands) > 1 else commands[0]
            )
        return len(commands)

    def fit_all_boxes_now(self) -> int:
        """Grow every box that cannot hold its name, as one undo step.

        Unlike :meth:`apply_autoscale` this ignores the auto-fit toggle: it is
        an explicit reformat request.
        """
        diag = self.active_diagram()
        boxes = [box for box in diag.activities if fit_box_to_text(box) != box.bounds]
        if boxes:
            self.push_command(AutoscaleBlocksCommand(diag, boxes))
        return len(boxes)

    def _persist_settings(self) -> None:
        from slop_ramus import app_settings

        self._settings = app_settings.EditorSettings(
            autoscale_blocks=self._autoscale_blocks,
            line_width=self._line_width,
            snap=self._snap,
            new_arrow_transparent=self._new_arrow_transparent,
            new_arrow_alignment=self._new_arrow_alignment,
            new_arrow_font_size=self._new_arrow_font_size,
        )
        app_settings.save(self._settings)

    @property
    def autoscale_blocks(self) -> bool:
        return self._autoscale_blocks

    def set_autoscale_blocks(self, enabled: bool) -> None:
        """Toggle auto-fitting box sizes to their text."""
        self._autoscale_blocks = bool(enabled)
        self._sync_drawer_widget("_autoscale_check", self._autoscale_blocks)
        self._persist_settings()
        if self._autoscale_blocks:
            self.apply_autoscale()

    def apply_autoscale(self) -> None:
        """Grow every box in the active diagram that cannot hold its name.

        A no-op unless auto-fit is enabled, so callers can invoke it
        unconditionally after any name/font change.
        """
        if not self._autoscale_blocks:
            return
        diag = self.active_diagram()
        boxes = [
            box for box in diag.activities if fit_box_to_text(box) != box.bounds
        ]
        if boxes:
            self.push_command(AutoscaleBlocksCommand(diag, boxes))

    def add_box_staircase(
        self, function_type: FunctionType = FunctionType.PROCESS
    ) -> None:
        """Add a box at the next dominance-diagonal slot (IDEF0 staircase,
        like the original's box placement).

        ``function_type`` picks what the box represents. Ramus gives a data
        store a squat box and a bold 8pt font (``MovingArea.
        createFunctionalObject``); a 20x12 external reference is left out on
        purpose - that size belongs to the DFD palette and would sit below the
        60x40 resize minimum this editor enforces.
        """
        diag = self.active_diagram()
        if not self.can_add_box(diag):
            self._refuse_box_add()
            return
        n = len(diag.activities)
        width = STAIR_BOX_W
        height = STAIR_BOX_H
        font_style = "plain"
        if function_type is FunctionType.DATA_STORE:
            height = STAIR_BOX_H / 2.0
            font_style = "bold"
        box = ActivityBox(
            id=f"a{self.next_id()}",
            node_number=f"A{n + 1}",
            name=function_type.label if not function_type.is_process else f"Activity {n + 1}",
            bounds=FRectangle(
                STAIR_X0 + n * STAIR_DX,
                STAIR_Y0 + n * STAIR_DY,
                width,
                height,
            ),
            function_type=function_type,
            font_size=8 if function_type is FunctionType.DATA_STORE else 12,
            font_style=font_style,
        )
        self.push_command(AddBoxCommand(diag, box))
        if self._autoscale_blocks:
            self.apply_autoscale()
        self.select(box.id)

    def eventFilter(self, obj: Any, event: Any) -> bool:
        """Track the space key globally for pan-with-space."""
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Space:
            self.canvas._space_held = True
            return True
        if (
            event.type() == QEvent.Type.KeyRelease
            and event.key() == Qt.Key.Key_Space
        ):
            self.canvas._space_held = False
            return True
        return super().eventFilter(obj, event)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        self._action(file_menu, "&Open…", "Ctrl+O", self._open_dialog)
        self._action(file_menu, "&Save", "Ctrl+S", lambda: self.save())
        self._action(file_menu, "Save &As…", "Ctrl+Shift+S", lambda: self.save_as())
        self._action(file_menu, "Export &PNG…", "", lambda: self._export_dialog("png"))
        self._action(file_menu, "Export &SVG…", "", lambda: self._export_dialog("svg"))
        self._action(file_menu, "Export All Levels (PNG)…", "", lambda: self._export_all_levels("png"))
        self._action(file_menu, "Export All Levels (SVG)…", "", lambda: self._export_all_levels("svg"))
        file_menu.addSeparator()
        file_menu.addSeparator()
        self._action(file_menu, "&MCP Server…", "", self.open_mcp_dialog)
        file_menu.addSeparator()
        self._action(file_menu, "&Quit", "Ctrl+Q", self.close)

        edit_menu = self.menuBar().addMenu("&Edit")
        self._action(edit_menu, "&Undo", "Ctrl+Z", self.undo)
        self._action(edit_menu, "&Redo", "Ctrl+Y", self.redo)
        edit_menu.addSeparator()
        self._action(edit_menu, "Add &Box", "Ctrl+N", self.add_box_staircase)
        self._action(edit_menu, "&Edit Selected…", "F2", self.edit_selected)
        self._action(edit_menu, "&Delete Selected", "Del", self.delete_selected)
        edit_menu.addSeparator()
        self._action(
            edit_menu,
            "Detach &Start from Block",
            "Ctrl+Shift+[",
            lambda: self.detach_endpoint("start"),
        )
        self._action(
            edit_menu,
            "Detach &End from Block",
            "Ctrl+Shift+]",
            lambda: self.detach_endpoint("end"),
        )
        self._action(
            edit_menu,
            "&Detach Both Ends",
            "Ctrl+Shift+D",
            lambda: self.detach_endpoint("both"),
        )
        edit_menu.addSeparator()
        self._snap_action = QAction("&Snap to Grid", self)
        self._snap_action.setCheckable(True)
        self._snap_action.setChecked(self._snap)
        self._snap_action.toggled.connect(self._toggle_snap)
        edit_menu.addAction(self._snap_action)

        diagram_menu = self.menuBar().addMenu("&Diagram")
        self._action(
            diagram_menu, "&Decompose Selected", "Ctrl+D", self.decompose_selected
        )
        self._action(diagram_menu, "Drill &Down", "Ctrl+Down", self.drill_down)
        self._action(diagram_menu, "Go &Up", "Ctrl+Up", self.go_up)
        diagram_menu.addSeparator()
        self._action(diagram_menu, "Run &Diagnostics", "Ctrl+E", self.run_diagnostics)
        diagram_menu.addSeparator()
        self._action(
            diagram_menu,
            "Add &External Reference",
            "",
            lambda: self.add_box_staircase(FunctionType.EXTERNAL_REFERENCE),
        )
        self._action(
            diagram_menu,
            "Add &Data Store",
            "",
            lambda: self.add_box_staircase(FunctionType.DATA_STORE),
        )
        diagram_menu.addSeparator()

        # Notation of the level on screen: IDEF0, DFD or DFDS. This is the
        # discoverable way to "make a DFD diagram" - the activity dialog sets
        # the notation of a box's *child* level, which is easy to miss.
        notation_menu = diagram_menu.addMenu("Level &notation")
        self._notation_group = QActionGroup(self)
        self._notation_actions: dict[DiagramType, QAction] = {}
        for value in DiagramType:
            action = QAction(f"{value.label}", self)
            action.setCheckable(True)
            action.setActionGroup(self._notation_group)
            action.triggered.connect(lambda _checked, v=value: self.set_level_type(v))
            notation_menu.addAction(action)
            self._notation_actions[value] = action
        notation_menu.aboutToShow.connect(self._sync_notation_actions)
        self._sync_notation_actions()

        view_menu = self.menuBar().addMenu("&View")
        self._action(view_menu, "Zoom &In", "Ctrl++", self.zoom_in)
        self._action(view_menu, "Zoom &Out", "Ctrl+-", self.zoom_out)
        self._action(view_menu, "&Fit", "Ctrl+0", self.zoom_fit)
        view_menu.addSeparator()
        self._action(
            view_menu, "Show &Overlaps", "Ctrl+Shift+O", lambda: self.toggle_overlaps()
        )
        view_menu.addAction(self._tree_action)

    def _action(
        self, menu: Any, text: str, shortcut: str, handler: Any
    ) -> None:
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(shortcut)
        action.triggered.connect(handler)
        menu.addAction(action)

    def _apply_label_style_clicked(self) -> None:
        changed = self.apply_label_style_to_all()
        self.statusBar().showMessage(
            f"Label style applied to {changed} arrow(s)."
            if changed
            else "Every arrow already uses this label style.",
            4000,
        )

    def _apply_fit_clicked(self) -> None:
        changed = self.fit_all_boxes_now()
        self.statusBar().showMessage(
            f"Fitted {changed} box(es) to their text."
            if changed
            else "Every box already fits its text.",
            4000,
        )

    def _toggle_snap(self, checked: bool) -> None:
        self._snap = checked
        self._persist_settings()

    def _open_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open model", "", "IDEF0 models (*.rsf *.json);;All files (*)"
        )
        if path:
            self.load_path(path)

    def _export_all_levels(self, fmt: str) -> None:
        """Export every diagram in the hierarchy (root + all decompositions),
        one file per level, named by node index - like the original Ramus."""
        from pathlib import Path as P

        from PySide6.QtWidgets import QFileDialog

        base_dir = QFileDialog.getExistingDirectory(
            self, f"Export all levels as {fmt.upper()} - choose directory"
        )
        if not base_dir:
            return
        try:
            from slop_ramus.render import render_doc

            exported = []
            for diag in self._root.all_diagrams():
                node = diag.node_index or diag.id
                safe = node.replace("/", "_").replace("\\", "_")
                out_path = str(P(base_dir) / f"{safe}.{fmt}")
                png_path = out_path if fmt in ("png", "both") else None
                svg_path = out_path if fmt in ("svg", "both") else None
                render_doc(
                    diagram_to_doc(diag),
                    fmt,
                    png_path,
                    svg_path,
                    diag.width,
                    diag.height,
                )
                exported.append(f"{node} -> {out_path}")
            self.statusBar().showMessage(
                f"Exported {len(exported)} diagram(s) to {base_dir}"
            )
        except Exception as e:  # noqa: BLE001 - shown to the user, not swallowed
            QMessageBox.critical(
                self, "Export error", f"Failed to export levels: {e}"
            )

    def _export_dialog(self, fmt: str) -> None:
        from slop_ramus.render import render_doc

        suggested = ""
        if self._path:
            from pathlib import Path

            suggested = str(Path(self._path).with_suffix(f".{fmt}"))
        path, _ = QFileDialog.getSaveFileName(
            self, f"Export {fmt.upper()}", suggested, f"{fmt.upper()} (*.{fmt})"
        )
        if not path:
            return
        try:
            png_path = path if fmt in ("png", "both") else None
            svg_path = path if fmt in ("svg", "both") else None
            render_doc(
                diagram_to_doc(self.active_diagram()),
                fmt,
                png_path,
                svg_path,
                self.active_diagram().width,
                self.active_diagram().height,
            )
        except Exception as e:  # noqa: BLE001 - shown to the user, not swallowed
            QMessageBox.critical(self, "Export error", f"Failed to export {path}:\n{e}")
            return
        self.statusBar().showMessage(f"Exported {path}")


    def closeEvent(self, event: Any) -> None:
        """Stop the MCP server when the window closes."""
        with contextlib.suppress(RuntimeError, TypeError):
            self.mcp.stop()
        super().closeEvent(event)


def main(argv: list[str] | None = None) -> int:
    """Entry point for ``python -m slop_ramus.editor [model_path]``."""
    configure_logging()
    argv = sys.argv[1:] if argv is None else argv
    app = QApplication.instance()
    if app is None:
        app = QApplication(argv or ["slop_ramus.editor"])
    win = EditorWindow(argv[0] if argv else None)
    if not argv:
        # Nothing to draw yet: the middle of the window asks for the
        # notation instead of opening a blank IDEF0 frame.
        win.show_notation_choice()
    win.showMaximized()
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(main())
