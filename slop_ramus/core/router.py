"""Deterministic Manhattan Router for IDEF0 Diagrams.

Faithful pure-Python port of legacy Ramus PointBuilder.java with zero GUI dependencies.
Guarantees strictly orthogonal Manhattan segments (no diagonals), deterministic
decision trees, feedback loops bypassing bounding envelopes with >=20px clearance,
and automatic collinear redundant point pruning.
"""

from __future__ import annotations

import math
from typing import Optional

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port

LINE_MIN_LENGTH: float = 6.0
FEEDBACK_CLEARANCE: float = 20.0
DEFAULT_DIAGRAM_WIDTH: float = 800.0
DEFAULT_DIAGRAM_HEIGHT: float = 555.0
BORDER_MARGIN: float = 7.0
TOLERANCE: float = 1e-5


def prune_collinear_points(points: list[Point], tol: float = TOLERANCE) -> list[Point]:
    """Removes duplicate vertices and intermediate redundant collinear points.

    Given a polyline [P0, P1, P2, ...], if P0, P1, P2 lie on the same straight
    horizontal or vertical line AND P1 is monotonically between P0 and P2, P1 is pruned.
    Consecutive identical points are deduplicated.
    """
    if len(points) <= 2:
        return [
            Point(p.x, p.y, p.x_ordinate_id, p.y_ordinate_id) for p in points
        ]

    # 1. Deduplicate consecutive identical points
    deduped: list[Point] = [
        Point(
            points[0].x,
            points[0].y,
            points[0].x_ordinate_id,
            points[0].y_ordinate_id,
        )
    ]
    for pt in points[1:]:
        if not pt.is_close_to(deduped[-1], tol=tol):
            deduped.append(
                Point(pt.x, pt.y, pt.x_ordinate_id, pt.y_ordinate_id)
            )

    if len(deduped) <= 2:
        return deduped

    # 2. Prune intermediate collinear points that are monotonic
    result: list[Point] = [deduped[0]]
    for i in range(1, len(deduped) - 1):
        prev = result[-1]
        curr = deduped[i]
        nxt = deduped[i + 1]

        is_horiz = (
            math.isclose(prev.y, curr.y, abs_tol=tol)
            and math.isclose(curr.y, nxt.y, abs_tol=tol)
            and ((prev.x <= curr.x <= nxt.x) or (prev.x >= curr.x >= nxt.x))
        )
        is_vert = (
            math.isclose(prev.x, curr.x, abs_tol=tol)
            and math.isclose(curr.x, nxt.x, abs_tol=tol)
            and ((prev.y <= curr.y <= nxt.y) or (prev.y >= curr.y >= nxt.y))
        )

        if not (is_horiz or is_vert):
            result.append(curr)

    result.append(deduped[-1])

    # Final pass to deduplicate any consecutive identical points
    final: list[Point] = [result[0]]
    for pt in result[1:]:
        if not pt.is_close_to(final[-1], tol=tol):
            final.append(pt)

    return final


def ensure_manhattan(points: list[Point], tol: float = TOLERANCE) -> list[Point]:
    """Enforces strict Manhattan geometry with zero diagonal segments.

    If any pair of consecutive points is diagonal (neither dx nor dy is near zero),
    inserts an orthogonal 90° corner point.
    """
    if len(points) < 2:
        return [
            Point(p.x, p.y, p.x_ordinate_id, p.y_ordinate_id) for p in points
        ]

    result: list[Point] = [
        Point(
            points[0].x,
            points[0].y,
            points[0].x_ordinate_id,
            points[0].y_ordinate_id,
        )
    ]
    for pt in points[1:]:
        prev = result[-1]
        if not prev.is_collinear_with(pt, tol=tol):
            # Insert orthogonal corner (horizontal then vertical)
            result.append(Point(pt.x, prev.y))
        result.append(Point(pt.x, pt.y, pt.x_ordinate_id, pt.y_ordinate_id))

    return result


class ManhattanRouter:
    """State machine routing engine faithfully ported from Ramus PointBuilder.java."""

    def __init__(
        self,
        line_min_length: float = LINE_MIN_LENGTH,
        feedback_clearance: float = FEEDBACK_CLEARANCE,
        diagram_width: float = DEFAULT_DIAGRAM_WIDTH,
        diagram_height: float = DEFAULT_DIAGRAM_HEIGHT,
        tol: float = TOLERANCE,
    ) -> None:
        self.line_min_length = line_min_length
        self.feedback_clearance = feedback_clearance
        self.diagram_width = diagram_width
        self.diagram_height = diagram_height
        self.tol = tol

    def route(
        self,
        start_port: Port,
        end_port: Port,
        start_box: Optional[ActivityBox] = None,
        end_box: Optional[ActivityBox] = None,
        obstacles: Optional[list[FRectangle]] = None,
        start_point: Optional[Point] = None,
        end_point: Optional[Point] = None,
    ) -> list[Point]:
        """Calculates Manhattan orthogonal waypoints between start and end ports."""
        p1 = (
            Point(
                start_point.x,
                start_point.y,
                start_point.x_ordinate_id,
                start_point.y_ordinate_id,
            )
            if start_point is not None
            else self._derive_port_point(start_port, start_box, is_start=True)
        )
        p2 = (
            Point(
                end_point.x,
                end_point.y,
                end_point.x_ordinate_id,
                end_point.y_ordinate_id,
            )
            if end_point is not None
            else self._derive_port_point(end_port, end_box, is_start=False)
        )

        # Collinear straight line check (PointBuilder.java lines 155-162)
        collinear = self._route_collinear(p1, p2, start_port.side, end_port.side)
        if collinear is not None:
            return self._finalize(collinear)

        has_fa = (
            start_box is not None
            and start_port.connection_type == ConnectionType.FUNCTION
        )
        has_fb = (
            end_box is not None and end_port.connection_type == ConnectionType.FUNCTION
        )

        if not has_fa and not has_fb:
            raw = self._route_cc(p1, p2, start_port.side, end_port.side)
        elif not has_fa and has_fb:
            raw = self._route_cf(
                p1, p2, start_port.side, end_port.side, end_box, obstacles  # type: ignore[arg-type]
            )
        elif has_fa and not has_fb:
            raw = self._route_fc(
                p1, p2, start_port.side, end_port.side, start_box, obstacles  # type: ignore[arg-type]
            )
        else:
            raw = self._route_ff(
                p1,
                p2,
                start_port.side,
                end_port.side,
                start_box,  # type: ignore[arg-type]
                end_box,  # type: ignore[arg-type]
                obstacles,
            )

        return self._finalize(raw)

    def _finalize(self, points: list[Point]) -> list[Point]:
        """Applies Manhattan enforcement and collinear point pruning."""
        manhattan = ensure_manhattan(points, tol=self.tol)
        return prune_collinear_points(manhattan, tol=self.tol)

    def _derive_port_point(
        self, port: Port, box: Optional[ActivityBox], is_start: bool
    ) -> Point:
        """Derives default port coordinate from activity box or diagram boundary."""
        if box is not None:
            b = box.bounds
            if port.side == PortSide.RIGHT:
                return Point(b.right, b.top + b.height / 2.0)
            elif port.side == PortSide.LEFT:
                return Point(b.left, b.top + b.height / 2.0)
            elif port.side == PortSide.TOP:
                return Point(b.left + b.width / 2.0, b.top)
            else:
                return Point(b.left + b.width / 2.0, b.bottom)

        w = self.diagram_width
        h = self.diagram_height
        m = BORDER_MARGIN
        if port.side == PortSide.LEFT:
            return Point(m, h / 2.0)
        elif port.side == PortSide.RIGHT:
            return Point(w - m, h / 2.0)
        elif port.side == PortSide.TOP:
            return Point(w / 2.0, m)
        else:
            return Point(w / 2.0, h - m)

    def _route_collinear(
        self, p1: Point, p2: Point, start_side: PortSide, end_side: PortSide
    ) -> Optional[list[Point]]:
        """Checks if points can form a single straight 2-point orthogonal segment."""
        # 1. Coordinate alignment check
        is_y_aligned = math.isclose(p1.y, p2.y, abs_tol=self.tol)
        is_x_aligned = math.isclose(p1.x, p2.x, abs_tol=self.tol)

        # 2. Shared ordinate tracking
        shares_x_ord = (
            p1.x_ordinate_id != -1 and p1.x_ordinate_id == p2.x_ordinate_id
        )
        shares_y_ord = (
            p1.y_ordinate_id != -1 and p1.y_ordinate_id == p2.y_ordinate_id
        )

        pt1 = Point(p1.x, p1.y, p1.x_ordinate_id, p1.y_ordinate_id)
        pt2 = Point(p2.x, p2.y, p2.x_ordinate_id, p2.y_ordinate_id)

        if is_y_aligned or shares_y_ord:
            # Valid horizontal straight line if exiting in forward direction or explicitly sharing ordinate
            if start_side == PortSide.RIGHT and p1.x <= p2.x:
                return [pt1, pt2]
            if start_side == PortSide.LEFT and p1.x >= p2.x:
                return [pt1, pt2]
            if shares_y_ord:
                return [pt1, pt2]

        if is_x_aligned or shares_x_ord:
            # Valid vertical straight line if exiting in forward direction or explicitly sharing ordinate
            if start_side == PortSide.BOTTOM and p1.y <= p2.y:
                return [pt1, pt2]
            if start_side == PortSide.TOP and p1.y >= p2.y:
                return [pt1, pt2]
            if shares_x_ord:
                return [pt1, pt2]

        return None

    def _route_cc(
        self, p1: Point, p2: Point, start_side: PortSide, end_side: PortSide
    ) -> list[Point]:
        """Crosspoint to Crosspoint routing matching PointBuilder.java lines 185-234.

        - CXCY (start horiz, end vert): 3 points
        - CYCX (start vert, end horiz): 3 points
        - CXCX (both horiz): 4 points (stepped dog-leg)
        - CYCY (both vert): 4 points (stepped dog-leg)
        """
        is_start_x = start_side.is_horizontal
        is_end_x = end_side.is_horizontal

        if is_start_x and not is_end_x:
            # CXCY
            return [Point(p1.x, p1.y), Point(p2.x, p1.y), Point(p2.x, p2.y)]
        elif not is_start_x and is_end_x:
            # CYCX
            return [Point(p1.x, p1.y), Point(p1.x, p2.y), Point(p2.x, p2.y)]
        elif is_start_x and is_end_x:
            # CXCX
            mid_x = (p1.x + p2.x) / 2.0
            return [
                Point(p1.x, p1.y),
                Point(mid_x, p1.y),
                Point(mid_x, p2.y),
                Point(p2.x, p2.y),
            ]
        else:
            # CYCY
            mid_y = (p1.y + p2.y) / 2.0
            return [
                Point(p1.x, p1.y),
                Point(p1.x, mid_y),
                Point(p2.x, mid_y),
                Point(p2.x, p2.y),
            ]

    def _route_ff(
        self,
        p1: Point,
        p2: Point,
        start_side: PortSide,
        end_side: PortSide,
        box_a: ActivityBox,
        box_b: ActivityBox,
        obstacles: Optional[list[FRectangle]],
    ) -> list[Point]:
        """Function to Function routing matching PointBuilder.java lines 243-379."""
        b_a = box_a.bounds
        b_b = box_b.bounds

        top = min(b_a.top, b_b.top)
        bottom = max(b_a.bottom, b_b.bottom)
        left = min(b_a.left, b_b.left)
        right = max(b_a.right, b_b.right)

        if obstacles:
            for obs in obstacles:
                top = min(top, obs.top)
                bottom = max(bottom, obs.bottom)
                left = min(left, obs.left)
                right = max(right, obs.right)

        L = self.line_min_length
        C = max(self.feedback_clearance, L)

        if start_side == PortSide.RIGHT:
            if end_side == PortSide.LEFT:
                if p1.x + 2.0 * L <= p2.x:
                    # Forward path (getFLFRPoints, lines 974-999)
                    if b_a.top <= p2.y <= b_a.bottom:
                        return [Point(p1.x, p2.y), Point(p2.x, p2.y)]
                    elif b_b.top <= p1.y <= b_b.bottom:
                        return [Point(p1.x, p1.y), Point(p2.x, p1.y)]
                    else:
                        mid_x = (p1.x + p2.x) / 2.0
                        return [
                            Point(p1.x, p1.y),
                            Point(mid_x, p1.y),
                            Point(mid_x, p2.y),
                            Point(p2.x, p2.y),
                        ]
                else:
                    # Feedback loop (getFRFLPoints, lines 946-963)
                    # 6-point perimeter loop with >=20px clearance
                    return [
                        Point(p1.x, p1.y),
                        Point(right + C, p1.y),
                        Point(right + C, bottom + C),
                        Point(p2.x - C, bottom + C),
                        Point(p2.x - C, p2.y),
                        Point(p2.x, p2.y),
                    ]

            elif end_side == PortSide.TOP:
                # getFFTPoints (lines 1007-1046)
                if p1.y > p2.y - L or p2.x < b_a.left:
                    if p1.y > p2.y - L and p1.y < b_b.bottom and p2.x > b_a.right:
                        p1x = b_b.left - L
                    else:
                        p1x = right + L
                    p2y = (top - L) if (p2.x < b_a.left) else (p2.y - L)
                    return [
                        Point(p1.x, p1.y),
                        Point(p1x, p1.y),
                        Point(p1x, p2y),
                        Point(p2.x, p2y),
                        Point(p2.x, p2.y),
                    ]
                elif p1.x + L < p2.x:
                    return [Point(p1.x, p1.y), Point(p2.x, p1.y), Point(p2.x, p2.y)]
                else:
                    return [
                        Point(p1.x, p1.y),
                        Point(right + L, p1.y),
                        Point(right + L, b_a.bottom + L),
                        Point(p2.x, b_a.bottom + L),
                        Point(p2.x, p2.y),
                    ]

            elif end_side == PortSide.BOTTOM:
                # getFFBPoints (lines 1056-1100)
                if p1.y < p2.y + L or (p1.x > p2.x and b_a.top - 2.0 * L < p2.y):
                    if (
                        p1.y < p2.y + L
                        and p1.y < b_b.bottom
                        and p1.y > b_b.top
                        and p1.x < p2.x
                    ):
                        p1x = b_b.left - L
                    else:
                        p1x = right + L
                    return [
                        Point(p1.x, p1.y),
                        Point(p1x, p1.y),
                        Point(p1x, bottom + L),
                        Point(p2.x, bottom + L),
                        Point(p2.x, p2.y),
                    ]
                elif p1.x + L > p2.x:
                    return [
                        Point(p1.x, p1.y),
                        Point(right + L, p1.y),
                        Point(right + L, bottom + L),
                        Point(p2.x, bottom + L),
                        Point(p2.x, p2.y),
                    ]
                else:
                    return [Point(p1.x, p1.y), Point(p2.x, p1.y), Point(p2.x, p2.y)]

        # General box-to-box standoff stubs (PointBuilder.java lines 279-378)
        start_stub: Optional[Point] = None
        end_stub: Optional[Point] = None

        if start_side == PortSide.TOP:
            if p1.y + 2.0 * L < p2.y:
                start_stub = Point(p1.x, b_a.top - L)
        elif start_side == PortSide.BOTTOM:
            if p1.y + 2.0 * L > p2.y:
                start_stub = Point(p1.x, b_a.bottom + L)
        elif start_side == PortSide.LEFT:
            if p1.x + 2.0 * L < p2.x:
                start_stub = Point(b_a.left - L, p1.y)
        elif start_side == PortSide.RIGHT:
            if p1.x + 2.0 * L > p2.x:
                start_stub = Point(b_a.right + L, p1.y)

        if end_side == PortSide.RIGHT:
            if p2.x - L > p1.x:
                end_stub = Point(b_b.right + L, p2.y)
        elif end_side == PortSide.LEFT:
            if p2.x + L < p1.x:
                end_stub = Point(b_b.left - L, p2.y)
        elif end_side == PortSide.TOP:
            if p1.y + L > p2.y:
                end_stub = Point(p2.x, b_b.top - L)
        elif end_side == PortSide.BOTTOM:
            if p1.y - L < p2.y:
                end_stub = Point(p2.x, b_b.bottom + L)

        mid_start = start_stub if start_stub is not None else p1
        mid_end = end_stub if end_stub is not None else p2

        mid_start_side = (
            (PortSide.LEFT if start_side.is_vertical else PortSide.TOP)
            if start_stub is not None
            else start_side
        )
        mid_end_side = (
            (PortSide.TOP if end_side.is_horizontal else PortSide.LEFT)
            if end_stub is not None
            else end_side
        )

        inter = self._route_cc(mid_start, mid_end, mid_start_side, mid_end_side)

        res: list[Point] = []
        if start_stub is not None:
            res.append(Point(p1.x, p1.y))
        res.extend(inter)
        if end_stub is not None:
            res.append(Point(p2.x, p2.y))

        return res

    def _route_fc(
        self,
        p1: Point,
        p2: Point,
        start_side: PortSide,
        end_side: PortSide,
        box_a: ActivityBox,
        obstacles: Optional[list[FRectangle]],
    ) -> list[Point]:
        """Function to Crosspoint/Border routing matching PointBuilder.java lines 388-567."""
        b_a = box_a.bounds
        L = self.line_min_length

        if start_side == PortSide.LEFT:
            if p2.x + L < p1.x:
                return self._route_cc(p1, p2, start_side, end_side)
            stub = Point(p1.x - L, p1.y)
            return [Point(p1.x, p1.y)] + self._route_cc(
                stub, p2, PortSide.TOP, end_side
            )

        elif start_side == PortSide.TOP:
            if p2.y + L < p1.y:
                return self._route_cc(p1, p2, start_side, end_side)
            stub = Point(p1.x, p1.y - L)
            return [Point(p1.x, p1.y)] + self._route_cc(
                stub, p2, PortSide.LEFT, end_side
            )

        elif start_side == PortSide.BOTTOM:
            if p2.y - L > p1.y:
                return self._route_cc(p1, p2, start_side, end_side)
            stub = Point(p1.x, p1.y + L)
            return [Point(p1.x, p1.y)] + self._route_cc(
                stub, p2, PortSide.LEFT, end_side
            )

        else:  # RIGHT
            if end_side.is_horizontal:
                # getFCXPoints (lines 473-534)
                if b_a.top <= p2.y <= b_a.bottom:
                    return [Point(p1.x, p2.y), Point(p2.x, p2.y)]
                if p1.x + 2.0 * L < p2.x:
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x + L, p1.y),
                        Point(p1.x + L, p2.y),
                        Point(p2.x, p2.y),
                    ]
                else:
                    if b_a.top - L < p2.y < b_a.bottom + L:
                        p2y = (b_a.top - L) if (p1.y < p2.y) else (b_a.bottom + L)
                        p3x = (
                            (p2.x + L)
                            if (b_a.left - 2.0 * L > p2.x)
                            else (p2.x - L)
                        )
                        return [
                            Point(p1.x, p1.y),
                            Point(p1.x + L, p1.y),
                            Point(p1.x + L, p2y),
                            Point(p3x, p2y),
                            Point(p3x, p2.y),
                            Point(p2.x, p2.y),
                        ]
                    else:
                        return [
                            Point(p1.x, p1.y),
                            Point(p1.x + L, p1.y),
                            Point(p1.x + L, p2.y),
                            Point(p2.x, p2.y),
                        ]
            else:
                # getFCYPoints (lines 545-567)
                if p1.x + 2.0 * L < p2.x:
                    return [Point(p1.x, p1.y), Point(p2.x, p1.y), Point(p2.x, p2.y)]
                else:
                    p2y = (b_a.top - L) if (p2.y < p1.y) else (b_a.bottom + L)
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x + L, p1.y),
                        Point(p1.x + L, p2y),
                        Point(p2.x, p2y),
                        Point(p2.x, p2.y),
                    ]

    def _route_cf(
        self,
        p1: Point,
        p2: Point,
        start_side: PortSide,
        end_side: PortSide,
        box_b: ActivityBox,
        obstacles: Optional[list[FRectangle]],
    ) -> list[Point]:
        """Crosspoint/Border to Function routing matching PointBuilder.java lines 576-935."""
        b_b = box_b.bounds
        L = self.line_min_length
        is_start_x = start_side.is_horizontal

        if is_start_x:
            if end_side == PortSide.TOP:
                # getCXFTPoints (lines 669-695)
                if p1.y <= p2.y - L:
                    return [Point(p1.x, p1.y), Point(p2.x, p1.y), Point(p2.x, p2.y)]
                else:
                    p1x = (
                        (b_b.left - L)
                        if (b_b.top - L < p1.y < b_b.bottom + L)
                        else (b_b.right + L)
                    )
                    return [
                        Point(p1.x, p1.y),
                        Point(p1x, p1.y),
                        Point(p1x, b_b.top - L),
                        Point(p2.x, b_b.top - L),
                        Point(p2.x, p2.y),
                    ]
            elif end_side == PortSide.LEFT:
                # getCXFLPoints (lines 707-738)
                if b_b.top <= p1.y <= b_b.bottom:
                    return [Point(p1.x, p1.y), Point(p2.x, p1.y)]
                return [
                    Point(p1.x, p1.y),
                    Point(p2.x - L, p1.y),
                    Point(p2.x - L, p2.y),
                    Point(p2.x, p2.y),
                ]
            elif end_side == PortSide.BOTTOM:
                # getCXFBPoints (lines 749-775)
                if p1.y >= p2.y + L:
                    return [Point(p1.x, p1.y), Point(p2.x, p1.y), Point(p2.x, p2.y)]
                else:
                    p1x = (
                        (b_b.left - L)
                        if (b_b.top - L < p1.y < b_b.bottom + L)
                        else (b_b.right + L)
                    )
                    return [
                        Point(p1.x, p1.y),
                        Point(p1x, p1.y),
                        Point(p1x, b_b.bottom + L),
                        Point(p2.x, b_b.bottom + L),
                        Point(p2.x, p2.y),
                    ]
            else:  # RIGHT
                # getCXFRPoints (lines 624-657)
                return [
                    Point(p1.x, p1.y),
                    Point(b_b.right + L, p1.y),
                    Point(b_b.right + L, p2.y),
                    Point(p2.x, p2.y),
                ]
        else:  # start is vertical (Y-aligned)
            if end_side == PortSide.TOP:
                # getCYFTPoints (lines 787-838)
                if b_b.left <= p1.x <= b_b.right:
                    return [Point(p1.x, p1.y), Point(p1.x, p2.y)]
                if p1.y < b_b.top - L:
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x, b_b.top - L),
                        Point(p2.x, b_b.top - L),
                        Point(p2.x, p2.y),
                    ]
                elif b_b.left - L < p1.x < b_b.right + L:
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x, b_b.bottom + L),
                        Point(b_b.right + L, b_b.bottom + L),
                        Point(b_b.right + L, b_b.top - L),
                        Point(p2.x, b_b.top - L),
                        Point(p2.x, p2.y),
                    ]
                else:
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x, b_b.top - L),
                        Point(p2.x, b_b.top - L),
                        Point(p2.x, p2.y),
                    ]
            elif end_side == PortSide.LEFT:
                # getCYFLPoints (lines 849-873)
                if p1.x + 2.0 * L < p2.x:
                    return [Point(p1.x, p1.y), Point(p1.x, p2.y), Point(p2.x, p2.y)]
                else:
                    p1y = (b_b.top - L) if (p2.y > p1.y) else (b_b.bottom + L)
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x, p1y),
                        Point(p2.x - L, p1y),
                        Point(p2.x - L, p2.y),
                        Point(p2.x, p2.y),
                    ]
            elif end_side == PortSide.BOTTOM:
                # getCYFBPoints (lines 883-934)
                if b_b.left <= p1.x <= b_b.right:
                    return [Point(p1.x, p1.y), Point(p1.x, p2.y)]
                if p1.y > b_b.bottom + L:
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x, b_b.bottom + L),
                        Point(p2.x, b_b.bottom + L),
                        Point(p2.x, p2.y),
                    ]
                elif b_b.left - L < p1.x < b_b.right + L:
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x, b_b.top - L),
                        Point(b_b.right + L, b_b.top - L),
                        Point(b_b.right + L, b_b.bottom + L),
                        Point(p2.x, b_b.bottom + L),
                        Point(p2.x, p2.y),
                    ]
                else:
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x, b_b.bottom + L),
                        Point(p2.x, b_b.bottom + L),
                        Point(p2.x, p2.y),
                    ]
            else:  # RIGHT
                # getCYFRPoints (lines 598-622)
                if p1.x - 2.0 * L > p2.x:
                    return [Point(p1.x, p1.y), Point(p1.x, p2.y), Point(p2.x, p2.y)]
                else:
                    p1y = (b_b.top - L) if (p2.y > p1.y) else (b_b.bottom + L)
                    return [
                        Point(p1.x, p1.y),
                        Point(p1.x, p1y),
                        Point(p2.x + L, p1y),
                        Point(p2.x + L, p2.y),
                        Point(p2.x, p2.y),
                    ]


def route_arrow(
    start_port: Port,
    end_port: Port,
    start_box: Optional[ActivityBox] = None,
    end_box: Optional[ActivityBox] = None,
    obstacles: Optional[list[FRectangle]] = None,
    clearance: float = FEEDBACK_CLEARANCE,
    start_point: Optional[Point] = None,
    end_point: Optional[Point] = None,
    feedback_clearance: Optional[float] = None,
    diagram_width: float = DEFAULT_DIAGRAM_WIDTH,
    diagram_height: float = DEFAULT_DIAGRAM_HEIGHT,
) -> list[Point]:
    """Convenience function routing an arrow between two ports.

    Guarantees strictly Manhattan orthogonal segments (zero diagonals)
    and removes redundant collinear points.
    """
    actual_clearance = (
        feedback_clearance if feedback_clearance is not None else clearance
    )
    router = ManhattanRouter(
        feedback_clearance=actual_clearance,
        diagram_width=diagram_width,
        diagram_height=diagram_height,
    )
    return router.route(
        start_port=start_port,
        end_port=end_port,
        start_box=start_box,
        end_box=end_box,
        obstacles=obstacles,
        start_point=start_point,
        end_point=end_point,
    )


def route_segment(
    segment: ArrowSegment,
    start_box: Optional[ActivityBox] = None,
    end_box: Optional[ActivityBox] = None,
    obstacles: Optional[list[FRectangle]] = None,
    clearance: float = FEEDBACK_CLEARANCE,
    feedback_clearance: Optional[float] = None,
) -> list[Point]:
    """Routes an existing ArrowSegment and updates its points in-place."""
    start_pt = segment.points[0] if segment.points else None
    end_pt = segment.points[-1] if segment.points else None
    actual_clearance = (
        feedback_clearance if feedback_clearance is not None else clearance
    )
    routed = route_arrow(
        start_port=segment.start_port,
        end_port=segment.end_port,
        start_box=start_box,
        end_box=end_box,
        obstacles=obstacles,
        clearance=actual_clearance,
        start_point=start_pt,
        end_point=end_pt,
    )
    segment.points = routed
    return routed
