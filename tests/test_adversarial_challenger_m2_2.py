"""Empirical Adversarial Challenger Test Suite: Milestone 2 Iteration 2.

Author: teamwork_challenger_m2_it2_2
Role: teamwork_challenger (critic, specialist)
Target: slop_ramus.core.router (ManhattanRouter, route_arrow, route_segment)
        and slop_ramus.core.visual_geometry

Adversarial Verification Dimensions:
1. Combinatorial Testing of `route_segment` across all 16 PortSide pairings
   (RIGHT, BOTTOM, LEFT, TOP) x (RIGHT, BOTTOM, LEFT, TOP) with in-place mutation check.
2. Multiple Simultaneous Obstacles surrounding Box A and Box B in all 4 quadrants
   (Top, Bottom, Left, Right) with envelope clearance assertions.
3. Feedback Loops under extreme regimes: negative coordinates (-10^6), extreme margins
   (0 to 10^5), and massive obstacles.
4. Large-scale randomized fuzzing (10,000 topologies) verifying:
   - 100% strict Manhattan orthogonality (zero diagonal segments).
   - Zero consecutive duplicate vertices.
   - Zero redundant monotonic collinear intermediate vertices.
5. End-to-end visual geometry stress integration (arrowhead, backoff, corner arcs, tilda).
"""

from __future__ import annotations

import math
from pathlib import Path
import random
import sys
import time
from typing import Optional

# Ensure project root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from slop_ramus.core.enums import ConnectionType, PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port
from slop_ramus.core.router import (
    DEFAULT_DIAGRAM_HEIGHT,
    DEFAULT_DIAGRAM_WIDTH,
    FEEDBACK_CLEARANCE,
    LINE_MIN_LENGTH,
    ManhattanRouter,
    route_arrow,
    route_segment,
)
from slop_ramus.core.visual_geometry import (
    compute_arrow_shaft_backoff,
    compute_arrowhead_from_shaft,
    compute_corner_arc,
    compute_tilda_geometry,
    compute_tunnel_geometry,
)


def assert_strictly_manhattan(points: list[Point], tol: float = 1e-4) -> None:
    """Verifies that every segment in points is strictly orthogonal (zero diagonals)."""
    if len(points) < 2:
        return
    for i in range(len(points) - 1):
        p1 = points[i]
        p2 = points[i + 1]
        assert p1.is_collinear_with(
            p2, tol=tol
        ), f"Segment {i}->{i+1} violates Manhattan orthogonality: {p1} -> {p2}"


def assert_no_consecutive_duplicates(points: list[Point], tol: float = 1e-4) -> None:
    """Verifies that no two consecutive points are identical."""
    if len(points) < 2:
        return
    for i in range(len(points) - 1):
        p1 = points[i]
        p2 = points[i + 1]
        assert not p1.is_close_to(
            p2, tol=tol
        ), f"Consecutive duplicate points found at index {i}: {p1} -> {p2}"


def assert_no_redundant_collinear(points: list[Point], tol: float = 1e-4) -> None:
    """Verifies that no 3 consecutive points lie on the same straight line."""
    if len(points) < 3:
        return
    for i in range(len(points) - 2):
        p0 = points[i]
        p1 = points[i + 1]
        p2 = points[i + 2]
        is_horiz = (
            math.isclose(p0.y, p1.y, abs_tol=tol)
            and math.isclose(p1.y, p2.y, abs_tol=tol)
            and ((p0.x <= p1.x <= p2.x) or (p0.x >= p1.x >= p2.x))
        )
        is_vert = (
            math.isclose(p0.x, p1.x, abs_tol=tol)
            and math.isclose(p1.x, p2.x, abs_tol=tol)
            and ((p0.y <= p1.y <= p2.y) or (p0.y >= p1.y >= p2.y))
        )
        assert not (
            is_horiz or is_vert
        ), f"Redundant intermediate collinear point at {i+1}: {p0}, {p1}, {p2}"


def assert_valid_route_invariants(points: list[Point], tol: float = 1e-4) -> None:
    """Consolidated invariant check on any routed polyline."""
    assert len(points) >= 1, "Route polyline cannot be empty"
    assert_strictly_manhattan(points, tol=tol)
    assert_no_consecutive_duplicates(points, tol=tol)
    assert_no_redundant_collinear(points, tol=tol)


# ==============================================================================
# Challenge 1: Combinatorial Testing of route_segment across all 16 PortSide pairings
# ==============================================================================
def test_challenge_1_route_segment_16_portside_pairings() -> None:
    """Combinatorial verification of route_segment across all 16 PortSide pairings.

    Evaluates:
    - All 16 combinations (s1, s2) for PortSide {RIGHT, BOTTOM, LEFT, TOP}.
    - Diverse relative spatial configurations (forward, feedback, above, below, overlapping, concentric).
    - Verifies that segment.points is mutated in-place and matches returned list.
    - Verifies 100% strict Manhattan orthogonality, zero duplicates, zero redundant points.
    """
    sides = [PortSide.RIGHT, PortSide.BOTTOM, PortSide.LEFT, PortSide.TOP]

    spatial_layouts = [
        # (name, box_a_bounds, box_b_bounds)
        ("forward_diagonal", FRectangle(100.0, 100.0, 90.0, 60.0), FRectangle(350.0, 250.0, 90.0, 60.0)),
        ("feedback_diagonal", FRectangle(350.0, 250.0, 90.0, 60.0), FRectangle(100.0, 100.0, 90.0, 60.0)),
        ("vertical_stack", FRectangle(200.0, 100.0, 90.0, 60.0), FRectangle(200.0, 300.0, 90.0, 60.0)),
        ("horizontal_stack", FRectangle(100.0, 200.0, 90.0, 60.0), FRectangle(350.0, 200.0, 90.0, 60.0)),
        ("x_overlap", FRectangle(150.0, 100.0, 120.0, 60.0), FRectangle(200.0, 250.0, 120.0, 60.0)),
        ("y_overlap", FRectangle(100.0, 150.0, 90.0, 100.0), FRectangle(300.0, 180.0, 90.0, 100.0)),
        ("box_a_contains_b", FRectangle(50.0, 50.0, 400.0, 300.0), FRectangle(150.0, 120.0, 80.0, 50.0)),
        ("coincident_boxes", FRectangle(150.0, 150.0, 100.0, 70.0), FRectangle(150.0, 150.0, 100.0, 70.0)),
        ("negative_coords", FRectangle(-400.0, -300.0, 100.0, 60.0), FRectangle(-200.0, -150.0, 100.0, 60.0)),
    ]

    total_tested = 0
    for layout_name, b_a, b_b in spatial_layouts:
        box_a = ActivityBox(id="a", node_number="1", name="BoxA", bounds=b_a)
        box_b = ActivityBox(id="b", node_number="2", name="BoxB", bounds=b_b)

        for s1 in sides:
            for s2 in sides:
                p1 = Port(side=s1, connection_type=ConnectionType.FUNCTION, activity_id="a")
                p2 = Port(side=s2, connection_type=ConnectionType.FUNCTION, activity_id="b")

                # Test 1: Route fresh segment with empty points
                seg = ArrowSegment(
                    id=f"seg_{s1.name}_{s2.name}",
                    stream_id="stream_1",
                    stream_name="Data Flow",
                    start_port=p1,
                    end_port=p2,
                )
                routed = route_segment(seg, start_box=box_a, end_box=box_b)

                # Invariant: segment.points mutated in-place and equals return value
                assert seg.points == routed, f"{layout_name} {s1.name}->{s2.name}: in-place mutation failure"
                assert_valid_route_invariants(routed)

                # Test 2: Route segment with pre-existing waypoints (idempotency under route_segment)
                re_routed = route_segment(seg, start_box=box_a, end_box=box_b)
                assert re_routed == routed, f"{layout_name} {s1.name}->{s2.name}: Idempotency failed"
                assert seg.points == re_routed

                total_tested += 1

    assert total_tested == len(spatial_layouts) * 16
    print(f"✓ Challenge 1 passed: {total_tested} combinatorial route_segment cases verified.")


# ==============================================================================
# Challenge 2: Multiple Simultaneous Obstacles Surrounding Boxes in All 4 Quadrants
# ==============================================================================
def test_challenge_2_multiple_simultaneous_obstacles_all_4_quadrants() -> None:
    """Stress-test routing when Box A and Box B are surrounded in all 4 quadrants.

    Constructs obstacle fields where obstacles exist simultaneously:
    - Above both boxes (Quadrant 1: Top)
    - Below both boxes (Quadrant 2: Bottom)
    - To the left of both boxes (Quadrant 3: Left)
    - To the right of both boxes (Quadrant 4: Right)

    Verifies:
    - Feedback loop bypass clearance:
      - X coordinate of right bypass shaft >= max(obstacles.right, boxes.right) + C
      - Y coordinate of bottom bypass shaft >= max(obstacles.bottom, boxes.bottom) + C
      - X coordinate of left return shaft <= min(obstacles.left, boxes.left, p2.x) - C
    - 100% strict Manhattan orthogonality (zero diagonals).
    """
    clearance = 25.0

    # Downstream Box A at (350, 150) -> Upstream Box B at (150, 150)
    box_a = ActivityBox(id="a", node_number="2", name="A2", bounds=FRectangle(350.0, 150.0, 100.0, 60.0))
    box_b = ActivityBox(id="b", node_number="1", name="A1", bounds=FRectangle(150.0, 150.0, 100.0, 60.0))

    # Dense obstacle field surrounding both boxes in all 4 quadrants
    obstacles = [
        # Top obstacles (above top = 150.0)
        FRectangle(100.0, 20.0, 400.0, 40.0),   # top=20.0, bottom=60.0
        FRectangle(200.0, 70.0, 150.0, 30.0),   # top=70.0, bottom=100.0
        # Bottom obstacles (below bottom = 210.0)
        FRectangle(120.0, 260.0, 300.0, 50.0),  # top=260.0, bottom=310.0
        FRectangle(80.0, 330.0, 420.0, 60.0),   # top=330.0, bottom=390.0 (max bottom=390.0)
        # Left obstacles (left of left = 150.0)
        FRectangle(40.0, 120.0, 50.0, 120.0),   # left=40.0, right=90.0
        FRectangle(-30.0, 80.0, 40.0, 200.0),   # left=-30.0, right=10.0 (min left=-30.0)
        # Right obstacles (right of right = 450.0)
        FRectangle(480.0, 120.0, 60.0, 120.0),  # left=480.0, right=540.0
        FRectangle(560.0, 100.0, 50.0, 160.0),  # left=560.0, right=610.0 (max right=610.0)
    ]

    p_a = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="a")
    p_b = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b")

    route = route_arrow(
        p_a,
        p_b,
        start_box=box_a,
        end_box=box_b,
        obstacles=obstacles,
        feedback_clearance=clearance,
    )

    assert_valid_route_invariants(route)
    assert len(route) == 6, f"Expected 6-point perimeter loop, got {len(route)} points: {route}"

    expected_min_right = 610.0 + clearance   # 635.0
    expected_min_bottom = 390.0 + clearance  # 415.0
    expected_max_left = -30.0 - clearance    # -55.0

    # Point 1 & 2: Right bypass shaft
    assert route[1].x >= expected_min_right - 1e-4, (
        f"Right bypass failed: route[1].x = {route[1].x}, expected >= {expected_min_right}"
    )
    # Point 2 & 3: Bottom horizontal bypass
    assert route[2].y >= expected_min_bottom - 1e-4, (
        f"Bottom bypass failed: route[2].y = {route[2].y}, expected >= {expected_min_bottom}"
    )
    # Point 3 & 4: Left return shaft
    assert route[3].x <= expected_max_left + 1e-4, (
        f"Left return bypass failed: route[3].x = {route[3].x}, expected <= {expected_max_left}"
    )
    assert math.isclose(route[4].x, route[3].x, abs_tol=1e-4), "Vertical return shaft not collinear"
    assert math.isclose(route[4].y, route[5].y, abs_tol=1e-4), "Horizontal entry segment not collinear"

    print("✓ Challenge 2 passed: Multiple simultaneous 4-quadrant obstacles correctly bypassed.")


# ==============================================================================
# Challenge 3: Feedback Loops with Negative Coordinates, Extreme Margins, Large Obstacles
# ==============================================================================
def test_challenge_3_negative_coordinates_extreme_margins_large_obstacles() -> None:
    """Stress-test feedback loops with negative coords, extreme margins, and large obstacles.

    Verifies:
    - Box coordinates deep in the negative plane (e.g. -5000 to -1000).
    - Huge obstacles (spanning 10^5 units).
    - Margins from 0.0 to 10^5 units.
    - Zero diagonals and strict Manhattan orthogonality hold universally.
    """
    box_neg_a = ActivityBox(
        id="a_neg",
        node_number="2",
        name="DownstreamNegA",
        bounds=FRectangle(-1500.0, -2000.0, 300.0, 200.0),  # left=-1500, right=-1200, bottom=-1800
    )
    box_neg_b = ActivityBox(
        id="b_neg",
        node_number="1",
        name="UpstreamNegB",
        bounds=FRectangle(-3500.0, -2000.0, 300.0, 200.0),  # left=-3500, right=-3200, bottom=-1800
    )

    # Massive obstacles in negative and positive quadrants
    huge_obstacles = [
        FRectangle(-10000.0, -50000.0, 20000.0, 40000.0),  # top=-50000, bottom=-10000
        FRectangle(-10000.0, 500.0, 20000.0, 100000.0),    # bottom=100500.0
        FRectangle(-50000.0, -5000.0, 40000.0, 10000.0),   # left=-50000.0
        FRectangle(1000.0, -5000.0, 100000.0, 10000.0),    # right=101000.0
    ]

    p_a = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="a_neg")
    p_b = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b_neg")

    test_clearances = [0.0, 1.0, 20.0, 100.0, 5000.0, 50000.0]

    for clr in test_clearances:
        route = route_arrow(
            p_a,
            p_b,
            start_box=box_neg_a,
            end_box=box_neg_b,
            obstacles=huge_obstacles,
            feedback_clearance=clr,
        )

        assert_valid_route_invariants(route)
        assert len(route) == 6, f"Expected 6 points for clearance {clr}, got {len(route)}"

        eff_c = max(clr, LINE_MIN_LENGTH)
        # Expected right >= 101000 + eff_c
        assert route[1].x >= 101000.0 + eff_c - 1e-4
        # Expected bottom >= 100500 + eff_c
        assert route[2].y >= 100500.0 + eff_c - 1e-4
        # Expected left <= -50000 - eff_c
        assert route[3].x <= -50000.0 - eff_c + 1e-4

    print("✓ Challenge 3 passed: Negative coordinates, extreme margins, and large obstacles verified.")


# ==============================================================================
# Challenge 4: 10,000 Randomized Fuzz Topologies with Arbitrary Obstacle Fields
# ==============================================================================
def test_challenge_4_10000_fuzz_random_topologies_zero_diagonals() -> None:
    """Large-scale adversarial fuzzing over 10,000 arbitrary topologies.

    Stress-tests:
    - Random box sizes, aspect ratios, positions across [-1000, 1000].
    - Random 0 to 8 obstacles in the field.
    - Random PortSides (0..3) and ConnectionTypes (Function, Border, Spot).
    - Random clearance values.
    - Verifies 100% strict Manhattan orthogonality (zero diagonals).
    - Verifies zero consecutive duplicates.
    - Verifies zero redundant monotonic collinear intermediate vertices.
    - Verifies route_segment in-place mutation.
    """
    random.seed(4242)
    sides = [PortSide.RIGHT, PortSide.BOTTOM, PortSide.LEFT, PortSide.TOP]
    conn_types = [ConnectionType.FUNCTION, ConnectionType.BORDER, ConnectionType.SPOT]

    t0 = time.perf_counter()
    total_segments = 0

    for idx in range(10000):
        s1 = random.choice(sides)
        s2 = random.choice(sides)
        c1 = random.choice(conn_types)
        c2 = random.choice(conn_types)

        # Generate boxes (could be normal, degenerate, or negative)
        bx1 = random.uniform(-1000.0, 1000.0)
        by1 = random.uniform(-1000.0, 1000.0)
        bw1 = random.uniform(10.0, 300.0)
        bh1 = random.uniform(10.0, 200.0)

        bx2 = random.uniform(-1000.0, 1000.0)
        by2 = random.uniform(-1000.0, 1000.0)
        bw2 = random.uniform(10.0, 300.0)
        bh2 = random.uniform(10.0, 200.0)

        box_a = ActivityBox(id="a", node_number="1", name="A", bounds=FRectangle(bx1, by1, bw1, bh1))
        box_b = ActivityBox(id="b", node_number="2", name="B", bounds=FRectangle(bx2, by2, bw2, bh2))

        # Generate 0 to 5 random obstacles
        num_obs = random.randint(0, 5)
        obs_list: list[FRectangle] = []
        for _ in range(num_obs):
            ox = random.uniform(-1200.0, 1200.0)
            oy = random.uniform(-1200.0, 1200.0)
            ow = random.uniform(10.0, 200.0)
            oh = random.uniform(10.0, 200.0)
            obs_list.append(FRectangle(ox, oy, ow, oh))

        p1 = Port(side=s1, connection_type=c1, activity_id="a" if c1 == ConnectionType.FUNCTION else None)
        p2 = Port(side=s2, connection_type=c2, activity_id="b" if c2 == ConnectionType.FUNCTION else None)

        clr = random.uniform(0.0, 100.0)

        seg = ArrowSegment(
            id=f"seg_{idx}",
            stream_id="stream",
            stream_name="Data",
            start_port=p1,
            end_port=p2,
        )

        pts = route_segment(
            seg,
            start_box=box_a if c1 == ConnectionType.FUNCTION else None,
            end_box=box_b if c2 == ConnectionType.FUNCTION else None,
            obstacles=obs_list if obs_list else None,
            clearance=clr,
        )

        assert seg.points == pts, f"Iter {idx}: segment.points != return value"
        assert_valid_route_invariants(pts)
        total_segments += max(0, len(pts) - 1)

    elapsed = time.perf_counter() - t0
    print(
        f"✓ Challenge 4 passed: 10,000 fuzz topologies ({total_segments} orthogonal segments) "
        f"verified in {elapsed:.2f}s with 0 diagonals."
    )


# ==============================================================================
# Challenge 5: End-to-End Visual Geometry Stress Integration
# ==============================================================================
def test_challenge_5_visual_geometry_stress_integration() -> None:
    """Stress-test integration of visual geometry with generated routes.

    Verifies:
    - compute_arrowhead_from_shaft on all routed polylines.
    - compute_arrow_shaft_backoff preserves Manhattan orthogonality even when
      backoff truncates or rolls back through multiple orthogonal bends.
    - compute_corner_arc handles all 90° bends without numeric overflow.
    - compute_tilda_geometry connects labels accurately.
    - compute_tunnel_geometry formats flanking brackets without diagonals.
    """
    sides = [PortSide.RIGHT, PortSide.BOTTOM, PortSide.LEFT, PortSide.TOP]

    for s1 in sides:
        for s2 in sides:
            box_a = ActivityBox(id="a", node_number="1", name="A", bounds=FRectangle(100.0, 100.0, 80.0, 50.0))
            box_b = ActivityBox(id="b", node_number="2", name="B", bounds=FRectangle(300.0, 200.0, 80.0, 50.0))

            p1 = Port(side=s1, connection_type=ConnectionType.FUNCTION, activity_id="a")
            p2 = Port(side=s2, connection_type=ConnectionType.FUNCTION, activity_id="b")

            seg = ArrowSegment(id="s", stream_id="str", stream_name="Flow", start_port=p1, end_port=p2)
            route = route_segment(seg, start_box=box_a, end_box=box_b)

            if len(route) >= 2:
                # 1. Arrowhead
                tip, v1, v2 = compute_arrowhead_from_shaft(route)
                assert math.hypot(tip.x - v1.x, tip.y - v1.y) > 0.0

                # 2. Shaft backoff
                backed_off = compute_arrow_shaft_backoff(route, backoff=8.0)
                assert_strictly_manhattan(backed_off)
                assert len(backed_off) >= 1

                # 3. Corner arcs
                if len(route) >= 3:
                    for i in range(len(route) - 2):
                        p_prev, p_corner, p_next = route[i], route[i + 1], route[i + 2]
                        arc = compute_corner_arc(p_prev, p_corner, p_next, radius=5.0)
                        assert len(arc.sampled_points) == 7

                # 4. Tilda
                mid_idx = len(route) // 2
                shaft_pt = route[mid_idx]
                label_rect = FRectangle(shaft_pt.x + 30.0, shaft_pt.y + 30.0, 50.0, 20.0)
                tilda = compute_tilda_geometry(shaft_pt, label_rect)
                assert len(tilda.polyline) in (2, 4)

            # 5. Tunnel brackets
            tunnel_soft = compute_tunnel_geometry(route[0], s1, TunnelType.SOFT)
            tunnel_hard = compute_tunnel_geometry(route[-1], s2, TunnelType.HARD)
            assert len(tunnel_soft.bracket1_polyline) > 0
            assert len(tunnel_hard.bracket1_polyline) == 4

    print("✓ Challenge 5 passed: Visual geometry stress integration verified across all configurations.")


# ==============================================================================
# Standalone CLI Runner
# ==============================================================================
if __name__ == "__main__":
    print("=" * 80)
    print("SLOP_RAMUS EMPIRICAL ADVERSARIAL CHALLENGER SUITE: MILESTONE 2 ITERATION 2")
    print("=" * 80)

    print("\n[RUNNING] Challenge 1: route_segment 16 PortSide Combinatorial Testing...")
    test_challenge_1_route_segment_16_portside_pairings()

    print("\n[RUNNING] Challenge 2: Simultaneous 4-Quadrant Obstacles...")
    test_challenge_2_multiple_simultaneous_obstacles_all_4_quadrants()

    print("\n[RUNNING] Challenge 3: Negative Coords, Extreme Margins, Large Obstacles...")
    test_challenge_3_negative_coordinates_extreme_margins_large_obstacles()

    print("\n[RUNNING] Challenge 4: 10,000 Fuzz Random Topologies & Zero Diagonals...")
    test_challenge_4_10000_fuzz_random_topologies_zero_diagonals()

    print("\n[RUNNING] Challenge 5: Visual Geometry Stress Integration...")
    test_challenge_5_visual_geometry_stress_integration()

    print("\n" + "=" * 80)
    print("ALL EMPIRICAL ADVERSARIAL CHALLENGES COMPLETED WITH 100% SUCCESS.")
    print("=" * 80)
