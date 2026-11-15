"""Unit Tests for Deterministic Manhattan Router.

Verifies:
- Zero GUI framework imports (pure Python standard library)
- Collinear straight lines (2 points)
- Crosspoint to Crosspoint (CC): CXCY, CYCX, CXCX, CYCY
- Function to Function (FF):
  - Forward paths (FLFR collinear snap 2-pt, stepped 4-pt)
  - Perimeter feedback loops (FRFL 6-point loop with >=20px clearance)
  - Output to Control (FFT 3-pt and 5-pt)
  - Output to Mechanism (FFB 3-pt and 5-pt)
  - General box-to-box standoff stubs (LINE_MIN_LENGTH = 6.0 pt)
- Function to Crosspoint (FC) and Crosspoint to Function (CF)
- Invariants: strictly Manhattan orthogonal (zero diagonals), collinear pruning, idempotency
"""

from __future__ import annotations

import math
import subprocess
import sys

import pytest

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port
from slop_ramus.core.router import (
    BORDER_MARGIN,
    DEFAULT_DIAGRAM_HEIGHT,
    DEFAULT_DIAGRAM_WIDTH,
    FEEDBACK_CLEARANCE,
    LINE_MIN_LENGTH,
    ManhattanRouter,
    ensure_manhattan,
    prune_collinear_points,
    route_arrow,
    route_segment,
)


def assert_is_manhattan(points: list[Point], tol: float = 1e-5) -> None:
    """Helper asserting that every consecutive pair of points is orthogonal."""
    assert len(points) >= 2, f"Polyline has fewer than 2 points: {points}"
    for i in range(len(points) - 1):
        p1 = points[i]
        p2 = points[i + 1]
        assert p1.is_collinear_with(
            p2, tol=tol
        ), f"Segment {i} -> {i+1} is diagonal: {p1} -> {p2}"


def assert_no_redundant_collinear(points: list[Point], tol: float = 1e-5) -> None:
    """Helper asserting that no 3 consecutive points lie on the same straight line."""
    for i in range(len(points) - 2):
        p0 = points[i]
        p1 = points[i + 1]
        p2 = points[i + 2]
        is_horiz = math.isclose(p0.y, p1.y, abs_tol=tol) and math.isclose(
            p1.y, p2.y, abs_tol=tol
        )
        is_vert = math.isclose(p0.x, p1.x, abs_tol=tol) and math.isclose(
            p1.x, p2.x, abs_tol=tol
        )
        assert not (
            is_horiz or is_vert
        ), f"Redundant collinear points at indices {i}, {i+1}, {i+2}: {p0}, {p1}, {p2}"


class TestZeroGuiDependencies:
    """Verifies that router operates with zero GUI dependencies."""

    def test_zero_gui_imports_in_router(self) -> None:
        cmd = [
            sys.executable,
            "-c",
            "import sys; import slop_ramus.core.router; "
            "gui_pkgs = [m for m in sys.modules if any(p in m.lower() for p in ('pyside', 'pyqt', 'tkinter', 'wx'))]; "
            "assert not gui_pkgs, f'GUI modules loaded: {gui_pkgs}'",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        assert res.returncode == 0, f"Subprocess failed:\n{res.stderr}"


class TestGeometricPrimitivesAndPruning:
    """Tests for prune_collinear_points and ensure_manhattan."""

    def test_prune_collinear_points_empty_and_trivial(self) -> None:
        assert prune_collinear_points([]) == []
        assert prune_collinear_points([Point(10.0, 10.0)]) == [Point(10.0, 10.0)]
        p2 = [Point(0.0, 0.0), Point(10.0, 0.0)]
        assert prune_collinear_points(p2) == p2

    def test_prune_collinear_points_removes_duplicates(self) -> None:
        pts = [
            Point(0.0, 0.0),
            Point(0.0, 0.0),
            Point(10.0, 0.0),
            Point(10.0, 0.0),
            Point(10.0, 20.0),
        ]
        pruned = prune_collinear_points(pts)
        assert len(pruned) == 3
        assert pruned == [Point(0.0, 0.0), Point(10.0, 0.0), Point(10.0, 20.0)]

    def test_prune_collinear_points_horizontal_and_vertical(self) -> None:
        # 4 points along horizontal line y=50
        pts_h = [
            Point(10.0, 50.0),
            Point(30.0, 50.0),
            Point(60.0, 50.0),
            Point(100.0, 50.0),
        ]
        pruned_h = prune_collinear_points(pts_h)
        assert len(pruned_h) == 2
        assert pruned_h == [Point(10.0, 50.0), Point(100.0, 50.0)]

        # 4 points along vertical line x=30
        pts_v = [
            Point(30.0, 10.0),
            Point(30.0, 40.0),
            Point(30.0, 70.0),
            Point(30.0, 90.0),
        ]
        pruned_v = prune_collinear_points(pts_v)
        assert len(pruned_v) == 2
        assert pruned_v == [Point(30.0, 10.0), Point(30.0, 90.0)]

    def test_ensure_manhattan_fixes_accidental_diagonals(self) -> None:
        diagonal = [Point(0.0, 0.0), Point(10.0, 10.0)]
        manhattan = ensure_manhattan(diagonal)
        assert len(manhattan) == 3
        assert_is_manhattan(manhattan)
        assert manhattan == [Point(0.0, 0.0), Point(10.0, 0.0), Point(10.0, 10.0)]

    def test_prune_collinear_zero_distance_duplicate_points(self) -> None:
        """Verifies that consecutive identical points [P, P] are collapsed to [P]."""
        p_ident = Point(42.0, 42.0)
        # 2 identical points must deduplicate to 1 point
        pruned_two = prune_collinear_points([p_ident, p_ident])
        assert len(pruned_two) == 1
        assert pruned_two[0] == p_ident

        # 3 identical points must deduplicate to 1 point
        pruned_three = prune_collinear_points([p_ident, p_ident, p_ident])
        assert len(pruned_three) == 1
        assert pruned_three[0] == p_ident

        # Alternating duplicates with distinct segments
        pts = [
            Point(0.0, 0.0),
            Point(0.0, 0.0),
            Point(50.0, 0.0),
            Point(50.0, 0.0),
        ]
        pruned_pairs = prune_collinear_points(pts)
        assert len(pruned_pairs) == 2
        assert pruned_pairs == [Point(0.0, 0.0), Point(50.0, 0.0)]


class TestCollinearStraightLineRoutes:
    """Tests for straight line routes (PointBuilder lines 155-162)."""

    def test_route_collinear_horizontal_output_to_input(self) -> None:
        port_a = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        port_b = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        p1 = Point(100.0, 200.0)
        p2 = Point(300.0, 200.0)

        route = route_arrow(port_a, port_b, start_point=p1, end_point=p2)
        assert len(route) == 2
        assert route[0] == p1
        assert route[1] == p2
        assert_is_manhattan(route)

    def test_route_collinear_vertical_bottom_to_top(self) -> None:
        port_a = Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION)
        port_b = Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION)
        p1 = Point(200.0, 100.0)
        p2 = Point(200.0, 400.0)

        route = route_arrow(port_a, port_b, start_point=p1, end_point=p2)
        assert len(route) == 2
        assert route[0] == p1
        assert route[1] == p2
        assert_is_manhattan(route)

    def test_route_collinear_shared_ordinate(self) -> None:
        port_a = Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT)
        port_b = Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT)
        p1 = Point(100.0, 200.0, y_ordinate_id=42)
        p2 = Point(300.0, 200.0, y_ordinate_id=42)

        route = route_arrow(port_a, port_b, start_point=p1, end_point=p2)
        assert len(route) == 2
        assert route[0] == p1
        assert route[1] == p2

    def test_route_arrow_border_unpositioned_no_consecutive_duplicates(self) -> None:
        """Verifies that routing zero-distance / unpositioned border ports produces no consecutive identical points."""
        # Explicit identical start and end points
        port_start = Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT)
        port_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT)
        pt_coincident = Point(100.0, 100.0)

        route = route_arrow(
            port_start,
            port_end,
            start_point=pt_coincident,
            end_point=pt_coincident,
        )
        assert len(route) == 1
        assert route[0] == pt_coincident

        # Unpositioned BORDER ports on the same canvas edge
        port_b1 = Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)
        port_b2 = Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)
        route_border = route_arrow(port_b1, port_b2)
        assert len(route_border) == 1
        assert route_border[0] == Point(
            DEFAULT_DIAGRAM_WIDTH - BORDER_MARGIN, DEFAULT_DIAGRAM_HEIGHT / 2.0
        )


class TestCrosspointToCrosspointRoutes:
    """Tests for Crosspoint to Crosspoint (CC) cases (PointBuilder lines 185-234)."""

    def test_route_cc_cxcy(self) -> None:
        # Start horizontal (RIGHT), End vertical (TOP)
        p_start = Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT)
        p_end = Port(side=PortSide.TOP, connection_type=ConnectionType.SPOT)
        p1 = Point(50.0, 100.0)
        p2 = Point(150.0, 250.0)

        route = route_arrow(p_start, p_end, start_point=p1, end_point=p2)
        assert len(route) == 3
        # L-bend: [p1, (p2.x, p1.y), p2]
        assert route[0] == p1
        assert route[1] == Point(150.0, 100.0)
        assert route[2] == p2
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

    def test_route_cc_cycx(self) -> None:
        # Start vertical (BOTTOM), End horizontal (LEFT)
        p_start = Port(side=PortSide.BOTTOM, connection_type=ConnectionType.SPOT)
        p_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT)
        p1 = Point(100.0, 50.0)
        p2 = Point(250.0, 150.0)

        route = route_arrow(p_start, p_end, start_point=p1, end_point=p2)
        assert len(route) == 3
        # L-bend: [p1, (p1.x, p2.y), p2]
        assert route[0] == p1
        assert route[1] == Point(100.0, 150.0)
        assert route[2] == p2
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

    def test_route_cc_cxcx_dog_leg(self) -> None:
        # Both horizontal: stepped 4-point dog-leg
        p_start = Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT)
        p_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT)
        p1 = Point(100.0, 80.0)
        p2 = Point(200.0, 180.0)

        route = route_arrow(p_start, p_end, start_point=p1, end_point=p2)
        assert len(route) == 4
        # Mid step at x = (100 + 200)/2 = 150
        assert route[0] == p1
        assert route[1] == Point(150.0, 80.0)
        assert route[2] == Point(150.0, 180.0)
        assert route[3] == p2
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

    def test_route_cc_cycy_dog_leg(self) -> None:
        # Both vertical: stepped 4-point dog-leg
        p_start = Port(side=PortSide.BOTTOM, connection_type=ConnectionType.SPOT)
        p_end = Port(side=PortSide.TOP, connection_type=ConnectionType.SPOT)
        p1 = Point(80.0, 100.0)
        p2 = Point(180.0, 200.0)

        route = route_arrow(p_start, p_end, start_point=p1, end_point=p2)
        assert len(route) == 4
        # Mid step at y = (100 + 200)/2 = 150
        assert route[0] == p1
        assert route[1] == Point(80.0, 150.0)
        assert route[2] == Point(180.0, 150.0)
        assert route[3] == p2
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)


class TestFunctionToFunctionRoutes:
    """Tests for Function to Function (FF) routing cases."""

    def test_route_ff_forward_collinear_snap(self) -> None:
        # Box A and Box B aligned so that target port Y falls within Box A's bounds
        box_a = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(50.0, 100.0, 100.0, 60.0),
        )
        box_b = ActivityBox(
            id="a2",
            node_number="2",
            name="A2",
            bounds=FRectangle(300.0, 110.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )
        port_b = Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a2",
        )

        route = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b)
        # Port B is at y = 110 + 30 = 140, which is in [100, 160] (Box A vertical span)
        # Collinear edge snap produces 2 points
        assert len(route) == 2
        assert math.isclose(route[0].x, 150.0)
        assert math.isclose(route[0].y, 140.0)
        assert math.isclose(route[1].x, 300.0)
        assert math.isclose(route[1].y, 140.0)
        assert_is_manhattan(route)

    def test_route_ff_forward_stepped_path(self) -> None:
        # Box A and Box B have disjoint vertical spans
        box_a = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(50.0, 50.0, 100.0, 60.0),
        )
        box_b = ActivityBox(
            id="a2",
            node_number="2",
            name="A2",
            bounds=FRectangle(300.0, 200.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )
        port_b = Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a2",
        )

        route = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b)
        assert len(route) == 4
        # p1 at (150, 80), p2 at (300, 230), mid_x = 225
        assert math.isclose(route[0].x, 150.0)
        assert math.isclose(route[0].y, 80.0)
        assert math.isclose(route[1].x, 225.0)
        assert math.isclose(route[1].y, 80.0)
        assert math.isclose(route[2].x, 225.0)
        assert math.isclose(route[2].y, 230.0)
        assert math.isclose(route[3].x, 300.0)
        assert math.isclose(route[3].y, 230.0)
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

    def test_route_ff_feedback_loop_six_points(self) -> None:
        # Box A is downstream (right), Box B is upstream (left)
        # a.x + 2*LINE_MIN_LENGTH > b.x -> triggers 6-point perimeter feedback loop
        box_a = ActivityBox(
            id="a2",
            node_number="2",
            name="Downstream",
            bounds=FRectangle(350.0, 100.0, 100.0, 60.0),
        )
        box_b = ActivityBox(
            id="a1",
            node_number="1",
            name="Upstream",
            bounds=FRectangle(100.0, 100.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a2",
        )
        port_b = Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )

        clearance = 25.0
        route = route_arrow(
            port_a,
            port_b,
            start_box=box_a,
            end_box=box_b,
            feedback_clearance=clearance,
        )
        assert len(route) == 6
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

        # Verify clearance >= 25.0 around union envelope
        envelope_right = max(box_a.bounds.right, box_b.bounds.right)  # 450.0
        envelope_bottom = max(box_a.bounds.bottom, box_b.bounds.bottom)  # 160.0

        assert route[1].x >= envelope_right + clearance - 1e-4
        assert route[2].y >= envelope_bottom + clearance - 1e-4
        assert route[3].x <= box_b.bounds.left - clearance + 1e-4

    def test_route_ff_feedback_loop_with_obstacles(self) -> None:
        box_a = ActivityBox(
            id="a2",
            node_number="2",
            name="A2",
            bounds=FRectangle(350.0, 100.0, 100.0, 60.0),
        )
        box_b = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(100.0, 100.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a2",
        )
        port_b = Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )

        # Intermediate obstacle located below the boxes
        obs = FRectangle(200.0, 150.0, 80.0, 80.0)  # bottom is at 230.0
        route = route_arrow(
            port_a,
            port_b,
            start_box=box_a,
            end_box=box_b,
            obstacles=[obs],
            clearance=20.0,
        )
        assert len(route) == 6
        assert_is_manhattan(route)

        # Loop must route below obstacle bottom (230.0 + 20.0 = 250.0)
        assert route[2].y >= 250.0 - 1e-4

    def test_route_ff_feedback_loop_obstacle_left_clearance(self) -> None:
        """Verifies that a 6-point feedback loop clears an obstacle located to the left of Box B by >= 20px."""
        box_a = ActivityBox(
            id="a2",
            node_number="2",
            name="Downstream",
            bounds=FRectangle(350.0, 100.0, 100.0, 60.0),
        )
        box_b = ActivityBox(
            id="a1",
            node_number="1",
            name="Upstream",
            bounds=FRectangle(150.0, 100.0, 100.0, 60.0),
        )
        # Obstacle positioned to the left of upstream Box B (box_b.left = 150.0)
        obs_left = FRectangle(50.0, 80.0, 80.0, 100.0)  # spans x from 50.0 to 130.0

        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a2",
        )
        port_b = Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )

        clearance = 20.0
        route = route_arrow(
            port_a,
            port_b,
            start_box=box_a,
            end_box=box_b,
            obstacles=[obs_left],
            feedback_clearance=clearance,
        )

        assert len(route) == 6
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

        envelope_left = min(box_a.bounds.left, box_b.bounds.left, obs_left.left)  # 50.0
        envelope_bottom = max(box_a.bounds.bottom, box_b.bounds.bottom, obs_left.bottom)  # 180.0
        envelope_right = max(box_a.bounds.right, box_b.bounds.right, obs_left.right)  # 450.0

        # Return vertical shaft (points 3 and 4) must clear the leftmost obstacle edge by >= 20.0 px
        assert math.isclose(route[3].x, route[4].x)
        assert route[3].x <= envelope_left - clearance + 1e-4  # x <= 30.0
        assert math.isclose(route[3].x, 30.0, abs_tol=1e-4)

        # Bottom perimeter shaft must clear envelope bottom by >= 20.0 px
        assert route[2].y >= envelope_bottom + clearance - 1e-4  # y >= 200.0

        # Right perimeter shaft must clear envelope right by >= 20.0 px
        assert route[1].x >= envelope_right + clearance - 1e-4  # x >= 470.0

    def test_route_ff_feedback_loop_wide_box_a_left_clearance(self) -> None:
        """Verifies that a 6-point feedback loop clears Box A when Box A spans further left than Box B."""
        # Box A is wider to the left (x: 0.0 to 500.0) than Box B (x: 200.0 to 300.0)
        box_wide_a = ActivityBox(
            id="a_wide",
            node_number="1",
            name="WideDownstream",
            bounds=FRectangle(0.0, 100.0, 500.0, 80.0),
        )
        box_inner_b = ActivityBox(
            id="b_inner",
            node_number="2",
            name="InnerUpstream",
            bounds=FRectangle(200.0, 110.0, 100.0, 60.0),
        )

        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a_wide",
        )
        port_b = Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="b_inner",
        )

        clearance = 20.0
        route = route_arrow(
            port_a,
            port_b,
            start_box=box_wide_a,
            end_box=box_inner_b,
            feedback_clearance=clearance,
        )

        assert len(route) == 6
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

        envelope_left = min(box_wide_a.bounds.left, box_inner_b.bounds.left)  # 0.0
        envelope_bottom = max(box_wide_a.bounds.bottom, box_inner_b.bounds.bottom)  # 180.0
        envelope_right = max(box_wide_a.bounds.right, box_inner_b.bounds.right)  # 500.0

        # Return vertical shaft must clear the union left edge by >= 20.0 px (x <= -20.0)
        assert math.isclose(route[3].x, route[4].x)
        assert route[3].x <= envelope_left - clearance + 1e-4
        assert math.isclose(route[3].x, -20.0, abs_tol=1e-4)

        # Must not penetrate into Box A's body
        assert route[3].x < box_wide_a.bounds.left

        # Bottom perimeter shaft must clear envelope bottom by >= 20.0 px
        assert route[2].y >= envelope_bottom + clearance - 1e-4

        # Right perimeter shaft must clear envelope right by >= 20.0 px
        assert route[1].x >= envelope_right + clearance - 1e-4

    def test_route_ff_output_to_control_direct_lbend(self) -> None:
        # Box A Output to Box B Control when Box B is above and to the right
        box_a = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(50.0, 200.0, 100.0, 60.0),
        )
        box_b = ActivityBox(
            id="a2",
            node_number="2",
            name="A2",
            bounds=FRectangle(250.0, 50.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )
        port_b = Port(
            side=PortSide.TOP,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a2",
        )

        # p1=(150, 230), p2=(300, 50). p1.x + 6 < p2.x, but p1.y (230) > p2.y - 6 (44)
        route = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b)
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

    def test_route_ff_output_to_control_loop(self) -> None:
        # Box B is to the left of Box A
        box_a = ActivityBox(
            id="a2",
            node_number="2",
            name="A2",
            bounds=FRectangle(300.0, 100.0, 100.0, 60.0),
        )
        box_b = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(100.0, 100.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a2",
        )
        port_b = Port(
            side=PortSide.TOP,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )

        route = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b)
        assert len(route) == 5
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

    def test_route_ff_output_to_mechanism_direct_and_loop(self) -> None:
        box_a = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(50.0, 50.0, 100.0, 60.0),
        )
        box_b = ActivityBox(
            id="a2",
            node_number="2",
            name="A2",
            bounds=FRectangle(250.0, 200.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )
        port_b = Port(
            side=PortSide.BOTTOM,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a2",
        )

        route = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b)
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

    def test_route_ff_control_to_control_standoff_stubs(self) -> None:
        # Control (TOP) to Control (TOP) creates outward stubs
        box_a = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(50.0, 150.0, 100.0, 60.0),
        )
        box_b = ActivityBox(
            id="a2",
            node_number="2",
            name="A2",
            bounds=FRectangle(250.0, 150.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.TOP,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )
        port_b = Port(
            side=PortSide.TOP,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a2",
        )

        route = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b)
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)
        # Exits top (upwards)
        assert route[1].y < box_a.bounds.top


class TestFunctionToCrosspointAndBorderRoutes:
    """Tests for FC and CF routing cases."""

    def test_route_fc_border_snap(self) -> None:
        # Output port to boundary point aligned with box vertical span
        box_a = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(50.0, 100.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )
        port_b = Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)
        border_pt = Point(793.0, 130.0)

        route = route_arrow(
            port_a, port_b, start_box=box_a, end_point=border_pt
        )
        # Snaps a.y = border_pt.y -> straight 2 points
        assert len(route) == 2
        assert math.isclose(route[0].y, 130.0)
        assert math.isclose(route[1].y, 130.0)
        assert_is_manhattan(route)

    def test_route_fc_left_port_backward_stub(self) -> None:
        # Port on LEFT with destination behind (to the right)
        box_a = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(200.0, 100.0, 100.0, 60.0),
        )
        port_a = Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )
        port_b = Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)
        target_pt = Point(500.0, 130.0)

        route = route_arrow(
            port_a, port_b, start_box=box_a, end_point=target_pt
        )
        assert_is_manhattan(route)
        # First step moves left (outward from box) by 6.0 pt: 200 - 6 = 194.0
        assert math.isclose(route[1].x, 194.0)

    def test_route_cf_border_to_control(self) -> None:
        # Boundary entering top Control port
        box_b = ActivityBox(
            id="a1",
            node_number="1",
            name="A1",
            bounds=FRectangle(200.0, 150.0, 100.0, 60.0),
        )
        port_a = Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER)
        port_b = Port(
            side=PortSide.TOP,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        )
        border_pt = Point(250.0, 7.0)

        route = route_arrow(
            port_a, port_b, end_box=box_b, start_point=border_pt
        )
        # Perfectly X-aligned border stub snaps directly to 2 points
        assert len(route) == 2
        assert_is_manhattan(route)


class TestRouteSegmentAndIdempotency:
    """Tests for route_segment and idempotent routing properties."""

    def test_route_segment_updates_in_place(self) -> None:
        port_a = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        port_b = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        seg = ArrowSegment(
            id="seg1",
            stream_id="st1",
            stream_name="Data",
            start_port=port_a,
            end_port=port_b,
            points=[Point(100.0, 100.0), Point(200.0, 200.0)],
        )
        routed = route_segment(seg)
        assert seg.points == routed
        assert_is_manhattan(seg.points)

    def test_routing_idempotency(self) -> None:
        port_a = Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT)
        port_b = Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT)
        p1 = Point(50.0, 50.0)
        p2 = Point(200.0, 150.0)

        route1 = route_arrow(port_a, port_b, start_point=p1, end_point=p2)
        route2 = route_arrow(port_a, port_b, start_point=p1, end_point=p2)
        assert route1 == route2

        # Re-routing with the first route's endpoints yields identical path
        route3 = route_arrow(
            port_a, port_b, start_point=route1[0], end_point=route1[-1]
        )
        assert route1 == route3
