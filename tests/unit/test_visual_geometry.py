"""Unit Tests for Visual Geometry Primitives and Generators.

Verifies:
- Zero GUI framework imports (pure Python standard library)
- Squiggle / Tilda polyline (3 pt amplitude, nearest bbox clamping, zero-length safety)
- Tunnel brackets (soft () vs hard [], 11x2 pt dimensions, all 4 PortSides)
- Arrowhead polygon (6x8 pt filled triangle, travel & target-port orientations, shaft backoff)
- 21 discrete line styles (all indices 0..20 present with correct width, patterns, and scales)
- Corner arc bends (5.0 pt radius, tangent points, arc sampling)
"""

from __future__ import annotations

import math
import subprocess
import sys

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


class TestZeroGuiDependencies:
    """Verifies that visual_geometry operates with zero GUI dependencies."""

    def test_zero_gui_imports_in_visual_geometry(self) -> None:
        cmd = [
            sys.executable,
            "-c",
            "import sys; import slop_ramus.core.visual_geometry; "
            "gui_pkgs = [m for m in sys.modules if any(p in m.lower() for p in ('pyside', 'pyqt', 'tkinter', 'wx'))]; "
            "assert not gui_pkgs, f'GUI modules loaded: {gui_pkgs}'",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        assert res.returncode == 0, f"Subprocess failed:\n{res.stderr}"


class TestTildaGeometry:
    """Tests for Squiggle / Tilda geometry (Feature 18)."""

    def test_tilda_polyline_horizontal_offset(self) -> None:
        shaft_pt = Point(100.0, 100.0)
        label_rect = FRectangle(150.0, 90.0, 60.0, 20.0)

        poly = compute_tilda_polyline(shaft_pt, label_rect, tilda_width=TILDA_WIDTH)
        assert len(poly) == 4

        # Start at shaft, end at clamped target (150, 100)
        assert math.isclose(poly[0].x, 100.0)
        assert math.isclose(poly[0].y, 100.0)
        assert math.isclose(poly[3].x, 150.0)
        assert math.isclose(poly[3].y, 100.0)

        # Midpoint is at bx=125, by=100. dx=50, dy=0.
        # Normal offsets are (0, -3) and (0, +3)
        assert math.isclose(poly[1].x, 125.0)
        assert math.isclose(poly[1].y, 97.0)
        assert math.isclose(poly[2].x, 125.0)
        assert math.isclose(poly[2].y, 103.0)

    def test_tilda_polyline_vertical_offset(self) -> None:
        shaft_pt = Point(100.0, 100.0)
        label_rect = FRectangle(90.0, 160.0, 20.0, 30.0)

        poly = compute_tilda_polyline(shaft_pt, label_rect, tilda_width=TILDA_WIDTH)
        assert len(poly) == 4

        # Target clamped to top edge of label: (100, 160)
        assert math.isclose(poly[0].x, 100.0)
        assert math.isclose(poly[0].y, 100.0)
        assert math.isclose(poly[3].x, 100.0)
        assert math.isclose(poly[3].y, 160.0)

        # Midpoint bx=100, by=130. dx=0, dy=60.
        # Normal offsets are (+3, 0) and (-3, 0)
        assert math.isclose(poly[1].x, 103.0)
        assert math.isclose(poly[1].y, 130.0)
        assert math.isclose(poly[2].x, 97.0)
        assert math.isclose(poly[2].y, 130.0)

    def test_tilda_polyline_diagonal_offset(self) -> None:
        shaft_pt = Point(0.0, 0.0)
        label_rect = FRectangle(30.0, 40.0, 20.0, 20.0)

        poly = compute_tilda_polyline(shaft_pt, label_rect, tilda_width=3.0)
        assert len(poly) == 4
        # Nearest point on label rect is (30, 40), distance = 50.0
        assert math.isclose(poly[0].x, 0.0)
        assert math.isclose(poly[0].y, 0.0)
        assert math.isclose(poly[3].x, 30.0)
        assert math.isclose(poly[3].y, 40.0)

        # Midpoint: (15, 20)
        # dx=30, dy=40, len=50. dx_norm = 30/50*3 = 1.8, dy_norm = 40/50*3 = 2.4
        # nx1 = 15 + 2.4 = 17.4, ny1 = 20 - 1.8 = 18.2
        # nx2 = 15 - 2.4 = 12.6, ny2 = 20 + 1.8 = 21.8
        assert math.isclose(poly[1].x, 17.4, abs_tol=1e-4)
        assert math.isclose(poly[1].y, 18.2, abs_tol=1e-4)
        assert math.isclose(poly[2].x, 12.6, abs_tol=1e-4)
        assert math.isclose(poly[2].y, 21.8, abs_tol=1e-4)

    def test_tilda_polyline_zero_distance_safety(self) -> None:
        shaft_pt = Point(100.0, 100.0)
        label_rect = FRectangle(80.0, 80.0, 40.0, 40.0)  # contains shaft_pt

        poly = compute_tilda_polyline(shaft_pt, label_rect)
        # Degenerate case returns 2-point direct line without error or division by zero
        assert len(poly) == 2
        assert math.isclose(poly[0].x, shaft_pt.x)
        assert math.isclose(poly[0].y, shaft_pt.y)

    def test_tilda_geometry_disc_and_polyline(self) -> None:
        shaft_pt = Point(50.0, 50.0)
        label_rect = FRectangle(100.0, 50.0, 40.0, 20.0)

        geom = compute_tilda_geometry(shaft_pt, label_rect, stroke_width=0.5)
        # min radius is 1.5
        assert math.isclose(geom.anchor_disc_radius, 1.5)
        assert geom.anchor_disc_center == shaft_pt
        assert len(geom.polyline) == 4

        geom_bold = compute_tilda_geometry(shaft_pt, label_rect, stroke_width=4.0)
        # 4.0 * 0.75 = 3.0 > 1.5
        assert math.isclose(geom_bold.anchor_disc_radius, 3.0)


class TestTunnelGeometry:
    """Tests for Tunnel Brackets geometry (SOFT and HARD)."""

    def test_tunnel_none_empty(self) -> None:
        pt = Point(100.0, 100.0)
        geom = compute_tunnel_geometry(pt, PortSide.LEFT, TunnelType.NONE)
        assert geom.tunnel_type == TunnelType.NONE
        assert len(geom.bracket1_polyline) == 0
        assert len(geom.bracket2_polyline) == 0

    @pytest.mark.parametrize(
        "side", [PortSide.RIGHT, PortSide.BOTTOM, PortSide.LEFT, PortSide.TOP]
    )
    def test_tunnel_hard_all_four_sides(self, side: PortSide) -> None:
        pt = Point(100.0, 200.0)
        geom = compute_tunnel_geometry(pt, side, TunnelType.HARD)
        assert geom.tunnel_type == TunnelType.HARD
        assert geom.side == side
        assert len(geom.bracket1_polyline) == 4
        assert len(geom.bracket2_polyline) == 4

        # Verify dimension constraints: length = 11.0, width = 2.0
        if side.is_vertical:
            # Vertical shaft along X: brackets flank along X, run along Y
            span_y1 = abs(geom.bracket1_polyline[2].y - geom.bracket1_polyline[1].y)
            arm_x1 = abs(geom.bracket1_polyline[0].x - geom.bracket1_polyline[1].x)
            assert math.isclose(span_y1, TUNNEL_LENGTH)
            assert math.isclose(arm_x1, TUNNEL_WIDTH)
        else:
            # Horizontal shaft along Y: brackets flank along Y, run along X
            span_x1 = abs(geom.bracket1_polyline[2].x - geom.bracket1_polyline[1].x)
            arm_y1 = abs(geom.bracket1_polyline[0].y - geom.bracket1_polyline[1].y)
            assert math.isclose(span_x1, TUNNEL_LENGTH)
            assert math.isclose(arm_y1, TUNNEL_WIDTH)

    @pytest.mark.parametrize(
        "side", [PortSide.RIGHT, PortSide.BOTTOM, PortSide.LEFT, PortSide.TOP]
    )
    def test_tunnel_soft_all_four_sides(self, side: PortSide) -> None:
        pt = Point(150.0, 150.0)
        geom = compute_tunnel_geometry(pt, side, TunnelType.SOFT)
        assert geom.tunnel_type == TunnelType.SOFT
        assert geom.side == side
        assert geom.bracket1_arc is not None
        assert geom.bracket2_arc is not None
        assert len(geom.bracket1_polyline) > 4
        assert len(geom.bracket2_polyline) > 4

        # Bounds should have dimension 11.0 along the shaft axis
        if side.is_vertical:
            assert math.isclose(geom.bracket1_arc.bounds.height, TUNNEL_LENGTH)
            assert math.isclose(geom.bracket1_arc.bounds.width, TUNNEL_WIDTH * 3.0)
        else:
            assert math.isclose(geom.bracket1_arc.bounds.width, TUNNEL_LENGTH)
            assert math.isclose(geom.bracket1_arc.bounds.height, TUNNEL_WIDTH * 3.0)

    def test_tunnel_soft_variant_simple_soft(self) -> None:
        pt = Point(80.0, 80.0)
        geom = compute_tunnel_geometry(pt, PortSide.TOP, TunnelType.SIMPLE_SOFT)
        assert geom.tunnel_type == TunnelType.SIMPLE_SOFT
        assert geom.bracket1_arc is not None


class TestArrowheadGeometry:
    """Tests for Arrowhead polygon and shaft backoff (Feature 23)."""

    def test_arrowhead_cardinal_directions(self) -> None:
        # Pointing RIGHT (+X)
        tip = Point(100.0, 50.0)
        tri = compute_arrowhead_polygon(tip, PortSide.RIGHT)
        p_tip, v1, v2 = tri
        assert p_tip == tip
        # Base backed off 8.0 pt along X -> x=92.0
        assert math.isclose(v1.x, 92.0)
        assert math.isclose(v2.x, 92.0)
        # Half-width = 3.0 pt -> y = 50 +/- 3
        assert {round(v1.y, 2), round(v2.y, 2)} == {47.0, 53.0}

        # Pointing DOWN (+Y)
        tip_down = Point(50.0, 100.0)
        tri_down = compute_arrowhead_polygon(tip_down, PortSide.BOTTOM)
        p_tip_d, v1_d, v2_d = tri_down
        assert p_tip_d == tip_down
        assert math.isclose(v1_d.y, 92.0)
        assert math.isclose(v2_d.y, 92.0)
        assert {round(v1_d.x, 2), round(v2_d.x, 2)} == {47.0, 53.0}

    def test_arrowhead_target_port_orientation(self) -> None:
        # Arrow enters functional box at LEFT port (Input)
        # Direction of travel into the box is RIGHT (+X)
        tip = Point(200.0, 150.0)
        tri = compute_arrowhead_polygon(tip, PortSide.LEFT, is_target_port=True)
        _, v1, v2 = tri
        assert math.isclose(v1.x, 192.0)
        assert math.isclose(v2.x, 192.0)

    def test_arrowhead_from_shaft(self) -> None:
        shaft = [Point(0.0, 0.0), Point(100.0, 0.0), Point(100.0, 50.0)]
        tri = compute_arrowhead_from_shaft(shaft)
        p_tip, v1, v2 = tri
        assert p_tip == Point(100.0, 50.0)
        # Final segment is downwards -> base at y=42.0
        assert math.isclose(v1.y, 42.0)
        assert math.isclose(v2.y, 42.0)

    def test_arrowhead_invalid_shaft_raises(self) -> None:
        with pytest.raises(ValueError):
            compute_arrowhead_from_shaft([Point(0.0, 0.0)])

    def test_shaft_backoff_single_segment(self) -> None:
        pts = [Point(0.0, 0.0), Point(100.0, 0.0)]
        backed_off = compute_arrow_shaft_backoff(pts, backoff=ARROW_HEIGHT)
        assert len(backed_off) == 2
        assert backed_off[0] == Point(0.0, 0.0)
        assert math.isclose(backed_off[1].x, 92.0)
        assert math.isclose(backed_off[1].y, 0.0)

    def test_shaft_backoff_multi_segment(self) -> None:
        # Final segment is 5 pt long (< 8.0 pt backoff).
        # Should consume final segment (5 pt) and back off remaining 3 pt into horizontal segment.
        pts = [Point(0.0, 0.0), Point(100.0, 0.0), Point(100.0, 5.0)]
        backed_off = compute_arrow_shaft_backoff(pts, backoff=8.0)
        assert len(backed_off) == 2
        assert backed_off[0] == Point(0.0, 0.0)
        assert math.isclose(backed_off[1].x, 97.0)
        assert math.isclose(backed_off[1].y, 0.0)

    def test_shaft_backoff_short_line_safety(self) -> None:
        # Total line length 4.0 pt < backoff 8.0 pt
        pts = [Point(0.0, 0.0), Point(4.0, 0.0)]
        backed_off = compute_arrow_shaft_backoff(pts, backoff=8.0)
        assert len(backed_off) == 2
        assert backed_off[0] == Point(0.0, 0.0)


class TestLineStyles:
    """Tests for the 21 Discrete Line Styles (Feature 22)."""

    def test_all_21_line_styles_present(self) -> None:
        assert len(LINE_STYLES) == 21
        assert set(LINE_STYLES.keys()) == set(range(21))

    def test_basic_stroke_widths_and_patterns(self) -> None:
        expected_widths = [0.5, 1.5, 2.5, 3.5, 4.5]
        for a, exp_w in enumerate(expected_widths):
            m = a + 1
            # Solid
            solid = get_stroke_spec(3 * a)
            assert solid.pattern == LinePattern.SOLID
            assert math.isclose(solid.width, exp_w)
            assert solid.dash_pattern == ()

            # Dashed
            dashed = get_stroke_spec(3 * a + 1)
            assert dashed.pattern == LinePattern.DASHED
            assert math.isclose(dashed.width, exp_w)
            assert dashed.dash_pattern == (float(5 * m), float(5 * m))

            # Dash-Dot
            dash_dot = get_stroke_spec(3 * a + 2)
            assert dash_dot.pattern == LinePattern.DASH_DOT
            assert math.isclose(dash_dot.width, exp_w)
            assert dash_dot.dash_pattern == (
                float(5 * m),
                float(5 * m),
                float(m),
                float(5 * m),
            )

    def test_arrowed_strokes_indices_15_to_17(self) -> None:
        scales = [1.7, 1.7 / 2.0, 1.7 / 3.0]
        for i, exp_s in enumerate(scales):
            spec = get_stroke_spec(15 + i)
            assert spec.pattern == LinePattern.ARROWED
            assert math.isclose(spec.scale, exp_s)
            assert math.isclose(spec.arrow_width, ARROW_WIDTH * exp_s)
            assert math.isclose(spec.arrow_height, ARROW_HEIGHT * exp_s)

    def test_way_strokes_indices_18_to_20(self) -> None:
        scales = [1.7, 1.7 / 2.0, 1.7 / 3.0]
        for i, exp_s in enumerate(scales):
            spec = get_stroke_spec(18 + i)
            assert spec.pattern == LinePattern.WAY
            assert math.isclose(spec.scale, exp_s)
            assert math.isclose(spec.arrow_width, ARROW_WIDTH * exp_s)
            assert math.isclose(spec.arrow_height, ARROW_WIDTH * exp_s * 2.0)

    def test_get_stroke_spec_invalid_key_raises(self) -> None:
        with pytest.raises(KeyError):
            get_stroke_spec(21)
        with pytest.raises(KeyError):
            get_stroke_spec(-1)

    def test_generate_arrowed_stroke_chevrons(self) -> None:
        p1 = Point(0.0, 0.0)
        p2 = Point(100.0, 0.0)
        spec = get_stroke_spec(15)
        chevrons = generate_arrowed_stroke_chevrons(p1, p2, spec)
        assert len(chevrons) > 0
        for ch in chevrons:
            assert len(ch) == 3

    def test_generate_way_stroke_polygons(self) -> None:
        p1 = Point(0.0, 0.0)
        p2 = Point(100.0, 0.0)
        spec = get_stroke_spec(18)
        polys = generate_way_stroke_polygons(p1, p2, spec)
        assert len(polys) > 0
        for poly in polys:
            assert len(poly) == 6


class TestCornerBends:
    """Tests for 90° Corner Arc Bends."""

    def test_corner_arc_parameters(self) -> None:
        p_prev = Point(0.0, 50.0)
        p_corner = Point(50.0, 50.0)
        p_next = Point(50.0, 100.0)

        arc = compute_corner_arc(p_prev, p_corner, p_next, radius=5.0)
        assert math.isclose(arc.arc_spec.bounds.width, 10.0)
        assert math.isclose(arc.arc_spec.bounds.height, 10.0)
        assert math.isclose(arc.tangent_in.x, 45.0)
        assert math.isclose(arc.tangent_in.y, 50.0)
        assert math.isclose(arc.tangent_out.x, 50.0)
        assert math.isclose(arc.tangent_out.y, 55.0)
        assert math.isclose(abs(arc.arc_spec.sweep_angle_deg), 90.0)
        assert len(arc.sampled_points) > 2

    def test_corner_arc_clamps_on_short_segments(self) -> None:
        p_prev = Point(48.0, 50.0)  # length = 2.0
        p_corner = Point(50.0, 50.0)
        p_next = Point(50.0, 100.0)

        arc = compute_corner_arc(p_prev, p_corner, p_next, radius=5.0)
        # Radius clamped to 2.0 / 2.0 = 1.0 pt
        assert math.isclose(arc.arc_spec.bounds.width, 2.0)
