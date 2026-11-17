"""Visual Geometry Primitives and Generators for IDEF0 Diagrams.

Faithful pure-Python port of legacy Ramus visual geometry algorithms from
ArrowPainter.java, LineStyleChooser.java, ArrowedStroke.java, and WayStroke.java.

Features:
- Feature 18: Squiggle / Tilda Geometry (connecting offset labels to arrow shafts)
- Feature 22: 21 Discrete Line Styles (solid, dashed, dash-dot, arrowed, way)
- Feature 23: Arrowhead Geometry (6x8 pt filled triangle) and Shaft Backoff (8 pt)
- Tunnel Bracket Geometry (SOFT () and HARD [])
- Corner Arc Bends (ARROW_ROTATE_WIDTH = 5.0 pt)

Zero GUI dependencies. Pure Python 3.12+ standard library.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math
from typing import Optional

from slop_ramus.core.enums import PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Point

# ---------------------------------------------------------------------------
# Visual Constants matching legacy Ramus ArrowPainter & LineStyleChooser
# ---------------------------------------------------------------------------
ARROW_WIDTH: float = 3.0  # Half-width of arrowhead base (total base width = 6.0 pt)
ARROW_HEIGHT: float = 8.0  # Length along shaft from tip to base (8.0 pt)
ARROW_ROTATE_WIDTH: float = 5.0  # Corner bend radius for rounded turns (5.0 pt)
TILDA_WIDTH: float = 3.0  # Squiggle amplitude perpendicular to chord (3.0 pt)
TUNNEL_LENGTH: float = 11.0  # Tunnel bracket length along/flanking shaft (11.0 pt)
TUNNEL_WIDTH: float = 2.0  # Tunnel bracket arm width / lateral offset (2.0 pt)
THIN_STROKE: float = 0.5  # Standard thin line width for tilda and tunnels (0.5 pt)


class LinePattern(StrEnum):
    """Line pattern classifications matching Ramus LineStyleChooser."""

    SOLID = "solid"
    DASHED = "dashed"
    DASH_DOT = "dash_dot"
    ARROWED = "arrowed"
    WAY = "way"


@dataclass(slots=True, frozen=True)
class StrokeSpec:
    """Specification of one of the 21 discrete Ramus line styles."""

    index: int
    pattern: LinePattern
    width: float
    dash_pattern: tuple[float, ...] = ()
    cap_style: str = "square"  # BasicStroke.CAP_SQUARE
    join_style: str = "miter"  # BasicStroke.JOIN_MITER
    miter_limit: float = 1.0
    scale: float = 1.0
    arrow_width: float = 0.0
    arrow_height: float = 0.0
    description: str = ""


@dataclass(slots=True, frozen=True)
class ArcSpec:
    """Analytic elliptical arc parameters for SOFT tunnel parentheses and corner bends."""

    bounds: FRectangle  # Bounding rectangle of the ellipse
    start_angle_deg: float  # Start angle in degrees (0 = +X, 90 = up in math coords)
    sweep_angle_deg: float  # Sweep angle in degrees (+ = CCW, - = CW)


@dataclass(slots=True)
class TunnelGeometry:
    """Complete geometric description of tunnel brackets flanking an arrow shaft."""

    tunnel_type: TunnelType
    side: PortSide
    bracket1_polyline: list[Point]  # Left/Top bracket polyline
    bracket2_polyline: list[Point]  # Right/Bottom bracket polyline
    bracket1_arc: Optional[ArcSpec] = None  # Exact elliptical arc for soft bracket 1
    bracket2_arc: Optional[ArcSpec] = None  # Exact elliptical arc for soft bracket 2


@dataclass(slots=True)
class TildaGeometry:
    """Complete geometric description of a tilda squiggle connecting shaft to label."""

    anchor_disc_center: Point
    anchor_disc_radius: float
    target_point: Point
    polyline: list[Point]  # 4 points forming the 3-segment squiggle


@dataclass(slots=True)
class CornerArc:
    """Geometric description of a rounded 90° corner bend."""

    arc_spec: ArcSpec
    tangent_in: Point
    tangent_out: Point
    sampled_points: list[Point]


# ---------------------------------------------------------------------------
# 21 Line Styles Table
# ---------------------------------------------------------------------------


def _build_line_styles() -> dict[int, StrokeSpec]:
    """Constructs the exact 21 line styles matching legacy Ramus LineStyleChooser."""
    styles: dict[int, StrokeSpec] = {}
    k = 0

    # 15 BasicStroke styles: 5 width levels x 3 patterns
    for a in range(5):
        w = a + 0.5
        m = a + 1

        # Pattern 0: Solid
        styles[k] = StrokeSpec(
            index=k,
            pattern=LinePattern.SOLID,
            width=w,
            dash_pattern=(),
            description=f"Solid {w}pt",
        )
        k += 1

        # Pattern 1: Dashed [5*(a+1), 5*(a+1)]
        styles[k] = StrokeSpec(
            index=k,
            pattern=LinePattern.DASHED,
            width=w,
            dash_pattern=(float(5 * m), float(5 * m)),
            description=f"Dashed {w}pt [{5*m}, {5*m}]",
        )
        k += 1

        # Pattern 2: Dash-Dot [5*(a+1), 5*(a+1), a+1, 5*(a+1)]
        styles[k] = StrokeSpec(
            index=k,
            pattern=LinePattern.DASH_DOT,
            width=w,
            dash_pattern=(float(5 * m), float(5 * m), float(m), float(5 * m)),
            description=f"Dash-Dot {w}pt [{5*m}, {5*m}, {m}, {5*m}]",
        )
        k += 1

    # 3 ArrowedStroke styles (indices 15..17)
    # Scales: 1.7, 1.7 / 2, 1.7 / 3
    arrow_scales = [1.7, 1.7 / 2.0, 1.7 / 3.0]
    for i, s in enumerate(arrow_scales):
        styles[k] = StrokeSpec(
            index=k,
            pattern=LinePattern.ARROWED,
            width=1.0,
            scale=s,
            arrow_width=ARROW_WIDTH * s,
            arrow_height=ARROW_HEIGHT * s,
            description=f"Arrowed Stroke Type {i} (Scale {s:.3f})",
        )
        k += 1

    # 3 WayStroke styles (indices 18..20)
    # Scales: 1.7, 1.7 / 2, 1.7 / 3
    way_scales = [1.7, 1.7 / 2.0, 1.7 / 3.0]
    for i, s in enumerate(way_scales):
        styles[k] = StrokeSpec(
            index=k,
            pattern=LinePattern.WAY,
            width=1.0,
            scale=s,
            arrow_width=ARROW_WIDTH * s,
            arrow_height=ARROW_WIDTH * s * 2.0,
            description=f"Way Stroke Type {i} (Scale {s:.3f})",
        )
        k += 1

    return styles


LINE_STYLES: dict[int, StrokeSpec] = _build_line_styles()


def get_stroke_spec(index: int) -> StrokeSpec:
    """Retrieve stroke specification by index (0..20)."""
    if index not in LINE_STYLES:
        raise KeyError(
            f"Invalid stroke index: {index}. Must be an integer between 0 and 20."
        )
    return LINE_STYLES[index]


# ---------------------------------------------------------------------------
# Squiggle / Tilda Generators (Feature 18)
# ---------------------------------------------------------------------------


def point_at_fraction(points: list[Point], fraction: float) -> Point:
    """Return the point a fraction of the way along a polyline by arc length.

    Ports the original's `PaintSector.TildaPos.getPoint()`: the position is
    normalised against the sector's total length, then walked pin by pin.

    Args:
        points: Polyline vertices, in order.
        fraction: Position along the polyline, 0.0 (start) to 1.0 (end).

    Returns:
        The point at that position; the first vertex for an empty polyline.
    """
    if not points:
        raise ValueError("point_at_fraction needs at least one point")
    if len(points) == 1:
        return points[0]

    remaining = max(0.0, min(1.0, fraction)) * sum(
        math.hypot(b.x - a.x, b.y - a.y)
        for a, b in zip(points, points[1:], strict=False)
    )
    for a, b in zip(points, points[1:], strict=False):
        seg = math.hypot(b.x - a.x, b.y - a.y)
        if seg >= remaining:
            if seg <= 0.0:
                return a
            t = remaining / seg
            return Point(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t)
        remaining -= seg
    return points[-1]


def compute_tilda_polyline(
    shaft_pt: Point,
    label_rect: FRectangle,
    tilda_width: float = TILDA_WIDTH,
) -> list[Point]:
    """Compute the 4-vertex (3-segment) zig-zag polyline connecting shaft to label.

    Matches legacy Ramus ArrowPainter.java (lines 186-226):
    1. Target point is clamped to the nearest edge of label_rect.
    2. If distance <= 0.2 pt, returns [shaft_pt, target_pt] (degeneracy guard).
    3. Otherwise, generates a 3-segment zig-zag polyline with normal amplitude tilda_width (3.0 pt).
    """
    target_pt = label_rect.clamp_point(shaft_pt)
    dx = target_pt.x - shaft_pt.x
    dy = target_pt.y - shaft_pt.y
    length = math.hypot(dx, dy)

    if length <= 0.2:
        return [Point(shaft_pt.x, shaft_pt.y), Point(target_pt.x, target_pt.y)]

    bx = (shaft_pt.x + target_pt.x) / 2.0
    by = (shaft_pt.y + target_pt.y) / 2.0

    # Normal vector scaled to tilda_width
    dx_norm = (dx / length) * tilda_width
    dy_norm = (dy / length) * tilda_width

    # Intermediate control points matching ArrowPainter.java lines 218-221:
    # nx1 = bx + dy; ny1 = by - dx;
    # nx2 = bx - dy; ny2 = by + dx;
    nx1 = bx + dy_norm
    ny1 = by - dx_norm
    nx2 = bx - dy_norm
    ny2 = by + dx_norm

    return [
        Point(shaft_pt.x, shaft_pt.y),
        Point(nx1, ny1),
        Point(nx2, ny2),
        Point(target_pt.x, target_pt.y),
    ]


def compute_tilda_geometry(
    shaft_pt: Point,
    label_rect: FRectangle,
    stroke_width: float = 1.0,
    tilda_width: float = TILDA_WIDTH,
) -> TildaGeometry:
    """Compute complete tilda geometry including anchor disc and zig-zag polyline.

    - Anchor disc is centered at shaft_pt with radius max(1.5, stroke_width * 0.75).
    - Polyline connects shaft_pt to nearest edge of label_rect.
    """
    disc_radius = max(1.5, stroke_width * 0.75)
    polyline = compute_tilda_polyline(shaft_pt, label_rect, tilda_width)
    target_pt = polyline[-1]
    return TildaGeometry(
        anchor_disc_center=Point(shaft_pt.x, shaft_pt.y),
        anchor_disc_radius=disc_radius,
        target_point=target_pt,
        polyline=polyline,
    )


# ---------------------------------------------------------------------------
# Tunnel Brackets Generators
# ---------------------------------------------------------------------------


def _sample_arc(
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    start_deg: float,
    sweep_deg: float,
    steps: int = 8,
) -> list[Point]:
    """Sample an elliptical arc into discrete polyline vertices in screen coords."""
    pts: list[Point] = []
    start_rad = math.radians(start_deg)
    sweep_rad = math.radians(sweep_deg)
    for i in range(steps + 1):
        angle = start_rad + sweep_rad * (i / float(steps))
        # In screen coordinates (+Y down), mathematical positive Y is inverted
        px = cx + rx * math.cos(angle)
        py = cy - ry * math.sin(angle)
        pts.append(Point(px, py))
    return pts


def compute_tunnel_geometry(
    point: Point,
    side: PortSide,
    tunnel_type: TunnelType,
) -> TunnelGeometry:
    """Compute flanking bracket polylines and arc specifications for tunnel symbols.

    Matches legacy Ramus ArrowPainter.java (lines 238-336):
    - Dimensions: length = 11.0 pt, width = 2.0 pt.
    - HARD ([]): square bracket polylines flanking the arrow shaft.
    - SOFT (()) & SIMPLE_SOFT: elliptical arc specs and sampled polylines flanking shaft.
    - NONE: empty geometry.
    """
    if tunnel_type == TunnelType.NONE:
        return TunnelGeometry(
            tunnel_type=TunnelType.NONE,
            side=side,
            bracket1_polyline=[],
            bracket2_polyline=[],
        )

    is_soft = tunnel_type in (TunnelType.SOFT, TunnelType.SIMPLE_SOFT)
    x, y = point.x, point.y
    L = TUNNEL_LENGTH  # 11.0 pt
    W = TUNNEL_WIDTH  # 2.0 pt

    if side == PortSide.BOTTOM:
        # Shaft is vertical along x; bracket extends downwards from y to y + L
        if not is_soft:
            # HARD []
            b1 = [
                Point(x - L / 2.0 + W, y),
                Point(x - L / 2.0, y),
                Point(x - L / 2.0, y + L),
                Point(x - L / 2.0 + W, y + L),
            ]
            b2 = [
                Point(x + L / 2.0 - W, y),
                Point(x + L / 2.0, y),
                Point(x + L / 2.0, y + L),
                Point(x + L / 2.0 - W, y + L),
            ]
            return TunnelGeometry(tunnel_type, side, b1, b2)
        else:
            # SOFT ()
            arc1 = ArcSpec(
                FRectangle(x - L / 2.0, y, W * 3.0, L),
                start_angle_deg=90.0,
                sweep_angle_deg=180.0,
            )
            arc2 = ArcSpec(
                FRectangle(x + L / 2.0 - W * 3.0, y, W * 3.0, L),
                start_angle_deg=90.0,
                sweep_angle_deg=-180.0,
            )
            p1 = _sample_arc(
                x - L / 2.0 + W * 1.5, y + L / 2.0, W * 1.5, L / 2.0, 90.0, 180.0
            )
            p2 = _sample_arc(
                x + L / 2.0 - W * 1.5, y + L / 2.0, W * 1.5, L / 2.0, 90.0, -180.0
            )
            return TunnelGeometry(tunnel_type, side, p1, p2, arc1, arc2)

    elif side == PortSide.TOP:
        # Shaft is vertical along x; bracket extends upwards from y - L to y
        if not is_soft:
            b1 = [
                Point(x - L / 2.0 + W, y - L),
                Point(x - L / 2.0, y - L),
                Point(x - L / 2.0, y),
                Point(x - L / 2.0 + W, y),
            ]
            b2 = [
                Point(x + L / 2.0 - W, y - L),
                Point(x + L / 2.0, y - L),
                Point(x + L / 2.0, y),
                Point(x + L / 2.0 - W, y),
            ]
            return TunnelGeometry(tunnel_type, side, b1, b2)
        else:
            arc1 = ArcSpec(
                FRectangle(x - L / 2.0, y - L, W * 3.0, L),
                start_angle_deg=90.0,
                sweep_angle_deg=180.0,
            )
            arc2 = ArcSpec(
                FRectangle(x + L / 2.0 - W * 3.0, y - L, W * 3.0, L),
                start_angle_deg=90.0,
                sweep_angle_deg=-180.0,
            )
            p1 = _sample_arc(
                x - L / 2.0 + W * 1.5, y - L / 2.0, W * 1.5, L / 2.0, 90.0, 180.0
            )
            p2 = _sample_arc(
                x + L / 2.0 - W * 1.5, y - L / 2.0, W * 1.5, L / 2.0, 90.0, -180.0
            )
            return TunnelGeometry(tunnel_type, side, p1, p2, arc1, arc2)

    elif side == PortSide.RIGHT:
        # Shaft is horizontal along y; bracket extends rightwards from x to x + L
        if not is_soft:
            b1 = [
                Point(x, y - L / 2.0 + W),
                Point(x, y - L / 2.0),
                Point(x + L, y - L / 2.0),
                Point(x + L, y - L / 2.0 + W),
            ]
            b2 = [
                Point(x, y + L / 2.0 - W),
                Point(x, y + L / 2.0),
                Point(x + L, y + L / 2.0),
                Point(x + L, y + L / 2.0 - W),
            ]
            return TunnelGeometry(tunnel_type, side, b1, b2)
        else:
            arc1 = ArcSpec(
                FRectangle(x, y - L / 2.0, L, W * 3.0),
                start_angle_deg=180.0,
                sweep_angle_deg=-180.0,
            )
            arc2 = ArcSpec(
                FRectangle(x, y + L / 2.0 - W * 3.0, L, W * 3.0),
                start_angle_deg=180.0,
                sweep_angle_deg=180.0,
            )
            p1 = _sample_arc(
                x + L / 2.0, y - L / 2.0 + W * 1.5, L / 2.0, W * 1.5, 180.0, -180.0
            )
            p2 = _sample_arc(
                x + L / 2.0, y + L / 2.0 - W * 1.5, L / 2.0, W * 1.5, 180.0, 180.0
            )
            return TunnelGeometry(tunnel_type, side, p1, p2, arc1, arc2)

    else:  # PortSide.LEFT
        # Shaft is horizontal along y; bracket extends leftwards from x - L to x
        if not is_soft:
            b1 = [
                Point(x - L, y - L / 2.0 + W),
                Point(x - L, y - L / 2.0),
                Point(x, y - L / 2.0),
                Point(x, y - L / 2.0 + W),
            ]
            b2 = [
                Point(x - L, y + L / 2.0 - W),
                Point(x - L, y + L / 2.0),
                Point(x, y + L / 2.0),
                Point(x, y + L / 2.0 - W),
            ]
            return TunnelGeometry(tunnel_type, side, b1, b2)
        else:
            arc1 = ArcSpec(
                FRectangle(x - L, y - L / 2.0, L, W * 3.0),
                start_angle_deg=180.0,
                sweep_angle_deg=-180.0,
            )
            arc2 = ArcSpec(
                FRectangle(x - L, y + L / 2.0 - W * 3.0, L, W * 3.0),
                start_angle_deg=180.0,
                sweep_angle_deg=180.0,
            )
            p1 = _sample_arc(
                x - L / 2.0, y - L / 2.0 + W * 1.5, L / 2.0, W * 1.5, 180.0, -180.0
            )
            p2 = _sample_arc(
                x - L / 2.0, y + L / 2.0 - W * 1.5, L / 2.0, W * 1.5, 180.0, 180.0
            )
            return TunnelGeometry(tunnel_type, side, p1, p2, arc1, arc2)


# ---------------------------------------------------------------------------
# Arrowhead Geometry and Shaft Backoff (Feature 23)
# ---------------------------------------------------------------------------


def compute_arrowhead_polygon(
    tip: Point,
    direction: PortSide | tuple[float, float],
    is_target_port: bool = False,
    width: float = ARROW_WIDTH,
    height: float = ARROW_HEIGHT,
) -> tuple[Point, Point, Point]:
    """Compute the 3 vertices of a 6x8 pt filled arrowhead polygon triangle.

    Matches legacy Ramus ArrowPainter.java lines 124-159:
    - tip: Target endpoint coordinate of the arrow.
    - direction: Either a unit/displacement vector tuple (dx, dy) pointing in travel direction,
      or a PortSide.
    - is_target_port: If True, PortSide represents the target box port face
      (e.g., PortSide.LEFT -> arrow enters left side, pointing RIGHT into box).
    - width: Half-width of the triangle base (default 3.0 pt, base width = 6.0 pt).
    - height: Axial length from base to tip (default 8.0 pt).

    Returns:
        (tip, base_v1, base_v2) forming the triangle.
    """
    if isinstance(direction, PortSide):
        if is_target_port:
            # Entering the target box port face
            dir_map = {
                PortSide.LEFT: (1.0, 0.0),  # Enters left side, points right (+X)
                PortSide.TOP: (0.0, 1.0),  # Enters top side, points down (+Y)
                PortSide.RIGHT: (-1.0, 0.0),  # Enters right side, points left (-X)
                PortSide.BOTTOM: (0.0, -1.0),  # Enters bottom side, points up (-Y)
            }
        else:
            # Arrow travel direction directly
            dir_map = {
                PortSide.RIGHT: (1.0, 0.0),  # Points right (+X)
                PortSide.BOTTOM: (0.0, 1.0),  # Points down (+Y)
                PortSide.LEFT: (-1.0, 0.0),  # Points left (-X)
                PortSide.TOP: (0.0, -1.0),  # Points up (-Y)
            }
        ux, uy = dir_map[direction]
    else:
        dx, dy = direction
        length = math.hypot(dx, dy)
        if length <= 1e-6:
            ux, uy = (1.0, 0.0)  # Default rightward fallback
        else:
            ux, uy = dx / length, dy / length

    # Base center point: backed off by height along travel direction
    bx = tip.x - height * ux
    by = tip.y - height * uy

    # Normal vector perpendicular to forward vector
    nx = -uy
    ny = ux

    # Two base vertices
    v1 = Point(bx + width * nx, by + width * ny)
    v2 = Point(bx - width * nx, by - width * ny)

    return (Point(tip.x, tip.y), v1, v2)


def compute_arrowhead_from_shaft(
    points: list[Point],
    width: float = ARROW_WIDTH,
    height: float = ARROW_HEIGHT,
) -> tuple[Point, Point, Point]:
    """Compute arrowhead triangle automatically from the final segment of arrow points."""
    if len(points) < 2:
        raise ValueError(
            "Arrow points must contain at least 2 vertices to compute direction."
        )
    tip = points[-1]
    prev = points[-2]
    return compute_arrowhead_polygon(
        tip=tip,
        direction=(tip.x - prev.x, tip.y - prev.y),
        width=width,
        height=height,
    )


def compute_arrow_shaft_backoff(
    points: list[Point],
    backoff: float = ARROW_HEIGHT,
) -> list[Point]:
    """Truncate the arrow polyline by backoff (8.0 pt) from the tip.

    Ensures the shaft stroke terminates at the base of the arrowhead triangle
    and does not protrude beyond the tip. Handles single-segment and multi-segment
    backoff across orthogonal corners safely.
    """
    if len(points) < 2:
        return [Point(p.x, p.y) for p in points]

    remaining = backoff
    result = [Point(p.x, p.y) for p in points]

    while len(result) >= 2 and remaining > 0:
        p_last = result[-1]
        p_prev = result[-2]
        seg_len = p_last.distance_to(p_prev)

        if seg_len <= remaining:
            remaining -= seg_len
            result.pop()
        else:
            frac = (seg_len - remaining) / seg_len
            nx = p_prev.x + frac * (p_last.x - p_prev.x)
            ny = p_prev.y + frac * (p_last.y - p_prev.y)
            result[-1] = Point(nx, ny)
            remaining = 0.0
            break

    if len(result) < 2:
        return [Point(points[0].x, points[0].y), Point(points[0].x, points[0].y)]

    return result


# ---------------------------------------------------------------------------
# Corner Arc Bends
# ---------------------------------------------------------------------------


def compute_corner_arc(
    p_prev: Point,
    p_corner: Point,
    p_next: Point,
    radius: float = ARROW_ROTATE_WIDTH,
) -> CornerArc:
    """Compute 90° circular arc parameters rounding an orthogonal corner bend.

    Matches legacy Ramus ArrowPainter.java lines 98-99, 435-501 (ARROW_ROTATE_WIDTH = 5.0 pt).
    Clamps radius if adjacent segments are shorter than 2 * radius.
    """
    l1 = p_corner.distance_to(p_prev)
    l2 = p_corner.distance_to(p_next)
    r = min(radius, l1 / 2.0, l2 / 2.0)
    if r < 1e-4:
        r = 1e-4

    # Unit vectors pointing away from the corner
    u1x = (p_prev.x - p_corner.x) / l1
    u1y = (p_prev.y - p_corner.y) / l1
    u2x = (p_next.x - p_corner.x) / l2
    u2y = (p_next.y - p_corner.y) / l2

    t_in = Point(p_corner.x + r * u1x, p_corner.y + r * u1y)
    t_out = Point(p_corner.x + r * u2x, p_corner.y + r * u2y)

    # Arc center
    cx = p_corner.x + r * (u1x + u2x)
    cy = p_corner.y + r * (u1y + u2y)
    bounds = FRectangle(cx - r, cy - r, 2.0 * r, 2.0 * r)

    # Angle calculation in mathematical coordinates
    a_in = math.degrees(math.atan2(-(t_in.y - cy), t_in.x - cx))
    a_out = math.degrees(math.atan2(-(t_out.y - cy), t_out.x - cx))
    sweep = (a_out - a_in) % 360.0
    if sweep > 180.0:
        sweep -= 360.0

    sampled = _sample_arc(cx, cy, r, r, a_in, sweep, steps=6)
    return CornerArc(
        arc_spec=ArcSpec(bounds, a_in, sweep),
        tangent_in=t_in,
        tangent_out=t_out,
        sampled_points=sampled,
    )


# ---------------------------------------------------------------------------
# Decorative Stroke Generators (Arrowed and Way Strokes)
# ---------------------------------------------------------------------------


def generate_arrowed_stroke_chevrons(
    p1: Point,
    p2: Point,
    stroke_spec: StrokeSpec,
) -> list[list[Point]]:
    """Generate repeating chevron polylines along a segment matching ArrowedStroke.java."""
    dx = p2.x - p1.x
    dy = p2.y - p1.y
    length = math.hypot(dx, dy)
    h = stroke_spec.arrow_height
    w = stroke_spec.arrow_width
    if length < 1e-4 or h < 1e-4:
        return []

    n = int(length / h)
    adjusted_h = length / float(n + 1)
    ux = dx / length
    uy = dy / length
    nx = -uy
    ny = ux

    chevrons: list[list[Point]] = []
    for i in range(n + 1):
        tip_dist = (i + 1) * adjusted_h
        base_dist = tip_dist - adjusted_h
        tip = Point(p1.x + tip_dist * ux, p1.y + tip_dist * uy)
        left = Point(p1.x + base_dist * ux + w * nx, p1.y + base_dist * uy + w * ny)
        right = Point(p1.x + base_dist * ux - w * nx, p1.y + base_dist * uy - w * ny)
        chevrons.append([left, tip, right])

    return chevrons


def generate_way_stroke_polygons(
    p1: Point,
    p2: Point,
    stroke_spec: StrokeSpec,
) -> list[list[Point]]:
    """Generate repeating double-chevron railway tie polygons along segment matching WayStroke.java."""
    dx = p2.x - p1.x
    dy = p2.y - p1.y
    length = math.hypot(dx, dy)
    w = stroke_spec.arrow_width
    h = w * 2.0
    if length < 1e-4 or h < 1e-4:
        return []

    n = max(0, int(length / h))
    adjusted_h = length / float(n + 1)
    ux = dx / length
    uy = dy / length
    nx = -uy
    ny = ux

    polys: list[list[Point]] = []
    for i in range(n + 1):
        z = (i + 1) * adjusted_h
        dec = adjusted_h
        # 6-vertex closed polygon matching WayStroke.java lines 35-43
        p_a = Point(p1.x + (z - dec) * ux + w * nx, p1.y + (z - dec) * uy + w * ny)
        p_b = Point(
            p1.x + (z - dec / 2.0) * ux + w * nx, p1.y + (z - dec / 2.0) * uy + w * ny
        )
        p_c = Point(p1.x + z * ux, p1.y + z * uy)
        p_d = Point(
            p1.x + (z - dec / 2.0) * ux - w * nx, p1.y + (z - dec / 2.0) * uy - w * ny
        )
        p_e = Point(p1.x + (z - dec) * ux - w * nx, p1.y + (z - dec) * uy - w * ny)
        p_f = Point(p1.x + (z - dec / 2.0) * ux, p1.y + (z - dec / 2.0) * uy)
        polys.append([p_a, p_b, p_c, p_d, p_e, p_f])

    return polys
