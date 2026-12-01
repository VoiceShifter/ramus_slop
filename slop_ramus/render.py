"""IDEF0 sheet renderer — replicates the original Ramus visual language.

Ported from the Java reference:
  idef0-common/.../elements/ArrowPainter.java   (paintTop / paintBottom)
  idef0-common/.../visual/IDEF0Object.java      (function box painting)
  idef0-common/.../visual/MovingArea.java       (sheet metrics)

Layout (all values derived from the sheet size, as in MovingArea):
    header_h = height / 5 * 0.6      (TOP_PART_A)
    footer_h = height / 5 * 0.4      (BOTTOM_PART_A)
    client_h = height - header_h - footer_h

Activity/arrow coordinates are **client-area relative**; painting offsets them
by header_h, exactly like the original's separate header/client/footer panels.

Visual language:
  - white sheet, black 1px lines, Arial
  - function boxes: white fill, black border, centred name, node code (A1...)
    right-aligned in the bottom-right corner, small diagonal tick in the
    top-left corner when the box is not decomposed
  - arrows: black Manhattan polylines with filled 6x8pt arrowheads
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Any

from slop_ramus.core.enums import PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.visual_geometry import (
    THIN_STROKE,
    compute_arrowhead_from_shaft,
    compute_corner_arc,
    compute_tilda_geometry,
    compute_tunnel_geometry,
    point_at_fraction,
)


def default_label_rect(
    points: list,
    est_w: float,
    est_h: float,
    boxes: list,
) -> tuple[float, float, float, float]:
    """Clean default placement for an arrow label's bounds rect.

    Anchors above the midpoint of the longest segment, then tries a small set
    of candidate positions (above/below, centered/left-aligned) and returns
    the first that does not overlap any activity box - so fresh labels never
    sit on top of a box. Falls back to the first candidate.
    """
    if len(points) < 2:
        x, y = points[0] if points else (0.0, 0.0)
        return (x + 4.0, y - est_h - 4.0, est_w, est_h)

    best_i = 0
    best_len = -1.0
    for i in range(len(points) - 1):
        seg_len = abs(points[i + 1][0] - points[i][0]) + abs(
            points[i + 1][1] - points[i][1]
        )
        if seg_len > best_len:
            best_len = seg_len
            best_i = i
    mx = (points[best_i][0] + points[best_i + 1][0]) / 2.0
    my = (points[best_i][1] + points[best_i + 1][1]) / 2.0

    candidates = [
        (mx - est_w / 2.0, my - est_h - 4.0),  # centered above
        (mx - est_w / 2.0, my + 4.0),  # centered below
        (points[best_i][0] + 4.0, points[best_i][1] - est_h - 4.0),
        (points[best_i][0] + 4.0, points[best_i][1] + 4.0),
    ]

    for cx, cy in candidates:
        rect = FRectangle(cx, cy, est_w, est_h)
        if not any(rect.intersects(b) for b in boxes):
            return (cx, cy, est_w, est_h)
    cx, cy = candidates[0]
    return (cx, cy, est_w, est_h)

# Original Ramus constants
SHEET_W = 800.0
SHEET_H = 555.0

# Default sheet size for a document that does not carry its own.
CANVAS_WIDTH = 1100.0
CANVAS_HEIGHT = 800.0
TOP_FRACTION = 0.6  # TOP_PART_A = height / 5 * 0.6
BOTTOM_FRACTION = 0.4  # BOTTOM_PART_A = height / 5 * 0.4

FRAME_FONT_SIZE = 8
BOX_FONT_SIZE = 9
BOX_FONT_FAMILY = "Arial"
# Interior margin between a box border and its text, per side.
BOX_TEXT_MARGIN = 3.0
# Legacy Ramus DEFAULT_ARROW_FONT is Dialog 8pt (PaintSector.java).
ARROW_FONT_SIZE = 8
NODE_FONT_SIZE = 7  # node codes render smaller than titles

STATUS_NAMES = ("DRAFT", "RECOMMENDED", "PUBLICATION", "")

WHITE = "#FFFFFF"
BLACK = "#000000"
# The original Ramus paints its diagram area (header + client + footer) in
# this pale cream, not white (verified by pixel-sampling the running app:
# rgb(255, 255, 235)). Function boxes are white on top of it.
SHEET_BG = "#FFFFEB"


@dataclass(frozen=True)
class SheetMetrics:
    """Geometry of the IDEF0 sheet and its title blocks."""

    width: float
    height: float
    header_h: float
    footer_h: float
    client_y: float
    client_h: float


def frame_edges(painter: Any, width: float) -> tuple[float, float]:
    """Logical x of the frame's left and right rules, snapped to device pixels.

    Ramus draws the frame in device space. Our painters are scaled, so a rule
    at ``x=0`` lands on the very edge (one solid column) while a rule at
    ``x=w-1`` lands part-way between columns and is split across two of them,
    which reads as a thinner border on the right. Snapping both rules to the
    centre of the outermost device column keeps the two sides identical; the
    caller must draw them with a 1px cosmetic pen.
    """
    transform = painter.transform()
    scale_x = transform.m11() or 1.0
    offset = transform.dx()
    # Snap to the nearest column centre. floor(x + 0.5) keeps a centred sheet
    # on column 0 even when the offset is a hair below zero, which it is: a
    # sheet fitted to the viewport computes offset = 0 +/- 1e-13, and a plain
    # floor() sends the left rule to column -1, i.e. off the image.
    left_dev = math.floor(offset + 0.5) + 0.5
    right_dev = math.floor(offset + scale_x * width - 0.5) + 0.5
    return (left_dev - offset) / scale_x, (right_dev - offset) / scale_x


def sheet_metrics(width: float, height: float) -> SheetMetrics:
    """Compute sheet geometry exactly as MovingArea does."""
    header_h = height / 5.0 * TOP_FRACTION
    footer_h = height / 5.0 * BOTTOM_FRACTION
    return SheetMetrics(
        width=width,
        height=height,
        header_h=header_h,
        footer_h=footer_h,
        client_y=header_h,
        client_h=height - header_h - footer_h,
    )


def client_offset(width: float, height: float) -> float:
    """Y offset of the client area (i.e. the header height)."""
    return sheet_metrics(width, height).header_h


def _to_float(val: Any, field: str) -> float:
    """Coerce external input to float, raising a readable error."""
    try:
        return float(val)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid numeric value for '{field}': {val!r}") from None


def _num(val: Any, default: float) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


# Smallest point size the box-name fitter will shrink to. Text that still
# does not fit at this size is drawn at it anyway rather than being sliced.
TEXT_FIT_MIN_SIZE = 6


def _wrapped_text_height(fm: Any, text: str, width: float, flags: int) -> int:
    """Height needed to draw `text` word-wrapped at `width`."""
    from PySide6.QtCore import QRect

    return fm.boundingRect(
        QRect(0, 0, max(1, int(width)), 100000), flags, text
    ).height()


def effective_label_bounds(
    fm: Any,
    text: str,
    tx: float,
    ty: float,
    tw: float,
    th: float,
    flags: int,
) -> tuple[float, float, float, float]:
    """The bounds a label actually renders at (client-area coordinates).

    Stored bounds (``tw > 0``) set the wrap width and the anchor; the HEIGHT
    is always what the wrapped text needs, never the stored height. Real model
    files carry generous label heights (the original lets you size the box
    freely; a real file's labels are 25-30px tall for 9-18px of text), so
    honouring the stored height leaves a band of empty space above and below
    every caption. Text that outgrows its old box still grows the rect, so
    nothing is ever clipped.

    Unstored bounds (``tw <= 0``) render as a single unclipped line at
    baseline ``ty + 10``: the measured extent of that line is returned.

    The editor draws its label sizing marks from these bounds, so the marks
    hug the text exactly like the ink does.
    """
    if tw > 0.0:
        needed = _wrapped_text_height(fm, text, tw, flags)
        return (tx, ty, tw, float(needed))
    advance = float(fm.horizontalAdvance(text))
    ascent = float(fm.ascent())
    descent = float(fm.descent())
    return (tx, ty + 10.0 - ascent, advance, ascent + descent)


def qfont(family: str, size_units: int, bold: bool = False, italic: bool = False) -> Any:
    """QFont with the size in LOGICAL UNITS, matching Java's Font(name, style, size).

    Java's Font size is in the coordinate system's units. Qt's QFont point
    size is converted to pixels via screen DPI (96/72 = 1.33x), making text
    33% larger than the original. setPixelSize matches Java's interpretation:
    the number IS the size in the 800x555 logical coordinate system.
    """
    from PySide6.QtGui import QFont

    f = QFont(family)
    f.setPixelSize(int(size_units))
    if bold:
        f.setBold(True)
    if italic:
        f.setItalic(True)
    return f


def fit_font_to_rects(
    base_font: Any,
    text: str,
    rects: list[Any],
    flags: int,
    start_size: int,
    min_size: int = TEXT_FIT_MIN_SIZE,
) -> tuple[Any, Any, bool]:
    """Largest point size at which `text` fits one of `rects`.

    Sizes are tried largest first, and for each size the rects in preference
    order - so the text stays as large as possible while preferring the
    preferred rect on a tie. Every size down to `min_size` is tried,
    `min_size` included - the previous loop stopped one size short and then
    drew text that was known not to fit, slicing it mid-line.

    Returns ``(font, rect, fits)``; when nothing fits, the minimum size and the
    last rect are returned with ``fits=False``.
    """
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QFont, QFontMetrics

    last_font = QFont(base_font)
    last_font.setPixelSize(int(min_size))
    last_rect = rects[-1]
    size = max(int(start_size), int(min_size))
    while size >= min_size:
        font = QFont(base_font)
        font.setPixelSize(size)
        fm = QFontMetrics(font)
        for rect in rects:
            # Measure against a very TALL rect at the rect's width:
            # boundingRect against a bounded rect caps and jitters the
            # reported height at the rect's own height, which made the
            # fit check unreliable (a size could "fit" a rect it overflows).
            br = fm.boundingRect(
                QRect(0, 0, max(1, int(rect.width())), 100000), flags, text
            )
            if br.width() <= rect.width() and br.height() <= rect.height():
                return font, rect, True
            last_font, last_rect = font, rect
        size -= 1
    return last_font, last_rect, False


# ---------------------------------------------------------------------------
# Frame pieces
# ---------------------------------------------------------------------------


def _paint_header(
    painter: Any,
    m: SheetMetrics,
    *,
    context: str,
    top_label: str,
    author: str,
    project: str,
    used_at: str,
    created: str,
    revised: str,
    readers: list[tuple[str, str]],
    status: int,
) -> None:
    """Draw the IDEF0 title-block header (ArrowPainter.paintTop)."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QPen

    w = m.width
    h = m.header_h
    font = qfont(BOX_FONT_FAMILY, FRAME_FONT_SIZE)
    painter.setFont(font)
    fm = painter.fontMetrics()

    # One device pixel, like the original's Graphics2D hairline, so the frame
    # keeps the same weight at every zoom.
    pen = QPen(QColor(BLACK))
    pen.setWidth(1)
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    # Outer frame + the two full-height side rules
    fx0, fx1 = frame_edges(painter, w)
    painter.drawRect(QRectF(fx0, 0.0, fx1 - fx0, h - 1.0))
    painter.drawLine(QPointF(fx0, 0.0), QPointF(fx0, h))
    painter.drawLine(QPointF(fx1, 0.0), QPointF(fx1, h))

    # Right-hand CONTEXT column
    div = max(1, int((w / h) * 0.65))
    x = w - w / div
    painter.drawLine(QPointF(x, 0.0), QPointF(x, h - 1.0))

    text_h = fm.height()

    def _row_text(rect: QRectF, s: str, h_align: int) -> None:
        """Draw one text vertically centred in its row rect.

        The original centres the string bounds in the row and draws at the
        baseline; computing baselines from fm.height() (which includes the
        descent) put every row too low and pushed the WORKING PAPERS row's
        descenders below the header border.
        """
        painter.drawText(
            rect, int(h_align | Qt.AlignmentFlag.AlignVCenter), s
        )

    _row_text(
        QRectF(x + 5.0, 3.0, w - x - 10.0, text_h + 2.0),
        context,
        int(Qt.AlignmentFlag.AlignLeft),
    )

    # TOP label centred in the context column
    _row_text(
        QRectF(x, 0.0, w - x, h),
        top_label,
        int(Qt.AlignmentFlag.AlignHCenter),
    )

    # Middle block: READER / DATE / STATUS rows. The original uses integer
    # division (final int w = height / 4), so the rows end 1px above the
    # frame bottom and text never lands on the divider.
    x2 = w / 2.0
    row_h = int(h) // 4
    w2 = (x - x2 + row_h) / 2.0
    painter.drawLine(QPointF(x2, 0.0), QPointF(x2, h - 1.0))
    painter.drawLine(QPointF(x2 + row_h, 0.0), QPointF(x2 + row_h, h - 1.0))
    painter.drawLine(QPointF(x2 + w2, 0.0), QPointF(x2 + w2, h - 1.0))

    left = int(Qt.AlignmentFlag.AlignLeft)
    right = int(Qt.AlignmentFlag.AlignRight)
    for i in range(4):
        painter.drawLine(QPointF(x2, i * row_h), QPointF(x, i * row_h))
        if i == 0:
            _row_text(
                QRectF(x2 + w2 + 2.0, i * row_h, x - x2 - w2 - 6.0, row_h),
                "READER",
                left,
            )
            _row_text(QRectF(x2 + w2, i * row_h, x - x2 - w2 - 2.0, row_h), "DATE", right)
        elif i - 1 < len(readers):
            reader, reader_date = readers[i - 1]
            if len(reader) > 13:
                reader = reader[:10] + "..."
            _row_text(
                QRectF(x2 + w2 + 2.0, i * row_h, x - x2 - w2 - 6.0, row_h),
                reader,
                left,
            )
            _row_text(
                QRectF(x2 + w2, i * row_h, x - x2 - w2 - 2.0, row_h),
                reader_date,
                right,
            )
        _row_text(
            QRectF(x2 + row_h + 2.0, i * row_h, w2 - row_h - 4.0, row_h),
            STATUS_NAMES[i],
            left,
        )
        if status == i:
            painter.fillRect(
                QRectF(x2, i * row_h, row_h, row_h), QColor(BLACK)
            )

    # Left block: AUTHOR / PROJECT / WORKING PAPERS / DATE-REV
    x3 = w / 6.0
    painter.drawLine(QPointF(x3, 0.0), QPointF(x3, h - 1.0))

    _row_text(
        QRectF(x3 + 2.0, 0.0, x2 - x3 - 4.0, row_h),
        f"AUTHOR: {author}",
        left,
    )
    _row_text(
        QRectF(x3 + 2.0, row_h, x2 - x3 - 4.0, row_h),
        "PROJECT: ",
        left,
    )
    # The WORKING PAPERS row is the last one: keep its text off the frame
    # bottom (the original's rows stop at height / 4 * 4 < height).
    last_row_h = min(row_h, h - 1.0 - 3.0 * row_h)
    notes_rect = QRectF(x3 + 2.0, 3.0 * row_h, x2 - x3 - 4.0, last_row_h)
    _row_text(notes_rect, "WORKING PAPERS", left)
    num_x = x3 + 2.0 + fm.horizontalAdvance("WORKING PAPERS") + 8.0
    for i in range(1, 11):
        _row_text(
            QRectF(num_x, 3.0 * row_h, x2 - num_x, last_row_h), str(i), left
        )
        num_x += fm.horizontalAdvance(str(i)) + 5.0

    # Project name: wrapped and top-aligned like the original's paintText
    # (CENTER_ALIGN, pos=0) - a single centred line clipped long names.
    date_label = "DATE: "
    rev_label = "REV: "
    date_w = fm.horizontalAdvance(created)
    label_w = max(fm.horizontalAdvance(date_label), fm.horizontalAdvance(rev_label))
    project_x = x3 + 2.0 + fm.horizontalAdvance("PROJECT: ")
    project_w = x2 - 4.0 - label_w - date_w - project_x
    if project_w > 10.0 and project:
        project_y = 1.45 * row_h - (row_h - text_h) / 2.0
        # Stop above the WORKING PAPERS row: the name shares this column
        # with it, so letting the rect run to the header bottom let a long
        # wrapped name overlap that row.
        project_bottom = 3.0 * row_h - 1.0
        project_rect = QRectF(
            project_x,
            project_y,
            project_w,
            max(0.0, project_bottom - project_y),
        )
        # Shrink the name until it fits: the PROJECT cell is narrow, and a
        # long model title used to be sliced at the row boundary.
        project_flags = int(
            Qt.AlignmentFlag.AlignHCenter
            | Qt.AlignmentFlag.AlignTop
            | Qt.TextFlag.TextWordWrap
        )
        project_font, project_rect, _fits = fit_font_to_rects(
            font, project, [project_rect], project_flags, FRAME_FONT_SIZE
        )
        painter.setFont(project_font)
        painter.drawText(project_rect, project_flags, project)
        painter.setFont(font)

    _row_text(
        QRectF(x2 - 2.0 - label_w - date_w, 0.0, label_w + date_w, row_h),
        date_label,
        left,
    )
    _row_text(
        QRectF(x2 - 2.0 - label_w - date_w, row_h, label_w + date_w, row_h),
        rev_label,
        left,
    )
    _row_text(
        QRectF(x2 - 2.0 - date_w, 0.0, date_w, row_h), created, left
    )
    _row_text(
        QRectF(x2 - 2.0 - date_w, row_h, date_w, row_h), revised, left
    )

    # USED AT label + text in the far-left column
    _row_text(
        QRectF(5.0, 3.0, x3 - 10.0, text_h + 2.0), "USED AT:", left
    )
    if used_at:
        painter.drawText(
            QRectF(5.0, text_h + 3.0, x3 - 11.0, h - text_h - 8.0),
            int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
            used_at,
        )


def _paint_footer(
    painter: Any,
    m: SheetMetrics,
    *,
    node_index: str,
    title: str,
    number: str,
) -> None:
    """Draw the IDEF0 footer (ArrowPainter.paintBottom)."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QPen

    w = m.width
    h = m.footer_h
    y0 = m.height - h
    font = qfont(BOX_FONT_FAMILY, FRAME_FONT_SIZE)
    painter.setFont(font)
    fm = painter.fontMetrics()

    pen = QPen(QColor(BLACK))
    pen.setWidth(1)
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    fx0, fx1 = frame_edges(painter, w)
    painter.drawRect(QRectF(fx0, y0, fx1 - fx0, h - 1.0))
    painter.drawLine(QPointF(fx0, y0), QPointF(fx0, y0 + h - 1.0))
    painter.drawLine(QPointF(fx1, y0), QPointF(fx1, y0 + h - 1.0))

    x = w / 5.0
    painter.drawLine(QPointF(x, y0), QPointF(x, y0 + h - 1.0))
    painter.drawLine(QPointF(w / 5.0 * 4.0, y0), QPointF(w / 5.0 * 4.0, y0 + h - 1.0))

    text_h = fm.height()
    baseline = y0 + 5.0 + 4.0 + text_h

    painter.drawText(QPointF(5.0, baseline), "NODE:")
    node_w = fm.horizontalAdvance("NODE:")
    painter.drawText(QPointF(5.0 + node_w + 5.0, baseline), node_index)

    painter.drawText(QPointF(w / 5.0 * 4.0 + 5.0, baseline), f"NUMBER {number}")

    painter.drawText(QPointF(x + 5.0, baseline), "TITLE:")
    title_w = fm.horizontalAdvance("TITLE:")
    painter.drawText(
        QRectF(x + 10.0 + title_w, y0 + 2.0, x * 3.0 - 10.0 - title_w, h),
        int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
        title,
    )


# ---------------------------------------------------------------------------
# Content
# ---------------------------------------------------------------------------


def _function_type(act: dict[str, Any]) -> Any:
    """The box's Ramus function type, tolerating names and missing values."""
    from slop_ramus.core.enums import FunctionType

    raw = act.get("function_type")
    if raw is None:
        return FunctionType.PROCESS
    try:
        return FunctionType.from_str(raw)
    except ValueError:
        return FunctionType.PROCESS


def _data_store_divider(painter: Any, act: dict[str, Any], width: float) -> float:
    """x offset of a data store's divider.

    Ramus sizes the left column to the node code it prints there, falling back
    to 20 px when the code is empty (``DataStore.EMPTY_LEFT``).
    """
    node = str(act.get("node_number", "") or "")
    if not node:
        return min(20.0, width / 2.0)
    painter.save()
    try:
        painter.setFont(
            qfont(str(act.get("font_name", BOX_FONT_FAMILY)), NODE_FONT_SIZE)
        )
        code_width = float(painter.fontMetrics().horizontalAdvance(node))
    finally:
        painter.restore()
    return min(max(20.0, code_width + 1.0), width / 2.0)


def ellipse_point(rect: Any, side: PortSide, fraction: float) -> Any:
    """Point on the outline of the ellipse inscribed in ``rect``.

    ``fraction`` runs 0..1 along that side of the bounding box. This is the
    same parametric solve as ``DFDFunctionEllipse.getX``/``getY``: a DFD arrow
    leaves from the ellipse itself, not from a rectangle edge.
    """
    import math

    from PySide6.QtCore import QPointF

    cx = rect.x() + rect.width() / 2.0
    cy = rect.y() + rect.height() / 2.0
    rx = rect.width() / 2.0
    ry = rect.height() / 2.0
    t = min(max(fraction, 0.0), 1.0)

    def solve_x(y: float, left: bool) -> float:
        ny = (y - cy) / ry if ry else 0.0
        root = math.sqrt(max(0.0, 1.0 - ny * ny))
        return cx + (-rx * root if left else rx * root)

    def solve_y(x: float, top: bool) -> float:
        nx = (x - cx) / rx if rx else 0.0
        root = math.sqrt(max(0.0, 1.0 - nx * nx))
        return cy + (-ry * root if top else ry * root)

    if side is PortSide.LEFT:
        y = rect.y() + t * rect.height()
        return QPointF(solve_x(y, True), y)
    if side is PortSide.RIGHT:
        y = rect.y() + t * rect.height()
        return QPointF(solve_x(y, False), y)
    if side is PortSide.TOP:
        x = rect.x() + t * rect.width()
        return QPointF(x, solve_y(x, True))
    x = rect.x() + t * rect.width()
    return QPointF(x, solve_y(x, False))


def _paint_activity(
    painter: Any,
    act: dict[str, Any],
    dy: float,
    dfd: bool = False,
    dfds: bool = False,
) -> None:
    """Draw one function box exactly like IDEF0Object.paint.

    On a DFD level a *process* is an ellipse (``DFDFunctionEllipse.paint``),
    while externals and data stores stay rectangles - Ramus only changes the
    process shape. Arrows attach to the ellipse outline, which
    ``ellipse_point`` computes.
    """
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QPen

    from slop_ramus.core.enums import FunctionType

    x = _num(act.get("x"), 100.0)
    y = _num(act.get("y"), 100.0) + dy
    w = _num(act.get("width"), 160.0)
    h = _num(act.get("height"), 80.0)
    rect = QRectF(x, y, w, h)

    function_kind = _function_type(act)
    is_dfd_process = dfd and function_kind.is_process
    is_dfds_role = dfds and function_kind is FunctionType.DFDS_ROLE
    painter.setBrush(QColor(str(act.get("background_color", WHITE))))
    border_pen = QPen(QColor(BLACK), 1.0)
    border_pen.setCosmetic(True)
    painter.setPen(border_pen)
    if is_dfd_process:
        # DFDFunction.paint: a rounded rectangle, 20px corner radius. The
        # DFDFunctionEllipse class exists in Ramus but nothing instantiates
        # it, so an ellipse was never the real DFD shape.
        painter.drawRoundedRect(rect, 20.0, 20.0)
    elif is_dfds_role:
        # DFDSRole.paint: a rounded rectangle, 4px radius.
        painter.drawRoundedRect(rect, 4.0, 4.0)
    else:
        painter.drawRect(rect)

    # Non-process rows, exactly as Ramus draws them: an external reference is
    # a rectangle with a second rule 2px inside its top and left edges
    # (dfd/visual/External.paint); a data store is a box divided by a vertical
    # line whose left column holds the node code (dfd/visual/DataStore.paint).
    function_type = _function_type(act)
    if function_type is FunctionType.EXTERNAL_REFERENCE:
        inset = 2.0
        painter.drawLine(
            QPointF(x + inset, y + inset), QPointF(x + inset, y + h)
        )
        painter.drawLine(
            QPointF(x + inset, y + inset), QPointF(x + w, y + inset)
        )
    elif function_type is FunctionType.DATA_STORE:
        divider = _data_store_divider(painter, act, w)
        painter.drawLine(QPointF(x + divider, y), QPointF(x + divider, y + h))

    font = qfont(
        str(act.get("font_name", BOX_FONT_FAMILY)),
        BOX_FONT_SIZE,
        bold="bold" in str(act.get("font_style", "plain")).lower(),
        italic="italic" in str(act.get("font_style", "plain")).lower(),
    )

    # Reserve the bottom-right strip for the node code (IDEF0Object.paint
    # draws the code there; the name must not collide with it).
    node = str(act.get("node_number", "") or "")
    probe = QFont(font)
    probe.setPixelSize(BOX_FONT_SIZE)
    from PySide6.QtGui import QFontMetrics

    code_h = QFontMetrics(probe).height() * 0.7 if node else 0.0
    inset_x = inset_y = BOX_TEXT_MARGIN
    text_rect = QRectF(
        x + inset_x,
        y + inset_y,
        w - 2.0 * inset_x,
        h - 2.0 * inset_y - (code_h + 4.0 if node else 0.0),
    )
    # Short boxes cannot spare the node-code strip: the name may then use the
    # whole interior instead of being squeezed into a sliver of it.
    full_rect = QRectF(
        x + BOX_TEXT_MARGIN,
        y + BOX_TEXT_MARGIN,
        w - 2.0 * BOX_TEXT_MARGIN,
        h - 2.0 * BOX_TEXT_MARGIN,
    )

    # Shrink the font until the wrapped name fits the text area, so a box is
    # never left showing a slice of its name. The original instead wrapped at
    # the saved size and dropped the lines that did not fit.
    name = str(act.get("name", ""))
    wrap_flags = int(
        Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
    )
    font, text_rect, _fits = fit_font_to_rects(
        font,
        name,
        [text_rect, full_rect],
        wrap_flags,
        int(_num(act.get("font_size"), BOX_FONT_SIZE)),
    )

    painter.setFont(font)
    painter.setPen(QPen(QColor(str(act.get("foreground_color", BLACK)))))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawText(text_rect, wrap_flags, name)

    # Node code: a data store prints it in its left column (that is what the
    # divider is for - DataStore.paint draws the code left-aligned and
    # vertically centred); everything else carries it right-aligned in the
    # bottom-right corner, smaller than the title (like the original).
    if node:
        painter.setFont(qfont(str(act.get("font_name", BOX_FONT_FAMILY)), NODE_FONT_SIZE))
        fm = painter.fontMetrics()
        code_h = fm.height() * 0.7
        if function_type is FunctionType.DATA_STORE:
            column = _data_store_divider(painter, act, w)
            painter.drawText(
                QRectF(x + 0.5, y, max(column - 1.5, 1.0), h),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                node,
            )
        elif function_type is FunctionType.EXTERNAL_REFERENCE:
            # External.paint prints the code 3px in from the top-left corner,
            # left-aligned - not in the bottom-right like a process box.
            painter.drawText(
                QRectF(x + 3.0, y + 3.0, w - 3.0, code_h + 2.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
                node,
            )
        else:
            painter.drawText(
                QRectF(x, y + h - code_h - 3.0, w - 3.0, code_h),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                node,
            )

    if not act.get("decomposition_id"):
        painter.setPen(QPen(QColor(BLACK), 1.0))
        if is_dfd_process:
            # DFDFunction.paint: a leaf process carries a 15px diagonal in its
            # top-left corner, "not decomposed further".
            painter.drawLine(QPointF(x + 15.0, y), QPointF(x, y + 15.0))
        else:
            # Diagonal tick in the top-left corner.
            tick = 4.0
            painter.drawLine(
                QPointF(x + tick, y), QPointF(x, y + tick)
            )


def _paint_tunnels(
    painter: Any, arr: dict[str, Any], pts: list[Point], color: Any
) -> None:
    """Draw ``[]`` / ``()`` tunnel brackets at whichever ends carry one.

    A tunnel marks an arrow that crosses this level's boundary without being
    drawn on the parent diagram: square brackets are HARD, rounded ones SOFT.
    The geometry comes from the ported ``compute_tunnel_geometry``, which
    returns already-sampled polylines for the rounded variants, so both kinds
    draw the same way.
    """
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QPen, QPolygonF

    for type_key, side_key, point in (
        ("start_tunnel", "start_side", pts[0]),
        ("end_tunnel", "end_side", pts[-1]),
    ):
        name = str(
            arr.get(type_key + "_drawn") or arr.get(type_key) or "none"
        ).lower()
        if name == "none":
            continue
        try:
            tunnel = TunnelType.from_str(name)
            side = PortSide.from_str(str(arr.get(side_key) or "left"))
        except ValueError:
            continue
        geometry = compute_tunnel_geometry(point, side, tunnel)

        pen = QPen(color, THIN_STROKE)
        pen.setCosmetic(True)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for bracket in (geometry.bracket1_polyline, geometry.bracket2_polyline):
            if len(bracket) >= 2:
                painter.drawPolyline(
                    QPolygonF([QPointF(p.x, p.y) for p in bracket])
                )


def _paint_tilda(
    painter: Any,
    arr: dict[str, Any],
    pts: list[Point],
    dy: float,
    line_width: float,
    color: Any,
) -> None:
    """Draw the label-to-shaft squiggle (ArrowPainter.paintTilda).

    Only when the arrow opts in and its label has real bounds to attach to -
    without bounds there is nothing to connect and the squiggle would point
    at an arbitrary spot.
    """
    if not arr.get("show_tilda") or _num(arr.get("text_width"), 0.0) <= 0.0:
        return

    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QBrush, QPen, QPolygonF

    rect = FRectangle(
        _num(arr.get("text_x"), pts[0].x + 4.0),
        _num(arr.get("text_y"), pts[0].y - 16.0) + dy,
        _num(arr.get("text_width"), 0.0),
        _num(arr.get("text_height"), 16.0),
    )
    geom = compute_tilda_geometry(
        point_at_fraction(pts, _num(arr.get("tilda_pos"), 0.5)),
        rect,
        stroke_width=float(line_width),
    )

    # Filled anchor disc where the squiggle meets the shaft, then the zig-zag.
    r = geom.anchor_disc_radius
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(color))
    painter.drawEllipse(
        QPointF(geom.anchor_disc_center.x, geom.anchor_disc_center.y), r, r
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)

    squiggle = QPen(color, THIN_STROKE)
    squiggle.setCosmetic(True)
    squiggle.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
    painter.setPen(squiggle)
    painter.drawPolyline(QPolygonF([QPointF(p.x, p.y) for p in geom.polyline]))


def _stroke_shaft(painter: Any, pts: list[Point]) -> None:
    """Stroke an orthogonal polyline with ROUNDED bends.

    Ramus's ArrowPainter rounds every corner with a small arc
    (ARROW_ROTATE_WIDTH = 5 pt) instead of a hard miter. The core exposes that
    geometry as ``compute_corner_arc``; here each interior vertex is replaced
    by its tangent-in -> arc -> tangent-out run, which also clamps the radius
    on short legs so neighbouring corners cannot overlap.
    """
    from PySide6.QtGui import QPainterPath

    path = QPainterPath()
    path.moveTo(pts[0].x, pts[0].y)
    for i in range(1, len(pts) - 1):
        arc = compute_corner_arc(pts[i - 1], pts[i], pts[i + 1])
        path.lineTo(arc.tangent_in.x, arc.tangent_in.y)
        # The sampled run starts at tangent_in and ends at tangent_out.
        for sample in arc.sampled_points[1:]:
            path.lineTo(sample.x, sample.y)
    path.lineTo(pts[-1].x, pts[-1].y)
    painter.drawPath(path)


def _project_border_end(
    arr: dict[str, Any],
    pts: list[Point],
    width: float,
    top_y: float,
    bottom_y: float,
) -> None:
    """Extend a border-attached end out to the frame.

    Ramus stores border pins ``PART_SPACE`` inside the edge and moves them
    along it, so the pin sits a few pixels short of the frame and an arrow
    that has been moved looks shorter than one that has not. The line is drawn
    to the edge instead, which is what the diagram means: an arrow leaves from
    the border.
    """
    from slop_ramus.core.decomposition import PART_SPACE

    tolerance = PART_SPACE + 8.0

    def snap(point: Point, end_key: str, side_key: str) -> Point:
        if str(arr.get(end_key) or "") != "border":
            return point
        side = str(arr.get(side_key) or "").lower()
        if side == "left" and point.x <= tolerance:
            return Point(0.0, point.y)
        if side == "right" and point.x >= width - tolerance:
            return Point(width, point.y)
        # The client area starts below the title block: its top edge is
        # ``top_y``, not the sheet's y=0, and its bottom is ``bottom_y``.
        if side == "top" and abs(point.y - top_y) <= tolerance:
            return Point(point.x, top_y)
        if side == "bottom" and abs(point.y - bottom_y) <= tolerance:
            return Point(point.x, bottom_y)
        return point

    pts[0] = snap(pts[0], "start_type", "start_side")
    pts[-1] = snap(pts[-1], "end_type", "end_side")


def _paint_arrow(
    painter: Any,
    arr: dict[str, Any],
    dy: float,
    line_width: float = 1.0,
    width: float | None = None,
    client_h: float | None = None,
) -> None:
    """Draw one arrow: black Manhattan polyline + filled arrowhead."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPen, QPolygonF

    raw = arr.get("points") or []
    pts: list[Point] = []
    for p in raw:
        try:
            pts.append(Point(float(p[0]), float(p[1]) + dy))
        except (TypeError, ValueError, IndexError):
            continue
    if len(pts) < 2:
        return
    if width is not None and client_h is not None:
        _project_border_end(arr, pts, width, dy, dy + client_h)

    color = QColor(str(arr.get("color", BLACK)))
    # Draw the whole shaft as ONE polyline. Stroking each segment with its
    # own drawLine rasterised every segment independently, so at fractional
    # zoom factors a vertical run could come out twice as thick as a
    # horizontal one and corners showed notches.
    pen = QPen(color, max(0.1, float(line_width)))
    # Cosmetic: the width is in DEVICE pixels at every zoom, so all runs stay
    # the same weight (a transformed 1px pen snapped axis-aligned runs to the
    # pixel grid, making a vertical run twice as thick as a horizontal one).
    pen.setCosmetic(True)
    pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
    pen.setCapStyle(Qt.PenCapStyle.SquareCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    # Rounded bends, like the original's corner arcs (see _stroke_shaft).
    _stroke_shaft(painter, pts)

    # Arrowheads at the arrow's terminus: at box entries AND at the diagram
    # border (output arrows point outward toward the boundary). Only
    # branch/join junctions (crosspoints) have no arrowhead.
    end_type = str(arr.get("end_type") or "").lower()
    if not end_type:
        target = arr.get("target")
        if isinstance(target, dict) and target.get("type") == "border":
            end_type = "border"
        else:
            end_type = "function"
    if len(pts) >= 2 and end_type != "spot":
        tip, v1, v2 = compute_arrowhead_from_shaft(pts)
        poly = QPolygonF()
        poly.append(QPointF(tip.x, tip.y))
        poly.append(QPointF(v1.x, v1.y))
        poly.append(QPointF(v2.x, v2.y))
        painter.setBrush(color)
        painter.drawPolygon(poly)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    # Tunnel brackets at either end (ArrowPainter.paintTunnel).
    _paint_tunnels(painter, arr, pts, color)

    # Tilda: the squiggle that ties a displaced label back to its shaft.
    _paint_tilda(painter, arr, pts, dy, line_width, color)

    # Ramus' ALTERNATIVE_TEXT replaces the sector name on the label.
    label_text = str(arr.get("alternative_text") or arr.get("name") or "")
    if arr.get("show_text", True) and label_text:
        from PySide6.QtCore import QRectF

        painter.setPen(QPen(color))
        font = qfont(
            str(arr.get("font_name", BOX_FONT_FAMILY)),
            int(_num(arr.get("font_size"), ARROW_FONT_SIZE)),
            bold="bold" in str(arr.get("font_style", "plain")).lower(),
            italic="italic" in str(arr.get("font_style", "plain")).lower(),
        )
        painter.setFont(font)
        # The label lives inside its text bounds rect (clipped), exactly
        # like the original's paintText - free-floating labels would overlap
        # neighbouring labels in dense diagrams.
        tx = _num(arr.get("text_x"), pts[0].x + 4.0)
        ty = _num(arr.get("text_y"), pts[0].y - 16.0) + dy
        tw = _num(arr.get("text_width"), 0.0)
        th = _num(arr.get("text_height"), 16.0)
        align = str(arr.get("text_alignment", "left")).lower()
        label_flags = int(
            {
                "center": Qt.AlignmentFlag.AlignHCenter,
                "right": Qt.AlignmentFlag.AlignRight,
            }.get(align, Qt.AlignmentFlag.AlignLeft)
            | Qt.AlignmentFlag.AlignTop
            | Qt.TextFlag.TextWordWrap
        )
        if tw > 0.0:
            # Stored bounds set the wrap width and the anchor; the height is a
            # minimum, grown to fit - otherwise a label whose text was renamed
            # (or saved by the original with a one-line box) is sliced.
            ex, ey, ew, eh = effective_label_bounds(
                painter.fontMetrics(), label_text, tx, ty, tw, th, label_flags
            )
            label_rect = QRectF(ex, ey, ew, eh)
            if not arr.get("transparent_label", False):
                # MovingText fills the label box with the sheet background
                # unless it is transparent, so an opaque label hides what it
                # covers.
                painter.fillRect(label_rect, QColor(SHEET_BG))
            painter.drawText(label_rect, label_flags, label_text)
        else:
            # No stored bounds: draw the full label unclipped.
            painter.drawText(QPointF(tx, ty + 10.0), label_text)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def paint_sheet(
    painter: Any,
    doc: dict[str, Any],
    width: float | None = None,
    height: float | None = None,
    *,
    node_index: str | None = None,
    number: str = "1",
    line_width: float | None = None,
) -> SheetMetrics:
    """Paint a complete IDEF0 sheet (background, frame, boxes, arrows).

    ``line_width`` overrides the arrow stroke width; when omitted the
    document's own ``line_width`` key is used (falling back to 1.0), so a
    saved model keeps the thickness it was drawn with.
    """
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPen

    w = _num(width if width is not None else doc.get("width"), SHEET_W)
    h = _num(height if height is not None else doc.get("height"), SHEET_H)
    m = sheet_metrics(w, h)
    # 1. Sheet background: the original's pale cream (the canvas must never
    # show the desktop theme)
    painter.fillRect(0, 0, math.ceil(w), math.ceil(h), QColor(SHEET_BG))
    painter.setBrush(Qt.BrushStyle.NoBrush)

    # 2. Client-area side rules. MovingArea draws these explicitly in device
    # space:
    #     g.drawLine(0, 0, 0, CLIENT_HEIGHT);
    #     g.drawLine(CLIENT_WIDTH - 1, 0, CLIENT_WIDTH - 1, CLIENT_HEIGHT);
    # The title blocks only draw their own bands, so without these the frame's
    # left and right borders stop at the header and the sheet looks unbounded.
    pen = QPen(QColor(BLACK))
    pen.setWidth(1)
    pen.setCosmetic(True)
    painter.setPen(pen)
    fx0, fx1 = frame_edges(painter, w)
    painter.drawLine(
        QPointF(fx0, m.client_y), QPointF(fx0, m.client_y + m.client_h)
    )
    painter.drawLine(
        QPointF(fx1, m.client_y), QPointF(fx1, m.client_y + m.client_h)
    )

    # 3. Content (client-area relative -> offset by the header height)
    notation = str(doc.get("decomposition_type", "idef0")).lower()
    for act in doc.get("activities", []):
        _paint_activity(
            painter, act, m.client_y, dfd=notation == "dfd", dfds=notation == "dfds"
        )
    # Arrow stroke width: explicit argument first, then the document's own
    # setting, then the original's 1px hairline.
    for arr in doc.get("arrows", []):
        _paint_arrow(
            painter,
            arr,
            m.client_y,
            float(line_width)
            if line_width is not None
            else _num(doc.get("line_width"), 1.0),
            width=w,
            client_h=m.client_h,
        )

    # 3. Title blocks
    # A title block carries a local calendar date, the same one Ramus prints;
    # a tz-aware date would show a different day near midnight.
    today = date.today().isoformat()  # noqa: DTZ011
    meta = doc.get("metadata") or {}
    _paint_header(
        painter,
        m,
        context="CONTEXT:",
        top_label="TOP",
        author=str(meta.get("author", "")),
        project=str(doc.get("model_name", "Model")),
        used_at=str(meta.get("used_at", "")),
        created=str(meta.get("created_date", today))[:10],
        revised=str(meta.get("revision_date", today))[:10],
        readers=list(meta.get("readers", [])),
        status=int(meta.get("status", 0)),
    )
    _paint_footer(
        painter,
        m,
        node_index=node_index or str(doc.get("node_index", "A0")),
        title=str(doc.get("model_name", "Model")),
        number=number,
    )
    return m

def paint_scene(
    painter: Any,
    doc: dict[str, Any],
    width: float | None = None,
    height: float | None = None,
) -> None:
    """Paint a complete IDEF0 sheet into any painter (widget, image, SVG)."""
    paint_sheet(painter, doc, width, height)


def render_doc(
    doc: dict[str, Any],
    fmt: str,
    png_path: str | None,
    svg_path: str | None,
    w: float,
    h: float,
) -> None:
    """Render a document to PNG and/or SVG files (offscreen Qt)."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QRectF, QSize
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgGenerator

    if QGuiApplication.instance() is None:
        QGuiApplication([])

    if fmt in ("png", "both") and png_path:
        parent = os.path.dirname(os.path.abspath(png_path))
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError as e:
            raise RuntimeError(f"Cannot create directory for {png_path}: {e}") from e
        img = QImage(int(w), int(h), QImage.Format.Format_ARGB32)
        img.fill(0xFFFFFFFF)
        painter = QPainter(img)
        try:
            paint_scene(painter, doc)
        finally:
            painter.end()
        # PySide6 stubs declare `format: bytes`, but this runtime build rejects
        # bytes and accepts str (as does the reference renderer in the tests).
        if not img.save(str(png_path), "PNG"):  # type: ignore[arg-type]
            raise RuntimeError(f"Failed to write PNG to {png_path}")

    if fmt in ("svg", "both") and svg_path:
        parent = os.path.dirname(os.path.abspath(svg_path))
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError as e:
            raise RuntimeError(f"Cannot create directory for {svg_path}: {e}") from e
        gen = QSvgGenerator()
        gen.setFileName(str(svg_path))
        gen.setSize(QSize(int(w), int(h)))
        gen.setViewBox(QRectF(0.0, 0.0, w, h))
        gen.setTitle(str(doc.get("model_name", "IDEF0 Diagram")))
        painter = QPainter(gen)
        try:
            paint_scene(painter, doc)
        finally:
            painter.end()
