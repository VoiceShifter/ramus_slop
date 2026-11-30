"""Regression tests for text fitting in the IDEF0 sheet renderer.

Both bugs covered here were visible in a real model (``as_is.rsf``): activity
boxes are 110x55 and carry long Russian names, and stream labels saved by the
original Ramus have one-line-high bounds (``235x25``) for text that wraps to
two or three lines.

1. ``_paint_activity`` shrank the box name only while ``size > 6``, so the
   minimum size was never tried. When 7pt was still too tall the loop exited
   leaving the font at 7pt and drew text that was known not to fit, slicing it
   mid-line.
2. ``_paint_arrow`` clipped labels to their stored bounds, so any label whose
   text wrapped (renamed, or saved by the original with a one-line box) was
   sliced at the bottom.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter
from PySide6.QtWidgets import QApplication

from slop_ramus.render import (
    BOX_FONT_FAMILY,
    BOX_FONT_SIZE,
    BOX_TEXT_MARGIN,
    FRAME_FONT_SIZE,
    TEXT_FIT_MIN_SIZE,
    _paint_activity,
    _paint_arrow,
    _wrapped_text_height,
    fit_font_to_rects,
    paint_sheet,
    qfont,
    sheet_metrics,
)

# The real names and geometry from as_is.rsf diagram A0.
REAL_BOX_NAMES = [
    "Стратегически отбирать и инициировать проекты",
    "Комплексно планировать проект, ресурсы и риски",
    "Исполнять проект и осуществлять мониторинг",
    "Контролировать изменения и управлять рисками",
    "Принимать результаты и закрывать проект",
]
REAL_BOX_W, REAL_BOX_H = 110.0, 55.0

WRAP_FLAGS = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
LABEL_FLAGS = int(
    Qt.AlignmentFlag.AlignLeft
    | Qt.AlignmentFlag.AlignTop
    | Qt.TextFlag.TextWordWrap
)


@pytest.fixture
def qapp(headless_env: str):
    """One QApplication for the module (fonts and metrics require it)."""
    inst = QApplication.instance()
    yield inst if inst is not None else QApplication([])


def _box_rects(w: float, h: float) -> tuple[QRectF, QRectF]:
    """The reserved (node-code aware) and full interior rects used by the painter."""
    probe = qfont(BOX_FONT_FAMILY, BOX_FONT_SIZE)
    code_h = QFontMetrics(probe).height() * 0.7
    m = BOX_TEXT_MARGIN
    reserved = QRectF(m, m, w - 2 * m, h - 2 * m - (code_h + 4.0))
    full = QRectF(m, m, w - 2 * m, h - 2 * m)
    return reserved, full


def _tall_measure(fm: QFontMetrics, text: str, width: float, flags: int) -> QRect:
    """Measure against a very tall rect (boundingRect against a bounded
    rect caps and jitters the height at the rect's own height)."""
    return fm.boundingRect(QRect(0, 0, max(1, int(width)), 100000), flags, text)


def test_fit_never_returns_text_that_does_not_fit(qapp) -> None:
    """Every returned font/rect pair must actually contain the wrapped text."""
    reserved, full = _box_rects(REAL_BOX_W, REAL_BOX_H)
    base = qfont(BOX_FONT_FAMILY, BOX_FONT_SIZE)
    for name in REAL_BOX_NAMES:
        font, rect, fits = fit_font_to_rects(
            base, name, [reserved, full], WRAP_FLAGS, BOX_FONT_SIZE
        )
        fm = QFontMetrics(font)
        br = _tall_measure(fm, name, rect.width(), WRAP_FLAGS)
        assert fits, f"{name!r} did not fit at any size"
        assert br.width() <= rect.width()
        assert br.height() <= rect.height()


def test_fit_tries_the_minimum_size(qapp) -> None:
    """Regression: the old loop stopped at `size > 6` and never tried 6pt.

    This box is sized so that only the minimum size fits; the fitter must
    return the minimum (and report a fit), not the size above it.
    """
    reserved, _full = _box_rects(70.0, 50.0)
    # This name wraps to 28px at 6px but 40px at 7px against the 33px
    # reserved rect, so only the minimum size fits (robust premise).
    name = "Контролировать изменения и управлять рисками предприятия целиком"
    base = qfont(BOX_FONT_FAMILY, BOX_FONT_SIZE)

    # Confirm the premise inside the reserved rect: the minimum size fits,
    # the next size up does not. Measured against a tall rect - a bounded
    # rect caps the reported height at its own height.
    min_font = QFont(base)
    min_font.setPixelSize(TEXT_FIT_MIN_SIZE)
    min_h = _tall_measure(
        QFontMetrics(min_font), name, reserved.width(), WRAP_FLAGS
    ).height()
    bigger = QFont(base)
    bigger.setPixelSize(TEXT_FIT_MIN_SIZE + 1)
    bigger_h = _tall_measure(
        QFontMetrics(bigger), name, reserved.width(), WRAP_FLAGS
    ).height()
    assert min_h <= reserved.height() < bigger_h

    font, rect, fits = fit_font_to_rects(
        base, name, [reserved], WRAP_FLAGS, BOX_FONT_SIZE
    )
    assert fits
    assert font.pixelSize() == TEXT_FIT_MIN_SIZE


def test_fit_prefers_the_largest_size(qapp) -> None:
    """A short box must not settle for a small font in the reserved rect when
    a larger font fits the full interior."""
    reserved, full = _box_rects(REAL_BOX_W, REAL_BOX_H)
    base = qfont(BOX_FONT_FAMILY, BOX_FONT_SIZE)
    name = "Принимать результаты и закрывать проект"
    font, rect, fits = fit_font_to_rects(
        base, name, [reserved, full], WRAP_FLAGS, BOX_FONT_SIZE
    )
    assert fits
    # The chosen size must be the largest that fits either rect.
    for bigger_size in range(font.pixelSize() + 1, BOX_FONT_SIZE + 1):
        probe = QFont(base)
        probe.setPixelSize(bigger_size)
        fm = QFontMetrics(probe)
        for candidate in (reserved, full):
            br = _tall_measure(fm, name, candidate.width(), WRAP_FLAGS)
            assert not (
                br.width() <= candidate.width()
                and br.height() <= candidate.height()
            ), f"{bigger_size}pt would also have fit"


def test_box_text_is_not_sliced_at_the_border(qapp) -> None:
    """End-to-end: a long name in a 110x55 box must not paint into the bottom
    border. Ink is measured from a real render of the box."""
    w, h = REAL_BOX_W, REAL_BOX_H
    name = "Комплексно планировать проект, ресурсы и риски"
    pad = 20
    img = QImage(int(w) + 2 * pad, int(h) + 2 * pad, QImage.Format.Format_ARGB32)
    img.fill(QColor("#FFFFEB"))
    painter = QPainter(img)
    _paint_activity(
        painter,
        {
            "name": name,
            "node_number": "2",
            "x": float(pad),
            "y": float(pad),
            "width": w,
            "height": h,
        },
        0.0,
    )
    painter.end()

    def dark(x: int, y: int) -> bool:
        c = img.pixelColor(x, y)
        return c.red() < 120 and c.green() < 120 and c.blue() < 120

    # Rows containing ink strictly inside the box (inset past the border).
    rows = [
        y
        for y in range(pad + 3, pad + int(h) - 2)
        if any(dark(x, y) for x in range(pad + 8, pad + int(w) - 8))
    ]
    assert rows, "no text was painted"
    bottom_border_y = pad + int(h)
    assert rows[-1] < bottom_border_y - 1, (
        f"text ink reaches y={rows[-1]}, the box bottom border is at "
        f"{bottom_border_y}"
    )


def test_label_height_grows_to_fit_wrapped_text(qapp) -> None:
    """Regression: stored label bounds are a minimum, not a hard clip.

    ``as_is.rsf`` stores 235x25 bounds for a two-line label; the renderer must
    grow the drawing rect so the second line is not sliced. The arrow carries
    an explicit 10pt font here so the wrap maths match the pinned metrics.
    """
    name = "Базовые и актуализированные планы проектов"
    # A narrow stored width forces the label to wrap to 3 lines (27px),
    # which is taller than the 25px stored height.
    stored_w, stored_h = 100.0, 25.0
    fm = QFontMetrics(qfont(BOX_FONT_FAMILY, FRAME_FONT_SIZE))
    needed = _wrapped_text_height(fm, name, stored_w, LABEL_FLAGS)
    assert needed > stored_h, "premise: the stored bounds are too short"

    img = QImage(400, 200, QImage.Format.Format_ARGB32)
    img.fill(QColor("#FFFFEB"))
    painter = QPainter(img)
    _paint_arrow(
        painter,
        {
            "name": name,
            "points": [[10.0, 10.0], [380.0, 10.0]],
            "show_text": True,
            "font_name": BOX_FONT_FAMILY,
            "font_size": FRAME_FONT_SIZE,
            "font_style": "plain",
            "text_x": 20.0,
            "text_y": 40.0,
            "text_width": stored_w,
            "text_height": stored_h,
        },
        0.0,
    )
    painter.end()

    def dark(x: int, y: int) -> bool:
        c = img.pixelColor(x, y)
        return c.red() < 120 and c.green() < 120 and c.blue() < 120

    # Ink must extend below the stored bottom (40 + 25 = 65) - proving the
    # rect grew - and must stop before the grown bottom.
    ink_rows = [y for y in range(35, 40 + int(needed) + 10) if any(dark(x, y) for x in range(20, 260))]
    assert ink_rows, "no label text was painted"
    # The ink must reach down to the GROWN height (not stop at the stored
    # bottom), proving the rect was not clipped to the stored bounds.
    assert max(ink_rows) >= 40 + needed - 4, (
        f"label was clipped to stored bounds (ink ends at {max(ink_rows)}, "
        f"grown bottom is {40 + needed})"
    )
    assert max(ink_rows) < 40 + needed + 2, "label ink exceeds the fitted height"


def test_arrow_stroke_is_uniform_at_fractional_zoom(qapp) -> None:
    """Regression: a bent arrow must not change thickness after a turn.

    Stroking each segment separately let Qt snap axis-aligned runs to the
    pixel grid, so at zoom 1.37 a vertical run rendered twice as thick as a
    horizontal one. The shaft is now one cosmetic-pen polyline.
    """

    def cuts(scale: float) -> tuple[list[float], list[float]]:
        w, h = int(300 * scale) + 20, int(200 * scale) + 20
        img = QImage(w, h, QImage.Format.Format_ARGB32)
        img.fill(QColor("#FFFFEB"))
        painter = QPainter(img)
        painter.scale(scale, scale)
        _paint_arrow(
            painter,
            {
                "name": "",
                "show_text": False,
                "points": [[40.0, 40.0], [200.0, 40.0], [200.0, 150.0]],
                "end_type": "border",
                "color": "#000000",
            },
            0.0,
        )
        painter.end()

        def coverage(x: int, y: int) -> float:
            c = img.pixelColor(x, y)
            return max(0.0, (255 - c.red()) / 255.0)

        hy = int(40 * scale)
        horiz = [
            round(sum(coverage(x, y) for y in range(hy - 4, hy + 5)), 2)
            for x in (int(60 * scale), int(100 * scale), int(160 * scale))
        ]
        vx = int(200 * scale)
        vert = [
            round(sum(coverage(x, y) for x in range(vx - 4, vx + 5)), 2)
            for y in (int(60 * scale), int(100 * scale), int(140 * scale))
        ]
        return horiz, vert

    for scale in (1.0, 1.37, 1.5, 2.0, 3.0):
        horiz, vert = cuts(scale)
        assert len(set(horiz)) == 1, f"horizontal run uneven at {scale}: {horiz}"
        assert len(set(vert)) == 1, f"vertical run uneven at {scale}: {vert}"
        assert abs(horiz[0] - vert[0]) < 0.06, (
            f"thickness changes after a turn at {scale}: "
            f"horizontal {horiz[0]} vs vertical {vert[0]}"
        )


def test_project_name_fits_its_cell(qapp) -> None:
    """A long model title is shrunk to fit the PROJECT cell instead of being
    sliced at the WORKING PAPERS row."""
    long_name = "Управлять ИТ-проектами компании Grupo Eroski"
    img = QImage(800, 555, QImage.Format.Format_ARGB32)
    img.fill(QColor("#FFFFEB"))
    painter = QPainter(img)
    paint_sheet(
        painter,
        {
            "model_name": long_name,
            "activities": [],
            "arrows": [],
            "width": 800.0,
            "height": 555.0,
        },
        800.0,
        555.0,
    )
    painter.end()

    w = img.width()
    row_h = int(sheet_metrics(800.0, 555.0).header_h) // 4
    x3, x2 = w // 6, w // 2

    def dark(x: int, y: int) -> bool:
        c = img.pixelColor(x, y)
        return c.red() < 110 and c.green() < 110 and c.blue() < 110

    def is_rule(y: int) -> bool:
        return sum(1 for x in range(w) if dark(x, y)) > w * 0.9

    # Ink in the PROJECT column (right of the label, left of the date cell).
    project_rows = [
        y
        for y in range(3 * row_h)
        if not is_rule(y) and any(dark(x, y) for x in range(x3 + 70, x2 - 70))
    ]
    assert project_rows, "the project name was not drawn"
    assert project_rows[-1] < 3 * row_h, (
        f"project name reaches y={project_rows[-1]}, the WORKING PAPERS row "
        f"starts at y={3 * row_h}"
    )


def test_arrow_stroke_width_is_configurable(qapp) -> None:
    """paint_sheet honours the arrow stroke width from the argument or the
    document, so the editor's thickness setting reaches renders and exports."""

    def stroke_thickness(doc_extra: dict, arg: float | None = None) -> int:
        doc = {
            "model_name": "W",
            "activities": [],
            "arrows": [
                {
                    "name": "",
                    "points": [[100.0, 200.0], [700.0, 200.0]],
                    "show_text": False,
                    "end_type": "border",
                    "color": "#000000",
                }
            ],
            **doc_extra,
        }
        img = QImage(800, 555, QImage.Format.Format_ARGB32)
        img.fill(QColor("#FFFFEB"))
        painter = QPainter(img)
        paint_sheet(painter, doc, 800.0, 555.0, line_width=arg)
        painter.end()
        # Vertical thickness of the horizontal shaft at x=400. Arrow y is in
        # client coordinates, so the painted row is y + header height.
        shaft_y = 200.0 + sheet_metrics(800.0, 555.0).client_y
        return sum(
            1
            for y in range(int(shaft_y) - 12, int(shaft_y) + 13)
            if img.pixelColor(400, y).red() < 120
        )

    thin = stroke_thickness({}, 1.0)
    thick = stroke_thickness({}, 4.0)
    assert thick > thin, (
        f"thicker width did not thicken the stroke: {thin} vs {thick}"
    )
    # The document's own setting is used when no argument is passed.
    assert stroke_thickness({"line_width": 4.0}) == thick
    # Default stays the original's 1px hairline.
    assert stroke_thickness({}) == thin


def test_arrow_label_default_font_is_8pt(qapp) -> None:
    """Without font fields the label renders at the legacy default (8pt,
    the original's DEFAULT_ARROW_FONT), not the old hardcoded 10pt."""

    def _label_ink_rows(font_fields: dict) -> list[int]:
        img = QImage(400, 80, QImage.Format.Format_ARGB32)
        img.fill(QColor("#FFFFEB"))
        painter = QPainter(img)
        _paint_arrow(
            painter,
            {
                "name": "Probe",
                "points": [[10.0, 10.0], [380.0, 10.0]],
                "show_text": True,
                "text_x": 20.0,
                "text_y": 10.0,
                "text_width": 0.0,
                "text_height": 16.0,
                **font_fields,
            },
            0.0,
        )
        painter.end()
        rows = []
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                if c.red() < 120 and c.green() < 120 and c.blue() < 120:
                    rows.append(y)
                    break
        return rows

    default_rows = _label_ink_rows({})
    explicit_8_rows = _label_ink_rows(
        {"font_name": "Arial", "font_size": 8, "font_style": "plain"}
    )
    assert default_rows, "no label ink was rendered"
    assert default_rows == explicit_8_rows  # default == Arial 8pt


def test_short_box_uses_full_interior(qapp) -> None:
    """A box too short for the node-code strip gives the name the full
    interior instead of a sliver of it."""
    # 100x45: the reserved rect forces 8px while the full interior allows 9px.
    reserved, full = _box_rects(100.0, 45.0)
    assert reserved.height() < full.height()
    base = qfont(BOX_FONT_FAMILY, BOX_FONT_SIZE)
    name = "Принимать результаты и закрывать проект"
    font, rect, fits = fit_font_to_rects(
        base, name, [reserved, full], WRAP_FLAGS, BOX_FONT_SIZE
    )
    assert fits
    # Restricting the name to the reserved rect forces a smaller font; the
    # full interior lets it stay larger.
    reserved_only_font, _r, reserved_only_fits = fit_font_to_rects(
        base, name, [reserved], WRAP_FLAGS, BOX_FONT_SIZE
    )
    assert reserved_only_fits
    assert font.pixelSize() > reserved_only_font.pixelSize()
    assert rect.height() == pytest.approx(full.height())


def test_sheet_metrics_unchanged(qapp) -> None:
    """Guard: the title-block metrics the box text is offset by."""
    m = sheet_metrics(800.0, 555.0)
    assert m.header_h == pytest.approx(66.6)
    assert m.footer_h == pytest.approx(44.4)
    assert m.client_h == pytest.approx(444.0)


def _tilda_doc(show_tilda: bool) -> dict:
    return {
        "model_name": "Tilda",
        "width": 800.0,
        "height": 555.0,
        "activities": [],
        "arrows": [
            {
                "name": "Signal",
                "points": [[100.0, 200.0], [400.0, 200.0]],
                "end_type": "function",
                "color": "#000000",
                "show_text": True,
                "show_tilda": show_tilda,
                "tilda_pos": 0.5,
                "font_name": BOX_FONT_FAMILY,
                "font_size": 8,
                "font_style": "plain",
                "text_x": 230.0,
                "text_y": 250.0,
                "text_width": 80.0,
                "text_height": 16.0,
            }
        ],
    }


def _dark_pixels(img: QImage, x0: int, x1: int, y0: int, y1: int) -> int:
    count = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            c = QColor(img.pixel(x, y))
            if c.red() + c.green() + c.blue() < 500:
                count += 1
    return count


def test_tilda_toggle_draws_squiggle(qapp) -> None:
    """Ticking ``show_tilda`` paints the squiggle; leaving it off paints nothing.

    The field round-tripped through JSON and RSF long before this, but no
    renderer read it, so the checkbox was a no-op.
    """
    dy = sheet_metrics(800.0, 555.0).client_y
    # The squiggle spans shaft (y=200) to label top (y=250), both in client
    # coordinates; it hangs off the shaft midpoint x=250 with 3pt amplitude.
    box = (238, 262, int(shaft_y := 200.0 + dy) + 4, int(250.0 + dy) - 3)

    images = []
    for show in (False, True):
        img = QImage(800, 555, QImage.Format.Format_ARGB32)
        img.fill(QColor("#FFFFEB"))
        painter = QPainter(img)
        paint_sheet(painter, _tilda_doc(show), 800.0, 555.0)
        painter.end()
        images.append(_dark_pixels(img, *box))

    off, on = images
    assert off == 0, f"no squiggle expected when off, found {off} dark px"
    assert on > 20, f"squiggle missing when on, found {on} dark px"
    assert shaft_y == pytest.approx(266.6)


def _tunnel_doc(start: str, end: str) -> dict:
    return {
        "model_name": "Tunnels",
        "width": 800.0,
        "height": 555.0,
        "activities": [],
        "arrows": [
            {
                "name": "Flow",
                "points": [[100.0, 200.0], [400.0, 200.0]],
                "end_type": "function",
                "color": "#000000",
                "show_text": False,
                "start_tunnel": start,
                "end_tunnel": end,
                "start_side": "left",
                "end_side": "right",
            }
        ],
    }


def _render_tunnel(doc: dict) -> QImage:
    img = QImage(800, 555, QImage.Format.Format_ARGB32)
    img.fill(QColor("#FFFFEB"))
    painter = QPainter(img)
    paint_sheet(painter, doc, 800.0, 555.0)
    painter.end()
    return img


def test_tunnel_brackets_drawn_at_both_ends(qapp) -> None:
    """Hard brackets are inked past each end; an untunneled arrow is clear.

    ``compute_tunnel_geometry`` extends a bracket L=11pt beyond the endpoint
    with a 5.5pt half-height, so the band just outside each end is empty when
    there is no tunnel and inked when there is one.
    """
    dy = int(sheet_metrics(800.0, 555.0).client_y + 200.0)
    left_band = (86, 99, dy - 5, dy + 6)
    right_band = (401, 414, dy - 5, dy + 6)

    plain = _render_tunnel(_tunnel_doc("none", "none"))
    tunneled = _render_tunnel(_tunnel_doc("hard", "hard"))

    assert _dark_pixels(plain, *left_band) == 0
    assert _dark_pixels(plain, *right_band) == 0
    assert _dark_pixels(tunneled, *left_band) > 5
    assert _dark_pixels(tunneled, *right_band) > 5


def test_soft_tunnel_uses_rounded_bracket(qapp) -> None:
    """SOFT also inks the band, but with the rounded shape, so counts differ."""
    dy = int(sheet_metrics(800.0, 555.0).client_y + 200.0)
    right_band = (401, 414, dy - 5, dy + 6)

    hard_px = _dark_pixels(_render_tunnel(_tunnel_doc("none", "hard")), *right_band)
    soft_px = _dark_pixels(_render_tunnel(_tunnel_doc("none", "soft")), *right_band)

    assert hard_px > 5
    assert soft_px > 5
    assert hard_px != soft_px


def test_tilda_skipped_without_label_bounds(qapp) -> None:
    """Without real label bounds there is nothing to connect, so no squiggle."""
    doc = _tilda_doc(True)
    doc["arrows"][0]["text_width"] = 0.0
    img = QImage(800, 555, QImage.Format.Format_ARGB32)
    img.fill(QColor("#FFFFEB"))
    painter = QPainter(img)
    paint_sheet(painter, doc, 800.0, 555.0)
    painter.end()
    assert _dark_pixels(img, 238, 262, 271, 314) == 0


def test_point_at_fraction_walks_arc_length(qapp) -> None:
    """``tilda_pos`` is a fraction of total shaft length, not of one segment."""
    from slop_ramus.core.geometry import Point
    from slop_ramus.core.visual_geometry import point_at_fraction

    # An L: 100 across then 100 down, so half the length is the corner.
    pts = [Point(0.0, 0.0), Point(100.0, 0.0), Point(100.0, 100.0)]
    assert point_at_fraction(pts, 0.0) == Point(0.0, 0.0)
    corner = point_at_fraction(pts, 0.5)
    assert (corner.x, corner.y) == pytest.approx((100.0, 0.0))
    end = point_at_fraction(pts, 1.0)
    assert (end.x, end.y) == pytest.approx((100.0, 100.0))
    quarter = point_at_fraction(pts, 0.25)
    assert (quarter.x, quarter.y) == pytest.approx((50.0, 0.0))
    # Clamped, like TildaPos.getPoint() with an out-of-range pos.
    assert point_at_fraction(pts, 2.0) == Point(100.0, 100.0)

def test_arrow_bends_are_rounded_not_mitred(qapp) -> None:
    """Ramus rounds every arrow bend with a small arc (ARROW_ROTATE_WIDTH = 5pt);
    the shaft used to be stroked as a plain polyline, giving a hard miter.

    The fillet cuts the vertex away and inks the arc between the tangent
    points, so both facts are checkable from pixels.
    """
    from slop_ramus.core.geometry import Point
    from slop_ramus.core.visual_geometry import compute_corner_arc
    from slop_ramus.render import _paint_arrow

    scale = 12
    pts = [[6.0, 26.0], [30.0, 26.0], [30.0, 52.0]]  # right, then down
    image = QImage(int(60 * scale), int(60 * scale), QImage.Format.Format_ARGB32)
    image.fill(QColor("#FFFFFF"))
    painter = QPainter(image)
    painter.scale(scale, scale)
    _paint_arrow(
        painter,
        {
            "name": "",
            "show_text": False,
            "points": pts,
            "start_port": {"side": "left", "connection_type": 0},
            "end_port": {"side": "bottom", "connection_type": 0},
        },
        0.0,
    )
    painter.end()

    def inked(x: float, y: float) -> bool:
        """True when any pixel in a 3x3 window around the point is dark."""
        cx, cy = int(round(x * scale)), int(round(y * scale))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if image.pixelColor(cx + dx, cy + dy).red() < 128:
                    return True
        return False

    # Index explicitly: Point(*sequence) cannot be type-checked against the
    # dataclass signature.
    vertex = Point(pts[1][0], pts[1][1])
    assert not inked(vertex.x, vertex.y), (
        "the corner vertex is inked: the bend is a miter, not a fillet"
    )

    arc = compute_corner_arc(
        Point(pts[0][0], pts[0][1]), vertex, Point(pts[2][0], pts[2][1])
    )
    assert arc.arc_spec.bounds.width > 0
    midpoint = arc.sampled_points[len(arc.sampled_points) // 2]
    assert inked(midpoint.x, midpoint.y), "the fillet arc is missing"

    # Straight runs keep their ink, so this is not a "nothing is drawn" pass
    assert inked(12.0, 26.0), "horizontal leg lost its ink"
    assert inked(30.0, 44.0), "vertical leg lost its ink"


def test_arrow_bend_radius_is_clamped_on_short_legs(qapp) -> None:
    """A bend whose legs are shorter than the radius must not overshoot: the
    arc is clamped to half the shorter leg, so adjacent corners cannot cross."""
    from slop_ramus.core.geometry import Point
    from slop_ramus.core.visual_geometry import ARROW_ROTATE_WIDTH, compute_corner_arc

    tight = compute_corner_arc(Point(4, 0), Point(6, 0), Point(6, 2))
    assert tight.tangent_in.x >= 4.0 and tight.tangent_in.x <= 6.0
    assert tight.tangent_out.y >= 0.0 and tight.tangent_out.y <= 2.0

    wide = compute_corner_arc(Point(0, 0), Point(100, 0), Point(100, 100))
    assert wide.tangent_in.x == pytest.approx(100.0 - ARROW_ROTATE_WIDTH)
    assert wide.tangent_out.y == pytest.approx(ARROW_ROTATE_WIDTH)



def test_frame_side_rules_span_the_client_area(qapp) -> None:
    """The sheet frame's left and right borders must cross the client area.

    MovingArea draws them explicitly (``g.drawLine(0, 0, 0, CLIENT_HEIGHT)``
    and the same at ``CLIENT_WIDTH - 1``). The title blocks only draw their
    own bands, so without them the frame stops at the header and the sheet
    looks unbounded - which is exactly how it looked before.
    """
    width, height = 1000, 700
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        paint_sheet(painter, {"activities": [], "arrows": []}, width, height)
    finally:
        painter.end()

    metrics = sheet_metrics(width, height)

    def is_ink(x: int, y: int) -> bool:
        return image.pixelColor(x, y).red() < 120

    # Sample the whole client band, not just its middle: a border that stops
    # short or that is only drawn by the title blocks shows up here.
    for step in range(1, 10):
        y = int(metrics.client_y + metrics.client_h * step / 10.0)
        assert is_ink(0, y), f"left frame border missing at y={y}"
        assert is_ink(width - 1, y), f"right frame border missing at y={y}"

    # The client interior stays blank, so this is a border and not a fill bug.
    assert not is_ink(width // 2, int(metrics.client_y + metrics.client_h / 2))

    # Both sides must be exactly one pixel wide. A rule that lands between
    # device columns is split across two of them and reads as a thinner
    # border on that side, which is how the frame looked before snapping.
    y = int(metrics.client_y + metrics.client_h / 2)
    assert is_ink(0, y) and not is_ink(1, y), "left frame rule is not 1px wide"
    assert is_ink(width - 1, y) and not is_ink(width - 2, y), (
        "right frame rule is not 1px wide"
    )
