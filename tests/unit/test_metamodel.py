"""Unit tests for slop_ramus.core metamodel, enums, and geometry."""

import math
import sys
import pytest

from slop_ramus.core.enums import (
    ConnectionType,
    CrosspointType,
    PortSide,
    TunnelType,
)
from slop_ramus.core.geometry import (
    FRectangle,
    Ordinate,
    OrdinateType,
    Point,
)
from slop_ramus.core.metamodel import (
    ActivityBox,
    ArrowSegment,
    Crosspoint,
    Diagram,
    Port,
    Stream,
)


def test_zero_gui_dependencies():
    """Verify core domain modules import without loading any GUI libraries in a clean process."""
    import subprocess

    code = (
        "import sys\n"
        "import slop_ramus.core\n"
        "gui_modules = ['PySide6', 'PyQt6', 'PyQt5', 'tkinter', 'wx']\n"
        "for mod in gui_modules:\n"
        "    assert mod not in sys.modules, f'GUI module {mod} was unexpectedly loaded!'\n"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, f"Import test failed:\n{res.stderr}"


def test_enums_values():
    """Verify exact integer constant values matching legacy Ramus Java code."""
    # PortSide
    assert PortSide.RIGHT == 0
    assert PortSide.BOTTOM == 1
    assert PortSide.LEFT == 2
    assert PortSide.TOP == 3

    # ConnectionType
    assert ConnectionType.BORDER == 0
    assert ConnectionType.FUNCTION == 1
    assert ConnectionType.SPOT == 2

    # CrosspointType
    assert CrosspointType.ONE_IN == 0
    assert CrosspointType.ONE_OUT == 1

    # TunnelType
    assert TunnelType.HARD == 0
    assert TunnelType.SOFT == 1
    assert TunnelType.NONE == 2
    assert TunnelType.SIMPLE_SOFT == 3


def test_enums_helpers():
    """Verify helper properties and methods on enums."""
    # PortSide opposite
    assert PortSide.RIGHT.opposite == PortSide.LEFT
    assert PortSide.BOTTOM.opposite == PortSide.TOP
    assert PortSide.LEFT.opposite == PortSide.RIGHT
    assert PortSide.TOP.opposite == PortSide.BOTTOM

    # PortSide icom_letter
    assert PortSide.RIGHT.icom_letter == "O"
    assert PortSide.BOTTOM.icom_letter == "M"
    assert PortSide.LEFT.icom_letter == "I"
    assert PortSide.TOP.icom_letter == "C"

    # PortSide role_name
    assert PortSide.RIGHT.role_name == "output"
    assert PortSide.BOTTOM.role_name == "mechanism"
    assert PortSide.LEFT.role_name == "input"
    assert PortSide.TOP.role_name == "control"

    # PortSide orientation
    assert PortSide.RIGHT.is_horizontal is True
    assert PortSide.LEFT.is_horizontal is True
    assert PortSide.TOP.is_horizontal is False
    assert PortSide.BOTTOM.is_horizontal is False
    assert PortSide.TOP.is_vertical is True
    assert PortSide.BOTTOM.is_vertical is True

    # PortSide from_str
    assert PortSide.from_str("RIGHT") == PortSide.RIGHT
    assert PortSide.from_str("o") == PortSide.RIGHT
    assert PortSide.from_str("Output") == PortSide.RIGHT
    assert PortSide.from_str("0") == PortSide.RIGHT
    assert PortSide.from_str("BOTTOM") == PortSide.BOTTOM
    assert PortSide.from_str("m") == PortSide.BOTTOM
    assert PortSide.from_str("Mechanism") == PortSide.BOTTOM
    assert PortSide.from_str("1") == PortSide.BOTTOM
    assert PortSide.from_str("LEFT") == PortSide.LEFT
    assert PortSide.from_str("i") == PortSide.LEFT
    assert PortSide.from_str("Input") == PortSide.LEFT
    assert PortSide.from_str("2") == PortSide.LEFT
    assert PortSide.from_str("TOP") == PortSide.TOP
    assert PortSide.from_str("c") == PortSide.TOP
    assert PortSide.from_str("Control") == PortSide.TOP
    assert PortSide.from_str("3") == PortSide.TOP
    with pytest.raises(ValueError, match="Unknown PortSide"):
        PortSide.from_str("invalid")

    # ConnectionType helpers
    assert ConnectionType.BORDER.is_border is True
    assert ConnectionType.BORDER.is_function is False
    assert ConnectionType.FUNCTION.is_function is True
    assert ConnectionType.SPOT.is_spot is True
    assert ConnectionType.from_str("BORDER") == ConnectionType.BORDER
    assert ConnectionType.from_str("boundary") == ConnectionType.BORDER
    assert ConnectionType.from_str("0") == ConnectionType.BORDER
    assert ConnectionType.from_str("FUNCTION") == ConnectionType.FUNCTION
    assert ConnectionType.from_str("activity") == ConnectionType.FUNCTION
    assert ConnectionType.from_str("box") == ConnectionType.FUNCTION
    assert ConnectionType.from_str("1") == ConnectionType.FUNCTION
    assert ConnectionType.from_str("SPOT") == ConnectionType.SPOT
    assert ConnectionType.from_str("junction") == ConnectionType.SPOT
    assert ConnectionType.from_str("crosspoint") == ConnectionType.SPOT
    assert ConnectionType.from_str("2") == ConnectionType.SPOT
    with pytest.raises(ValueError, match="Unknown ConnectionType"):
        ConnectionType.from_str("xyz")

    # CrosspointType helpers
    assert CrosspointType.ONE_IN.is_fork is True
    assert CrosspointType.ONE_IN.is_join is False
    assert CrosspointType.ONE_OUT.is_join is True
    assert CrosspointType.ONE_OUT.is_fork is False
    assert CrosspointType.from_str("ONE_IN") == CrosspointType.ONE_IN
    assert CrosspointType.from_str("fork") == CrosspointType.ONE_IN
    assert CrosspointType.from_str("branch") == CrosspointType.ONE_IN
    assert CrosspointType.from_str("split") == CrosspointType.ONE_IN
    assert CrosspointType.from_str("0") == CrosspointType.ONE_IN
    assert CrosspointType.from_str("ONE_OUT") == CrosspointType.ONE_OUT
    assert CrosspointType.from_str("join") == CrosspointType.ONE_OUT
    assert CrosspointType.from_str("merge") == CrosspointType.ONE_OUT
    assert CrosspointType.from_str("1") == CrosspointType.ONE_OUT
    with pytest.raises(ValueError, match="Unknown CrosspointType"):
        CrosspointType.from_str("xyz")

    # TunnelType helpers
    assert TunnelType.HARD.is_tunneled is True
    assert TunnelType.SOFT.is_tunneled is True
    assert TunnelType.SIMPLE_SOFT.is_tunneled is True
    assert TunnelType.NONE.is_tunneled is False
    assert TunnelType.HARD.bracket_str == "[]"
    assert TunnelType.SOFT.bracket_str == "()"
    assert TunnelType.SIMPLE_SOFT.bracket_str == "()"
    assert TunnelType.NONE.bracket_str == ""
    assert TunnelType.from_str("HARD") == TunnelType.HARD
    assert TunnelType.from_str("[]") == TunnelType.HARD
    assert TunnelType.from_str("square") == TunnelType.HARD
    assert TunnelType.from_str("0") == TunnelType.HARD
    assert TunnelType.from_str("SOFT") == TunnelType.SOFT
    assert TunnelType.from_str("()") == TunnelType.SOFT
    assert TunnelType.from_str("parentheses") == TunnelType.SOFT
    assert TunnelType.from_str("1") == TunnelType.SOFT
    assert TunnelType.from_str("NONE") == TunnelType.NONE
    assert TunnelType.from_str("") == TunnelType.NONE
    assert TunnelType.from_str("2") == TunnelType.NONE
    assert TunnelType.from_str("SIMPLE_SOFT") == TunnelType.SIMPLE_SOFT
    assert TunnelType.from_str("simple") == TunnelType.SIMPLE_SOFT
    assert TunnelType.from_str("3") == TunnelType.SIMPLE_SOFT
    with pytest.raises(ValueError, match="Unknown TunnelType"):
        TunnelType.from_str("bad")


def test_ordinate():
    """Verify Ordinate creation and serialization."""
    ord1 = Ordinate(id=10, type=OrdinateType.X, value=150.5)
    assert ord1.id == 10
    assert ord1.type == OrdinateType.X
    assert ord1.value == 150.5

    d = ord1.to_dict()
    assert d == {"id": 10, "type": 0, "value": 150.5}

    restored = Ordinate.from_dict(d)
    assert restored.id == 10
    assert restored.type == OrdinateType.X
    assert restored.value == 150.5


def test_point_basic_and_distance():
    """Verify Point coordinates, conversion, and distances."""
    p1 = Point(0.0, 0.0)
    p2 = Point(3.0, 4.0)

    assert p1.as_tuple() == (0.0, 0.0)
    assert p2.to_list() == [3.0, 4.0]
    assert Point.from_list([3.0, 4.0]) == p2

    assert p1.distance_to(p2) == pytest.approx(5.0)
    assert p1.manhattan_distance_to(p2) == pytest.approx(7.0)


def test_point_collinear_and_close():
    """Verify Point collinearity check and proximity check."""
    p1 = Point(10.0, 20.0)
    p_horiz = Point(50.0, 20.0)
    p_vert = Point(10.0, 80.0)
    p_diag = Point(30.0, 40.0)

    assert p1.is_collinear_with(p_horiz) is True
    assert p1.is_collinear_with(p_vert) is True
    assert p1.is_collinear_with(p_diag) is False

    p_close = Point(10.000001, 20.0)
    assert p1.is_close_to(p_close) is True
    assert p1.is_close_to(p_diag) is False


def test_point_offset_and_serialization():
    """Verify Point offset translation and dictionary round-trip."""
    p = Point(10.0, 20.0, x_ordinate_id=1, y_ordinate_id=2)
    p_off = p.offset(5.0, -10.0)
    assert p_off.x == 15.0
    assert p_off.y == 10.0
    assert p_off.x_ordinate_id == -1
    assert p_off.y_ordinate_id == -1

    d = p.to_dict()
    assert d == {"x": 10.0, "y": 20.0, "x_ordinate_id": 1, "y_ordinate_id": 2}
    p_restored = Point.from_dict(d)
    assert p_restored == p

    # Point without ordinate IDs
    p_plain = Point(5.0, 7.0)
    d_plain = p_plain.to_dict()
    assert "x_ordinate_id" not in d_plain
    assert "y_ordinate_id" not in d_plain
    assert Point.from_dict(d_plain) == p_plain


def test_frectangle_properties():
    """Verify FRectangle corner coordinates and center."""
    rect = FRectangle(x=10.0, y=20.0, width=100.0, height=50.0)
    assert rect.left == 10.0
    assert rect.right == 110.0
    assert rect.top == 20.0
    assert rect.bottom == 70.0
    assert rect.center == Point(60.0, 45.0)
    assert rect.top_left == Point(10.0, 20.0)
    assert rect.top_right == Point(110.0, 20.0)
    assert rect.bottom_left == Point(10.0, 70.0)
    assert rect.bottom_right == Point(110.0, 70.0)
    assert rect.to_tuple() == (10.0, 20.0, 100.0, 50.0)

    d = rect.to_dict()
    assert d == {"x": 10.0, "y": 20.0, "width": 100.0, "height": 50.0}
    assert FRectangle.from_dict(d) == rect


def test_frectangle_contains_and_intersects():
    """Verify containment and intersection operations."""
    rect = FRectangle(10.0, 10.0, 100.0, 80.0)

    # Point containment
    assert rect.contains_point(Point(50.0, 50.0)) is True
    assert rect.contains_point((10.0, 10.0)) is True  # on boundary
    assert rect.contains_point(Point(110.0, 90.0)) is True  # corner
    assert rect.contains_point(Point(5.0, 50.0)) is False  # outside left
    assert rect.contains_point(Point(50.0, 100.0)) is False  # outside bottom

    # Rectangle containment
    inner_rect = FRectangle(20.0, 20.0, 30.0, 30.0)
    assert rect.contains_rect(inner_rect) is True
    overlapping_rect = FRectangle(50.0, 50.0, 100.0, 100.0)
    assert rect.contains_rect(overlapping_rect) is False

    # Intersections
    assert rect.intersects(inner_rect) is True
    assert rect.intersects(overlapping_rect) is True
    separate_rect = FRectangle(200.0, 200.0, 50.0, 50.0)
    assert rect.intersects(separate_rect) is False


def test_frectangle_expansion_and_clamp():
    """Verify expansion and point clamping on FRectangle."""
    rect = FRectangle(10.0, 20.0, 100.0, 50.0)
    exp = rect.expanded_by(5.0)
    assert exp.x == 5.0
    assert exp.y == 15.0
    assert exp.width == 110.0
    assert exp.height == 60.0

    # Inside point clamped to itself
    assert rect.clamp_point(Point(50.0, 40.0)) == Point(50.0, 40.0)
    # Point outside left-top clamped to top-left corner
    assert rect.clamp_point(Point(0.0, 0.0)) == Point(10.0, 20.0)
    # Point outside right clamped to right edge
    assert rect.clamp_point(Point(150.0, 40.0)) == Point(110.0, 40.0)


def test_port_creation_and_slots():
    """Verify Port instantiation, int coercion, and serialization."""
    p = Port(
        side=0,  # int coerced to PortSide.RIGHT
        connection_type=1,  # int coerced to ConnectionType.FUNCTION
        activity_id="box_1",
        tunnel_type=1,  # int coerced to TunnelType.SOFT
    )
    assert p.side == PortSide.RIGHT
    assert p.connection_type == ConnectionType.FUNCTION
    assert p.activity_id == "box_1"
    assert p.tunnel_type == TunnelType.SOFT

    d = p.to_dict()
    assert d["side"] == 0
    assert d["connection_type"] == 1
    assert d["activity_id"] == "box_1"
    assert d["tunnel_type"] == 1

    p_restored = Port.from_dict(d)
    assert p_restored.side == PortSide.RIGHT
    assert p_restored.connection_type == ConnectionType.FUNCTION
    assert p_restored.activity_id == "box_1"
    assert p_restored.tunnel_type == TunnelType.SOFT


def test_stream_creation_and_serialization():
    """Verify Stream metadata and dictionary round-trip."""
    st = Stream(
        id="str_1",
        name="Material Flow",
        description="Physical raw material",
        legacy_id=101,
    )
    assert st.id == "str_1"
    assert st.name == "Material Flow"
    assert st.legacy_id == 101

    d = st.to_dict()
    assert d["id"] == "str_1"
    assert d["name"] == "Material Flow"
    assert d["legacy_id"] == 101

    st_restored = Stream.from_dict(d)
    assert st_restored == st


def test_crosspoint_fork_join_and_dangling():
    """Verify Crosspoint branching properties and dangling detection."""
    fork_cp = Crosspoint(
        id="cp_fork",
        type=0,  # coerced to CrosspointType.ONE_IN
        is_dlevel=True,
        in_segment_ids=["s_in"],
        out_segment_ids=["s_out1", "s_out2"],
    )
    assert fork_cp.is_fork is True
    assert fork_cp.is_join is False
    assert fork_cp.is_dlevel is True
    assert fork_cp.is_dangling is False

    join_cp = Crosspoint(
        id="cp_join",
        type=CrosspointType.ONE_OUT,
        in_segment_ids=["s_in1", "s_in2"],
        out_segment_ids=["s_out"],
    )
    assert join_cp.is_join is True
    assert join_cp.is_fork is False
    assert join_cp.is_dangling is False

    dangling_cp = Crosspoint(
        id="cp_dangle",
        type=CrosspointType.ONE_IN,
        in_segment_ids=["s_in"],
        out_segment_ids=[],
    )
    assert dangling_cp.is_dangling is True

    d = fork_cp.to_dict()
    assert d["type"] == 0
    assert d["is_dlevel"] is True
    restored = Crosspoint.from_dict(d)
    assert restored == fork_cp


def test_activity_box_creation_and_serialization():
    """Verify ActivityBox fields and serialization."""
    bounds = FRectangle(100.0, 100.0, 120.0, 80.0)
    box = ActivityBox(
        id="box_a1",
        node_number="A1",
        name="Process Orders",
        bounds=bounds,
        decomposition_id="diag_a1",
        status="WORK",
        background_color="#FFFFEB",
        foreground_color="#000000",
    )
    assert box.is_decomposed is True

    box_leaf = ActivityBox(
        id="box_a2",
        node_number="A2",
        name="Assemble",
        bounds=bounds,
    )
    assert box_leaf.is_decomposed is False

    d = box.to_dict()
    assert d["node_number"] == "A1"
    assert d["decomposition_id"] == "diag_a1"
    restored = ActivityBox.from_dict(d)
    assert restored == box


def test_arrow_segment_manhattan():
    """Verify ArrowSegment Manhattan orthogonal verification."""
    p_start = Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER)
    p_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_1")

    # Orthogonal Manhattan points: (10, 20) -> (50, 20) -> (50, 100) -> (80, 100)
    seg_valid = ArrowSegment(
        id="s_ortho",
        stream_id="str_1",
        stream_name="Data",
        start_port=p_start,
        end_port=p_end,
        points=[
            Point(10.0, 20.0),
            Point(50.0, 20.0),
            Point(50.0, 100.0),
            Point(80.0, 100.0),
        ],
    )
    assert seg_valid.is_manhattan() is True
    assert seg_valid.start_point == Point(10.0, 20.0)
    assert seg_valid.end_point == Point(80.0, 100.0)

    # Diagonal segment: (10, 20) -> (50, 60)
    seg_invalid = ArrowSegment(
        id="s_diag",
        stream_id="str_1",
        stream_name="Data",
        start_port=p_start,
        end_port=p_end,
        points=[Point(10.0, 20.0), Point(50.0, 60.0)],
    )
    assert seg_invalid.is_manhattan() is False


def test_arrow_segment_length_and_tilda_point():
    """Verify polyline length and parametric tilda point calculation."""
    # (0, 0) -> (100, 0) -> (100, 50). Total length = 100 + 50 = 150.
    seg = ArrowSegment(
        id="s_len",
        stream_id="s1",
        stream_name="Flow",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        points=[Point(0.0, 0.0), Point(100.0, 0.0), Point(100.0, 50.0)],
        tilda_pos=0.5,
    )
    assert seg.length() == pytest.approx(150.0)

    # At tilda_pos = 0.5: target distance = 75.0 (along first segment from 0 to 100)
    pt_half = seg.tilda_point()
    assert pt_half is not None
    assert pt_half.x == pytest.approx(75.0)
    assert pt_half.y == pytest.approx(0.0)

    # At tilda_pos = 0.0: target distance = 0
    seg.tilda_pos = 0.0
    assert seg.tilda_point() == Point(0.0, 0.0)

    # At tilda_pos = 1.0: target distance = 150
    seg.tilda_pos = 1.0
    pt_end = seg.tilda_point()
    assert pt_end is not None
    assert pt_end.x == pytest.approx(100.0)
    assert pt_end.y == pytest.approx(50.0)

    # At tilda_pos = 0.8: target distance = 120 (100 on first seg + 20 on second seg)
    seg.tilda_pos = 0.8
    pt_80 = seg.tilda_point()
    assert pt_80 is not None
    assert pt_80.x == pytest.approx(100.0)
    assert pt_80.y == pytest.approx(20.0)


def test_diagram_mutation_and_queries():
    """Verify adding/removing activities, segments, crosspoints, and boundary lookups."""
    diag = Diagram(id="d1", title="Test Diagram", node_index="A0")

    box1 = ActivityBox("b1", "A1", "Activity 1", FRectangle(100, 100, 100, 60))
    box2 = ActivityBox("b2", "A2", "Activity 2", FRectangle(300, 200, 100, 60))
    diag.add_activity(box1)
    diag.add_activity(box2)

    with pytest.raises(ValueError, match="already exists"):
        diag.add_activity(box1)

    assert diag.find_activity("b1") == box1
    assert diag.find_activity("unknown") is None

    # Add stream
    st1 = Stream("str1", "Orders")
    diag.add_stream(st1)
    assert diag.find_stream("str1") == st1

    # Add segment
    seg1 = ArrowSegment(
        id="s1",
        stream_id="str1",
        stream_name="Orders",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
        points=[Point(7.0, 130.0), Point(100.0, 130.0)],
    )
    diag.add_segment(seg1)
    assert diag.find_segment("s1") == seg1

    # Query boundary segments
    b_segs = diag.boundary_segments()
    assert len(b_segs) == 1
    assert b_segs[0] == seg1
    assert len(diag.boundary_segments(side=PortSide.LEFT)) == 1
    assert len(diag.boundary_segments(side=PortSide.RIGHT)) == 0

    # Query activity segments
    act_segs = diag.activity_segments("b1")
    assert len(act_segs) == 1
    assert act_segs[0] == seg1
    assert len(diag.activity_segments("b1", side=PortSide.LEFT)) == 1
    assert len(diag.activity_segments("b1", side=PortSide.TOP)) == 0
    assert len(diag.activity_segments("b2")) == 0

    # Remove segment
    assert diag.remove_segment("s1") is True
    assert diag.find_segment("s1") is None
    assert diag.remove_segment("s1") is False

    # Remove activity
    assert diag.remove_activity("b1") is True
    assert diag.find_activity("b1") is None


def test_arrow_segment_tilda_edge_cases():
    """Verify tilda point with empty and single point lists."""
    p_start = Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER)
    p_end = Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER)

    seg_empty = ArrowSegment("s_empty", "s1", "F", p_start, p_end, points=[])
    assert seg_empty.tilda_point() is None
    assert seg_empty.length() == 0.0

    seg_single = ArrowSegment("s_one", "s1", "F", p_start, p_end, points=[Point(10.0, 10.0)])
    assert seg_single.tilda_point() == Point(10.0, 10.0)
    assert seg_single.length() == 0.0


def test_diagram_crosspoint_mutation():
    """Verify adding, finding, and removing Crosspoints in Diagram."""
    diag = Diagram(id="d_cp", title="CP Test", node_index="A0")
    cp = Crosspoint(id="cp1", type=CrosspointType.ONE_IN, in_segment_ids=["s1"], out_segment_ids=["s2", "s3"])

    diag.add_crosspoint(cp)
    assert diag.find_crosspoint("cp1") == cp

    with pytest.raises(ValueError, match="already exists"):
        diag.add_crosspoint(cp)

    assert diag.remove_crosspoint("cp1") is True
    assert diag.find_crosspoint("cp1") is None
    assert diag.remove_crosspoint("cp1") is False


def test_diagram_full_roundtrip():
    """Verify full Diagram serialization and deserialization fidelity."""
    box = ActivityBox("b1", "A1", "Activity 1", FRectangle(100, 100, 100, 60))
    cp = Crosspoint("cp1", CrosspointType.ONE_IN, is_dlevel=True, in_segment_ids=["s1"], out_segment_ids=["s2"])
    stream = Stream("str1", "Control Policy", "Internal policy")
    seg = ArrowSegment(
        id="s1",
        stream_id="str1",
        stream_name="Control Policy",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.SPOT, crosspoint_id="cp1"),
        points=[Point(150.0, 7.0), Point(150.0, 37.0)],
        text_bounds=FRectangle(155.0, 9.0, 60.0, 14.0),
    )

    diag = Diagram(
        id="diag_root",
        title="Top Level",
        node_index="A-0",
        width=800.0,
        height=555.0,
        activities=[box],
        segments=[seg],
        crosspoints=[cp],
        streams=[stream],
    )

    d = diag.to_dict()
    restored = Diagram.from_dict(d)

    assert restored.id == diag.id
    assert restored.title == diag.title
    assert restored.node_index == diag.node_index
    assert restored.width == diag.width
    assert restored.height == diag.height
    assert len(restored.activities) == 1
    assert restored.activities[0] == box
    assert len(restored.segments) == 1
    assert restored.segments[0].id == seg.id
    assert restored.segments[0].text_bounds == seg.text_bounds
    assert len(restored.crosspoints) == 1
    assert restored.crosspoints[0] == cp
    assert len(restored.streams) == 1
    assert restored.streams[0] == stream
