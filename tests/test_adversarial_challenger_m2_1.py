"""Empirical Adversarial Challenger Test Suite for Milestone 2.

Author: teamwork_challenger_m2_1
Role: teamwork_challenger (critic, specialist)
Target: slop_ramus.core.router (Manhattan Router, Feedback Loops, Pruning, Idempotency)

Stress-testing dimensions:
1. Large combinatorial/random topologies: 1000+ random box positions, port pairings
   (ICOM 0..3 x 0..3), overlapping boxes, reverse feedback configurations.
2. Invariant check 1: 100% of generated segments are strictly Manhattan orthogonal
   (p[i].x == p[i+1].x or p[i].y == p[i+1].y). Zero diagonal segments permitted.
3. Invariant check 2: 6-point perimeter feedback loops bypass box envelopes with >= 20.0 px clearance.
4. Invariant check 3: Redundant collinear points are pruned and no consecutive identical points exist.
5. Invariant check 4: Idempotency of routing already-routed points and segments.
6. Extreme coordinates (+-10^6) and degenerate boxes (0x0).
"""

from __future__ import annotations

import math
from pathlib import Path
import random
import sys
import time
from typing import Any

# Ensure project root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port
from slop_ramus.core.router import (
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


def assert_is_manhattan(points: list[Point], tol: float = 1e-4) -> None:
    """Helper asserting that every consecutive pair of points is strictly Manhattan orthogonal."""
    if len(points) < 2:
        return
    for i in range(len(points) - 1):
        p1 = points[i]
        p2 = points[i + 1]
        assert p1.is_collinear_with(
            p2, tol=tol
        ), f"Segment {i} -> {i+1} is diagonal: {p1} -> {p2}"


def assert_no_redundant_collinear(points: list[Point], tol: float = 1e-4) -> None:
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


# ==============================================================================
# Challenge 1: 1000+ Combinatorial / Random Topologies & Zero Diagonal Invariant
# ==============================================================================
def test_challenge_1_1000_combinatorial_random_topologies_manhattan() -> None:
    """Challenge 1: Stress-test 1200+ random combinatorial topologies.

    Verifies:
    - Invariant 1: 100% of generated segments are strictly Manhattan orthogonal. Zero diagonals!
    - Invariant 3 (part 1): Zero redundant collinear points along straight runs.
    """
    random.seed(1337)
    connection_types = [
        ConnectionType.BORDER,
        ConnectionType.FUNCTION,
        ConnectionType.SPOT,
    ]
    sides = [PortSide.RIGHT, PortSide.BOTTOM, PortSide.LEFT, PortSide.TOP]

    total_routes = 0
    total_segments = 0

    t0 = time.perf_counter()
    for _ in range(1200):
        s1 = random.choice(sides)
        s2 = random.choice(sides)
        c1 = random.choice(connection_types)
        c2 = random.choice(connection_types)

        # Random box coordinates and dimensions
        x1 = random.uniform(-500.0, 500.0)
        y1 = random.uniform(-500.0, 500.0)
        w1 = random.uniform(20.0, 300.0)
        h1 = random.uniform(20.0, 300.0)
        box_a = ActivityBox(
            id="a", node_number="1", name="A", bounds=FRectangle(x1, y1, w1, h1)
        )

        x2 = random.uniform(-500.0, 500.0)
        y2 = random.uniform(-500.0, 500.0)
        w2 = random.uniform(20.0, 300.0)
        h2 = random.uniform(20.0, 300.0)
        box_b = ActivityBox(
            id="b", node_number="2", name="B", bounds=FRectangle(x2, y2, w2, h2)
        )

        # Optional random obstacles
        obs = []
        if random.random() < 0.25:
            for _ in range(random.randint(1, 3)):
                obs.append(
                    FRectangle(
                        random.uniform(-500.0, 500.0),
                        random.uniform(-500.0, 500.0),
                        random.uniform(20.0, 100.0),
                        random.uniform(20.0, 100.0),
                    )
                )

        p_start = Port(
            side=s1,
            connection_type=c1,
            activity_id="a" if c1 == ConnectionType.FUNCTION else None,
        )
        p_end = Port(
            side=s2,
            connection_type=c2,
            activity_id="b" if c2 == ConnectionType.FUNCTION else None,
        )

        route = route_arrow(
            start_port=p_start,
            end_port=p_end,
            start_box=box_a if c1 == ConnectionType.FUNCTION else None,
            end_box=box_b if c2 == ConnectionType.FUNCTION else None,
            obstacles=obs,
        )
        total_routes += 1
        total_segments += max(0, len(route) - 1)

        # Invariant 1: Strictly Manhattan orthogonal
        assert_is_manhattan(route)

        # Invariant 3: Pruning of intermediate collinear points
        assert_no_redundant_collinear(route)

    elapsed = time.perf_counter() - t0
    assert total_routes == 1200
    assert total_segments > 2000
    assert elapsed < 3.0, f"Routing 1200 topologies took too long: {elapsed:.2f}s"


# ==============================================================================
# Challenge 2: Routing Idempotency across 1000 Topologies
# ==============================================================================
def test_challenge_2_routing_idempotency() -> None:
    """Challenge 2: Invariant Check 4 - Routing Idempotency.

    1. Re-routing an arrow whose endpoints are already routed must produce identical coordinates.
    2. Calling route_segment twice on ArrowSegment must produce identical in-place points.
    """
    random.seed(2026)
    connection_types = [
        ConnectionType.BORDER,
        ConnectionType.FUNCTION,
        ConnectionType.SPOT,
    ]
    sides = [PortSide.RIGHT, PortSide.BOTTOM, PortSide.LEFT, PortSide.TOP]

    for trial in range(1000):
        s1 = random.choice(sides)
        s2 = random.choice(sides)
        c1 = random.choice(connection_types)
        c2 = random.choice(connection_types)

        box_a = ActivityBox(
            id="a",
            node_number="1",
            name="A",
            bounds=FRectangle(
                random.uniform(0.0, 300.0),
                random.uniform(0.0, 300.0),
                random.uniform(50.0, 150.0),
                random.uniform(40.0, 100.0),
            ),
        )
        box_b = ActivityBox(
            id="b",
            node_number="2",
            name="B",
            bounds=FRectangle(
                random.uniform(350.0, 600.0),
                random.uniform(0.0, 300.0),
                random.uniform(50.0, 150.0),
                random.uniform(40.0, 100.0),
            ),
        )

        p_start = Port(
            side=s1,
            connection_type=c1,
            activity_id="a" if c1 == ConnectionType.FUNCTION else None,
        )
        p_end = Port(
            side=s2,
            connection_type=c2,
            activity_id="b" if c2 == ConnectionType.FUNCTION else None,
        )

        # 1. Test route_arrow endpoint idempotency
        r1 = route_arrow(
            p_start,
            p_end,
            start_box=box_a if c1 == ConnectionType.FUNCTION else None,
            end_box=box_b if c2 == ConnectionType.FUNCTION else None,
        )
        r2 = route_arrow(
            p_start,
            p_end,
            start_box=box_a if c1 == ConnectionType.FUNCTION else None,
            end_box=box_b if c2 == ConnectionType.FUNCTION else None,
            start_point=r1[0],
            end_point=r1[-1],
        )

        assert len(r1) == len(r2), f"Length mismatch on trial {trial}: {r1} vs {r2}"
        for pA, pB in zip(r1, r2):
            assert pA.is_close_to(pB, tol=1e-5), f"Point mismatch: {pA} vs {pB}"

        # 2. Test route_segment in-place idempotency
        seg = ArrowSegment(
            id=f"seg_{trial}",
            stream_id="str1",
            stream_name="Data",
            start_port=p_start,
            end_port=p_end,
        )
        pts1 = route_segment(
            seg,
            start_box=box_a if c1 == ConnectionType.FUNCTION else None,
            end_box=box_b if c2 == ConnectionType.FUNCTION else None,
        )
        pts2 = route_segment(
            seg,
            start_box=box_a if c1 == ConnectionType.FUNCTION else None,
            end_box=box_b if c2 == ConnectionType.FUNCTION else None,
        )
        assert pts1 == pts2
        assert seg.points == pts1


# ==============================================================================
# Challenge 3: Extreme Coordinates (+-10^6) and Degenerate Boxes
# ==============================================================================
def test_challenge_3_extreme_coordinates_and_degenerate_boxes() -> None:
    """Challenge 3: Verify numerical stability under +-10^6 coordinates and degenerate 0x0 boxes."""
    # 1. Massive coordinates +-1,000,000
    box_far_neg = ActivityBox(
        id="aneg",
        node_number="1",
        name="FarNeg",
        bounds=FRectangle(-1_000_000.0, -1_000_000.0, 500.0, 300.0),
    )
    box_far_pos = ActivityBox(
        id="apos",
        node_number="2",
        name="FarPos",
        bounds=FRectangle(1_000_000.0, 1_000_000.0, 500.0, 300.0),
    )

    for s1 in PortSide:
        for s2 in PortSide:
            p1 = Port(side=s1, connection_type=ConnectionType.FUNCTION, activity_id="aneg")
            p2 = Port(side=s2, connection_type=ConnectionType.FUNCTION, activity_id="apos")
            route = route_arrow(p1, p2, start_box=box_far_neg, end_box=box_far_pos)
            assert len(route) >= 2
            assert_is_manhattan(route)
            assert_no_redundant_collinear(route)

    # 2. Degenerate zero-size box (0 width, 0 height)
    box_zero = ActivityBox(
        id="azero",
        node_number="3",
        name="ZeroSize",
        bounds=FRectangle(100.0, 100.0, 0.0, 0.0),
    )
    box_normal = ActivityBox(
        id="anorm",
        node_number="4",
        name="Normal",
        bounds=FRectangle(300.0, 100.0, 100.0, 60.0),
    )
    p_zero = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="azero")
    p_norm = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="anorm")
    route_zero = route_arrow(p_zero, p_norm, start_box=box_zero, end_box=box_normal)
    assert len(route_zero) >= 2
    assert_is_manhattan(route_zero)


# ==============================================================================
# Challenge 4: Monotonic Redundant Collinear Pruning
# ==============================================================================
def test_challenge_4_collinear_monotonic_pruning() -> None:
    """Challenge 4: Invariant Check 3 (Collinear Pruning).

    Ensures that intermediate vertices along straight collinear horizontal or
    vertical runs are pruned while preserving directional inflection bends.
    """
    # 1. 20 consecutive collinear horizontal points
    pts_h = [Point(float(i * 10), 50.0) for i in range(20)]
    pruned_h = prune_collinear_points(pts_h)
    assert len(pruned_h) == 2
    assert pruned_h[0] == Point(0.0, 50.0)
    assert pruned_h[1] == Point(190.0, 50.0)

    # 2. 20 consecutive collinear vertical points (descending)
    pts_v = [Point(75.0, float(200 - i * 10)) for i in range(20)]
    pruned_v = prune_collinear_points(pts_v)
    assert len(pruned_v) == 2
    assert pruned_v[0] == Point(75.0, 200.0)
    assert pruned_v[1] == Point(75.0, 10.0)

    # 3. Polyline with intermediate collinear vertices on each leg of an S-bend
    s_bend = [
        Point(0.0, 0.0),
        Point(10.0, 0.0),  # collinear, prune
        Point(20.0, 0.0),  # collinear, prune
        Point(30.0, 0.0),  # turn 1
        Point(30.0, 15.0),  # collinear, prune
        Point(30.0, 30.0),  # turn 2
        Point(45.0, 30.0),  # collinear, prune
        Point(60.0, 30.0),  # endpoint
    ]
    pruned_s = prune_collinear_points(s_bend)
    assert len(pruned_s) == 4
    assert pruned_s == [
        Point(0.0, 0.0),
        Point(30.0, 0.0),
        Point(30.0, 30.0),
        Point(60.0, 30.0),
    ]
    assert_is_manhattan(pruned_s)
    assert_no_redundant_collinear(pruned_s)


# ==============================================================================
# Challenge 5: Standard Feedback Loop Perimeter Clearance
# ==============================================================================
def test_challenge_5_standard_feedback_loop_clearance() -> None:
    """Challenge 5: Verify 6-point perimeter feedback loop clearance in standard layout."""
    box_downstream = ActivityBox(
        id="a2",
        node_number="2",
        name="Downstream",
        bounds=FRectangle(400.0, 100.0, 120.0, 80.0),  # right=520, bottom=180
    )
    box_upstream = ActivityBox(
        id="a1",
        node_number="1",
        name="Upstream",
        bounds=FRectangle(100.0, 100.0, 120.0, 80.0),  # left=100, bottom=180
    )
    p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="a2")
    p_in = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="a1")

    for clearance in [20.0, 35.0, 50.0]:
        route = route_arrow(
            p_out,
            p_in,
            start_box=box_downstream,
            end_box=box_upstream,
            feedback_clearance=clearance,
        )
        assert len(route) == 6
        assert_is_manhattan(route)
        assert_no_redundant_collinear(route)

        # Clearance check around right, bottom, left
        assert route[1].x >= 520.0 + clearance - 1e-4
        assert route[2].y >= 180.0 + clearance - 1e-4
        assert route[3].x <= 100.0 - clearance + 1e-4


# ==============================================================================
# Challenge 6 (Defect 1 Probe): Zero-Distance Ports Consecutive Duplicate Bug
# ==============================================================================
@pytest.mark.xfail(
    reason="Defect 1: prune_collinear_points early returns when len(points) <= 2, "
    "failing to deduplicate consecutive identical points [P, P]. "
    "Violates Invariant 3 ('no consecutive identical points exist').",
    strict=True,
)
def test_challenge_6_zero_distance_and_duplicate_vertex_bug_probe() -> None:
    """Challenge 6: Invariant Check 3 - No consecutive identical points.

    DISCOVERED BUG:
    In slop_ramus/core/router.py line 33:
        if len(points) <= 2:
            return [Point(p.x, p.y, p.x_ordinate_id, p.y_ordinate_id) for p in points]

    Because prune_collinear_points early returns when len(points) <= 2 before deduplicating,
    a 2-element polyline [P, P] with identical points is NEVER deduplicated!
    However, a 3-element polyline [P, P, P] is deduplicated to [P].
    This bug causes route_arrow to return [P, P] whenever start_point == end_point or
    when unpositioned BORDER ports share the same default coordinate.
    """
    # Probe 1: Direct unit check on prune_collinear_points with identical vertices
    p_ident = Point(42.0, 42.0)
    pruned_two = prune_collinear_points([p_ident, p_ident])
    # Must have no consecutive identical points (deduplicated to 1 point)
    assert len(pruned_two) == 1, (
        f"prune_collinear_points failed to deduplicate [P, P]: got {pruned_two}"
    )

    # Probe 2: route_arrow with explicit zero-distance endpoints
    port_start = Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT)
    port_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT)
    route_zero = route_arrow(
        port_start,
        port_end,
        start_point=Point(100.0, 100.0),
        end_point=Point(100.0, 100.0),
    )
    for i in range(len(route_zero) - 1):
        assert not route_zero[i].is_close_to(route_zero[i + 1]), (
            f"Consecutive identical points in route_zero: {route_zero}"
        )

    # Probe 3: route_arrow between BORDER ports on the same side without explicit points
    port_b1 = Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)
    port_b2 = Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)
    route_border = route_arrow(port_b1, port_b2)
    for i in range(len(route_border) - 1):
        assert not route_border[i].is_close_to(route_border[i + 1]), (
            f"Consecutive identical points in border route: {route_border}"
        )


# ==============================================================================
# Challenge 7 (Defect 2 Probe): Feedback Loop Envelope Clearance Bug
# ==============================================================================
@pytest.mark.xfail(
    reason="Defect 2: _route_ff uses p2.x - C instead of min(left, p2.x) - C, "
    "failing to clear the union bounding envelope by >= 20px when Box A spans left "
    "of Box B or obstacles exist to the left of Box B. "
    "Violates Invariant 2 ('feedback loops bypass box envelopes with >= 20px clearance').",
    strict=True,
)
def test_challenge_7_feedback_loop_envelope_clearance_bug_probe() -> None:
    """Challenge 7: Invariant Check 2 - Feedback loop bypass >= 20px envelope clearance.

    DISCOVERED BUG:
    In slop_ramus/core/router.py lines 360-366 (_route_ff):
        left = min(b_a.left, b_b.left)
        if obstacles:
            for obs in obstacles:
                left = min(left, obs.left)
        ...
        return [
            Point(p1.x, p1.y),
            Point(right + C, p1.y),
            Point(right + C, bottom + C),
            Point(p2.x - C, bottom + C),   # BUG: uses p2.x - C instead of left - C
            Point(p2.x - C, p2.y),        # BUG: uses p2.x - C instead of left - C
            Point(p2.x, p2.y),
        ]

    When Box A is wider / overlaps Box B to the left, or when an obstacle is located
    to the left of Box B (obs.left < b_b.left), p2.x - C does NOT clear the envelope.
    Points 3 and 4 cut directly through Box A or through the obstacle!
    """
    clearance = 20.0

    # Probe 1: Obstacle located to the left of upstream Box B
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
        bounds=FRectangle(150.0, 100.0, 100.0, 60.0),
    )
    # Obstacle spanning x: 50.0 -> 140.0
    obs_left = FRectangle(50.0, 80.0, 90.0, 100.0)

    p_a = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="a2")
    p_b = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="a1")

    route_obs = route_arrow(
        p_a,
        p_b,
        start_box=box_a,
        end_box=box_b,
        obstacles=[obs_left],
        feedback_clearance=clearance,
    )

    envelope_left = min(box_a.bounds.left, box_b.bounds.left, obs_left.left)  # 50.0
    # Must clear obstacle on left by >= clearance (20.0 px), meaning x <= 50.0 - 20.0 = 30.0
    assert route_obs[3].x <= envelope_left - clearance + 1e-4, (
        f"Feedback loop failed left envelope clearance with obstacle: "
        f"route[3].x = {route_obs[3].x}, required <= {envelope_left - clearance}"
    )

    # Probe 2: Box A spans further left than Box B (overlapping / wide Box A)
    box_wide_a = ActivityBox(
        id="a_wide",
        node_number="1",
        name="WideA",
        bounds=FRectangle(0.0, 100.0, 500.0, 200.0),  # left=0, right=500, bottom=300
    )
    box_inner_b = ActivityBox(
        id="b_inner",
        node_number="2",
        name="InnerB",
        bounds=FRectangle(200.0, 120.0, 100.0, 60.0),  # left=200, right=300, bottom=180
    )
    p_wide = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="a_wide")
    p_inner = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b_inner")

    route_wide = route_arrow(
        p_wide,
        p_inner,
        start_box=box_wide_a,
        end_box=box_inner_b,
        feedback_clearance=clearance,
    )
    union_left = min(box_wide_a.bounds.left, box_inner_b.bounds.left)  # 0.0
    assert route_wide[3].x <= union_left - clearance + 1e-4, (
        f"Feedback loop failed envelope clearance with wide Box A: "
        f"route[3].x = {route_wide[3].x}, required <= {union_left - clearance}"
    )


# ==============================================================================
# Standalone CLI Runner for Direct Empirical Verification
# ==============================================================================
if __name__ == "__main__":
    print("=" * 80)
    print("SLOP_RAMUS EMPIRICAL ADVERSARIAL CHALLENGER SUITE: MILESTONE 2 (ROUTER)")
    print("=" * 80)

    print("\n[RUNNING] Challenge 1: 1200+ Combinatorial/Random Topologies & Zero Diagonals...")
    test_challenge_1_1000_combinatorial_random_topologies_manhattan()
    print("✓ PASSED: 100% of 1200 random topologies are strictly Manhattan orthogonal (0 diagonals).")

    print("\n[RUNNING] Challenge 2: Routing Idempotency across 1000 Topologies...")
    test_challenge_2_routing_idempotency()
    print("✓ PASSED: Idempotency verified 100% across 1000 route_arrow and route_segment tests.")

    print("\n[RUNNING] Challenge 3: Extreme Coordinates (+-10^6) and Degenerate Boxes...")
    test_challenge_3_extreme_coordinates_and_degenerate_boxes()
    print("✓ PASSED: Numerical stability and Manhattan orthogonality hold at +-10^6 coords.")

    print("\n[RUNNING] Challenge 4: Monotonic Redundant Collinear Pruning...")
    test_challenge_4_collinear_monotonic_pruning()
    print("✓ PASSED: Monotonic collinear intermediate vertices correctly pruned.")

    print("\n[RUNNING] Challenge 5: Standard Feedback Loop Clearance...")
    test_challenge_5_standard_feedback_loop_clearance()
    print("✓ PASSED: Standard downstream-to-upstream feedback loops bypass with >= 20px clearance.")

    print("\n[PROBING] Challenge 6: Zero-Distance Ports Consecutive Duplicate Bug...")
    try:
        test_challenge_6_zero_distance_and_duplicate_vertex_bug_probe()
        print("✓ PASSED (Unexpected: bug was not detected!)")
    except AssertionError as e:
        print(f"✗ BUG CONFIRMED EMPIRICALLY: {e}")

    print("\n[PROBING] Challenge 7: Feedback Loop Left Envelope Clearance Bug...")
    try:
        test_challenge_7_feedback_loop_envelope_clearance_bug_probe()
        print("✓ PASSED (Unexpected: bug was not detected!)")
    except AssertionError as e:
        print(f"✗ BUG CONFIRMED EMPIRICALLY: {e}")

    print("\n" + "=" * 80)
    print("EMPIRICAL ADVERSARIAL SUITE EXECUTION COMPLETE.")
    print("=" * 80)
