"""Empirical Adversarial Challenger Test Suite for Milestone 1 Iteration 2.

Author: challenger_m1_4
Role: teamwork_challenger (critic, specialist)
Target: slop_ramus.core.decomposition & integration with slop_ramus.core.balance
"""

import math
import time

import pytest

from slop_ramus.core.balance import validate_icom_balance
from slop_ramus.core.decomposition import (
    calculate_proportional_position,
    decompose_activity,
    derive_child_node_index,
    generate_boundary_stub,
)
from slop_ramus.core.enums import (
    ConnectionType,
    CrosspointType,
    PortSide,
    TunnelType,
)
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import (
    ActivityBox,
    ArrowSegment,
    Diagram,
    Port,
)


def test_challenge_1_e2e_integration_invariant_16_arrows():
    """Challenge 1: Re-test End-to-End Integration Invariant.

    - Parent diagram with 16 arrows (4 per ICOM side: 4 In, 4 Ctrl, 4 Out, 4 Mech).
    - Multi-box parent (target box + adjacent boxes).
    - Duplicate stream names to stress multi-set conservation.
    - Soft & hard tunneled arrows, transferred with their tunnel preserved
      (the balance counters ignore them on both sides).
    - Decompose target box.
    - Validate ICOM balance: must be is_balanced=True and dangling_sectors_count=0.
    """
    parent = Diagram(
        id="diag_parent_root",
        title="Enterprise Production Model",
        node_index="A0",
        width=1000.0,
        height=700.0,
    )

    box_target = ActivityBox(
        id="box_target",
        node_number="1",
        name="Core Processing Facility",
        bounds=FRectangle(250.0, 150.0, 500.0, 400.0),
    )
    box_other1 = ActivityBox(
        id="box_other1",
        node_number="2",
        name="External Upstream Supplier",
        bounds=FRectangle(50.0, 50.0, 120.0, 80.0),
    )
    box_other2 = ActivityBox(
        id="box_other2",
        node_number="3",
        name="External Downstream Distributor",
        bounds=FRectangle(800.0, 550.0, 150.0, 100.0),
    )
    parent.activities.extend([box_target, box_other1, box_other2])

    # 4 Inputs on LEFT (2 with identical stream name "Raw Iron")
    input_specs = [
        ("arr_in_1", "Raw Iron", 200.0),
        ("arr_in_2", "Raw Iron", 260.0),  # duplicate name
        ("arr_in_3", "Chemical Catalyst", 320.0),
        ("arr_in_4", "Water Supply", 380.0),
    ]
    for seg_id, sname, y_pos in input_specs:
        parent.segments.append(
            ArrowSegment(
                id=seg_id,
                stream_id=f"str_{seg_id}",
                stream_name=sname,
                start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
                end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_target"),
                points=[Point(7.0, y_pos), Point(250.0, y_pos)],
            )
        )

    # 4 Controls on TOP (2 with identical stream name "Safety ISO-9001")
    ctrl_specs = [
        ("arr_ctrl_1", "Safety ISO-9001", 300.0),
        ("arr_ctrl_2", "Safety ISO-9001", 400.0),  # duplicate name
        ("arr_ctrl_3", "Production Schedule", 500.0),
        ("arr_ctrl_4", "Environmental Limit", 600.0),
    ]
    for seg_id, sname, x_pos in ctrl_specs:
        parent.segments.append(
            ArrowSegment(
                id=seg_id,
                stream_id=f"str_{seg_id}",
                stream_name=sname,
                start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
                end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_target"),
                points=[Point(x_pos, 7.0), Point(x_pos, 150.0)],
            )
        )

    # 4 Outputs on RIGHT (2 with identical stream name "Steel Coils")
    out_specs = [
        ("arr_out_1", "Steel Coils", 220.0),
        ("arr_out_2", "Steel Coils", 300.0),  # duplicate name
        ("arr_out_3", "Scrap Metal", 380.0),
        ("arr_out_4", "Thermal Byproduct", 460.0),
    ]
    for seg_id, sname, y_pos in out_specs:
        parent.segments.append(
            ArrowSegment(
                id=seg_id,
                stream_id=f"str_{seg_id}",
                stream_name=sname,
                start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_target"),
                end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
                points=[Point(750.0, y_pos), Point(993.0, y_pos)],
            )
        )

    # 4 Mechanisms on BOTTOM (2 with identical stream name "Automated Mill")
    mech_specs = [
        ("arr_mech_1", "Automated Mill", 320.0),
        ("arr_mech_2", "Automated Mill", 420.0),  # duplicate name
        ("arr_mech_3", "Engineering Team", 520.0),
        ("arr_mech_4", "Electrical Grid", 620.0),
    ]
    for seg_id, sname, x_pos in mech_specs:
        parent.segments.append(
            ArrowSegment(
                id=seg_id,
                stream_id=f"str_{seg_id}",
                stream_name=sname,
                start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
                end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="box_target"),
                points=[Point(x_pos, 693.0), Point(x_pos, 550.0)],
            )
        )

    # Add 2 Tunneled arrows on target box (SOFT and HARD) - transferred to the
    # child with the tunnel preserved, so the balance counters skip them
    parent.segments.append(
        ArrowSegment(
            id="arr_tunneled_soft",
            stream_id="str_tsoft",
            stream_name="Soft Internal Signal",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(
                side=PortSide.LEFT,
                connection_type=ConnectionType.FUNCTION,
                activity_id="box_target",
                tunnel_type=TunnelType.SOFT,
            ),
            points=[Point(7.0, 500.0), Point(250.0, 500.0)],
        )
    )
    parent.segments.append(
        ArrowSegment(
            id="arr_tunneled_hard",
            stream_id="str_thard",
            stream_name="Hard Local Emission",
            start_port=Port(
                side=PortSide.RIGHT,
                connection_type=ConnectionType.FUNCTION,
                activity_id="box_target",
                tunnel_type=TunnelType.HARD,
            ),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(750.0, 520.0), Point(993.0, 520.0)],
        )
    )

    # Add 2 unrelated arrows connecting other boxes
    parent.segments.append(
        ArrowSegment(
            id="arr_other_1",
            stream_id="str_other_1",
            stream_name="Supplier Fuel",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_other1"),
            points=[Point(7.0, 80.0), Point(50.0, 80.0)],
        )
    )
    parent.segments.append(
        ArrowSegment(
            id="arr_other_2",
            stream_id="str_other_2",
            stream_name="Distributor Sales",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_other2"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(950.0, 600.0), Point(993.0, 600.0)],
        )
    )

    # Perform decomposition
    child = decompose_activity(parent, "box_target", child_width=1200.0, child_height=800.0)

    # Verify structural counts: 16 plain arrows plus the 2 tunneled ones.
    # Only SOFT tunnels leave boundary accounting (Ramus' isTunnelSoft), so
    # the HARD one is counted on both sides: 17 + 17, still balanced.
    assert child.node_index == "A1"
    assert len(child.segments) == 18, f"Expected 18 stubs, got {len(child.segments)}"
    assert len(child.crosspoints) == 18, f"Expected 18 crosspoints, got {len(child.crosspoints)}"

    # Run balance verification
    report = validate_icom_balance(parent, child)

    assert report.is_balanced is True, f"Balance failed: {report.details}"
    assert report.dangling_sectors_count == 0, f"Dangling count: {report.dangling_sectors_count}"
    assert len(report.missing_on_decomposition) == 0
    assert len(report.phantom_on_decomposition) == 0
    assert len(report.side_mismatches) == 0
    assert report.context_boundary_arrows_count == 17
    assert report.decomposition_boundary_arrows_count == 17


def test_challenge_2_self_feedback_loop_decomposition_balance():
    """Challenge 2: Decompose activity box with self-feedback loop.

    An arrow connects Output of box_a0 directly to Input of box_a0.
    Decomposition must create an output stub AND an input stub on the child.
    Balance validator must recognize both and evaluate is_balanced=True, dangling=0.
    """
    parent = Diagram(id="p_fb", title="Feedback Parent", node_index="A-0")
    box = ActivityBox(id="b_fb", node_number="0", name="Cybernetic Control", bounds=FRectangle(100.0, 100.0, 200.0, 150.0))
    parent.activities.append(box)

    # Self-feedback loop
    arr_feedback = ArrowSegment(
        id="arr_loop",
        stream_id="str_fb",
        stream_name="Feedback Signal",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b_fb"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b_fb"),
        points=[
            Point(300.0, 150.0),
            Point(350.0, 150.0),
            Point(350.0, 300.0),
            Point(50.0, 300.0),
            Point(50.0, 200.0),
            Point(100.0, 200.0),
        ],
    )
    # Plus 1 normal input and 1 normal output
    arr_in = ArrowSegment(
        id="arr_in_norm",
        stream_id="str_in",
        stream_name="External Command",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b_fb"),
        points=[Point(7.0, 130.0), Point(100.0, 130.0)],
    )
    arr_out = ArrowSegment(
        id="arr_out_norm",
        stream_id="str_out",
        stream_name="Controlled Output",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b_fb"),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        points=[Point(300.0, 220.0), Point(793.0, 220.0)],
    )
    parent.segments.extend([arr_feedback, arr_in, arr_out])

    child = decompose_activity(parent, "b_fb")

    # The feedback loop touches box twice (Output and Input), so child must have 4 stubs:
    # 1 input stub for arr_in, 1 output stub for arr_out, 1 input stub for arr_loop, 1 output stub for arr_loop
    assert len(child.segments) == 4
    assert len(child.crosspoints) == 4

    fb_stubs = [s for s in child.segments if s.stream_name == "Feedback Signal"]
    assert len(fb_stubs) == 2
    sides = {s.start_port.side if s.start_port.connection_type == ConnectionType.BORDER else s.end_port.side for s in fb_stubs}
    assert PortSide.RIGHT in sides
    assert PortSide.LEFT in sides

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is True, f"Feedback balance failed: {report.details}"
    assert report.dangling_sectors_count == 0
    assert report.context_boundary_arrows_count == 4
    assert report.decomposition_boundary_arrows_count == 4


def test_challenge_3_node_index_derivation_matrix():
    """Challenge 3: Exhaustive verification of derive_child_node_index."""
    # Mandatory core requirements from prompt:
    assert derive_child_node_index("A0", "1") == "A1"
    assert derive_child_node_index("A-0", "0") == "A0"
    assert derive_child_node_index("A1", "2") == "A12"

    # Deep hierarchy & FIPS 183 / ГОСТ conformance:
    # Root context variations:
    assert derive_child_node_index("A-0", "A0") == "A0"
    assert derive_child_node_index("A-0", "") == "A0"
    assert derive_child_node_index("a-0", "0") == "A0"
    assert derive_child_node_index(" A-0 ", " 0 ") == "A0"
    assert derive_child_node_index("A0", "A0") == "A0"

    # A0 diagram decomposing standard activity box digits:
    assert derive_child_node_index("A0", "A1") == "A1"
    assert derive_child_node_index("A0", "01") == "A1"
    assert derive_child_node_index("A0", "A01") == "A1"
    assert derive_child_node_index("A0", "2") == "A2"
    assert derive_child_node_index("A0", "3") == "A3"
    assert derive_child_node_index("A0", "6") == "A6"
    assert derive_child_node_index("A0", "10") == "A10"
    assert derive_child_node_index("A0", "A06") == "A6"

    # Deep tree progression (L1 -> L2 -> L3 -> L4):
    assert derive_child_node_index("A1", "3") == "A13"
    assert derive_child_node_index("A1", "A13") == "A13"
    assert derive_child_node_index("A13", "4") == "A134"
    assert derive_child_node_index("A13", "A134") == "A134"
    assert derive_child_node_index("A134", "5") == "A1345"

    # Whitespace and case resilience:
    assert derive_child_node_index(" a0 ", " 1 ") == "A1"
    assert derive_child_node_index(" a1 ", " 2 ") == "A12"


def test_challenge_4_boundary_stub_geometry_strictness():
    """Challenge 4: Strict verification of boundary stub geometry.

    Checks:
    - Lengths strictly 30.0px.
    - Diagram boundary margin strictly 7.0px (PART_SPACE).
    - Strict Manhattan orthogonality (delta_x == 0 or delta_y == 0).
    - Upward mechanism vector (starts at H - 7.0, ends at H - 37.0, delta_y == -30.0).
    - Text bounds and placement.
    """
    canvas_sizes = [
        (800.0, 555.0),
        (100.0, 100.0),
        (3840.0, 2160.0),
        (833.33, 577.77),
    ]

    for w, h in canvas_sizes:
        for pos in [15.0, 50.0, 150.0, 300.0, 500.0]:
            # 1. INPUT (LEFT, incoming)
            s_in, cp_in = generate_boundary_stub("sid_i", "InputFlow", PortSide.LEFT, True, pos, w, h)
            p0, p1 = s_in.points[0], s_in.points[1]
            assert p0.x == pytest.approx(7.0)
            assert p0.y == pytest.approx(pos)
            assert p1.x == pytest.approx(37.0)
            assert p1.y == pytest.approx(pos)
            # Vector checks
            assert p1.x - p0.x == pytest.approx(30.0)
            assert p1.y == p0.y  # Purely horizontal Manhattan
            assert math.hypot(p1.x - p0.x, p1.y - p0.y) == pytest.approx(30.0)
            assert cp_in.type == CrosspointType.ONE_IN
            assert cp_in.is_dlevel is True

            # 2. CONTROL (TOP, incoming)
            s_ctrl, cp_ctrl = generate_boundary_stub("sid_c", "ControlFlow", PortSide.TOP, True, pos, w, h)
            p0, p1 = s_ctrl.points[0], s_ctrl.points[1]
            assert p0.x == pytest.approx(pos)
            assert p0.y == pytest.approx(7.0)
            assert p1.x == pytest.approx(pos)
            assert p1.y == pytest.approx(37.0)
            # Vector checks
            assert p1.y - p0.y == pytest.approx(30.0)
            assert p1.x == p0.x  # Purely vertical Manhattan
            assert math.hypot(p1.x - p0.x, p1.y - p0.y) == pytest.approx(30.0)
            assert cp_ctrl.type == CrosspointType.ONE_IN
            assert cp_ctrl.is_dlevel is True

            # 3. MECHANISM (BOTTOM, incoming) - UPWARD VECTOR!
            s_mech, cp_mech = generate_boundary_stub("sid_m", "MechFlow", PortSide.BOTTOM, True, pos, w, h)
            p0, p1 = s_mech.points[0], s_mech.points[1]
            assert p0.x == pytest.approx(pos)
            assert p0.y == pytest.approx(h - 7.0)
            assert p1.x == pytest.approx(pos)
            assert p1.y == pytest.approx(h - 37.0)
            # Upward vector check: delta_y is strictly -30.0!
            assert p1.y - p0.y == pytest.approx(-30.0)
            assert p1.y < p0.y, "Mechanism stub must point UP (-Y) into canvas!"
            assert p1.x == p0.x  # Purely vertical Manhattan
            assert math.hypot(p1.x - p0.x, p1.y - p0.y) == pytest.approx(30.0)
            assert cp_mech.type == CrosspointType.ONE_IN
            assert cp_mech.is_dlevel is True

            # 4. OUTPUT (RIGHT, outgoing)
            s_out, cp_out = generate_boundary_stub("sid_o", "OutputFlow", PortSide.RIGHT, False, pos, w, h)
            p0, p1 = s_out.points[0], s_out.points[1]
            assert p0.x == pytest.approx(w - 37.0)
            assert p0.y == pytest.approx(pos)
            assert p1.x == pytest.approx(w - 7.0)
            assert p1.y == pytest.approx(pos)
            # Rightward vector check: delta_x is strictly +30.0 towards right border
            assert p1.x - p0.x == pytest.approx(30.0)
            assert p1.x > p0.x
            assert p1.y == p0.y  # Purely horizontal Manhattan
            assert math.hypot(p1.x - p0.x, p1.y - p0.y) == pytest.approx(30.0)
            assert cp_out.type == CrosspointType.ONE_OUT
            assert cp_out.is_dlevel is True


def test_challenge_5_boundary_stub_nonstandard_directions():
    """Challenge 5: Verify non-standard stub directions (reverse input and feedback exits)."""
    w, h = 800.0, 555.0
    pos = 200.0

    # 1. Reverse input (incoming from RIGHT border) -> points LEFT
    s_rev_in, cp_rev_in = generate_boundary_stub("s1", "RevIn", PortSide.RIGHT, True, pos, w, h)
    assert s_rev_in.points[0] == Point(793.0, 200.0)
    assert s_rev_in.points[1] == Point(763.0, 200.0)
    assert s_rev_in.points[1].x - s_rev_in.points[0].x == pytest.approx(-30.0)
    assert cp_rev_in.type == CrosspointType.ONE_IN

    # 2. Feedback exit (outgoing to LEFT border) -> points LEFT
    s_fb_l, cp_fb_l = generate_boundary_stub("s2", "FbLeft", PortSide.LEFT, False, pos, w, h)
    assert s_fb_l.points[0] == Point(37.0, 200.0)
    assert s_fb_l.points[1] == Point(7.0, 200.0)
    assert s_fb_l.points[1].x - s_fb_l.points[0].x == pytest.approx(-30.0)
    assert cp_fb_l.type == CrosspointType.ONE_OUT

    # 3. Feedback exit (outgoing to TOP border) -> points UP
    s_fb_t, cp_fb_t = generate_boundary_stub("s3", "FbTop", PortSide.TOP, False, pos, w, h)
    assert s_fb_t.points[0] == Point(200.0, 37.0)
    assert s_fb_t.points[1] == Point(200.0, 7.0)
    assert s_fb_t.points[1].y - s_fb_t.points[0].y == pytest.approx(-30.0)
    assert cp_fb_t.type == CrosspointType.ONE_OUT

    # 4. Call arrow exit (outgoing to BOTTOM border) -> points DOWN
    s_call, cp_call = generate_boundary_stub("s4", "CallBot", PortSide.BOTTOM, False, pos, w, h)
    assert s_call.points[0] == Point(200.0, 518.0)
    assert s_call.points[1] == Point(200.0, 548.0)
    assert s_call.points[1].y - s_call.points[0].y == pytest.approx(30.0)
    assert cp_call.type == CrosspointType.ONE_OUT


def test_challenge_6_extreme_canvas_and_degenerate_boxes():
    """Challenge 6: Stress test extreme canvas sizes and degenerate box coordinates."""
    # Degenerate zero-size box (width=0, height=0)
    pos_zero_w = calculate_proportional_position(100.0, 100.0, 0.0, 800.0)
    assert pos_zero_w == pytest.approx(400.0)  # Midpoint fallback

    # Port coordinate negative or far outside box bounds
    pos_extreme_neg = calculate_proportional_position(-500.0, 100.0, 200.0, 1000.0)
    assert pos_extreme_neg == pytest.approx(100.0)  # Clamped to min_ratio=0.1 * 1000.0

    pos_extreme_pos = calculate_proportional_position(9999.0, 100.0, 200.0, 1000.0)
    assert pos_extreme_pos == pytest.approx(900.0)  # Clamped to max_ratio=0.9 * 1000.0

    # Microscopic canvas (10px x 10px)
    stub, cp = generate_boundary_stub("s_micro", "Micro", PortSide.LEFT, True, 5.0, 10.0, 10.0)
    assert len(stub.points) == 2
    assert stub.points[0] == Point(7.0, 5.0)
    assert stub.points[1] == Point(37.0, 5.0)

    # Massive canvas (100,000px x 50,000px)
    stub_m, cp_m = generate_boundary_stub("s_max", "Max", PortSide.RIGHT, False, 25000.0, 100000.0, 50000.0)
    assert stub_m.points[1] == Point(99993.0, 25000.0)
    assert stub_m.points[0] == Point(99963.0, 25000.0)


def test_challenge_7_large_scale_decomposition_and_balance_performance():
    """Challenge 7: Stress performance with 200 arrows on a decomposed activity."""
    parent = Diagram(id="p_perf", title="PerfParent", node_index="A0")
    box = ActivityBox(id="b_perf", node_number="1", name="Heavy Load Box", bounds=FRectangle(100.0, 100.0, 800.0, 600.0))
    parent.activities.append(box)

    sides = [PortSide.LEFT, PortSide.TOP, PortSide.RIGHT, PortSide.BOTTOM]
    # Add 200 arrows (50 on each side)
    for i in range(200):
        side = sides[i % 4]
        is_incoming = side != PortSide.RIGHT
        stream_name = f"Stream_{i // 2}"  # Pairs of duplicate stream names

        if is_incoming:
            start_p = Port(side=side, connection_type=ConnectionType.BORDER)
            end_p = Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="b_perf")
        else:
            start_p = Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="b_perf")
            end_p = Port(side=side, connection_type=ConnectionType.BORDER)

        parent.segments.append(
            ArrowSegment(
                id=f"arr_{i}",
                stream_id=f"sid_{i}",
                stream_name=stream_name,
                start_port=start_p,
                end_port=end_p,
                points=[Point(100.0, 100.0), Point(200.0, 200.0)],
            )
        )

    t0 = time.perf_counter()
    child = decompose_activity(parent, "b_perf")
    t_decomp = time.perf_counter() - t0

    assert len(child.segments) == 200
    assert len(child.crosspoints) == 200

    t1 = time.perf_counter()
    report = validate_icom_balance(parent, child)
    t_balance = time.perf_counter() - t1

    assert report.is_balanced is True
    assert report.dangling_sectors_count == 0
    assert t_decomp < 0.1, f"Decomposition took too long: {t_decomp:.4f}s"
    assert t_balance < 0.1, f"Balance validation took too long: {t_balance:.4f}s"


if __name__ == "__main__":
    print("Running Empirical Adversarial Challenger Test Suite...")
    test_challenge_1_e2e_integration_invariant_16_arrows()
    print("✓ Challenge 1 Passed: E2E Integration Invariant (16 arrows across 4 ICOM sides)")
    test_challenge_2_self_feedback_loop_decomposition_balance()
    print("✓ Challenge 2 Passed: Self-Feedback Loop Decomposition & Balance")
    test_challenge_3_node_index_derivation_matrix()
    print("✓ Challenge 3 Passed: Exhaustive Node Index Derivation Matrix")
    test_challenge_4_boundary_stub_geometry_strictness()
    print("✓ Challenge 4 Passed: Boundary Stub Geometry Strictness (30px, 7px, Manhattan, Upward Mech)")
    test_challenge_5_boundary_stub_nonstandard_directions()
    print("✓ Challenge 5 Passed: Boundary Stub Non-standard Directions (Reverse & Feedback)")
    test_challenge_6_extreme_canvas_and_degenerate_boxes()
    print("✓ Challenge 6 Passed: Extreme Canvas & Degenerate Boxes")
    test_challenge_7_large_scale_decomposition_and_balance_performance()
    print("✓ Challenge 7 Passed: Large Scale Decomposition (200 arrows) & Performance")
    print("\nALL CHALLENGES PASSED EMPIRICALLY WITH 100% SUCCESS.")
