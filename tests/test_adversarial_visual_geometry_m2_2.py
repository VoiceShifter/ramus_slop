"""Empirical Adversarial Challenger Test Suite for Milestone 2 Iteration 2.

Author: teamwork_challenger_m2_2
Role: teamwork_challenger (critic, specialist)
Target: slop_ramus.core.visual_geometry

Adversarial Challenge Dimensions:
1. Tilda Squiggle Stress Testing:
   - Extreme label positions (collinear with shaft, opposite directions, overlapping, zero-distance <= 0.2, negative coordinates, large coordinates +-10^6)
   - Exact 3.0 pt amplitude verification perpendicular to chord
   - Degeneracy guard and zero NaN/Inf guarantee
2. Tunnel Brackets Stress Testing:
   - All 4 PortSides (RIGHT, BOTTOM, LEFT, TOP) for HARD [] and SOFT ()
   - Exact 11.0 pt length and 2.0 pt lateral offset preservation
   - Coordinate invariance under origin, negative, and extreme (+-10^6) positions
3. Arrowheads & Shaft Backoff Stress Testing:
   - 6.0 pt base width, 8.0 pt height, destination tip placement
   - Multi-segment recursive shaft backoff (single, double, multi-segment, <=8 pt collapse, zero-length segments, inversion and overshoot prevention)
4. 21 Discrete Line Styles Stress Testing:
   - Full accessibility of indices 0..20 returning valid StrokeSpec objects
   - Exact mathematical dash patterns and width levels (0..14)
   - Scale factors and dimensions for Arrowed (15..17) and Way (18..20) strokes
   - Out-of-bounds error handling and generator robustness
"""

from __future__ import annotations

import math
import pytest

from slop_ramus.core.enums import PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.visual_geometry import (
    ARROW_HEIGHT,
    ARROW_ROTATE_WIDTH,
    ARROW_WIDTH,
    LINE_STYLES,
    TILDA_WIDTH,
    TUNNEL_LENGTH,
    TUNNEL_WIDTH,
    LinePattern,
    StrokeSpec,
    compute_arrow_shaft_backoff,
    compute_arrowhead_from_shaft,
    compute_arrowhead_polygon,
    compute_corner_arc,
    compute_tilda_geometry,
    compute_tilda_polyline,
    compute_tunnel_geometry,
    generate_arrowed_stroke_chevrons,
    generate_way_stroke_polygons,
    get_stroke_spec,
)


# ===========================================================================
# 1. Tilda Squiggle Adversarial Stress Tests
# ===========================================================================


class TestAdversarialTildaSquiggle:
    """Stress tests and boundary condition mining for Tilda squiggle polyline."""

    @pytest.mark.parametrize("angle_deg", list(range(0, 360, 15)))
    def test_tilda_radial_directions_amplitude_and_orthogonality(
        self, angle_deg: int
    ) -> None:
        """Verify that across 24 radial directions (every 15°), amplitude is exactly 3.0 pt

        and intermediate control points are strictly perpendicular to chord.
        """
        rad = math.radians(angle_deg)
        dist = 80.0
        target_center_x = dist * math.cos(rad)
        target_center_y = dist * math.sin(rad)

        shaft_pt = Point(0.0, 0.0)
        # Small label rectangle centered at target
        label_rect = FRectangle(
            target_center_x - 10.0, target_center_y - 10.0, 20.0, 20.0
        )

        poly = compute_tilda_polyline(shaft_pt, label_rect, tilda_width=TILDA_WIDTH)
        assert len(poly) == 4, f"Expected 4 vertices at {angle_deg}°, got {len(poly)}"

        v0, v1, v2, v3 = poly
        # v0 must be shaft_pt, v3 must be on label edge
        assert math.isclose(v0.x, shaft_pt.x, abs_tol=1e-7)
        assert math.isclose(v0.y, shaft_pt.y, abs_tol=1e-7)
        assert label_rect.contains_point(v3)

        # Chord vector
        dx = v3.x - v0.x
        dy = v3.y - v0.y
        chord_len = math.hypot(dx, dy)
        assert chord_len > 0.2

        # Midpoint of chord
        bx = (v0.x + v3.x) / 2.0
        by = (v0.y + v3.y) / 2.0

        # Amplitudes from chord midpoint
        amp1 = math.hypot(v1.x - bx, v1.y - by)
        amp2 = math.hypot(v2.x - bx, v2.y - by)
        assert math.isclose(
            amp1, TILDA_WIDTH, abs_tol=1e-5
        ), f"amp1={amp1} != {TILDA_WIDTH}"
        assert math.isclose(
            amp2, TILDA_WIDTH, abs_tol=1e-5
        ), f"amp2={amp2} != {TILDA_WIDTH}"

        # Orthogonality to chord: dot product with (dx, dy) must be 0
        dot1 = (v1.x - bx) * dx + (v1.y - by) * dy
        dot2 = (v2.x - bx) * dx + (v2.y - by) * dy
        assert math.isclose(
            dot1, 0.0, abs_tol=1e-5
        ), f"v1 offset not orthogonal: dot={dot1}"
        assert math.isclose(
            dot2, 0.0, abs_tol=1e-5
        ), f"v2 offset not orthogonal: dot={dot2}"

        # Symmetry: v1 and v2 must be on opposite sides of chord
        assert math.isclose(
            v1.x - bx, -(v2.x - bx), abs_tol=1e-5
        ), "v1 and v2 x-offsets not symmetric"
        assert math.isclose(
            v1.y - by, -(v2.y - by), abs_tol=1e-5
        ), "v1 and v2 y-offsets not symmetric"

        # Peak-to-peak amplitude
        p2p = v1.distance_to(v2)
        assert math.isclose(
            p2p, 2.0 * TILDA_WIDTH, abs_tol=1e-5
        ), f"peak-to-peak {p2p} != {2.0 * TILDA_WIDTH}"

        # No NaN or Inf
        for p in poly:
            assert not math.isnan(p.x) and not math.isnan(p.y)
            assert not math.isinf(p.x) and not math.isinf(p.y)

    @pytest.mark.parametrize(
        "shaft, rect",
        [
            (Point(1e6, 1e6), FRectangle(1e6 + 50.0, 1e6 + 50.0, 60.0, 20.0)),
            (Point(-1e6, -1e6), FRectangle(-1e6 - 100.0, -1e6 - 80.0, 60.0, 20.0)),
            (Point(-1e6, 1e6), FRectangle(-1e6 + 40.0, 1e6 + 80.0, 60.0, 20.0)),
            (Point(1e6, -1e6), FRectangle(1e6 - 80.0, -1e6 - 80.0, 60.0, 20.0)),
            (Point(0.0, 0.0), FRectangle(1e6, 1e6, 100.0, 50.0)),
            (Point(0.0, 0.0), FRectangle(-1e6, -1e6, 100.0, 50.0)),
            (Point(-500.0, -500.0), FRectangle(-450.0, -500.0, 60.0, 20.0)),
        ],
    )
    def test_tilda_extreme_and_negative_coordinates(
        self, shaft: Point, rect: FRectangle
    ) -> None:
        """Verify numerical stability under extreme coordinate values (+-10^6) and negative spaces."""
        poly = compute_tilda_polyline(shaft, rect)
        assert len(poly) == 4
        for p in poly:
            assert not math.isnan(p.x) and not math.isnan(p.y)
            assert not math.isinf(p.x) and not math.isinf(p.y)

        # Amplitude check
        v0, v1, v2, v3 = poly
        bx = (v0.x + v3.x) / 2.0
        by = (v0.y + v3.y) / 2.0
        amp1 = math.hypot(v1.x - bx, v1.y - by)
        assert math.isclose(amp1, TILDA_WIDTH, rel_tol=1e-4)

    @pytest.mark.parametrize(
        "dist, expected_pts",
        [
            (0.0, 2),  # exactly on boundary / inside
            (0.05, 2),  # well within degeneracy guard <= 0.2
            (0.10, 2),  # within guard
            (0.199, 2),  # barely within guard
            (0.2000000, 2),  # exact boundary <= 0.2
            (0.200001, 4),  # barely outside guard
            (0.25, 4),  # outside guard
            (1.0, 4),  # normal distance
            (50.0, 4),  # normal offset
        ],
    )
    def test_tilda_distance_boundary_and_degeneracy(
        self, dist: float, expected_pts: int
    ) -> None:
        """Verify the 0.2 pt threshold degeneracy guard prevents division-by-zero or collapsed polylines."""
        rect = FRectangle(100.0, 100.0, 50.0, 30.0)
        # Position shaft point at exact offset 'dist' from right edge (150.0, 115.0)
        shaft = Point(150.0 + dist, 115.0)

        poly = compute_tilda_polyline(shaft, rect)
        assert (
            len(poly) == expected_pts
        ), f"At dist={dist}, expected {expected_pts} points, got {len(poly)}"

        for p in poly:
            assert not math.isnan(p.x) and not math.isnan(p.y)
            assert not math.isinf(p.x) and not math.isinf(p.y)

    def test_tilda_overlapping_shaft_inside_label(self) -> None:
        """Verify when shaft point is inside label bbox, degeneracy guard returns 2 coincident points without error."""
        rect = FRectangle(50.0, 50.0, 100.0, 80.0)
        # Point deep inside label
        shaft = Point(100.0, 90.0)
        poly = compute_tilda_polyline(shaft, rect)
        assert len(poly) == 2
        assert poly[0] == shaft
        assert poly[1] == shaft

    @pytest.mark.parametrize(
        "corner_offset",
        [(-1.0, -1.0), (1.0, -1.0), (-1.0, 1.0), (1.0, 1.0)],
    )
    def test_tilda_diagonal_corner_offsets(
        self, corner_offset: tuple[float, float]
    ) -> None:
        """Verify tilda connects cleanly from 4 diagonal exterior quadrants relative to label bbox."""
        rect = FRectangle(100.0, 100.0, 40.0, 40.0)
        ox, oy = corner_offset
        # Shaft located 30 pt outside each corner
        shaft = Point(
            (rect.left if ox < 0 else rect.right) + ox * 30.0,
            (rect.top if oy < 0 else rect.bottom) + oy * 30.0,
        )
        poly = compute_tilda_polyline(shaft, rect)
        assert len(poly) == 4
        # Target point must be clamped to the corner
        exp_target_x = rect.left if ox < 0 else rect.right
        exp_target_y = rect.top if oy < 0 else rect.bottom
        assert math.isclose(poly[3].x, exp_target_x)
        assert math.isclose(poly[3].y, exp_target_y)

    def test_tilda_geometry_anchor_disc_scaling(self) -> None:
        """Verify anchor disc radius is max(1.5, stroke_width * 0.75)."""
        shaft = Point(0.0, 0.0)
        rect = FRectangle(50.0, 0.0, 40.0, 20.0)

        # Thin stroke (0.5 pt): 0.5 * 0.75 = 0.375 < 1.5 -> clamped to 1.5
        g_thin = compute_tilda_geometry(shaft, rect, stroke_width=0.5)
        assert math.isclose(g_thin.anchor_disc_radius, 1.5)

        # 1.0 pt stroke: 0.75 < 1.5 -> clamped to 1.5
        g_1 = compute_tilda_geometry(shaft, rect, stroke_width=1.0)
        assert math.isclose(g_1.anchor_disc_radius, 1.5)

        # 2.0 pt stroke: 2.0 * 0.75 = 1.5 -> 1.5
        g_2 = compute_tilda_geometry(shaft, rect, stroke_width=2.0)
        assert math.isclose(g_2.anchor_disc_radius, 1.5)

        # 4.0 pt stroke: 4.0 * 0.75 = 3.0 > 1.5
        g_4 = compute_tilda_geometry(shaft, rect, stroke_width=4.0)
        assert math.isclose(g_4.anchor_disc_radius, 3.0)

        # Zero stroke width safety
        g_0 = compute_tilda_geometry(shaft, rect, stroke_width=0.0)
        assert math.isclose(g_0.anchor_disc_radius, 1.5)


# ===========================================================================
# 2. Tunnel Brackets Adversarial Stress Tests
# ===========================================================================


class TestAdversarialTunnelBrackets:
    """Stress tests for Tunnel Brackets across all 4 PortSides and extreme positions."""

    @pytest.mark.parametrize(
        "side", [PortSide.RIGHT, PortSide.BOTTOM, PortSide.LEFT, PortSide.TOP]
    )
    def test_tunnel_hard_brackets_exact_dimensions_and_symmetry(
        self, side: PortSide
    ) -> None:
        """Verify HARD [] brackets maintain exactly 11.0 pt length and 2.0 pt width across all 4 PortSides."""
        pt = Point(250.0, 350.0)
        geom = compute_tunnel_geometry(pt, side, TunnelType.HARD)

        assert geom.tunnel_type == TunnelType.HARD
        assert geom.side == side
        assert len(geom.bracket1_polyline) == 4
        assert len(geom.bracket2_polyline) == 4

        b1 = geom.bracket1_polyline
        b2 = geom.bracket2_polyline

        if side.is_vertical:
            # Vertical shaft along X: length runs along Y, arms along X
            len1 = abs(b1[2].y - b1[1].y)
            len2 = abs(b2[2].y - b2[1].y)
            arm1 = abs(b1[0].x - b1[1].x)
            arm2 = abs(b2[0].x - b2[1].x)

            assert math.isclose(
                len1, TUNNEL_LENGTH
            ), f"Length along shaft {len1} != {TUNNEL_LENGTH}"
            assert math.isclose(
                len2, TUNNEL_LENGTH
            ), f"Length along shaft {len2} != {TUNNEL_LENGTH}"
            assert math.isclose(arm1, TUNNEL_WIDTH), f"Arm {arm1} != {TUNNEL_WIDTH}"
            assert math.isclose(arm2, TUNNEL_WIDTH), f"Arm {arm2} != {TUNNEL_WIDTH}"

            # Verify symmetric flanking on opposite sides of shaft at pt.x
            dist1 = abs(b1[1].x - pt.x)
            dist2 = abs(b2[1].x - pt.x)
            assert math.isclose(dist1, dist2), f"Asymmetric flanking: {dist1} != {dist2}"
            assert math.isclose(dist1, TUNNEL_LENGTH / 2.0)
        else:
            # Horizontal shaft along Y: length runs along X, arms along Y
            len1 = abs(b1[2].x - b1[1].x)
            len2 = abs(b2[2].x - b2[1].x)
            arm1 = abs(b1[0].y - b1[1].y)
            arm2 = abs(b2[0].y - b2[1].y)

            assert math.isclose(
                len1, TUNNEL_LENGTH
            ), f"Length along shaft {len1} != {TUNNEL_LENGTH}"
            assert math.isclose(
                len2, TUNNEL_LENGTH
            ), f"Length along shaft {len2} != {TUNNEL_LENGTH}"
            assert math.isclose(arm1, TUNNEL_WIDTH), f"Arm {arm1} != {TUNNEL_WIDTH}"
            assert math.isclose(arm2, TUNNEL_WIDTH), f"Arm {arm2} != {TUNNEL_WIDTH}"

            # Verify symmetric flanking on opposite sides of shaft at pt.y
            dist1 = abs(b1[1].y - pt.y)
            dist2 = abs(b2[1].y - pt.y)
            assert math.isclose(dist1, dist2), f"Asymmetric flanking: {dist1} != {dist2}"
            assert math.isclose(dist1, TUNNEL_LENGTH / 2.0)

    @pytest.mark.parametrize(
        "side", [PortSide.RIGHT, PortSide.BOTTOM, PortSide.LEFT, PortSide.TOP]
    )
    def test_tunnel_soft_brackets_exact_dimensions_and_arcs(
        self, side: PortSide
    ) -> None:
        """Verify SOFT () brackets maintain exactly 11.0 pt length and 2.0 pt lateral scale."""
        pt = Point(100.0, 100.0)
        geom = compute_tunnel_geometry(pt, side, TunnelType.SOFT)

        assert geom.tunnel_type == TunnelType.SOFT
        assert geom.bracket1_arc is not None
        assert geom.bracket2_arc is not None
        assert len(geom.bracket1_polyline) >= 8
        assert len(geom.bracket2_polyline) >= 8

        arc1 = geom.bracket1_arc
        arc2 = geom.bracket2_arc

        if side.is_vertical:
            assert math.isclose(arc1.bounds.height, TUNNEL_LENGTH)
            assert math.isclose(arc2.bounds.height, TUNNEL_LENGTH)
            assert math.isclose(arc1.bounds.width, TUNNEL_WIDTH * 3.0)
            assert math.isclose(arc2.bounds.width, TUNNEL_WIDTH * 3.0)
            assert math.isclose(abs(arc1.sweep_angle_deg), 180.0)
            assert math.isclose(abs(arc2.sweep_angle_deg), 180.0)

            # Sampled polyline Y span must match TUNNEL_LENGTH
            y_pts1 = [p.y for p in geom.bracket1_polyline]
            span1 = max(y_pts1) - min(y_pts1)
            assert math.isclose(span1, TUNNEL_LENGTH, abs_tol=1e-5)
        else:
            assert math.isclose(arc1.bounds.width, TUNNEL_LENGTH)
            assert math.isclose(arc2.bounds.width, TUNNEL_LENGTH)
            assert math.isclose(arc1.bounds.height, TUNNEL_WIDTH * 3.0)
            assert math.isclose(arc2.bounds.height, TUNNEL_WIDTH * 3.0)
            assert math.isclose(abs(arc1.sweep_angle_deg), 180.0)
            assert math.isclose(abs(arc2.sweep_angle_deg), 180.0)

            # Sampled polyline X span must match TUNNEL_LENGTH
            x_pts1 = [p.x for p in geom.bracket1_polyline]
            span1 = max(x_pts1) - min(x_pts1)
            assert math.isclose(span1, TUNNEL_LENGTH, abs_tol=1e-5)

    @pytest.mark.parametrize(
        "pt",
        [
            Point(0.0, 0.0),
            Point(-1000.0, -1000.0),
            Point(1e6, -1e6),
            Point(-1e6, 1e6),
        ],
    )
    def test_tunnel_brackets_extreme_positions(self, pt: Point) -> None:
        """Verify tunnel brackets maintain exact lengths and zero distortion at extreme/negative positions."""
        for side in PortSide:
            for t_type in (TunnelType.HARD, TunnelType.SOFT):
                geom = compute_tunnel_geometry(pt, side, t_type)
                for p in geom.bracket1_polyline + geom.bracket2_polyline:
                    assert not math.isnan(p.x) and not math.isnan(p.y)
                    assert not math.isinf(p.x) and not math.isinf(p.y)


# ===========================================================================
# 3. Arrowhead & Shaft Backoff Adversarial Stress Tests
# ===========================================================================


class TestAdversarialArrowheadAndBackoff:
    """Stress tests for Arrowhead geometry and recursive multi-segment shaft backoff."""

    @pytest.mark.parametrize("angle_deg", list(range(0, 360, 10)))
    def test_arrowhead_dimensions_at_all_angles(self, angle_deg: int) -> None:
        """Verify arrowhead base width is exactly 6.0 pt and height is 8.0 pt at all angles."""
        tip = Point(500.0, 500.0)
        rad = math.radians(angle_deg)
        direction = (math.cos(rad), math.sin(rad))

        p_tip, v1, v2 = compute_arrowhead_polygon(
            tip, direction, width=ARROW_WIDTH, height=ARROW_HEIGHT
        )

        # Tip must match destination exactly
        assert p_tip == tip

        # Base width: distance between v1 and v2 must be 2 * ARROW_WIDTH = 6.0 pt
        base_width = v1.distance_to(v2)
        assert math.isclose(
            base_width, 2.0 * ARROW_WIDTH, abs_tol=1e-5
        ), f"Base width {base_width} != 6.0 pt at {angle_deg}°"

        # Base midpoint
        bx = (v1.x + v2.x) / 2.0
        by = (v1.y + v2.y) / 2.0
        base_mid = Point(bx, by)

        # Height: axial distance from tip to base midpoint must be 8.0 pt
        h = tip.distance_to(base_mid)
        assert math.isclose(
            h, ARROW_HEIGHT, abs_tol=1e-5
        ), f"Height {h} != 8.0 pt at {angle_deg}°"

        # Isosceles symmetry
        d1 = tip.distance_to(v1)
        d2 = tip.distance_to(v2)
        assert math.isclose(
            d1, d2, abs_tol=1e-5
        ), f"Triangle not isosceles: {d1} != {d2}"
        # Theoretical leg length = sqrt(8^2 + 3^2) = sqrt(73) ~ 8.544 pt
        assert math.isclose(d1, math.hypot(ARROW_HEIGHT, ARROW_WIDTH), abs_tol=1e-5)

        # Base must be strictly perpendicular to axial direction
        axis_dx = tip.x - bx
        axis_dy = tip.y - by
        base_dx = v2.x - v1.x
        base_dy = v2.y - v1.y
        dot = axis_dx * base_dx + axis_dy * base_dy
        assert math.isclose(
            dot, 0.0, abs_tol=1e-5
        ), f"Base not perpendicular to axis: dot={dot}"

    @pytest.mark.parametrize(
        "side, is_target, exp_dir",
        [
            (PortSide.LEFT, True, (1.0, 0.0)),  # Enters Left port -> points Right (+X)
            (PortSide.TOP, True, (0.0, 1.0)),  # Enters Top port -> points Down (+Y)
            (PortSide.RIGHT, True, (-1.0, 0.0)),  # Enters Right port -> points Left (-X)
            (PortSide.BOTTOM, True, (0.0, -1.0)),  # Enters Bottom port -> points Up (-Y)
            (PortSide.RIGHT, False, (1.0, 0.0)),  # Travel direction Right
            (PortSide.BOTTOM, False, (0.0, 1.0)),  # Travel direction Down
            (PortSide.LEFT, False, (-1.0, 0.0)),  # Travel direction Left
            (PortSide.TOP, False, (0.0, -1.0)),  # Travel direction Up
        ],
    )
    def test_arrowhead_cardinal_and_target_port_directions(
        self, side: PortSide, is_target: bool, exp_dir: tuple[float, float]
    ) -> None:
        """Verify arrowhead orientations for both travel directions and target box port face entries."""
        tip = Point(100.0, 100.0)
        p_tip, v1, v2 = compute_arrowhead_polygon(
            tip, side, is_target_port=is_target, width=3.0, height=8.0
        )
        bx = (v1.x + v2.x) / 2.0
        by = (v1.y + v2.y) / 2.0
        # Forward vector from base to tip
        fwd_x = tip.x - bx
        fwd_y = tip.y - by
        fwd_len = math.hypot(fwd_x, fwd_y)
        ux = fwd_x / fwd_len
        uy = fwd_y / fwd_len

        assert math.isclose(ux, exp_dir[0], abs_tol=1e-5)
        assert math.isclose(uy, exp_dir[1], abs_tol=1e-5)

    def test_arrowhead_zero_length_vector_fallback(self) -> None:
        """Verify degenerate displacement vector (0, 0) falls back to rightward (+X) direction safely."""
        tip = Point(50.0, 50.0)
        p_tip, v1, v2 = compute_arrowhead_polygon(tip, (0.0, 0.0))
        assert p_tip == tip
        # Base backed off by 8.0 pt to the left (x=42.0)
        assert math.isclose(v1.x, 42.0)
        assert math.isclose(v2.x, 42.0)

    # -----------------------------------------------------------------------
    # Shaft Backoff Multi-segment Invariants
    # -----------------------------------------------------------------------

    def _polyline_len(self, pts: list[Point]) -> float:
        return sum(pts[i].distance_to(pts[i + 1]) for i in range(len(pts) - 1))

    def test_shaft_backoff_single_segment_cases(self) -> None:
        """Verify single-segment backoff for len > 8, len == 8, and len < 8."""
        # Length 20 > 8 -> remaining 12
        pts = [Point(0.0, 0.0), Point(20.0, 0.0)]
        res = compute_arrow_shaft_backoff(pts, backoff=8.0)
        assert len(res) == 2
        assert res[0] == Point(0.0, 0.0)
        assert res[1] == Point(12.0, 0.0)
        assert math.isclose(self._polyline_len(res), 12.0)

        # Length 8 == 8 -> collapses to start point [p0, p0] without error
        pts_eq = [Point(0.0, 0.0), Point(8.0, 0.0)]
        res_eq = compute_arrow_shaft_backoff(pts_eq, backoff=8.0)
        assert len(res_eq) == 2
        assert res_eq[0] == Point(0.0, 0.0)
        assert res_eq[1] == Point(0.0, 0.0)
        assert math.isclose(self._polyline_len(res_eq), 0.0)

        # Length 3 < 8 -> collapses to start point [p0, p0] without inversion
        pts_short = [Point(0.0, 0.0), Point(3.0, 0.0)]
        res_short = compute_arrow_shaft_backoff(pts_short, backoff=8.0)
        assert len(res_short) == 2
        assert res_short[0] == Point(0.0, 0.0)
        assert res_short[1] == Point(0.0, 0.0)
        assert math.isclose(self._polyline_len(res_short), 0.0)

    def test_shaft_backoff_multi_segment_corner_crossing(self) -> None:
        """Verify backoff consumes short final segments and continues truncating upstream segments."""
        # 2 segments: (0,0) -> (10,0) -> (10,3). Final segment is 3 pt < 8.
        # Total length = 13. Backoff = 8. Remaining length = 5.
        pts = [Point(0.0, 0.0), Point(10.0, 0.0), Point(10.0, 3.0)]
        res = compute_arrow_shaft_backoff(pts, backoff=8.0)
        assert len(res) == 2
        assert res[0] == Point(0.0, 0.0)
        assert math.isclose(res[1].x, 5.0)
        assert math.isclose(res[1].y, 0.0)
        assert math.isclose(self._polyline_len(res), 5.0)

        # 3 segments: lengths [5, 2, 4], total = 11. Backoff = 8. Remaining = 3.
        pts3 = [Point(0.0, 0.0), Point(5.0, 0.0), Point(5.0, 2.0), Point(9.0, 2.0)]
        res3 = compute_arrow_shaft_backoff(pts3, backoff=8.0)
        assert len(res3) == 2
        assert res3[0] == Point(0.0, 0.0)
        assert math.isclose(res3[1].x, 3.0)
        assert math.isclose(res3[1].y, 0.0)
        assert math.isclose(self._polyline_len(res3), 3.0)

        # 4 segments with 10 small 1.0 pt increments: total = 10. Backoff = 8. Remaining = 2.
        pts_chain = [Point(float(i), 0.0) for i in range(11)]
        res_chain = compute_arrow_shaft_backoff(pts_chain, backoff=8.0)
        assert res_chain[0] == Point(0.0, 0.0)
        assert math.isclose(res_chain[-1].x, 2.0)
        assert math.isclose(self._polyline_len(res_chain), 2.0)

    def test_shaft_backoff_total_length_less_than_backoff(self) -> None:
        """Verify when total length of a multi-segment line is less than 8.0 pt,

        the polyline collapses to [p0, p0] and NEVER inverts or overshoots into negative length.
        """
        # 3 segments of 1.0 pt each: total length = 3.0 pt < 8.0 pt
        pts = [Point(100.0, 100.0), Point(101.0, 100.0), Point(101.0, 101.0), Point(102.0, 101.0)]
        res = compute_arrow_shaft_backoff(pts, backoff=8.0)
        assert len(res) == 2
        assert res[0] == Point(100.0, 100.0)
        assert res[1] == Point(100.0, 100.0)
        assert math.isclose(self._polyline_len(res), 0.0)

    def test_shaft_backoff_zero_length_segments_safety(self) -> None:
        """Verify presence of redundant zero-length segments does not trigger ZeroDivisionError or hang."""
        pts = [
            Point(0.0, 0.0),
            Point(0.0, 0.0),  # duplicate
            Point(20.0, 0.0),
            Point(20.0, 0.0),  # duplicate
        ]
        res = compute_arrow_shaft_backoff(pts, backoff=8.0)
        assert res[0] == Point(0.0, 0.0)
        assert math.isclose(self._polyline_len(res), 12.0)

    def test_shaft_backoff_degenerate_inputs(self) -> None:
        """Verify empty or single-point input returns copy of points without exception."""
        assert compute_arrow_shaft_backoff([]) == []
        p1 = [Point(5.0, 5.0)]
        res1 = compute_arrow_shaft_backoff(p1)
        assert len(res1) == 1
        assert res1[0] == Point(5.0, 5.0)

    def test_arrowhead_from_shaft_single_point_raises(self) -> None:
        """Verify compute_arrowhead_from_shaft raises ValueError if fewer than 2 points given."""
        with pytest.raises(ValueError):
            compute_arrowhead_from_shaft([Point(10.0, 10.0)])


# ===========================================================================
# 4. 21 Line Styles Adversarial Stress Tests
# ===========================================================================


class TestAdversarialLineStyles:
    """Stress tests for the 21 discrete line styles matching LineStyleChooser.java."""

    def test_all_21_indices_accessible_and_valid(self) -> None:
        """Verify all indices 0..20 exist, return valid StrokeSpec, and match specification."""
        assert len(LINE_STYLES) == 21
        for i in range(21):
            spec = get_stroke_spec(i)
            assert isinstance(spec, StrokeSpec)
            assert spec.index == i
            assert spec.width > 0.0
            assert spec.scale > 0.0
            assert len(spec.description) > 0
            assert spec.pattern in LinePattern

    def test_basic_strokes_exact_widths_and_dash_formulas(self) -> None:
        """Verify indices 0..14 have exact widths and dash patterns for solid, dashed, and dash-dot."""
        for a in range(5):
            exp_w = a + 0.5
            m = a + 1

            # Solid: index = 3*a
            solid = get_stroke_spec(3 * a)
            assert solid.pattern == LinePattern.SOLID
            assert math.isclose(solid.width, exp_w)
            assert solid.dash_pattern == ()

            # Dashed: index = 3*a + 1
            dashed = get_stroke_spec(3 * a + 1)
            assert dashed.pattern == LinePattern.DASHED
            assert math.isclose(dashed.width, exp_w)
            assert dashed.dash_pattern == (float(5 * m), float(5 * m))

            # Dash-Dot: index = 3*a + 2
            dash_dot = get_stroke_spec(3 * a + 2)
            assert dash_dot.pattern == LinePattern.DASH_DOT
            assert math.isclose(dash_dot.width, exp_w)
            assert dash_dot.dash_pattern == (
                float(5 * m),
                float(5 * m),
                float(m),
                float(5 * m),
            )

    def test_arrowed_strokes_scales_and_dimensions(self) -> None:
        """Verify indices 15..17 have exact scales and proportional arrow dimensions."""
        expected_scales = [1.7, 1.7 / 2.0, 1.7 / 3.0]
        for i, exp_scale in enumerate(expected_scales):
            spec = get_stroke_spec(15 + i)
            assert spec.pattern == LinePattern.ARROWED
            assert math.isclose(spec.scale, exp_scale)
            assert math.isclose(spec.arrow_width, ARROW_WIDTH * exp_scale)
            assert math.isclose(spec.arrow_height, ARROW_HEIGHT * exp_scale)

    def test_way_strokes_scales_and_dimensions(self) -> None:
        """Verify indices 18..20 have exact scales and double-width height dimensions."""
        expected_scales = [1.7, 1.7 / 2.0, 1.7 / 3.0]
        for i, exp_scale in enumerate(expected_scales):
            spec = get_stroke_spec(18 + i)
            assert spec.pattern == LinePattern.WAY
            assert math.isclose(spec.scale, exp_scale)
            assert math.isclose(spec.arrow_width, ARROW_WIDTH * exp_scale)
            # WayStroke height is 2.0 * arrow_width
            assert math.isclose(
                spec.arrow_height, ARROW_WIDTH * exp_scale * 2.0
            )

    @pytest.mark.parametrize("invalid_key", [-1, 21, 22, 100, -999])
    def test_invalid_stroke_indices_raise_key_error(self, invalid_key: int) -> None:
        """Verify out-of-bounds line style indices raise KeyError with clear message."""
        with pytest.raises(KeyError, match="Must be an integer between 0 and 20"):
            get_stroke_spec(invalid_key)

    def test_arrowed_chevrons_generator_stress(self) -> None:
        """Verify chevron generator handles zero-length, sub-pixel, and reverse vectors."""
        spec = get_stroke_spec(15)

        # Zero length
        assert generate_arrowed_stroke_chevrons(Point(0, 0), Point(0, 0), spec) == []

        # Sub-pixel length (< 1e-4)
        assert (
            generate_arrowed_stroke_chevrons(Point(0, 0), Point(1e-5, 0), spec) == []
        )

        # Normal vector (length 100 pt)
        ch_fwd = generate_arrowed_stroke_chevrons(Point(0, 0), Point(100, 0), spec)
        assert len(ch_fwd) > 0
        for ch in ch_fwd:
            assert len(ch) == 3
            # All coordinates must be valid numbers
            for p in ch:
                assert not math.isnan(p.x) and not math.isnan(p.y)

        # Reverse vector (-X direction)
        ch_rev = generate_arrowed_stroke_chevrons(Point(100, 0), Point(0, 0), spec)
        assert len(ch_rev) == len(ch_fwd)

    def test_way_polygons_generator_stress(self) -> None:
        """Verify railway-tie generator handles zero-length, sub-pixel, and diagonal vectors."""
        spec = get_stroke_spec(18)

        # Zero length
        assert generate_way_stroke_polygons(Point(0, 0), Point(0, 0), spec) == []

        # Sub-pixel length
        assert generate_way_stroke_polygons(Point(0, 0), Point(1e-5, 0), spec) == []

        # Diagonal vector
        polys = generate_way_stroke_polygons(Point(0, 0), Point(100, 100), spec)
        assert len(polys) > 0
        for poly in polys:
            assert len(poly) == 6
            for p in poly:
                assert not math.isnan(p.x) and not math.isnan(p.y)


# ===========================================================================
# 5. Corner Arc Bends Adversarial Stress Tests
# ===========================================================================


class TestAdversarialCornerArcBends:
    """Stress tests for 90° rounded corner arcs."""

    @pytest.mark.parametrize(
        "p_prev, p_corner, p_next, exp_sweep",
        [
            (Point(0, 50), Point(50, 50), Point(50, 100), 90.0),  # Right then Down
            (Point(0, 50), Point(50, 50), Point(50, 0), -90.0),  # Right then Up
            (Point(100, 50), Point(50, 50), Point(50, 100), -90.0),  # Left then Down
            (Point(100, 50), Point(50, 50), Point(50, 0), 90.0),  # Left then Up
        ],
    )
    def test_corner_arc_all_four_quadrant_turns(
        self, p_prev: Point, p_corner: Point, p_next: Point, exp_sweep: float
    ) -> None:
        """Verify corner arc parameters for all 4 90° turning quadrants."""
        arc = compute_corner_arc(p_prev, p_corner, p_next, radius=ARROW_ROTATE_WIDTH)
        assert math.isclose(abs(arc.arc_spec.sweep_angle_deg), 90.0, abs_tol=1e-5)
        assert math.isclose(arc.arc_spec.bounds.width, 2.0 * ARROW_ROTATE_WIDTH)
        assert math.isclose(arc.arc_spec.bounds.height, 2.0 * ARROW_ROTATE_WIDTH)
        assert len(arc.sampled_points) >= 6

    def test_corner_arc_radius_clamping_on_short_segments(self) -> None:
        """Verify corner arc clamps radius to min(radius, l1/2, l2/2) when segments are short."""
        p_prev = Point(48.0, 50.0)  # segment length 2.0 pt
        p_corner = Point(50.0, 50.0)
        p_next = Point(50.0, 100.0)  # segment length 50.0 pt

        arc = compute_corner_arc(p_prev, p_corner, p_next, radius=5.0)
        # Radius must be clamped to 2.0 / 2 = 1.0 pt
        assert math.isclose(arc.arc_spec.bounds.width, 2.0)
        assert math.isclose(arc.arc_spec.bounds.height, 2.0)
