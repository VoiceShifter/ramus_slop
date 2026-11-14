"""Comprehensive unit tests for Native JSON Persistence (.idef0.json).

Conforms strictly to:
- JSON Schema Draft 2020-12
- FIPS PUB 183 & ГОСТ Р 50.1.028-2001
- Clean Git diff determinism
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import pytest

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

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
from slop_ramus.core.decomposition import decompose_activity
from slop_ramus.persistence.json_persistence import (
    IDEF0_JSON_SCHEMA,
    diagram_from_json,
    diagram_to_json,
    load_json,
    save_json,
    validate_idef0_json,
    validate_json,
)


def test_schema_draft_2020_12_meta_validation():
    """Verify IDEF0_JSON_SCHEMA compiles cleanly under Draft 2020-12 meta-schema."""
    Draft202012Validator.check_schema(IDEF0_JSON_SCHEMA)


def test_validate_idef0_json_valid_and_invalid():
    """Test validator catches missing required fields, bad version, or bad types."""
    valid_doc = {
        "schema_version": "1.0.0",
        "metadata": {
            "title": "Valid Model",
        },
        "model": {
            "context_diagram": {
                "id": "ctx",
                "node_index": "A-0",
                "activities": [
                    {
                        "id": "1",
                        "node_number": "0",
                        "name": "Main Function",
                        "bounds": {"x": 100, "y": 100, "width": 200, "height": 100},
                    }
                ],
            }
        },
    }
    is_valid, errors = validate_idef0_json(valid_doc, raise_on_error=False)
    assert is_valid, f"Expected valid, got errors: {errors}"

    # Missing schema_version
    invalid_doc1 = dict(valid_doc)
    del invalid_doc1["schema_version"]
    is_valid1, errors1 = validate_idef0_json(invalid_doc1, raise_on_error=False)
    assert not is_valid1
    assert any("schema_version" in e for e in errors1)

    # Bad schema_version
    invalid_doc2 = dict(valid_doc)
    invalid_doc2["schema_version"] = "2.0.0"
    is_valid2, errors2 = validate_idef0_json(invalid_doc2, raise_on_error=False)
    assert not is_valid2

    # Missing metadata.title
    invalid_doc3 = json.loads(json.dumps(valid_doc))
    del invalid_doc3["metadata"]["title"]
    with pytest.raises(ValidationError):
        validate_idef0_json(invalid_doc3, raise_on_error=True)


def test_diagram_roundtrip_basic():
    """Test basic diagram with activities and streams round-trips losslessly."""
    diag = Diagram(id="d1", title="Order Processing", node_index="A0")
    diag.add_activity(
        ActivityBox(
            id="act_1",
            node_number="1",
            name="Verify Order",
            bounds=FRectangle(100.0, 150.0, 160.0, 90.0),
            background_color="#FFFFEB",
            foreground_color="#000000",
        )
    )
    diag.add_activity(
        ActivityBox(
            id="act_2",
            node_number="2",
            name="Fulfill Order",
            bounds=FRectangle(350.0, 250.0, 160.0, 90.0),
            background_color="#FFFFEB",
            foreground_color="#000000",
        )
    )
    diag.add_stream(Stream(id="st_1", name="Order Data", description="Raw customer request"))

    doc = diagram_to_json(diag)
    is_valid, errors = validate_idef0_json(doc)
    assert is_valid, f"Schema validation errors: {errors}"

    restored = diagram_from_json(doc)
    assert restored.id == diag.id
    assert restored.title == diag.title
    assert restored.node_index == diag.node_index
    assert len(restored.activities) == 2
    assert restored.activities[0].name == "Verify Order"
    assert restored.activities[1].name == "Fulfill Order"
    assert len(restored.streams) == 1
    assert restored.streams[0].name == "Order Data"


def test_diagram_roundtrip_with_arrows_and_crosspoints():
    """Test arrow segment points, start/end ports, and crosspoints round-tripping."""
    diag = Diagram(id="d2", title="Arrow Test", node_index="A0")
    diag.add_activity(ActivityBox("b1", "1", "Source", FRectangle(100, 100, 120, 80)))
    diag.add_activity(ActivityBox("b2", "2", "Target", FRectangle(350, 100, 120, 80)))

    stream = Stream(id="s1", name="Information Flow")
    diag.add_stream(stream)

    p_start = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1")
    p_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b2")
    pts = [Point(220, 140), Point(285, 140), Point(285, 140), Point(350, 140)]

    seg = ArrowSegment(
        id="arr_1",
        stream_id="s1",
        stream_name="Information Flow",
        start_port=p_start,
        end_port=p_end,
        points=pts,
        show_text=True,
        text="Information Flow",
        text_bounds=FRectangle(240, 120, 80, 20),
        stroke_style=1,
        color="#0000FF",
    )
    diag.add_segment(seg)

    cp = Crosspoint(
        id="cp_1",
        type=CrosspointType.ONE_IN,
        is_dlevel=False,
        in_segment_ids=["arr_1"],
        out_segment_ids=[],
    )
    diag.add_crosspoint(cp)

    doc = diagram_to_json(diag)
    validate_json(doc)

    restored = diagram_from_json(doc)
    assert len(restored.segments) == 1
    r_seg = restored.segments[0]
    assert r_seg.id == "arr_1"
    assert r_seg.color == "#0000FF"
    assert r_seg.stroke_style == 1
    assert len(r_seg.points) == 4
    assert r_seg.points[0] == Point(220, 140)
    assert r_seg.start_port.side == PortSide.RIGHT
    assert r_seg.start_port.connection_type == ConnectionType.FUNCTION
    assert r_seg.start_port.activity_id == "b1"
    assert len(restored.crosspoints) == 1
    assert restored.crosspoints[0].is_fork


def test_boundary_stubs_and_dlevel_preservation():
    """Verify that boundary arrow stubs and is_dlevel Crosspoints are preserved."""
    parent = Diagram(id="p1", title="Parent", node_index="A-0")
    box = ActivityBox(id="b0", node_number="0", name="Parent Box", bounds=FRectangle(150, 100, 200, 120))
    parent.add_activity(box)

    # Add an input arrow to parent box
    p_in = Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER)
    p_box = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0")
    seg_in = ArrowSegment(
        id="p_arr_1",
        stream_id="st_in",
        stream_name="External Input",
        start_port=p_in,
        end_port=p_box,
        points=[Point(20, 160), Point(150, 160)],
    )
    parent.add_segment(seg_in)
    parent.add_stream(Stream(id="st_in", name="External Input"))

    # Decompose parent box
    child = decompose_activity(parent, box.id, "A0")
    parent.child_diagrams.append(child)

    doc = diagram_to_json(parent)
    validate_json(doc)

    restored_parent = diagram_from_json(doc)
    assert len(restored_parent.child_diagrams) == 1
    restored_child = restored_parent.child_diagrams[0]

    # Find the boundary stub in the child diagram
    stubs = [s for s in restored_child.segments if s.start_port.connection_type == ConnectionType.BORDER]
    assert len(stubs) == 1
    stub = stubs[0]
    assert stub.stream_name == "External Input"
    assert stub.end_port.connection_type == ConnectionType.SPOT
    assert stub.end_port.crosspoint_id is not None

    cp = restored_child.find_crosspoint(stub.end_port.crosspoint_id)
    assert cp is not None
    assert cp.is_dlevel is True


def test_tunnel_bracket_variants_preservation():
    """Verify that all 4 TunnelType variants round-trip cleanly."""
    diag = Diagram(id="d_tunnel", node_index="A1")
    tunnels = [
        (TunnelType.NONE, "none"),
        (TunnelType.SOFT, "soft"),
        (TunnelType.HARD, "hard"),
        (TunnelType.SIMPLE_SOFT, "simple_soft"),
    ]

    for idx, (tt, name) in enumerate(tunnels):
        seg = ArrowSegment(
            id=f"seg_{idx}",
            stream_id=f"st_{idx}",
            stream_name=f"Flow {name}",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER, tunnel_type=tt),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER, tunnel_type=tt),
            points=[Point(10, 100 + idx * 50), Point(40, 100 + idx * 50)],
        )
        diag.add_segment(seg)

    doc = diagram_to_json(diag)
    restored = diagram_from_json(doc)

    for idx, (expected_tt, _) in enumerate(tunnels):
        r_seg = restored.find_segment(f"seg_{idx}")
        assert r_seg is not None
        assert r_seg.start_port.tunnel_type == expected_tt
        assert r_seg.end_port.tunnel_type == expected_tt


def test_tilda_and_label_bounds_preservation():
    """Verify arrow segment tilda squiggle position and label bounds round-trip."""
    diag = Diagram(id="d_tilda", node_index="A2")
    seg = ArrowSegment(
        id="s_tilda",
        stream_id="st_mat",
        stream_name="Raw Materials",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        points=[Point(50, 200), Point(250, 200)],
        show_tilda=True,
        tilda_pos=0.75,
        text="Raw Materials",
        text_bounds=FRectangle(120.5, 175.5, 95.0, 18.0),
    )
    diag.add_segment(seg)

    doc = diagram_to_json(diag)
    restored = diagram_from_json(doc)

    r_seg = restored.segments[0]
    assert r_seg.show_tilda is True
    assert pytest.approx(r_seg.tilda_pos, 1e-4) == 0.75
    assert r_seg.text_bounds is not None
    assert pytest.approx(r_seg.text_bounds.x, 1e-4) == 120.5
    assert pytest.approx(r_seg.text_bounds.y, 1e-4) == 175.5
    assert pytest.approx(r_seg.text_bounds.width, 1e-4) == 95.0
    assert pytest.approx(r_seg.text_bounds.height, 1e-4) == 18.0


def test_hierarchical_decomposition_roundtrip():
    """Verify multi-level hierarchy (A-0 -> A0 -> A1) preserves links and slots."""
    ctx = Diagram(id="diag_ctx", title="Enterprise Model", node_index="A-0")
    b0 = ActivityBox(id="box_a0", node_number="0", name="Manage Enterprise", bounds=FRectangle(100, 100, 200, 100))
    b0.decomposition_id = "diag_a0"
    ctx.add_activity(b0)

    a0 = Diagram(id="diag_a0", title="Enterprise Architecture", node_index="A0", parent_activity_id="box_a0")
    b1 = ActivityBox(id="box_a1", node_number="1", name="Finance", bounds=FRectangle(100, 100, 150, 80))
    b1.decomposition_id = "diag_a1"
    b2 = ActivityBox(id="box_a2", node_number="2", name="Operations", bounds=FRectangle(300, 100, 150, 80))
    a0.add_activity(b1)
    a0.add_activity(b2)

    a1 = Diagram(id="diag_a1", title="Finance Operations", node_index="A1", parent_activity_id="box_a1")
    a1.add_activity(ActivityBox(id="box_a11", node_number="1", name="Billing", bounds=FRectangle(100, 100, 140, 70)))

    ctx.child_diagrams = [a0, a1]
    ctx.metadata = {
        "title": "Enterprise Model",
        "author": "Chief Architect",
        "project_name": "Digital Transformation",
    }

    doc = diagram_to_json(ctx)
    validate_json(doc)

    restored = diagram_from_json(doc)
    assert restored.metadata["author"] == "Chief Architect"
    assert len(restored.child_diagrams) == 2

    # Verify lookup helpers
    found_a1 = restored.find_diagram("diag_a1")
    assert found_a1 is not None
    assert found_a1.node_index == "A1"

    found_by_node = restored.find_diagram_by_node("a0")
    assert found_by_node is not None
    assert found_by_node.id == "diag_a0"

    all_d = restored.all_diagrams()
    assert len(all_d) == 3


def test_deterministic_git_diff_order():
    """Verify that serialization produces 100% deterministic, byte-identical strings."""
    d = Diagram(id="d_det", title="Determinism Test", node_index="A0")
    d.add_activity(ActivityBox("b_2", "2", "Beta", FRectangle(200, 100, 80, 50)))
    d.add_activity(ActivityBox("b_1", "1", "Alpha", FRectangle(100, 100, 80, 50)))

    s1 = json.dumps(diagram_to_json(d), indent=2)
    s2 = json.dumps(diagram_to_json(d), indent=2)
    assert s1 == s2, "Serialization is not byte-identical across runs!"

    # Verify key order in JSON document
    doc = diagram_to_json(d)
    top_keys = list(doc.keys())
    assert top_keys == ["$schema", "$id", "schema_version", "metadata", "streams", "model"]


def test_file_save_and_load_json_utf8_cyrillic():
    """Test disk I/O, Cyrillic UTF-8 encoding, and trailing newline."""
    diag = Diagram(id="diag_cyrillic", title="Модель предприятия", node_index="A-0")
    diag.add_activity(
        ActivityBox(
            id="act_cyr",
            node_number="0",
            name="Управление процессами компании",
            bounds=FRectangle(120.0, 120.0, 220.0, 110.0),
        )
    )

    with tempfile.NamedTemporaryFile(suffix=".idef0.json", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        save_json(diag, tmp_path, indent=2, validate=True)
        # Verify trailing newline
        content = tmp_path.read_text(encoding="utf-8")
        assert content.endswith("\n"), "File must end with a trailing newline"

        # Load and verify UTF-8 content
        loaded = load_json(tmp_path, validate=True)
        assert loaded.title == "Модель предприятия"
        assert loaded.activities[0].name == "Управление процессами компании"
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_save_and_load_with_stream_io():
    """Test save_json and load_json using in-memory StringIO streams."""
    diag = Diagram(id="d_stream", title="Stream Test", node_index="A0")
    diag.add_activity(ActivityBox("b_s", "1", "Stream Act", FRectangle(10, 10, 80, 40)))

    buf = io.StringIO()
    save_json(diag, buf, validate=True)
    buf.seek(0)

    loaded = load_json(buf, validate=True)
    assert loaded.id == "d_stream"
    assert len(loaded.activities) == 1
    assert loaded.activities[0].name == "Stream Act"
