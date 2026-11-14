"""Empirical Challenger Deep Stress Test Harness for Milestone 1.

Targets: slop_ramus/core/balance.py and slop_ramus/core/decomposition.py
Focus Areas:
1. Dead-end Join crosspoints (CrosspointType.ONE_OUT with 2 inputs and 0 outputs)
2. Connected Join crosspoints
3. Multi-set stream conservation (same stream name across different and identical sides)
4. Pass-through border-to-border arrows
5. Segment order invariance (reversals, random permutations)
6. Complex decomposition stub balance and dangling checks
"""

import random
from collections import Counter
from slop_ramus.core.enums import PortSide, ConnectionType, CrosspointType, TunnelType
from slop_ramus.core.metamodel import Diagram, ActivityBox, ArrowSegment, Port, Crosspoint
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.balance import validate_icom_balance, count_dangling_sectors, port_side_to_str
from slop_ramus.core.decomposition import decompose_activity, generate_boundary_stub, derive_child_node_index

def make_box(box_id: str, name: str, node: str = "A1") -> ActivityBox:
    return ActivityBox(
        id=box_id,
        node_number=node,
        name=name,
        bounds=FRectangle(100.0, 100.0, 120.0, 80.0),
    )

def test_dead_end_join():
    print("=== TEST 1: Dead-end Join Crosspoint ===")
    b1 = make_box("b1", "Box 1", "A1")
    cp = Crosspoint(
        id="cp_dead_join",
        type=CrosspointType.ONE_OUT,
        is_dlevel=False,
        in_segment_ids=["s_in1", "s_in2"],
        out_segment_ids=[],
    )
    s1 = ArrowSegment(
        id="s_in1", stream_id="str1", stream_name="Input 1",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_dead_join"),
    )
    s2 = ArrowSegment(
        id="s_in2", stream_id="str2", stream_name="Input 2",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_dead_join"),
    )
    diag = Diagram(id="d_dead", activities=[b1], crosspoints=[cp], segments=[s1, s2])
    dangling = count_dangling_sectors(diag)
    print(f"Dead-end join dangling count: {dangling}")
    assert dangling == 2, f"Expected 2 dangling segments for dead-end join, got {dangling}"

    # Also test 3 inputs dead-end join
    cp3 = Crosspoint(
        id="cp_dead_join3",
        type=CrosspointType.ONE_OUT,
        is_dlevel=False,
        in_segment_ids=["s1", "s2", "s3"],
        out_segment_ids=[],
    )
    s3 = ArrowSegment(
        id="s3", stream_id="str3", stream_name="Input 3",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_dead_join3"),
    )
    s1_3 = ArrowSegment(
        id="s1", stream_id="str1", stream_name="Input 1",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_dead_join3"),
    )
    s2_3 = ArrowSegment(
        id="s2", stream_id="str2", stream_name="Input 2",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_dead_join3"),
    )
    diag3 = Diagram(id="d_dead3", activities=[b1], crosspoints=[cp3], segments=[s1_3, s2_3, s3])
    dangling3 = count_dangling_sectors(diag3)
    print(f"Dead-end 3-input join dangling count: {dangling3}")
    assert dangling3 == 3, f"Expected 3 dangling segments for 3-input dead-end join, got {dangling3}"
    print("PASS: Dead-end join successfully detected as dangling.")

def test_connected_join():
    print("\n=== TEST 2: Connected Join Crosspoint ===")
    b1 = make_box("b1", "Box 1", "A1")
    b2 = make_box("b2", "Box 2", "A2")
    b3 = make_box("b3", "Box 3", "A3")

    cp = Crosspoint(
        id="cp_conn_join",
        type=CrosspointType.ONE_OUT,
        is_dlevel=False,
        in_segment_ids=["s_in1", "s_in2"],
        out_segment_ids=["s_out"],
    )
    s_in1 = ArrowSegment(
        id="s_in1", stream_id="str1", stream_name="Input 1",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_conn_join"),
    )
    s_in2 = ArrowSegment(
        id="s_in2", stream_id="str2", stream_name="Input 2",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b2"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_conn_join"),
    )
    s_out = ArrowSegment(
        id="s_out", stream_id="str3", stream_name="Merged Flow",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_conn_join"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b3"),
    )
    diag = Diagram(id="d_conn", activities=[b1, b2, b3], crosspoints=[cp], segments=[s_in1, s_in2, s_out])
    dangling = count_dangling_sectors(diag)
    print(f"Connected join dangling count: {dangling}")
    assert dangling == 0, f"Expected 0 dangling segments for connected join, got {dangling}"

    # 3-input connected join
    cp3 = Crosspoint(
        id="cp_conn_join3",
        type=CrosspointType.ONE_OUT,
        is_dlevel=False,
        in_segment_ids=["s_in1", "s_in2", "s_in3"],
        out_segment_ids=["s_out"],
    )
    b4 = make_box("b4", "Box 4", "A4")
    s_in3 = ArrowSegment(
        id="s_in3", stream_id="str3", stream_name="Input 3",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b4"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_conn_join3"),
    )
    s_in1.end_port.crosspoint_id = "cp_conn_join3"
    s_in2.end_port.crosspoint_id = "cp_conn_join3"
    s_out.start_port.crosspoint_id = "cp_conn_join3"
    diag3 = Diagram(id="d_conn3", activities=[b1, b2, b3, b4], crosspoints=[cp3], segments=[s_in1, s_in2, s_in3, s_out])
    dangling3 = count_dangling_sectors(diag3)
    print(f"Connected 3-input join dangling count: {dangling3}")
    assert dangling3 == 0, f"Expected 0 dangling segments for connected 3-input join, got {dangling3}"
    print("PASS: Connected join is NOT flagged as dangling.")

def test_multiset_stream_conservation():
    print("\n=== TEST 3: Multi-set Stream Conservation ===")
    b0 = make_box("b0", "Box 0", "A0")
    b_child = make_box("bc", "Child Box", "A1")

    # Parent has two input arrows with same stream name: one on LEFT, one on TOP
    s_p_left = ArrowSegment(
        id="sp1", stream_id="str_shared", stream_name="SharedStream",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    s_p_top = ArrowSegment(
        id="sp2", stream_id="str_shared", stream_name="SharedStream",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    parent = Diagram(id="p", activities=[b0], segments=[s_p_left, s_p_top])

    # Case 3a: Child only provides LEFT, missing TOP
    s_c_left = ArrowSegment(
        id="sc1", stream_id="str_shared", stream_name="SharedStream",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="bc"),
    )
    child_missing_one = Diagram(id="c_miss", parent_activity_id="b0", activities=[b_child], segments=[s_c_left])
    rep = validate_icom_balance(parent, child_missing_one)
    print(f"3a Missing 1 of 2: is_balanced={rep.is_balanced}, missing={rep.missing_on_decomposition}")
    assert not rep.is_balanced, "Validation should fail when 1 of 2 identical stream name arrows is missing"
    assert rep.missing_on_decomposition == ["SharedStream"]
    assert any("missing from child boundary" in d for d in rep.details)

    # Case 3b: Child provides both LEFT and TOP -> BALANCED
    s_c_top = ArrowSegment(
        id="sc2", stream_id="str_shared", stream_name="SharedStream",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="bc"),
    )
    child_both = Diagram(id="c_both", parent_activity_id="b0", activities=[b_child], segments=[s_c_left, s_c_top])
    rep_both = validate_icom_balance(parent, child_both)
    print(f"3b Both provided: is_balanced={rep_both.is_balanced}")
    assert rep_both.is_balanced, "Validation should pass when both arrows are provided"

    # Case 3c: Child provides LEFT and BOTTOM (wrong side)
    s_c_bot = ArrowSegment(
        id="sc3", stream_id="str_shared", stream_name="SharedStream",
        start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="bc"),
    )
    child_mismatch = Diagram(id="c_mis", parent_activity_id="b0", activities=[b_child], segments=[s_c_left, s_c_bot])
    rep_mis = validate_icom_balance(parent, child_mismatch)
    print(f"3c Wrong side: is_balanced={rep_mis.is_balanced}, mismatches={rep_mis.side_mismatches}")
    assert not rep_mis.is_balanced
    assert len(rep_mis.side_mismatches) == 1
    assert rep_mis.side_mismatches[0]["parent_side"] == "top"
    assert rep_mis.side_mismatches[0]["child_side"] == "bottom"

    # Case 3d: Multiple arrows on SAME side (2 inputs on LEFT)
    s_p_left2 = ArrowSegment(
        id="sp_l2", stream_id="str_shared2", stream_name="DoubleLeft",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    s_p_left3 = ArrowSegment(
        id="sp_l3", stream_id="str_shared2", stream_name="DoubleLeft",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    parent_double = Diagram(id="p_dbl", activities=[b0], segments=[s_p_left2, s_p_left3])
    # Child provides only 1 LEFT
    s_c_l_single = ArrowSegment(
        id="sc_ls", stream_id="str_shared2", stream_name="DoubleLeft",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="bc"),
    )
    child_single = Diagram(id="c_sgl", parent_activity_id="b0", activities=[b_child], segments=[s_c_l_single])
    rep_sgl = validate_icom_balance(parent_double, child_single)
    print(f"3d Double on same side, child provides 1: is_balanced={rep_sgl.is_balanced}, missing={rep_sgl.missing_on_decomposition}")
    assert not rep_sgl.is_balanced
    assert rep_sgl.missing_on_decomposition == ["DoubleLeft"]

    # Child provides 3 LEFT (phantom!)
    s_c_l2 = ArrowSegment(
        id="sc_l2", stream_id="str_shared2", stream_name="DoubleLeft",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="bc"),
    )
    s_c_l3 = ArrowSegment(
        id="sc_l3", stream_id="str_shared2", stream_name="DoubleLeft",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="bc"),
    )
    child_triple = Diagram(id="c_tpl", parent_activity_id="b0", activities=[b_child], segments=[s_c_l_single, s_c_l2, s_c_l3])
    rep_tpl = validate_icom_balance(parent_double, child_triple)
    print(f"3d Child provides 3 for 2 on parent: is_balanced={rep_tpl.is_balanced}, phantom={rep_tpl.phantom_on_decomposition}")
    assert not rep_tpl.is_balanced
    assert rep_tpl.phantom_on_decomposition == ["DoubleLeft"]
    print("PASS: Multi-set stream conservation fully enforced.")

def test_passthrough_arrows():
    print("\n=== TEST 4: Pass-through Border-to-Border Arrows ===")
    b0 = make_box("b0", "Box 0", "A0")

    # Parent has an input on LEFT and an output on RIGHT with same stream name
    s_in = ArrowSegment(
        id="p_in", stream_id="str_pt", stream_name="PassThru",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    s_out = ArrowSegment(
        id="p_out", stream_id="str_pt", stream_name="PassThru",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    parent = Diagram(id="p_pt", activities=[b0], segments=[s_in, s_out])

    # Direct pass-through border-to-border on child (start at LEFT border, end at RIGHT border)
    c_pt = ArrowSegment(
        id="c_pt", stream_id="str_pt", stream_name="PassThru",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    child = Diagram(id="c_pt_diag", parent_activity_id="b0", segments=[c_pt])

    rep = validate_icom_balance(parent, child)
    print(f"Pass-through balanced: {rep.is_balanced}, context_count={rep.context_boundary_arrows_count}, decomp_count={rep.decomposition_boundary_arrows_count}")
    assert rep.is_balanced, f"Expected pass-through arrow to be balanced, details: {rep.details}"
    assert rep.context_boundary_arrows_count == 2
    assert rep.decomposition_boundary_arrows_count == 2

    # What if child has pass-through but parent only has input (missing output on parent)?
    parent_only_in = Diagram(id="p_only_in", activities=[b0], segments=[s_in])
    rep_missing_p = validate_icom_balance(parent_only_in, child)
    print(f"Parent only has in: is_balanced={rep_missing_p.is_balanced}, phantom={rep_missing_p.phantom_on_decomposition}")
    assert not rep_missing_p.is_balanced
    assert rep_missing_p.phantom_on_decomposition == ["PassThru"]

    # Vertical pass-through: TOP (control) -> BOTTOM (mechanism / call)
    s_top = ArrowSegment(
        id="p_top", stream_id="str_v", stream_name="VertFlow",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    s_bot = ArrowSegment(
        id="p_bot", stream_id="str_v", stream_name="VertFlow",
        start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
        end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
    )
    parent_vert = Diagram(id="p_v", activities=[b0], segments=[s_top, s_bot])
    c_vert = ArrowSegment(
        id="c_v", stream_id="str_v", stream_name="VertFlow",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
    )
    child_vert = Diagram(id="c_v_diag", parent_activity_id="b0", segments=[c_vert])
    rep_v = validate_icom_balance(parent_vert, child_vert)
    print(f"Vertical pass-through balanced: {rep_v.is_balanced}")
    assert rep_v.is_balanced
    print("PASS: Pass-through border-to-border arrows correctly handled.")

def test_segment_order_invariance():
    print("\n=== TEST 5: Segment Order Invariance ===")
    b0 = make_box("b0", "Box 0", "A0")
    b1 = make_box("b1", "Box 1", "A1")

    # Create 8 arrows with mixed names, sides, and duplicates
    p_segs = [
        ArrowSegment(id="p1", stream_id="s1", stream_name="Alpha", start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0")),
        ArrowSegment(id="p2", stream_id="s2", stream_name="Beta", start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0")),
        ArrowSegment(id="p3", stream_id="s3", stream_name="Alpha", start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0")),
        ArrowSegment(id="p4", stream_id="s4", stream_name="Gamma", start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b0"), end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)),
        ArrowSegment(id="p5", stream_id="s5", stream_name="Delta", start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="b0")),
        ArrowSegment(id="p6", stream_id="s6", stream_name="Beta", start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b0"), end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)),
    ]

    c_segs = [
        ArrowSegment(id="c1", stream_id="s1", stream_name="Alpha", start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1")),
        ArrowSegment(id="c2", stream_id="s2", stream_name="Beta", start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b1")),
        ArrowSegment(id="c3", stream_id="s3", stream_name="Alpha", start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1")),
        ArrowSegment(id="c4", stream_id="s4", stream_name="Gamma", start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"), end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)),
        ArrowSegment(id="c5", stream_id="s5", stream_name="Delta", start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="b1")),
        ArrowSegment(id="c6", stream_id="s6", stream_name="Beta", start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"), end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)),
    ]

    parent = Diagram(id="p_ord", activities=[b0], segments=p_segs)
    child = Diagram(id="c_ord", parent_activity_id="b0", activities=[b1], segments=c_segs)

    base_rep = validate_icom_balance(parent, child)
    assert base_rep.is_balanced, "Base configuration must be balanced"

    # Reversal test
    child_rev = Diagram(id="c_rev", parent_activity_id="b0", activities=[b1], segments=list(reversed(c_segs)))
    parent_rev = Diagram(id="p_rev", activities=[b0], segments=list(reversed(p_segs)))
    rep_rev = validate_icom_balance(parent_rev, child_rev)

    assert rep_rev.is_balanced == base_rep.is_balanced
    assert rep_rev.missing_on_decomposition == base_rep.missing_on_decomposition
    assert rep_rev.phantom_on_decomposition == base_rep.phantom_on_decomposition
    assert rep_rev.side_mismatches == base_rep.side_mismatches
    assert rep_rev.dangling_sectors_count == base_rep.dangling_sectors_count

    # 100 Random Permutations
    rng = random.Random(42)
    for trial in range(100):
        c_perm = list(c_segs)
        p_perm = list(p_segs)
        rng.shuffle(c_perm)
        rng.shuffle(p_perm)
        d_p = Diagram(id=f"p_{trial}", activities=[b0], segments=p_perm)
        d_c = Diagram(id=f"c_{trial}", parent_activity_id="b0", activities=[b1], segments=c_perm)
        r = validate_icom_balance(d_p, d_c)
        assert r.is_balanced is True, f"Failed at trial {trial}"
        assert r.dangling_sectors_count == 0

    print("PASS: 100 random permutations confirmed 100% segment order invariance.")

def test_decomposition_stub_creation_and_balance():
    print("\n=== TEST 6: Decomposition Stub Creation and Immediate Balance ===")
    b0 = make_box("box_0", "Top Activity", "A0")
    parent = Diagram(id="p_root", node_index="A-0", title="Root Context", activities=[b0])

    # 4 ICOM boundary arrows
    s_in = ArrowSegment(id="s1", stream_id="st1", stream_name="InputA", start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"))
    s_ctrl = ArrowSegment(id="s2", stream_id="st2", stream_name="ControlA", start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_0"))
    s_out = ArrowSegment(id="s3", stream_id="st3", stream_name="OutputA", start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"), end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER))
    s_mech = ArrowSegment(id="s4", stream_id="st4", stream_name="MechA", start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER), end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="box_0"))
    parent.segments = [s_in, s_ctrl, s_out, s_mech]

    child = decompose_activity(parent, "box_0")
    print(f"Child diagram generated: id={child.id}, node_index={child.node_index}, segments={len(child.segments)}, crosspoints={len(child.crosspoints)}")

    dangling = count_dangling_sectors(child)
    print(f"Child newly decomposed dangling sectors: {dangling}")
    assert dangling == 0, f"Decomposed child boundary stubs must NOT be marked dangling! Got {dangling}"

    rep = validate_icom_balance(parent, child)
    print(f"Immediate balance: {rep.is_balanced}, missing={rep.missing_on_decomposition}, phantom={rep.phantom_on_decomposition}, mismatches={rep.side_mismatches}")
    assert rep.is_balanced, f"Decomposed child diagram must immediately be balanced with parent! Details: {rep.details}"
    print("PASS: Decomposition stubs are immediately balanced and non-dangling.")

def test_self_feedback_loop_on_parent():
    print("\n=== TEST 7: Self-Feedback Loop on Parent Activity ===")
    b0 = make_box("box_0", "Loop Activity", "A0")
    # Loop starts at RIGHT (Output) of box_0 and loops back to LEFT (Input) of box_0
    s_feedback = ArrowSegment(
        id="s_fb", stream_id="st_fb", stream_name="FeedbackLoop",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
    )
    parent = Diagram(id="p_fb", activities=[b0], segments=[s_feedback])

    # Decomposing box_0 produces an output stub (RIGHT) and an input stub (LEFT) for FeedbackLoop
    child = decompose_activity(parent, "box_0")
    rep = validate_icom_balance(parent, child)
    print(f"Feedback loop balanced: {rep.is_balanced}, context_count={rep.context_boundary_arrows_count}, decomp_count={rep.decomposition_boundary_arrows_count}")
    assert rep.is_balanced
    assert rep.context_boundary_arrows_count == 2
    assert rep.decomposition_boundary_arrows_count == 2
    print("PASS: Self-feedback loop on parent registers both output and input endpoints.")

def main():
    test_dead_end_join()
    test_connected_join()
    test_multiset_stream_conservation()
    test_passthrough_arrows()
    test_segment_order_invariance()
    test_decomposition_stub_creation_and_balance()
    test_self_feedback_loop_on_parent()
    print("\n" + "="*80)
    print("ALL 7 CHALLENGER STRESS TESTS PASSED SUCCESSFULLY!")
    print("="*80)

if __name__ == "__main__":
    main()
