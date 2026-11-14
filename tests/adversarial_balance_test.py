"""Adversarial stress-test suite for slop_ramus.core.balance.

Empirical verification of ICOM Balance Validation:
1. Deep multi-level decomposition chains (A-0 -> A0 -> A1 -> A11).
2. Multi-box parent diagrams with auto-resolution of parent box.
3. Tunneling edge cases (mixed tunneled/untunneled, soft/hard, simple_soft).
4. Dangling sector topologies (forks missing outputs, joins missing inputs,
   joins missing outputs, orphaned spots, cyclic segments).
5. Extreme stream names (Cyrillic, Unicode, emojis, whitespace, empty).
6. Complex multi-branch streams (1-to-3+ forks, 3+-to-1 joins).
7. Pass-through boundary-to-boundary arrows on child diagram.
8. Stress & performance benchmarks (scaling to thousands of elements).
"""

from __future__ import annotations

import sys
import time
from typing import Any

from slop_ramus.core.balance import (
    ICOMBalanceReport,
    count_dangling_sectors,
    port_side_to_str,
    validate_icom_balance,
)
from slop_ramus.core.decomposition import decompose_activity, generate_boundary_stub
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
    Crosspoint,
    Diagram,
    Port,
    Stream,
)


def make_box(box_id: str, name: str, node: str = "A1") -> ActivityBox:
    return ActivityBox(
        id=box_id,
        node_number=node,
        name=name,
        bounds=FRectangle(100.0, 100.0, 120.0, 80.0),
    )


# ==============================================================================
# Suite 1: Deep multi-level decomposition chains (A-0 -> A0 -> A1 -> A11)
# ==============================================================================
def run_suite_1_deep_decomposition() -> dict[str, Any]:
    print("\n--- Suite 1: Deep Multi-Level Decomposition Chains ---")
    results = {}

    # Level 0: A-0 Context
    box_a0 = make_box("box_a0", "Enterprise System", "A0")
    diag_a_minus_0 = Diagram(id="diag_a_minus_0", title="A-0", node_index="A-0", activities=[box_a0])

    s_in_0 = ArrowSegment(
        id="s_in_0", stream_id="str_raw", stream_name="Raw Material",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_a0"),
    )
    s_ctrl_0 = ArrowSegment(
        id="s_ctrl_0", stream_id="str_spec", stream_name="Safety Standard",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_a0"),
    )
    s_out_0 = ArrowSegment(
        id="s_out_0", stream_id="str_prod", stream_name="Shipped Product",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_a0"),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    s_mech_0 = ArrowSegment(
        id="s_mech_0", stream_id="str_op", stream_name="Operator Workforce",
        start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="box_a0"),
    )
    diag_a_minus_0.segments = [s_in_0, s_ctrl_0, s_out_0, s_mech_0]

    # Decompose A-0 -> A0
    diag_a0 = decompose_activity(diag_a_minus_0, "box_a0", child_diagram_id="diag_a0")
    # Add boxes to A0
    box_a1 = make_box("box_a1", "Fabrication", "A1")
    box_a2 = make_box("box_a2", "Assembly", "A2")
    diag_a0.activities = [box_a1, box_a2]

    # Connect A0 stubs to internal boxes and add internal arrows
    # Connect input stub to box_a1
    seg_in_stub = next(s for s in diag_a0.segments if s.stream_name == "Raw Material")
    seg_in_stub.end_port = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_a1")

    # Connect ctrl stub to box_a1
    seg_ctrl_stub = next(s for s in diag_a0.segments if s.stream_name == "Safety Standard")
    seg_ctrl_stub.end_port = Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_a1")

    # Connect mech stub to box_a1
    seg_mech_stub = next(s for s in diag_a0.segments if s.stream_name == "Operator Workforce")
    seg_mech_stub.end_port = Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="box_a1")

    # Connect internal arrow from box_a1 to box_a2
    internal_seg_1 = ArrowSegment(
        id="s_int_1", stream_id="str_parts", stream_name="Fabricated Parts",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_a1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_a2"),
    )
    diag_a0.segments.append(internal_seg_1)

    # Connect output stub to box_a2
    seg_out_stub = next(s for s in diag_a0.segments if s.stream_name == "Shipped Product")
    seg_out_stub.start_port = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_a2")

    # Validate A-0 -> A0
    rep_0 = validate_icom_balance(diag_a_minus_0, diag_a0)
    results["L0_to_L1_balanced"] = rep_0.is_balanced
    print(f"L0 (A-0) -> L1 (A0) Balance: {rep_0.is_balanced} (Missing: {rep_0.missing_on_decomposition}, Details: {rep_0.details})")

    # Decompose A1 -> A1 diagram
    diag_a1 = decompose_activity(diag_a0, "box_a1", child_diagram_id="diag_a1")
    box_a11 = make_box("box_a11", "Milling", "A11")
    box_a12 = make_box("box_a12", "Grinding", "A12")
    diag_a1.activities = [box_a11, box_a12]

    # Wire A1 boundary stubs
    s_raw_a1 = next(s for s in diag_a1.segments if s.stream_name == "Raw Material")
    s_raw_a1.end_port = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_a11")

    s_std_a1 = next(s for s in diag_a1.segments if s.stream_name == "Safety Standard")
    s_std_a1.end_port = Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_a11")

    s_op_a1 = next(s for s in diag_a1.segments if s.stream_name == "Operator Workforce")
    s_op_a1.end_port = Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="box_a11")

    s_parts_a1 = next(s for s in diag_a1.segments if s.stream_name == "Fabricated Parts")
    s_parts_a1.start_port = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_a12")

    # Internal between A11 and A12
    diag_a1.segments.append(
        ArrowSegment(
            id="s_int_a1", stream_id="str_rough", stream_name="Rough Cuts",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_a11"),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_a12"),
        )
    )

    # Validate A0 -> A1
    rep_1 = validate_icom_balance(diag_a0, diag_a1, parent_activity_id="box_a1")
    results["L1_to_L2_balanced"] = rep_1.is_balanced
    print(f"L1 (A0) -> L2 (A1) Balance: {rep_1.is_balanced} (Missing: {rep_1.missing_on_decomposition})")

    # Decompose A11 -> A11 diagram
    diag_a11 = decompose_activity(diag_a1, "box_a11", child_diagram_id="diag_a11")
    box_a111 = make_box("box_a111", "Rough Cut Machine", "A111")
    diag_a11.activities = [box_a111]

    for s in diag_a11.segments:
        if s.start_port.connection_type == ConnectionType.BORDER:
            s.end_port = Port(side=s.start_port.side, connection_type=ConnectionType.FUNCTION, activity_id="box_a111")
        elif s.end_port.connection_type == ConnectionType.BORDER:
            s.start_port = Port(side=s.end_port.side, connection_type=ConnectionType.FUNCTION, activity_id="box_a111")

    rep_2 = validate_icom_balance(diag_a1, diag_a11, parent_activity_id="box_a11")
    results["L2_to_L3_balanced"] = rep_2.is_balanced
    print(f"L2 (A1) -> L3 (A11) Balance: {rep_2.is_balanced} (Missing: {rep_2.missing_on_decomposition})")

    # Now introduce deliberate discrepancy at L2: delete an incoming stub on A11
    diag_a11_broken = Diagram.from_dict(diag_a11.to_dict())
    diag_a11_broken.segments = [s for s in diag_a11_broken.segments if s.stream_name != "Raw Material"]
    rep_broken = validate_icom_balance(diag_a1, diag_a11_broken, parent_activity_id="box_a11")
    results["L3_broken_detected"] = (not rep_broken.is_balanced) and ("Raw Material" in rep_broken.missing_on_decomposition)
    print(f"L3 Deliberate Broken Check: is_balanced={rep_broken.is_balanced}, missing={rep_broken.missing_on_decomposition}")

    return results


# ==============================================================================
# Suite 2: Multi-box parent diagrams with auto-resolution
# ==============================================================================
def run_suite_2_parent_resolution() -> dict[str, Any]:
    print("\n--- Suite 2: Multi-Box Parent Auto-Resolution ---")
    results = {}

    b1 = make_box("b1", "Box 1", "A1")
    b2 = make_box("b2", "Box 2", "A2")
    b3 = make_box("b3", "Box 3", "A3")
    parent = Diagram(id="p", activities=[b1, b2, b3])

    # Segments on parent
    s1 = ArrowSegment(
        id="s1", stream_id="str1", stream_name="StreamForB2",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b2"),
    )
    parent.segments = [s1]

    # Child diagram with parent_activity_id = "b2"
    child_b2 = Diagram(id="c2", parent_activity_id="b2")
    c_s1 = ArrowSegment(
        id="cs1", stream_id="str1", stream_name="StreamForB2",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
    )
    child_b2.segments = [c_s1]

    # 2a: Auto-resolve via child.parent_activity_id
    rep_auto = validate_icom_balance(parent, child_b2)
    results["auto_resolve_via_child_prop"] = rep_auto.is_balanced
    print(f"Auto-resolve via child.parent_activity_id: {rep_auto.is_balanced}")

    # 2b: Explicit parent_activity_id overrides child property
    rep_explicit = validate_icom_balance(parent, child_b2, parent_activity_id="b1")
    # b1 has no arrows connected on parent, so child's "StreamForB2" is phantom
    results["explicit_parent_activity_override"] = (not rep_explicit.is_balanced) and ("StreamForB2" in rep_explicit.phantom_on_decomposition)
    print(f"Explicit override targeting b1: is_balanced={rep_explicit.is_balanced}, phantom={rep_explicit.phantom_on_decomposition}")

    # 2c: Unresolvable when parent has multiple boxes and child has None
    child_orphan = Diagram(id="c_orph", parent_activity_id=None)
    rep_unresolved = validate_icom_balance(parent, child_orphan)
    results["unresolvable_fails_cleanly"] = (not rep_unresolved.is_balanced) and any("Could not resolve" in d for d in rep_unresolved.details)
    print(f"Unresolvable multi-box handled cleanly: {rep_unresolved.is_balanced}")

    # 2d: Parent has 0 boxes
    parent_empty = Diagram(id="p_empty", activities=[])
    rep_empty = validate_icom_balance(parent_empty, child_b2)
    results["empty_parent_fails_cleanly"] = not rep_empty.is_balanced
    print(f"Empty parent handled cleanly: {rep_empty.is_balanced}")

    # 2e: child.parent_activity_id points to nonexistent ID
    child_ghost = Diagram(id="c_ghost", parent_activity_id="nonexistent_box_xyz")
    rep_ghost = validate_icom_balance(parent, child_ghost)
    results["nonexistent_parent_id_handled"] = (not rep_ghost.is_balanced) and any("Could not resolve" in d for d in rep_ghost.details)
    print(f"Nonexistent parent ID handled cleanly: {rep_ghost.is_balanced}")

    return results


# ==============================================================================
# Suite 3: Tunneling edge cases
# ==============================================================================
def run_suite_3_tunneling_edge_cases() -> dict[str, Any]:
    print("\n--- Suite 3: Tunneling Edge Cases ---")
    results = {}

    b0 = make_box("b0", "Box 0", "A0")
    parent = Diagram(id="p", activities=[b0])

    # Box 0 has 4 incoming arrows on TOP:
    # 1. Untunneled (NONE)
    # 2. Soft tunneled (SOFT)
    # 3. Hard tunneled (HARD)
    # 4. Simple Soft tunneled (SIMPLE_SOFT)
    s_none = ArrowSegment(
        id="s_none", stream_id="str1", stream_name="UntunneledCtrl",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0", tunnel_type=TunnelType.NONE),
    )
    s_soft = ArrowSegment(
        id="s_soft", stream_id="str2", stream_name="SoftCtrl",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0", tunnel_type=TunnelType.SOFT),
    )
    s_hard = ArrowSegment(
        id="s_hard", stream_id="str3", stream_name="HardCtrl",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0", tunnel_type=TunnelType.HARD),
    )
    s_simple = ArrowSegment(
        id="s_simple", stream_id="str4", stream_name="SimpleSoftCtrl",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0", tunnel_type=TunnelType.SIMPLE_SOFT),
    )
    parent.segments = [s_none, s_soft, s_hard, s_simple]

    # Child diagram decomposing b0
    b_child = make_box("b_child", "Child Box", "A1")
    child = Diagram(id="c", parent_activity_id="b0", activities=[b_child])

    # Scenario 3a: Child contains ONLY the untunneled arrow
    c_none = ArrowSegment(
        id="c_none", stream_id="str1", stream_name="UntunneledCtrl",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b_child"),
    )
    child.segments = [c_none]

    rep_3a = validate_icom_balance(parent, child)
    results["all_tunnel_types_suppressed"] = rep_3a.is_balanced
    print(f"Tunneled arrows suppressed (SOFT, HARD, SIMPLE_SOFT): {rep_3a.is_balanced}")

    # Scenario 3b: Child boundary mistakenly includes one of the tunneled arrows as untunneled stub
    c_soft_leak = ArrowSegment(
        id="c_leak", stream_id="str2", stream_name="SoftCtrl",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER, tunnel_type=TunnelType.NONE),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b_child"),
    )
    child_leaked = Diagram(id="c_leak", parent_activity_id="b0", activities=[b_child], segments=[c_none, c_soft_leak])
    rep_3b = validate_icom_balance(parent, child_leaked)
    results["leaked_tunneled_detected_as_phantom"] = (not rep_3b.is_balanced) and ("SoftCtrl" in rep_3b.phantom_on_decomposition)
    print(f"Untunneled stub of tunneled parent detected as phantom: {results['leaked_tunneled_detected_as_phantom']}")

    # Scenario 3c: Child boundary includes tunneled stub with tunnel_type=SOFT
    c_soft_valid = ArrowSegment(
        id="c_soft_ok", stream_id="str2", stream_name="SoftCtrl",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER, tunnel_type=TunnelType.SOFT),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b_child"),
    )
    child_proper_tunnel = Diagram(id="c_ok", parent_activity_id="b0", activities=[b_child], segments=[c_none, c_soft_valid])
    rep_3c = validate_icom_balance(parent, child_proper_tunnel)
    results["child_tunneled_stub_ignored"] = rep_3c.is_balanced
    print(f"Child tunneled stub properly ignored: {rep_3c.is_balanced}")

    return results


# ==============================================================================
# Suite 4: Dangling sector topologies
# ==============================================================================
def run_suite_4_dangling_topologies() -> dict[str, Any]:
    print("\n--- Suite 4: Dangling Sector Topologies ---")
    results = {}

    b1 = make_box("b1", "Box 1", "A1")

    # 4a: Fork with NO outgoing segments
    cp_fork_dead = Crosspoint(id="cp_fork_dead", type=CrosspointType.ONE_IN, in_segment_ids=["s_f_in"], out_segment_ids=[])
    s_f_in = ArrowSegment(
        id="s_f_in", stream_id="str1", stream_name="ForkIn",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_fork_dead"),
    )
    diag_4a = Diagram(id="d4a", activities=[b1], crosspoints=[cp_fork_dead], segments=[s_f_in])
    d_4a = count_dangling_sectors(diag_4a)
    results["fork_missing_outputs_detected"] = (d_4a > 0)
    print(f"Fork missing outputs detected: count = {d_4a}")

    # 4b: Join with NO incoming segments
    cp_join_no_in = Crosspoint(id="cp_join_no_in", type=CrosspointType.ONE_OUT, in_segment_ids=[], out_segment_ids=["s_j_out"])
    s_j_out = ArrowSegment(
        id="s_j_out", stream_id="str2", stream_name="JoinOut",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_join_no_in"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
    )
    diag_4b = Diagram(id="d4b", activities=[b1], crosspoints=[cp_join_no_in], segments=[s_j_out])
    d_4b = count_dangling_sectors(diag_4b)
    results["join_missing_inputs_detected"] = (d_4b > 0)
    print(f"Join missing inputs detected: count = {d_4b}")

    # 4c: Join with 2 incoming segments but NO outgoing segment (THE DISCOVERED BUG)
    cp_join_no_out = Crosspoint(id="cp_join_no_out", type=CrosspointType.ONE_OUT, in_segment_ids=["s_j1", "s_j2"], out_segment_ids=[])
    s_j1 = ArrowSegment(
        id="s_j1", stream_id="str3", stream_name="JoinIn1",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_join_no_out"),
    )
    s_j2 = ArrowSegment(
        id="s_j2", stream_id="str4", stream_name="JoinIn2",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_join_no_out"),
    )
    diag_4c = Diagram(id="d4c", activities=[b1], crosspoints=[cp_join_no_out], segments=[s_j1, s_j2])
    d_4c = count_dangling_sectors(diag_4c)
    results["join_missing_outputs_detected"] = (d_4c > 0)
    print(f"[BUG PROBE] Join missing outputs detected: count = {d_4c} (Expected > 0, got {d_4c})")

    # 4d: Orphaned spot connection (crosspoint not in diagram)
    s_orph_cp = ArrowSegment(
        id="s_orph", stream_id="str5", stream_name="OrphanCP",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="ghost_cp_999"),
    )
    diag_4d = Diagram(id="d4d", activities=[b1], segments=[s_orph_cp])
    d_4d = count_dangling_sectors(diag_4d)
    results["orphaned_crosspoint_detected"] = (d_4d > 0)
    print(f"Orphaned crosspoint detected: count = {d_4d}")

    # 4e: Cyclic segment (connected from cp to cp)
    cp_cycle = Crosspoint(id="cp_cyc", type=CrosspointType.ONE_IN, in_segment_ids=["s_cyc"], out_segment_ids=["s_cyc"])
    s_cyc = ArrowSegment(
        id="s_cyc", stream_id="str6", stream_name="Cycle",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_cyc"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_cyc"),
    )
    diag_4e = Diagram(id="d4e", activities=[b1], crosspoints=[cp_cycle], segments=[s_cyc])
    d_4e = count_dangling_sectors(diag_4e)
    results["cyclic_isolated_segment_dangling"] = (d_4e > 0)
    print(f"Cyclic isolated segment dangling: count = {d_4e}")

    return results


# ==============================================================================
# Suite 5: Extreme stream names
# ==============================================================================
def run_suite_5_extreme_names() -> dict[str, Any]:
    print("\n--- Suite 5: Extreme Stream Names ---")
    results = {}

    b0 = make_box("b0", "Box 0", "A0")
    b1 = make_box("b1", "Box 1", "A1")

    test_cases = [
        # Cyrillic
        ("Материалы и сырье", PortSide.LEFT),
        ("Управление качеством", PortSide.TOP),
        ("Готовая продукция (ГОСТ 15150-69)", PortSide.RIGHT),
        ("Персонал и оборудование", PortSide.BOTTOM),
        # Unicode / Emojis / Math
        ("📦 Inbound Cargo #123", PortSide.LEFT),
        ("λ-Calculus Engine ⚙️", PortSide.TOP),
        ("Output: 𝒳 = ∫ 𝑓(𝑡) 𝑑𝑡", PortSide.RIGHT),
        ("🛠️ Worker [42] & Robot (α)", PortSide.BOTTOM),
        # Whitespace
        ("  Leading and Trailing Spaces  ", PortSide.LEFT),
        ("Multi \t Tab \n String", PortSide.TOP),
    ]

    parent_segs = []
    child_segs = []

    for idx, (name, side) in enumerate(test_cases):
        # Parent segment
        if side == PortSide.RIGHT:
            s_p = ArrowSegment(
                id=f"p_{idx}", stream_id=f"st_{idx}", stream_name=name,
                start_port=Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
                end_port=Port(side=side, connection_type=ConnectionType.BORDER),
            )
            s_c = ArrowSegment(
                id=f"c_{idx}", stream_id=f"st_{idx}", stream_name=name.strip(),
                start_port=Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
                end_port=Port(side=side, connection_type=ConnectionType.BORDER),
            )
        else:
            s_p = ArrowSegment(
                id=f"p_{idx}", stream_id=f"st_{idx}", stream_name=name,
                start_port=Port(side=side, connection_type=ConnectionType.BORDER),
                end_port=Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            )
            s_c = ArrowSegment(
                id=f"c_{idx}", stream_id=f"st_{idx}", stream_name=name.strip(),
                start_port=Port(side=side, connection_type=ConnectionType.BORDER),
                end_port=Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            )
        parent_segs.append(s_p)
        child_segs.append(s_c)

    parent = Diagram(id="p_ext", activities=[b0], segments=parent_segs)
    child = Diagram(id="c_ext", parent_activity_id="b0", activities=[b1], segments=child_segs)

    rep = validate_icom_balance(parent, child)
    results["extreme_names_balanced"] = rep.is_balanced
    results["missing"] = rep.missing_on_decomposition
    results["mismatches"] = rep.side_mismatches
    print(f"Extreme Names Balance: {rep.is_balanced} (Context count: {rep.context_boundary_arrows_count})")

    # Empty and whitespace-only stream names
    s_empty = ArrowSegment(
        id="s_emp", stream_id="st_emp", stream_name="",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    s_space = ArrowSegment(
        id="s_spc", stream_id="st_spc", stream_name="    ",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    p_empty = Diagram(id="p_emp", activities=[b0], segments=[s_empty, s_space])
    c_empty = Diagram(id="c_emp", parent_activity_id="b0", activities=[b1], segments=[])
    rep_emp = validate_icom_balance(p_empty, c_empty)
    results["empty_stream_names_ignored"] = rep_emp.is_balanced
    print(f"Empty stream names ignored (balanced={rep_emp.is_balanced})")

    return results


# ==============================================================================
# Suite 6: Complex multi-branch streams (forks to 3+ boxes)
# ==============================================================================
def run_suite_6_multibranch() -> dict[str, Any]:
    print("\n--- Suite 6: Complex Multi-Branch Streams ---")
    results = {}

    b0 = make_box("b0", "Parent Box", "A0")
    s_in = ArrowSegment(
        id="sin", stream_id="st_flow", stream_name="MainFeed",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    parent = Diagram(id="p", activities=[b0], segments=[s_in])

    # Child diagram with 3 activity boxes
    b1 = make_box("b1", "Unit 1", "A1")
    b2 = make_box("b2", "Unit 2", "A2")
    b3 = make_box("b3", "Unit 3", "A3")

    # Boundary stub on child
    stub_seg, cp_fork = generate_boundary_stub(
        stream_id="st_flow",
        stream_name="MainFeed",
        side=PortSide.LEFT,
        is_incoming=True,
        pos=200.0,
        stub_id="stub_feed",
        crosspoint_id="cp_fork_feed",
    )

    # 3 outgoing branches from cp_fork to b1, b2, b3
    b_seg1 = ArrowSegment(
        id="b_seg1", stream_id="st_flow", stream_name="MainFeed",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_fork_feed"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
    )
    b_seg2 = ArrowSegment(
        id="b_seg2", stream_id="st_flow", stream_name="MainFeed",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_fork_feed"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b2"),
    )
    b_seg3 = ArrowSegment(
        id="b_seg3", stream_id="st_flow", stream_name="MainFeed",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_fork_feed"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b3"),
    )
    cp_fork.out_segment_ids = ["b_seg1", "b_seg2", "b_seg3"]

    child = Diagram(
        id="c", parent_activity_id="b0",
        activities=[b1, b2, b3],
        crosspoints=[cp_fork],
        segments=[stub_seg, b_seg1, b_seg2, b_seg3],
    )

    dangling = count_dangling_sectors(child)
    rep = validate_icom_balance(parent, child)

    results["fork_to_3_boxes_dangling_count"] = dangling
    results["fork_to_3_boxes_balanced"] = rep.is_balanced
    results["boundary_arrows_ratio"] = f"{rep.context_boundary_arrows_count}:{rep.decomposition_boundary_arrows_count}"
    print(f"1-to-3 Fork on child: balanced = {rep.is_balanced}, dangling = {dangling}, ratio = {results['boundary_arrows_ratio']}")

    return results


# ==============================================================================
# Suite 7: Pass-through arrows & duplicate stream names
# ==============================================================================
def run_suite_7_passthrough_and_duplicates() -> dict[str, Any]:
    print("\n--- Suite 7: Pass-Through Arrows & Stream Name Collisions ---")
    results = {}

    b0 = make_box("b0", "Box 0", "A0")

    # Case 7a: Pass-through where stream name is shared between parent input and output
    s_in = ArrowSegment(
        id="sin", stream_id="st_pass", stream_name="PassStream",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    s_out = ArrowSegment(
        id="sout", stream_id="st_pass", stream_name="PassStream",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    parent = Diagram(id="p", activities=[b0], segments=[s_in, s_out])

    # Direct border-to-border pass-through arrow on child
    c_pass = ArrowSegment(
        id="cpass", stream_id="st_pass", stream_name="PassStream",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    child_direct = Diagram(id="c_direct", parent_activity_id="b0", segments=[c_pass])

    rep_7a = validate_icom_balance(parent, child_direct)
    results["direct_passthrough_balanced"] = rep_7a.is_balanced
    results["direct_passthrough_details"] = rep_7a.details
    print(f"[BUG PROBE] Direct border-to-border pass-through balanced: {rep_7a.is_balanced}")
    print(f"Details: {rep_7a.details}")

    # Case 7b: Two distinct input arrows with the SAME stream name on parent
    s_in1 = ArrowSegment(
        id="sin1", stream_id="st_dup", stream_name="SharedName",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    s_in2 = ArrowSegment(
        id="sin2", stream_id="st_dup", stream_name="SharedName",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
    )
    parent_dup = Diagram(id="p_dup", activities=[b0], segments=[s_in1, s_in2])

    # Child only provides the TOP arrow, missing the LEFT arrow!
    c_stub2 = ArrowSegment(
        id="cin2", stream_id="st_dup", stream_name="SharedName",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
    )
    child_missing_one = Diagram(id="c_dup", parent_activity_id="b0", segments=[c_stub2])

    rep_7b = validate_icom_balance(parent_dup, child_missing_one)
    results["duplicate_stream_missing_arrow_detected"] = not rep_7b.is_balanced
    print(f"[BUG PROBE] Missing 1 of 2 arrows with same stream name detected as missing: {not rep_7b.is_balanced}")
    print(f"Report: is_balanced={rep_7b.is_balanced}, missing={rep_7b.missing_on_decomposition}, details={rep_7b.details}")

    return results


# ==============================================================================
# Suite 8: Stress & Performance Benchmarking
# ==============================================================================
def run_suite_8_stress_performance() -> dict[str, Any]:
    print("\n--- Suite 8: Stress & Performance Benchmarking ---")
    results = {}

    for num_activities, num_arrows in [(10, 50), (100, 500), (500, 2500), (1000, 5000)]:
        # Build parent diagram
        p_boxes = [make_box(f"pb_{i}", f"Parent Box {i}", f"A{i}") for i in range(num_activities)]
        target_box = p_boxes[0]

        p_segs = []
        c_segs = []
        for i in range(num_arrows):
            side = PortSide(i % 4)
            name = f"Stream_{i}"
            if side == PortSide.RIGHT:
                s_p = ArrowSegment(
                    id=f"ps_{i}", stream_id=f"st_{i}", stream_name=name,
                    start_port=Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id=target_box.id),
                    end_port=Port(side=side, connection_type=ConnectionType.BORDER),
                )
                s_c = ArrowSegment(
                    id=f"cs_{i}", stream_id=f"st_{i}", stream_name=name,
                    start_port=Port(side=side, connection_type=ConnectionType.BORDER),
                    end_port=Port(side=side, connection_type=ConnectionType.BORDER),
                )
            else:
                s_p = ArrowSegment(
                    id=f"ps_{i}", stream_id=f"st_{i}", stream_name=name,
                    start_port=Port(side=side, connection_type=ConnectionType.BORDER),
                    end_port=Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id=target_box.id),
                )
                s_c = ArrowSegment(
                    id=f"cs_{i}", stream_id=f"st_{i}", stream_name=name,
                    start_port=Port(side=side, connection_type=ConnectionType.BORDER),
                    end_port=Port(side=side, connection_type=ConnectionType.BORDER),
                )
            p_segs.append(s_p)
            c_segs.append(s_c)

        parent = Diagram(id="p_bench", activities=p_boxes, segments=p_segs)
        child = Diagram(id="c_bench", parent_activity_id=target_box.id, activities=p_boxes, segments=c_segs)

        t0 = time.perf_counter()
        rep = validate_icom_balance(parent, child)
        elapsed = time.perf_counter() - t0

        results[f"perf_{num_activities}act_{num_arrows}arr_time_sec"] = elapsed
        print(f"Bench {num_activities} boxes, {num_arrows} arrows: {elapsed:.4f}s (balanced={rep.is_balanced})")

    return results


def main() -> None:
    print("=" * 80)
    print("SLOP_RAMUS EMPIRICAL ADVERSARIAL CHALLENGER SUITE")
    print("Target: slop_ramus.core.balance (ICOM Balance Validation)")
    print("=" * 80)

    s1 = run_suite_1_deep_decomposition()
    s2 = run_suite_2_parent_resolution()
    s3 = run_suite_3_tunneling_edge_cases()
    s4 = run_suite_4_dangling_topologies()
    s5 = run_suite_5_extreme_names()
    s6 = run_suite_6_multibranch()
    s7 = run_suite_7_passthrough_and_duplicates()
    s8 = run_suite_8_stress_performance()

    print("\n" + "=" * 80)
    print("SUMMARY OF EMPIRICAL FINDINGS:")
    print("=" * 80)
    print("Suite 1 Deep Decomposition:", s1)
    print("Suite 2 Parent Resolution:", s2)
    print("Suite 3 Tunneling:", s3)
    print("Suite 4 Dangling Topologies:", s4)
    print("Suite 5 Extreme Names:", s5)
    print("Suite 6 Multi-branch:", s6)
    print("Suite 7 Pass-Through & Duplicates:", s7)
    print("Suite 8 Performance:", s8)


if __name__ == "__main__":
    main()
