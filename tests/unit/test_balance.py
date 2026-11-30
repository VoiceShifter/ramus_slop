"""Unit tests for slop_ramus.core.balance verifying ICOM balance validation."""

import pytest

from slop_ramus.core.balance import (
    ICOMBalanceReport,
    count_dangling_sectors,
    port_side_to_str,
    validate_icom_balance,
)
from slop_ramus.core.decomposition import decompose_activity
from slop_ramus.core.enums import ConnectionType, CrosspointType, PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Crosspoint, Diagram, Port


def make_box(box_id: str, name: str, node: str = "A1") -> ActivityBox:
    return ActivityBox(
        id=box_id,
        node_number=node,
        name=name,
        bounds=FRectangle(100.0, 100.0, 120.0, 80.0),
    )


def test_port_side_to_str():
    assert port_side_to_str(PortSide.RIGHT) == "right"
    assert port_side_to_str(PortSide.BOTTOM) == "bottom"
    assert port_side_to_str(PortSide.LEFT) == "left"
    assert port_side_to_str(PortSide.TOP) == "top"
    assert port_side_to_str(0) == "right"
    assert port_side_to_str(1) == "bottom"
    assert port_side_to_str(2) == "left"
    assert port_side_to_str(3) == "top"
    assert port_side_to_str("Input") == "left"
    assert port_side_to_str("Control") == "top"
    assert port_side_to_str("Output") == "right"
    assert port_side_to_str("Mechanism") == "bottom"
    assert port_side_to_str("UNKNOWN_VAL") == "unknown"


def test_balanced_diagram():
    # 1. Parent Diagram with Box A0
    box_a0 = make_box("box_0", "Manage Enterprise", "A0")
    parent = Diagram(id="diag_p", title="A-0 Context", node_index="A-0", activities=[box_a0])

    # Inputs/Controls/Outputs/Mechanisms on parent box
    s_in = ArrowSegment(
        id="s1",
        stream_id="str1",
        stream_name="Order",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
    )
    s_ctrl = ArrowSegment(
        id="s2",
        stream_id="str2",
        stream_name="Regulations",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
    )
    s_out = ArrowSegment(
        id="s3",
        stream_id="str3",
        stream_name="Product",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    s_mech = ArrowSegment(
        id="s4",
        stream_id="str4",
        stream_name="Equipment",
        start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
    )
    parent.segments = [s_in, s_ctrl, s_out, s_mech]

    # 2. Child Decomposition Diagram
    box_a1 = make_box("box_1", "Production", "A1")
    child = Diagram(
        id="diag_c",
        title="A0 Decomposition",
        node_index="A0",
        parent_activity_id="box_0",
        activities=[box_a1],
    )

    # Matching boundary stubs
    c_in = ArrowSegment(
        id="c1",
        stream_id="str1",
        stream_name="Order",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
    )
    c_ctrl = ArrowSegment(
        id="c2",
        stream_id="str2",
        stream_name="Regulations",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
    )
    c_out = ArrowSegment(
        id="c3",
        stream_id="str3",
        stream_name="Product",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    c_mech = ArrowSegment(
        id="c4",
        stream_id="str4",
        stream_name="Equipment",
        start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
    )
    child.segments = [c_in, c_ctrl, c_out, c_mech]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is True
    assert len(report.missing_on_decomposition) == 0
    assert len(report.phantom_on_decomposition) == 0
    assert len(report.side_mismatches) == 0
    assert report.dangling_sectors_count == 0
    assert report.context_boundary_arrows_count == 4
    assert report.decomposition_boundary_arrows_count == 4


def test_missing_on_decomposition():
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])
    parent.segments = [
        ArrowSegment(
            id="s1",
            stream_id="str1",
            stream_name="Order",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        ),
        ArrowSegment(
            id="s2",
            stream_id="str2",
            stream_name="Budget",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        ),
    ]

    box_a1 = make_box("box_1", "Production")
    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0", activities=[box_a1])
    # Child only has "Order", missing "Budget"
    child.segments = [
        ArrowSegment(
            id="c1",
            stream_id="str1",
            stream_name="Order",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
        ),
    ]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is False
    assert report.missing_on_decomposition == ["Budget"]
    assert report.phantom_on_decomposition == []
    assert report.side_mismatches == []


def test_phantom_on_decomposition():
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])
    parent.segments = [
        ArrowSegment(
            id="s1",
            stream_id="str1",
            stream_name="Order",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        ),
    ]

    box_a1 = make_box("box_1", "Production")
    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0", activities=[box_a1])
    child.segments = [
        ArrowSegment(
            id="c1",
            stream_id="str1",
            stream_name="Order",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
        ),
        # Phantom arrow on child boundary: "Unexpected Flow"
        ArrowSegment(
            id="c2",
            stream_id="str_extra",
            stream_name="Unexpected Flow",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
        ),
    ]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is False
    assert report.missing_on_decomposition == []
    assert report.phantom_on_decomposition == ["Unexpected Flow"]
    assert report.side_mismatches == []


def test_side_mismatch():
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])
    parent.segments = [
        # Input (LEFT) on parent
        ArrowSegment(
            id="s1",
            stream_id="str1",
            stream_name="Raw Data",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        ),
    ]

    box_a1 = make_box("box_1", "Production")
    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0", activities=[box_a1])
    # Control (TOP) on child -> Mismatch!
    child.segments = [
        ArrowSegment(
            id="c1",
            stream_id="str1",
            stream_name="Raw Data",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
        ),
    ]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is False
    assert len(report.side_mismatches) == 1
    assert report.side_mismatches[0] == {
        "stream": "Raw Data",
        "parent_side": "left",
        "child_side": "top",
    }
    assert report.missing_on_decomposition == []
    assert report.phantom_on_decomposition == []


def test_tunneled_arrow_exclusion():
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])
    # Tunneled Control arrow on parent box (soft tunnel)
    parent.segments = [
        ArrowSegment(
            id="s1",
            stream_id="str1",
            stream_name="Internal Audit",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(
                side=PortSide.TOP,
                connection_type=ConnectionType.FUNCTION,
                activity_id="box_0",
                tunnel_type=TunnelType.SOFT,
            ),
        ),
    ]

    box_a1 = make_box("box_1", "Production")
    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0", activities=[box_a1])
    # Soft tunnel on the child boundary. Ramus' isTunnelSoft only excludes
    # SOFT/SIMPLE_SOFT from boundary accounting - HARD (0) is the stored
    # default of an ordinary sector border, so it stays in the boundary.
    child.segments = [
        ArrowSegment(
            id="c1",
            stream_id="str2",
            stream_name="Local Sensor",
            start_port=Port(
                side=PortSide.LEFT,
                connection_type=ConnectionType.BORDER,
                tunnel_type=TunnelType.SOFT,
            ),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
        ),
    ]

    report = validate_icom_balance(parent, child)
    # Neither should be reported as missing or phantom because both are tunneled!
    assert report.is_balanced is True
    assert report.missing_on_decomposition == []
    assert report.phantom_on_decomposition == []
    assert report.side_mismatches == []
    assert report.dangling_sectors_count == 0


def test_dangling_sector_detection():
    box_a1 = make_box("box_1", "Production")
    # Fork crosspoint with NO outgoing branches
    dead_cp = Crosspoint(
        id="cp1",
        type=CrosspointType.ONE_IN,
        in_segment_ids=["s_dangle"],
        out_segment_ids=[],
    )
    diag = Diagram(id="d", title="D", node_index="A0", activities=[box_a1], crosspoints=[dead_cp])

    dangling_seg = ArrowSegment(
        id="s_dangle",
        stream_id="str1",
        stream_name="Dangling Arrow",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp1"),
    )
    diag.segments = [dangling_seg]

    count = count_dangling_sectors(diag)
    assert count == 1

    # Validate in balance report
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[make_box("box_0", "P")])
    diag.parent_activity_id = "box_0"
    report = validate_icom_balance(parent, diag)
    assert report.is_balanced is False
    assert report.dangling_sectors_count == 1


def test_dangling_orphaned_ports():
    """Verify orphaned FUNCTION port or None port counts as dangling."""
    diag = Diagram(id="d", title="D", node_index="A0", activities=[make_box("b1", "B1")])

    # End port references non-existent activity "ghost_box"
    s_bad_func = ArrowSegment(
        id="s_bad",
        stream_id="str1",
        stream_name="Bad",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="ghost_box"),
    )
    diag.segments = [s_bad_func]
    assert count_dangling_sectors(diag) == 1

    # Endpoint is None
    s_none_port = ArrowSegment(
        id="s_none",
        stream_id="str2",
        stream_name="None Port",
        start_port=None,  # type: ignore[arg-type]
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    diag.segments = [s_none_port]
    assert count_dangling_sectors(diag) == 1


def test_none_diagram_handling():
    report = validate_icom_balance(None, None)
    assert report.is_balanced is False
    assert len(report.details) > 0


def test_unresolvable_parent_activity():
    """Verify that multiple parent activities without parent_activity_id cannot resolve."""
    parent = Diagram(
        id="p",
        title="P",
        node_index="A0",
        activities=[make_box("b1", "B1"), make_box("b2", "B2")],
    )
    child = Diagram(id="c", title="C", node_index="A1")
    report = validate_icom_balance(parent, child)
    assert report.is_balanced is False
    assert any("Could not resolve parent activity box" in d for d in report.details)


def test_self_feedback_loop_on_parent():
    """Verify that a feedback loop arrow on the parent box is tracked on both exit and entry."""
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])

    # Feedback loop: exits box_0 on RIGHT (Output), loops around and re-enters on TOP (Control)
    s_feedback = ArrowSegment(
        id="s_fb",
        stream_id="str_fb",
        stream_name="Feedback Signal",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
    )
    parent.segments = [s_feedback]

    box_a1 = make_box("box_1", "Production")
    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0", activities=[box_a1])

    # Child has matching exit stub on RIGHT and entry stub on TOP
    child.segments = [
        ArrowSegment(
            id="c_out",
            stream_id="str_fb",
            stream_name="Feedback Signal",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        ),
        ArrowSegment(
            id="c_in",
            stream_id="str_fb",
            stream_name="Feedback Signal",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
        ),
    ]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is True
    assert report.context_boundary_arrows_count == 2
    assert report.decomposition_boundary_arrows_count == 2


def test_pass_through_arrow_on_child():
    """Verify pass-through arrow from boundary to boundary on child diagram balances both sides on parent."""
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])
    parent.segments = [
        ArrowSegment(
            id="s_in",
            stream_id="s1",
            stream_name="PassThrough",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        ),
        ArrowSegment(
            id="s_out",
            stream_id="s1",
            stream_name="PassThrough",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        ),
    ]

    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0")
    # Pass-through: enters LEFT border, exits RIGHT border
    pass_seg = ArrowSegment(
        id="c_pass",
        stream_id="s1",
        stream_name="PassThrough",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    child.segments = [pass_seg]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is True
    assert report.context_boundary_arrows_count == 2
    assert report.decomposition_boundary_arrows_count == 2


def test_whitespace_normalization():
    """Verify that trailing and leading whitespace in stream names is normalized."""
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[make_box("b0", "B0")])
    parent.segments = [
        ArrowSegment(
            id="s1",
            stream_id="str1",
            stream_name="  Customer Order  ",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
        )
    ]

    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="b0")
    child.segments = [
        ArrowSegment(
            id="c1",
            stream_id="str1",
            stream_name="Customer Order",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        )
    ]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is True
    assert report.missing_on_decomposition == []


def test_icom_balance_report_to_dict():
    rep = ICOMBalanceReport(
        is_balanced=True,
        missing_on_decomposition=[],
        phantom_on_decomposition=[],
        side_mismatches=[],
        dangling_sectors_count=0,
        details=["OK"],
        context_boundary_arrows_count=2,
        decomposition_boundary_arrows_count=2,
    )
    d = rep.to_dict()
    assert d["is_balanced"] is True
    assert d["context_boundary_arrows_count"] == 2
    assert d["decomposition_boundary_arrows_count"] == 2


def test_dead_end_join_detected():
    """Verify dead-end Join crosspoints (>=2 inputs, 0 outputs) are detected as dangling."""
    box = ActivityBox(id="b1", node_number="A1", name="Box", bounds=FRectangle(10, 10, 100, 50))
    cp_dead_join = Crosspoint(
        id="cp_join_dead",
        type=CrosspointType.ONE_OUT,
        in_segment_ids=["s_in1", "s_in2"],
        out_segment_ids=[],
    )
    s1 = ArrowSegment(
        id="s_in1", stream_id="str1", stream_name="Input1",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_join_dead"),
    )
    s2 = ArrowSegment(
        id="s_in2", stream_id="str2", stream_name="Input2",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_join_dead"),
    )
    diag = Diagram(id="d_join", activities=[box], segments=[s1, s2], crosspoints=[cp_dead_join])

    dangling_count = count_dangling_sectors(diag)
    assert dangling_count == 2, f"Expected 2 dangling sectors for dead-end join, got {dangling_count}"


def test_connected_join_not_dangling():
    """Verify fully connected Join crosspoint (>=2 inputs, >=1 output) is valid."""
    box1 = ActivityBox(id="b1", node_number="A1", name="Box1", bounds=FRectangle(10, 10, 100, 50))
    box2 = ActivityBox(id="b2", node_number="A2", name="Box2", bounds=FRectangle(200, 10, 100, 50))
    cp_join = Crosspoint(
        id="cp_join_ok",
        type=CrosspointType.ONE_OUT,
        in_segment_ids=["s_in1", "s_in2"],
        out_segment_ids=["s_out"],
    )
    s1 = ArrowSegment(
        id="s_in1", stream_id="str1", stream_name="Flow",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_join_ok"),
    )
    s2 = ArrowSegment(
        id="s_in2", stream_id="str1", stream_name="Flow",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_join_ok"),
    )
    s_out = ArrowSegment(
        id="s_out", stream_id="str1", stream_name="Flow",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_join_ok"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b2"),
    )
    diag = Diagram(id="d_join_ok", activities=[box1, box2], segments=[s1, s2, s_out], crosspoints=[cp_join])

    assert count_dangling_sectors(diag) == 0


def test_decomposition_boundary_stubs_not_dangling():
    """Verify newly decomposed boundary stubs (is_dlevel=True, total_conns=1) are not dangling."""
    parent = Diagram(id="p", title="Parent", node_index="A-0")
    box = ActivityBox(id="b0", node_number="A0", name="System", bounds=FRectangle(100, 100, 200, 100))
    parent.activities.append(box)

    for side, name in [(PortSide.LEFT, "In"), (PortSide.TOP, "Ctrl"), (PortSide.RIGHT, "Out"), (PortSide.BOTTOM, "Mech")]:
        if side == PortSide.RIGHT:
            s = ArrowSegment(
                id=f"s_{name}", stream_id=f"str_{name}", stream_name=name,
                start_port=Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
                end_port=Port(side=side, connection_type=ConnectionType.BORDER),
            )
        else:
            s = ArrowSegment(
                id=f"s_{name}", stream_id=f"str_{name}", stream_name=name,
                start_port=Port(side=side, connection_type=ConnectionType.BORDER),
                end_port=Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            )
        parent.segments.append(s)

    child = decompose_activity(parent, "b0")
    assert count_dangling_sectors(child) == 0
    report = validate_icom_balance(parent, child)
    assert report.is_balanced is True
    assert report.dangling_sectors_count == 0


def test_self_feedback_loop_on_parent_balanced_both_orders():
    """Verify that a self-feedback loop on parent box is balanced in both forward and reversed child orders."""
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])

    # Feedback loop: exits box_0 on RIGHT (Output), loops around and re-enters on TOP (Control)
    s_feedback = ArrowSegment(
        id="s_fb",
        stream_id="str_fb",
        stream_name="Feedback Signal",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
    )
    parent.segments = [s_feedback]

    box_a1 = make_box("box_1", "Production")
    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0", activities=[box_a1])

    # Child must have both exit stub on RIGHT and entry stub on TOP
    child.segments = [
        ArrowSegment(
            id="c_out",
            stream_id="str_fb",
            stream_name="Feedback Signal",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        ),
        ArrowSegment(
            id="c_in",
            stream_id="str_fb",
            stream_name="Feedback Signal",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
        ),
    ]

    # Verify forward order
    report_fwd = validate_icom_balance(parent, child)
    assert report_fwd.is_balanced is True
    assert report_fwd.context_boundary_arrows_count == 2
    assert report_fwd.decomposition_boundary_arrows_count == 2

    # Verify reversed order (Order Invariance)
    child.segments.reverse()
    report_rev = validate_icom_balance(parent, child)
    assert report_rev.is_balanced is True
    assert report_rev.side_mismatches == []


def test_self_feedback_loop_missing_stub_detected():
    """Verify missing stub in feedback loop is flagged as missing on decomposition."""
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])
    s_feedback = ArrowSegment(
        id="s_fb",
        stream_id="str_fb",
        stream_name="Feedback Signal",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
    )
    parent.segments = [s_feedback]

    box_a1 = make_box("box_1", "Production")
    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0", activities=[box_a1])
    # Child only provides output stub on RIGHT, missing TOP stub
    child.segments = [
        ArrowSegment(
            id="c_out",
            stream_id="str_fb",
            stream_name="Feedback Signal",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_1"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        ),
    ]
    report = validate_icom_balance(parent, child)
    assert report.is_balanced is False
    assert report.missing_on_decomposition == ["Feedback Signal"]
    assert any("ICOM: top" in d for d in report.details)


def test_pass_through_arrow_on_child_balanced():
    """Verify border-to-border pass-through arrow matches parent input and output."""
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])
    parent.segments = [
        ArrowSegment(
            id="s_in",
            stream_id="s1",
            stream_name="PassThrough",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        ),
        ArrowSegment(
            id="s_out",
            stream_id="s1",
            stream_name="PassThrough",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        ),
    ]

    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0")
    # Pass-through: enters LEFT border, exits RIGHT border
    pass_seg = ArrowSegment(
        id="c_pass",
        stream_id="s1",
        stream_name="PassThrough",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    child.segments = [pass_seg]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is True
    assert report.context_boundary_arrows_count == 2
    assert report.decomposition_boundary_arrows_count == 2


def test_pass_through_arrow_phantom_on_child():
    """Verify child pass-through exit border without parent output is flagged as phantom."""
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])
    parent.segments = [
        ArrowSegment(
            id="s_in",
            stream_id="s1",
            stream_name="PassThrough",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        ),
    ]

    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0")
    pass_seg = ArrowSegment(
        id="c_pass",
        stream_id="s1",
        stream_name="PassThrough",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    child.segments = [pass_seg]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is False
    assert report.phantom_on_decomposition == ["PassThrough"]
    assert any("ICOM: right" in d for d in report.details)


def test_duplicate_stream_name_multiplicity():
    """Verify multiplicity conservation when multiple arrows share the same stream name."""
    box_a0 = make_box("box_0", "Manage Enterprise")
    parent = Diagram(id="p", title="P", node_index="A-0", activities=[box_a0])
    parent.segments = [
        ArrowSegment(
            id="s1", stream_id="str1", stream_name="Shared Stream",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        ),
        ArrowSegment(
            id="s2", stream_id="str2", stream_name="Shared Stream",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
        ),
    ]

    child = Diagram(id="c", title="C", node_index="A0", parent_activity_id="box_0")
    # Child only provides the TOP arrow
    child.segments = [
        ArrowSegment(
            id="c1", stream_id="str2", stream_name="Shared Stream",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        ),
    ]

    report = validate_icom_balance(parent, child)
    assert report.is_balanced is False
    assert report.missing_on_decomposition == ["Shared Stream"]
    assert report.side_mismatches == []
