"""Unit tests for slop_ramus.core.decomposition."""

import sys

import pytest

from slop_ramus.core.balance import validate_icom_balance
from slop_ramus.core.decomposition import (
    calculate_proportional_position,
    decompose_activity,
    derive_child_node_index,
    generate_boundary_stub,
    sync_all_boundary_visuals,
    sync_boundary_visuals,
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


def test_calculate_proportional_position():
    """Verify coordinate mapping and clamping logic."""
    # Midpoint of box face
    pos = calculate_proportional_position(150.0, 100.0, 100.0, 800.0)
    assert pos == pytest.approx(400.0)

    # Low clamped ratio (0.05 clamped to 0.1)
    pos_low = calculate_proportional_position(105.0, 100.0, 100.0, 800.0)
    assert pos_low == pytest.approx(80.0)

    # High clamped ratio (0.95 clamped to 0.9)
    pos_high = calculate_proportional_position(195.0, 100.0, 100.0, 800.0)
    assert pos_high == pytest.approx(720.0)

    # Zero dimension fallback
    pos_zero = calculate_proportional_position(100.0, 100.0, 0.0, 800.0)
    assert pos_zero == pytest.approx(400.0)


def test_generate_boundary_stub_vectors():
    """Verify exact 30px vector directions for all 4 ICOM roles."""
    w, h = 800.0, 555.0
    pos = 200.0

    # 1. Input (LEFT)
    stub_in, cp_in = generate_boundary_stub("s1", "Input", PortSide.LEFT, True, pos, w, h)
    assert stub_in.points[0] == Point(7.0, 200.0)
    assert stub_in.points[1] == Point(37.0, 200.0)
    assert cp_in.type == CrosspointType.ONE_IN
    assert cp_in.is_dlevel is True

    # 2. Control (TOP)
    stub_ctrl, cp_ctrl = generate_boundary_stub("s2", "Control", PortSide.TOP, True, pos, w, h)
    assert stub_ctrl.points[0] == Point(200.0, 7.0)
    assert stub_ctrl.points[1] == Point(200.0, 37.0)
    assert cp_ctrl.type == CrosspointType.ONE_IN
    assert cp_ctrl.is_dlevel is True

    # 3. Mechanism (BOTTOM) - Points UP into diagram!
    stub_mech, cp_mech = generate_boundary_stub("s3", "Mechanism", PortSide.BOTTOM, True, pos, w, h)
    assert stub_mech.points[0] == Point(200.0, 548.0)  # 555 - 7
    assert stub_mech.points[1] == Point(200.0, 518.0)  # 555 - 37
    assert cp_mech.type == CrosspointType.ONE_IN
    assert cp_mech.is_dlevel is True

    # 4. Output (RIGHT) - Points right towards border!
    stub_out, cp_out = generate_boundary_stub("s4", "Output", PortSide.RIGHT, False, pos, w, h)
    assert stub_out.points[0] == Point(763.0, 200.0)  # 800 - 37
    assert stub_out.points[1] == Point(793.0, 200.0)  # 800 - 7
    assert cp_out.type == CrosspointType.ONE_OUT
    assert cp_out.is_dlevel is True


def test_decompose_activity_full_icom():
    """Verify complete parent-to-child decomposition with all 4 ICOM arrows."""
    parent = Diagram(
        id="diag_ctx",
        title="Context",
        node_index="A-0",
        width=800.0,
        height=555.0,
    )
    box = ActivityBox(
        id="box_a0",
        node_number="A0",
        name="Manage Enterprise",
        bounds=FRectangle(200.0, 150.0, 200.0, 100.0),
    )
    parent.activities.append(box)

    # 4 arrows connecting to box A0
    arrows = [
        # Input on Left at y=175 (ratio = (175-150)/100 = 0.25)
        ArrowSegment(
            id="arr_i",
            stream_id="str_i",
            stream_name="Raw Material",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_a0"),
            points=[Point(7.0, 175.0), Point(200.0, 175.0)],
        ),
        # Control on Top at x=300 (ratio = (300-200)/200 = 0.5)
        ArrowSegment(
            id="arr_c",
            stream_id="str_c",
            stream_name="Budget",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_a0"),
            points=[Point(300.0, 7.0), Point(300.0, 150.0)],
        ),
        # Output on Right at y=200 (ratio = (200-150)/100 = 0.5)
        ArrowSegment(
            id="arr_o",
            stream_id="str_o",
            stream_name="Finished Product",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_a0"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(400.0, 200.0), Point(793.0, 200.0)],
        ),
        # Mechanism on Bottom at x=350 (ratio = (350-200)/200 = 0.75)
        ArrowSegment(
            id="arr_m",
            stream_id="str_m",
            stream_name="Workers",
            start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="box_a0"),
            points=[Point(350.0, 548.0), Point(350.0, 250.0)],
        ),
    ]
    parent.segments.extend(arrows)

    child = decompose_activity(parent, "box_a0")

    # Assertions
    assert box.decomposition_id == child.id
    assert child.parent_activity_id == "box_a0"
    assert child.node_index == "A0"
    assert len(child.segments) == 4
    assert len(child.crosspoints) == 4

    # Verify projected coordinates
    # Input ratio 0.25 * 555 = 138.75
    stub_i = next(s for s in child.segments if s.stream_name == "Raw Material")
    assert stub_i.points[0].y == pytest.approx(138.75)

    # Control ratio 0.5 * 800 = 400.0
    stub_c = next(s for s in child.segments if s.stream_name == "Budget")
    assert stub_c.points[0].x == pytest.approx(400.0)

    # Output ratio 0.5 * 555 = 277.5
    stub_o = next(s for s in child.segments if s.stream_name == "Finished Product")
    assert stub_o.points[0].y == pytest.approx(277.5)

    # Mechanism ratio 0.75 * 800 = 600.0
    stub_m = next(s for s in child.segments if s.stream_name == "Workers")
    assert stub_m.points[0].x == pytest.approx(600.0)
    assert stub_m.points[0].y == pytest.approx(548.0)
    assert stub_m.points[1].y == pytest.approx(518.0)  # points UP


def test_tunneling_arrows_are_transferred():
    """Tunneled arrows DO become boundary stubs.

    The original's MovingArea.addLevel() transfers every sector of the
    decomposed function - tunneled or not - and the tunnel type is carried
    onto the stub so the ICOM balance validator (which ignores tunneled
    arrows on both sides) stays consistent.
    """
    parent = Diagram(id="p1", title="Parent", node_index="A0")
    box = ActivityBox(id="b1", node_number="A1", name="Box", bounds=FRectangle(100, 100, 100, 100))
    parent.activities.append(box)

    # Tunneled input (SOFT)
    arr_tunneled = ArrowSegment(
        id="a_soft",
        stream_id="s1",
        stream_name="Local Input",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="b1",
            tunnel_type=TunnelType.SOFT,
        ),
    )
    # Untunneled output
    arr_normal = ArrowSegment(
        id="a_norm",
        stream_id="s2",
        stream_name="Public Output",
        start_port=Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="b1",
            tunnel_type=TunnelType.NONE,
        ),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
    )
    parent.segments.extend([arr_tunneled, arr_normal])

    child = decompose_activity(parent, "b1")
    assert len(child.segments) == 2
    tunneled = next(
        s for s in child.segments if s.stream_name == "Local Input"
    )
    assert tunneled.start_port.tunnel_type == TunnelType.SOFT
    normal = next(
        s for s in child.segments if s.stream_name == "Public Output"
    )
    assert normal.end_port.tunnel_type == TunnelType.NONE


def test_hierarchical_node_index_generation():
    """Verify node index progression: A-0 -> A0 -> A1 -> A13."""
    assert derive_child_node_index("A-0", "A0") == "A0"
    assert derive_child_node_index("A-0", "0") == "A0"
    assert derive_child_node_index("A0", "1") == "A1"
    assert derive_child_node_index("A0", "A1") == "A1"
    assert derive_child_node_index("A1", "A12") == "A12"
    assert derive_child_node_index("A1", "3") == "A13"

    diag_a_0 = Diagram(id="d0", title="Root", node_index="A-0")
    b0 = ActivityBox(id="b0", node_number="A0", name="Context Box", bounds=FRectangle(0, 0, 10, 10))
    diag_a_0.activities.append(b0)
    d_a0 = decompose_activity(diag_a_0, "b0")
    assert d_a0.node_index == "A0"

    b1 = ActivityBox(id="b1", node_number="1", name="Child Box 1", bounds=FRectangle(0, 0, 10, 10))
    d_a0.activities.append(b1)
    d_a1 = decompose_activity(d_a0, "b1")
    assert d_a1.node_index == "A1"

    b13 = ActivityBox(id="b13", node_number="3", name="Sub-child Box 13", bounds=FRectangle(0, 0, 10, 10))
    d_a1.activities.append(b13)
    d_a13 = decompose_activity(d_a1, "b13")
    assert d_a13.node_index == "A13"


def test_derive_child_node_index_a0_box1():
    """Verify derive_child_node_index('A0', '1') yields 'A1' and other A0 digit combinations."""
    assert derive_child_node_index("A0", "1") == "A1"
    assert derive_child_node_index("A0", "A1") == "A1"
    assert derive_child_node_index("A0", "A01") == "A1"
    assert derive_child_node_index("A0", "01") == "A1"
    assert derive_child_node_index("A0", "2") == "A2"
    assert derive_child_node_index("A0", "A2") == "A2"
    assert derive_child_node_index("A0", "3") == "A3"
    assert derive_child_node_index("A0", "10") == "A10"


def test_complex_12_arrow_decomposition_balance():
    """Verify end-to-end integration invariant with 12 ICOM boundary arrows.

    Asserts that validate_icom_balance(parent, decompose_activity(parent, box_id))
    passes with is_balanced == True and dangling_sectors_count == 0.
    """
    parent = Diagram(
        id="p_complex",
        title="Enterprise System Context",
        node_index="A0",
        width=800.0,
        height=555.0,
    )
    box_main = ActivityBox(
        id="box_main",
        node_number="1",
        name="Process Orders & Manufacturing",
        bounds=FRectangle(200.0, 150.0, 400.0, 250.0),
    )
    box_aux = ActivityBox(
        id="box_aux",
        node_number="2",
        name="Auxiliary Facility",
        bounds=FRectangle(650.0, 450.0, 100.0, 80.0),
    )
    parent.activities.extend([box_main, box_aux])

    # 1. 3 Input arrows (LEFT -> box_main LEFT)
    for i in range(1, 4):
        y_pos = 150.0 + i * 50.0
        parent.segments.append(
            ArrowSegment(
                id=f"arr_inp_{i}",
                stream_id=f"str_inp_{i}",
                stream_name=f"Input Material {i}",
                start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
                end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_main"),
                points=[Point(7.0, y_pos), Point(200.0, y_pos)],
            )
        )

    # 2. 3 Control arrows (TOP -> box_main TOP)
    for i in range(1, 4):
        x_pos = 200.0 + i * 80.0
        parent.segments.append(
            ArrowSegment(
                id=f"arr_ctrl_{i}",
                stream_id=f"str_ctrl_{i}",
                stream_name=f"Control Standard {i}",
                start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
                end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="box_main"),
                points=[Point(x_pos, 7.0), Point(x_pos, 150.0)],
            )
        )

    # 3. 3 Output arrows (box_main RIGHT -> RIGHT border)
    for i in range(1, 4):
        y_pos = 150.0 + i * 50.0
        parent.segments.append(
            ArrowSegment(
                id=f"arr_out_{i}",
                stream_id=f"str_out_{i}",
                stream_name=f"Output Product {i}",
                start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_main"),
                end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
                points=[Point(600.0, y_pos), Point(793.0, y_pos)],
            )
        )

    # 4. 3 Mechanism arrows (BOTTOM border -> box_main BOTTOM)
    for i in range(1, 4):
        x_pos = 200.0 + i * 80.0
        parent.segments.append(
            ArrowSegment(
                id=f"arr_mech_{i}",
                stream_id=f"str_mech_{i}",
                stream_name=f"Mechanism Resource {i}",
                start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
                end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="box_main"),
                points=[Point(x_pos, 548.0), Point(x_pos, 400.0)],
            )
        )

    # 5. 1 Tunneled arrow on box_main (transferred too, keeping its tunnel;
    #    the balance counters below ignore it on both sides)
    parent.segments.append(
        ArrowSegment(
            id="arr_tunneled",
            stream_id="str_tunneled",
            stream_name="Internal Lubrication",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(
                side=PortSide.LEFT,
                connection_type=ConnectionType.FUNCTION,
                activity_id="box_main",
                tunnel_type=TunnelType.SOFT,
            ),
            points=[Point(7.0, 320.0), Point(200.0, 320.0)],
        )
    )

    # 6. 1 Unrelated arrow connected to box_aux (must NOT appear on box_main child diagram)
    parent.segments.append(
        ArrowSegment(
            id="arr_aux",
            stream_id="str_aux",
            stream_name="Auxiliary Service",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="box_aux"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(750.0, 490.0), Point(793.0, 490.0)],
        )
    )

    # Decompose activity
    child = decompose_activity(parent, "box_main")

    # Invariant checks: 12 plain arrows plus the tunneled one, which the
    # original also transfers.
    assert child.node_index == "A1"
    assert len(child.segments) == 13
    assert len(child.crosspoints) == 13

    # Validate ICOM balance
    report = validate_icom_balance(parent, child)
    assert report.is_balanced is True, f"Balance failed: {report.details}"
    assert report.dangling_sectors_count == 0
    assert len(report.missing_on_decomposition) == 0
    assert len(report.phantom_on_decomposition) == 0
    assert len(report.side_mismatches) == 0
    assert report.context_boundary_arrows_count == 12
    assert report.decomposition_boundary_arrows_count == 12


def test_decompose_nonexistent_activity_raises():
    """Verify KeyError is raised when activity_id does not exist."""
    parent = Diagram(id="d", title="D", node_index="A0")
    with pytest.raises(KeyError, match="not found"):
        decompose_activity(parent, "nonexistent_id")


def test_generate_boundary_stub_reverse_and_feedback():
    """Verify reverse/feedback edge vectors for non-standard stub directions."""
    w, h = 800.0, 555.0
    pos = 150.0

    # Incoming from RIGHT (reverse entry from right border)
    stub_rev_in, _ = generate_boundary_stub("s_rev_in", "RevIn", PortSide.RIGHT, True, pos, w, h)
    assert stub_rev_in.points[0] == Point(793.0, 150.0)  # w - 7
    assert stub_rev_in.points[1] == Point(763.0, 150.0)  # w - 37 (points left)

    # Outgoing to LEFT (feedback exit to left border)
    stub_fb_left, _ = generate_boundary_stub("s_fb_l", "FbLeft", PortSide.LEFT, False, pos, w, h)
    assert stub_fb_left.points[0] == Point(37.0, 150.0)
    assert stub_fb_left.points[1] == Point(7.0, 150.0)  # points left

    # Outgoing to TOP (feedback exit to top border)
    stub_fb_top, _ = generate_boundary_stub("s_fb_t", "FbTop", PortSide.TOP, False, pos, w, h)
    assert stub_fb_top.points[0] == Point(150.0, 37.0)
    assert stub_fb_top.points[1] == Point(150.0, 7.0)  # points up

    # Outgoing to BOTTOM (call arrow exit to bottom border)
    stub_call_bot, _ = generate_boundary_stub("s_call", "CallBot", PortSide.BOTTOM, False, pos, w, h)
    assert stub_call_bot.points[0] == Point(150.0, 518.0)  # h - 37
    assert stub_call_bot.points[1] == Point(150.0, 548.0)  # h - 7 (points down)


def test_decompose_activity_without_segment_points():
    """Verify fallback to box face midpoint when arrow points list is empty."""
    parent = Diagram(id="p_empty", title="P", node_index="A-0")
    box = ActivityBox(id="b_empty", node_number="A0", name="Box", bounds=FRectangle(100.0, 100.0, 200.0, 100.0))
    parent.activities.append(box)

    # Incoming arrow without waypoints
    arr = ArrowSegment(
        id="arr_no_pts",
        stream_id="str1",
        stream_name="Data",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b_empty"),
        points=[],
    )
    parent.segments.append(arr)

    child = decompose_activity(parent, "b_empty")
    assert len(child.segments) == 1
    # Box bounds: y=100, height=100 -> center y=150. Ratio = (150-100)/100 = 0.5. Child height 555 -> 277.5
    stub = child.segments[0]
    assert stub.points[0].y == pytest.approx(277.5)


def test_sync_boundary_visuals_updates_existing_stubs():
    """Re-decomposing syncs colours onto a child created before the recolour.

    The original copies a sector's visual attributes only in addLevel(), so
    an existing decomposition keeps the colour it was built with.
    """
    parent = Diagram(id="p1", title="Parent", node_index="A0")
    box = ActivityBox(
        id="b1", node_number="1", name="Box", bounds=FRectangle(100, 100, 200, 150)
    )
    parent.activities.append(box)
    parent.segments.append(
        ArrowSegment(
            id="a1",
            stream_id="s1",
            stream_name="Input Stream",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(
                side=PortSide.LEFT,
                connection_type=ConnectionType.FUNCTION,
                activity_id="b1",
            ),
            points=[Point(7.0, 150.0), Point(100.0, 150.0)],
            color="#000000",
        )
    )

    child = decompose_activity(parent, "b1")
    assert child.segments[0].color == "#000000"

    # The author recolours the parent arrow after the decomposition exists.
    parent.segments[0].color = "#00AA00"
    parent.segments[0].stroke_style = 3
    parent.segments[0].font_size = 11

    assert sync_boundary_visuals(parent, child, "b1") == 1
    stub = child.segments[0]
    assert stub.color == "#00AA00"
    assert stub.stroke_style == 3
    assert stub.font_size == 11


def test_sync_boundary_visuals_matches_crosspoint_stub():
    """A LEFT input is a crosspoint-to-function sector, with no BORDER port.

    The original writes child inputs that way, so side-based matching would
    miss them; the sync matches on the stream name instead.
    """
    parent = Diagram(id="p1", title="Parent", node_index="A0")
    box = ActivityBox(
        id="b1", node_number="1", name="Box", bounds=FRectangle(100, 100, 200, 150)
    )
    parent.activities.append(box)
    parent.segments.append(
        ArrowSegment(
            id="a1",
            stream_id="s1",
            stream_name="Left Input",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(
                side=PortSide.LEFT,
                connection_type=ConnectionType.FUNCTION,
                activity_id="b1",
            ),
            points=[Point(7.0, 150.0), Point(100.0, 150.0)],
            color="#123456",
        )
    )

    child = Diagram(id="c1", title="Child", node_index="A1")
    stub = ArrowSegment(
        id="202",
        stream_id="s1",
        stream_name="Left Input",
        start_port=Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.SPOT,
            crosspoint_id="1",
        ),
        end_port=Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="child_box",
        ),
        points=[Point(7.0, 150.0), Point(37.0, 150.0)],
        color="#000000",
    )
    child.segments.append(stub)

    assert sync_boundary_visuals(parent, child, "b1") == 1
    assert stub.color == "#123456"


def test_sync_boundary_visuals_no_match_returns_zero():
    parent = Diagram(id="p1", title="Parent", node_index="A0")
    box = ActivityBox(
        id="b1", node_number="1", name="Box", bounds=FRectangle(100, 100, 200, 150)
    )
    parent.activities.append(box)
    child = Diagram(id="c1", title="Child", node_index="A1")
    assert sync_boundary_visuals(parent, child, "b1") == 0
    assert sync_boundary_visuals(parent, child, "missing") == 0


def test_sync_all_boundary_visuals_is_retroactive():
    """Opening an old model recolours its decompositions without any edit.

    The original copies visuals only in addLevel(), so a child saved before
    its arrows were recoloured keeps the old colour. The file loader runs
    this over the whole tree so the colours actually show.
    """
    root = Diagram(id="p1", title="Context", node_index="A-0")
    box = ActivityBox(
        id="b1", node_number="0", name="Box", bounds=FRectangle(100, 100, 200, 150)
    )
    box.decomposition_id = "c1"
    root.activities.append(box)
    root.segments.append(
        ArrowSegment(
            id="a1",
            stream_id="s1",
            stream_name="Green Input",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(
                side=PortSide.LEFT,
                connection_type=ConnectionType.FUNCTION,
                activity_id="b1",
            ),
            points=[Point(7.0, 150.0), Point(100.0, 150.0)],
            color="#00AA00",
        )
    )

    child = Diagram(id="c1", title="Child", node_index="A0")
    stub = ArrowSegment(
        id="202",
        stream_id="s1",
        stream_name="Green Input",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.SPOT,
            crosspoint_id="cp",
        ),
        points=[Point(7.0, 150.0), Point(37.0, 150.0)],
        color="#000000",
    )
    child.segments.append(stub)
    root.add_child_diagram(child)

    assert stub.color == "#000000"
    assert sync_all_boundary_visuals(root) == 1
    assert stub.color == "#00AA00"
    # Idempotent: nothing left to change on a second pass is still counted
    # (the values already match), so only the colour result is asserted.
    sync_all_boundary_visuals(root)
    assert stub.color == "#00AA00"


def test_sync_all_boundary_visuals_reaches_nested_levels():
    """The walk descends past the first child diagram."""
    root = Diagram(id="p0", title="Context", node_index="A-0")
    mid = Diagram(id="p1", title="Middle", node_index="A0")
    deep = Diagram(id="p2", title="Deep", node_index="A1")

    outer_box = ActivityBox(
        id="b0", node_number="0", name="Outer", bounds=FRectangle(0, 0, 100, 100)
    )
    outer_box.decomposition_id = "p1"
    root.activities.append(outer_box)

    mid_box = ActivityBox(
        id="b1", node_number="1", name="Inner", bounds=FRectangle(0, 0, 100, 100)
    )
    mid_box.decomposition_id = "p2"
    mid.activities.append(mid_box)
    mid.segments.append(
        ArrowSegment(
            id="a1",
            stream_id="s1",
            stream_name="Deep Signal",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(
                side=PortSide.TOP,
                connection_type=ConnectionType.FUNCTION,
                activity_id="b1",
            ),
            points=[Point(50.0, 7.0), Point(50.0, 0.0)],
            color="#E5A50A",
        )
    )

    deep_stub = ArrowSegment(
        id="d1",
        stream_id="s1",
        stream_name="Deep Signal",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(
            side=PortSide.TOP,
            connection_type=ConnectionType.SPOT,
            crosspoint_id="cp",
        ),
        points=[Point(50.0, 7.0), Point(50.0, 37.0)],
        color="#000000",
    )
    deep.segments.append(deep_stub)

    mid.add_child_diagram(deep)
    root.add_child_diagram(mid)

    assert sync_all_boundary_visuals(root) == 1
    assert deep_stub.color == "#E5A50A"


def test_zero_gui_dependencies():
    """Verify decomposition module operates cleanly without GUI imports in a clean process."""
    import subprocess

    code = (
        "import sys\n"
        "import slop_ramus.core.decomposition\n"
        "gui_modules = ['PySide6', 'PyQt6', 'PyQt5', 'tkinter', 'wx']\n"
        "for mod in gui_modules:\n"
        "    assert mod not in sys.modules, f'GUI module {mod} was unexpectedly loaded!'\n"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, f"Import test failed:\n{res.stderr}"
