"""Empirical Adversarial Challenger Test Suite for Milestone 3 (JSON Persistence & Multi-Level Decomposition).

Author: teamwork_challenger_m3_2
Role: teamwork_challenger (critic, specialist)
Target: slop_ramus.persistence.json_persistence & slop_ramus.core.metamodel

Adversarial Stress Dimensions:
1. JSON Schema Draft 2020-12 Fuzzing:
   - Systematic stripping of required fields across all schema definitions.
   - Injection of invalid enum values, corrupt styles, negative/out-of-range bounds, and malformed ports.
   - Boundary condition testing of tilda_pos (0.0..1.0), stroke_style, and hex colors.
2. 4-Level Deep Hierarchical Decomposition (A-0 -> A0 -> A1 -> A11):
   - Comprehensive model with boundary arrow stubs, tunnels, tildas, and streams.
   - Full fidelity verification across serialization & deserialization.
   - Empirical demonstration of the nested-tree serialization truncation flaw.
3. Git Diff Determinism & IEEE-754 Flutter Elimination:
   - Byte-identical output across repeated serialization cycles and randomized insertion orders.
   - Key order enforcement and float rounding to 4 decimal places.
4. Cross-Format Bidirectional Interoperability:
   - Full roundtrip: RSF archive -> Diagram -> JSON -> Diagram -> RSF.
   - Tested against live legacy V1 and modern V2+ Ramus archives.
"""
from __future__ import annotations

import copy
import io
import json
from pathlib import Path
import random
import tempfile
from typing import Any
import pytest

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
from slop_ramus.persistence.rsf_archive import load_rsf, save_rsf


# ---------------------------------------------------------------------------
# Helper: Minimal Valid IDEF0 JSON Document
# ---------------------------------------------------------------------------

def make_minimal_valid_doc() -> dict[str, Any]:
    """Constructs a minimal, strictly valid .idef0.json dictionary."""
    return {
        "schema_version": "1.0.0",
        "metadata": {
            "title": "Minimal Model",
            "project_name": "Adversarial Suite",
            "author": "Challenger 2",
            "created_date": "2026-11-14T12:00:00Z",
            "revision_date": "2026-11-14T12:00:00Z",
            "model_letter": "A",
        },
        "streams": [
            {"id": "st_0", "name": "Control Signal"}
        ],
        "model": {
            "context_diagram": {
                "id": "diag_ctx",
                "node_index": "A-0",
                "title": "Context",
                "width": 800.0,
                "height": 555.0,
                "activities": [
                    {
                        "id": "act_0",
                        "node_number": "0",
                        "name": "Root Process",
                        "bounds": {"x": 100.0, "y": 100.0, "width": 200.0, "height": 120.0},
                        "background_color": "#FFFFEB",
                        "foreground_color": "#000000",
                    }
                ],
                "segments": [
                    {
                        "id": "seg_0",
                        "stream_id": "st_0",
                        "stream_name": "Control Signal",
                        "start_port": {
                            "side": "top",
                            "connection_type": "border",
                            "tunnel_type": "none",
                        },
                        "end_port": {
                            "side": "top",
                            "connection_type": "function",
                            "activity_id": "act_0",
                            "tunnel_type": "none",
                        },
                        "points": [[200.0, 50.0], [200.0, 100.0]],
                        "show_text": True,
                        "text": "Control Signal",
                        "show_tilda": False,
                        "tilda_pos": 0.5,
                        "stroke_style": 0,
                        "color": "#000000",
                    }
                ],
                "crosspoints": [],
            },
            "decompositions": [],
        },
    }


# ---------------------------------------------------------------------------
# Dimension 1: JSON Schema Draft 2020-12 Fuzzing & Invalid Payloads
# ---------------------------------------------------------------------------

class TestSchemaDraft202012Fuzzing:
    """Stress-test JSON Schema Draft 2020-12 with invalid and mutated payloads."""

    def test_schema_compiles_under_draft_2020_12(self):
        """Verify the embedded schema itself is valid Draft 2020-12."""
        from jsonschema import Draft202012Validator
        Draft202012Validator.check_schema(IDEF0_JSON_SCHEMA)

    @pytest.mark.parametrize(
        "key_path",
        [
            ["schema_version"],
            ["metadata"],
            ["metadata", "title"],
            ["model"],
            ["model", "context_diagram"],
            ["model", "context_diagram", "id"],
            ["model", "context_diagram", "node_index"],
            ["model", "context_diagram", "activities", 0, "id"],
            ["model", "context_diagram", "activities", 0, "node_number"],
            ["model", "context_diagram", "activities", 0, "name"],
            ["model", "context_diagram", "activities", 0, "bounds"],
            ["model", "context_diagram", "activities", 0, "bounds", "x"],
            ["model", "context_diagram", "activities", 0, "bounds", "y"],
            ["model", "context_diagram", "activities", 0, "bounds", "width"],
            ["model", "context_diagram", "activities", 0, "bounds", "height"],
            ["model", "context_diagram", "segments", 0, "id"],
            ["model", "context_diagram", "segments", 0, "stream_id"],
            ["model", "context_diagram", "segments", 0, "start_port"],
            ["model", "context_diagram", "segments", 0, "end_port"],
            ["model", "context_diagram", "segments", 0, "points"],
            ["model", "context_diagram", "segments", 0, "start_port", "side"],
            ["model", "context_diagram", "segments", 0, "start_port", "connection_type"],
            ["streams", 0, "id"],
            ["streams", 0, "name"],
        ],
    )
    def test_missing_required_fields_rejected(self, key_path: list[Any]):
        """Verify that omitting any required field fails Draft 2020-12 validation."""
        doc = make_minimal_valid_doc()
        # Navigate to target parent and delete target key
        target = doc
        for step in key_path[:-1]:
            target = target[step]
        del target[key_path[-1]]

        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert not is_valid, f"Doc unexpectedly passed after removing {key_path}"
        assert len(errors) > 0

        with pytest.raises(ValidationError):
            validate_idef0_json(doc, raise_on_error=True)

    @pytest.mark.parametrize(
        "bad_version",
        ["2.0.0", "1.0", "1.0.1", "0.9.0", 1, None, True],
    )
    def test_invalid_schema_version_rejected(self, bad_version: Any):
        """Schema version must strictly be '1.0.0'."""
        doc = make_minimal_valid_doc()
        doc["schema_version"] = bad_version
        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert not is_valid, f"Version {bad_version!r} was not rejected"

    @pytest.mark.parametrize(
        "bad_side",
        [-1, 4, 10, "diagonal", "north", "center", "MIDDLE", None, 3.5],
    )
    def test_invalid_port_side_rejected(self, bad_side: Any):
        """Port side must be 0..3 or canonical strings ('right','bottom','left','top', etc.)."""
        doc = make_minimal_valid_doc()
        doc["model"]["context_diagram"]["segments"][0]["start_port"]["side"] = bad_side
        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert not is_valid, f"Bad side {bad_side!r} was not rejected"

    @pytest.mark.parametrize(
        "bad_conn",
        [-1, 3, 10, "curved", "bezier", "pin", "wire", None],
    )
    def test_invalid_port_connection_type_rejected(self, bad_conn: Any):
        """Connection type must be 0..2 or canonical strings ('border','function','spot')."""
        doc = make_minimal_valid_doc()
        doc["model"]["context_diagram"]["segments"][0]["start_port"]["connection_type"] = bad_conn
        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert not is_valid, f"Bad connection_type {bad_conn!r} was not rejected"

    @pytest.mark.parametrize(
        "bad_tunnel",
        [-1, 4, 100, "zigzag", "double_bracket", "circle", "{}"],
    )
    def test_invalid_tunnel_type_rejected(self, bad_tunnel: Any):
        """Tunnel type must be 0..3 or canonical strings ('none','soft','hard','simple_soft','()','[]')."""
        doc = make_minimal_valid_doc()
        doc["model"]["context_diagram"]["segments"][0]["start_port"]["tunnel_type"] = bad_tunnel
        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert not is_valid, f"Bad tunnel_type {bad_tunnel!r} was not rejected"

    @pytest.mark.parametrize(
        "bad_cp_type",
        [-1, 2, 5, "star", "tee", "loop", "cross", None],
    )
    def test_invalid_crosspoint_type_rejected(self, bad_cp_type: Any):
        """Crosspoint type must be 0..1 or canonical strings ('fork','join', etc.)."""
        doc = make_minimal_valid_doc()
        doc["model"]["context_diagram"]["crosspoints"] = [
            {"id": "cp_bad", "type": bad_cp_type}
        ]
        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert not is_valid, f"Bad crosspoint type {bad_cp_type!r} was not rejected"

    @pytest.mark.parametrize(
        "bad_tilda_pos",
        [-0.001, -1.0, 1.001, 2.5, 100.0],
    )
    def test_tilda_pos_out_of_range_rejected(self, bad_tilda_pos: float):
        """Tilda pos must be bounded to 0.0 <= tilda_pos <= 1.0."""
        doc = make_minimal_valid_doc()
        doc["model"]["context_diagram"]["segments"][0]["tilda_pos"] = bad_tilda_pos
        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert not is_valid, f"Tilda pos {bad_tilda_pos} was not rejected"

    @pytest.mark.parametrize(
        "bad_points",
        [
            [],  # Empty (minItems: 2)
            [[10.0, 20.0]],  # Only 1 point
            [[10.0, 20.0, 30.0], [40.0, 50.0, 60.0]],  # 3D points
            "not-points",
            [10.0, 20.0],
        ],
    )
    def test_malformed_points_rejected(self, bad_points: Any):
        """Points array must contain at least 2 2D coordinates."""
        doc = make_minimal_valid_doc()
        doc["model"]["context_diagram"]["segments"][0]["points"] = bad_points
        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert not is_valid, f"Bad points {bad_points!r} was not rejected"

    @pytest.mark.parametrize(
        "bad_color",
        ["red", "#FFF", "#GGGGGG", "rgb(0,0,0)", "123456", "#1234567", ""],
    )
    def test_invalid_box_hex_color_rejected(self, bad_color: str):
        """ActivityBox background/foreground colors must match ^#[0-9A-Fa-f]{6}$."""
        doc = make_minimal_valid_doc()
        doc["model"]["context_diagram"]["activities"][0]["background_color"] = bad_color
        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert not is_valid, f"Bad color {bad_color!r} was not rejected"

    def test_schema_unvalidated_segment_color_asymmetry(self):
        """Observation: ArrowSegment.color lacks a pattern regex in the schema.
        
        Demonstrates that while ActivityBox rejects 'red', ArrowSegment accepts it.
        """
        doc = make_minimal_valid_doc()
        doc["model"]["context_diagram"]["segments"][0]["color"] = "unvalidated_color_string"
        is_valid, _ = validate_idef0_json(doc, raise_on_error=False)
        assert is_valid, "ArrowSegment.color unexpectedly rejected unvalidated color string"


# ---------------------------------------------------------------------------
# Dimension 2: 4-Level Deep Multi-Level Decomposition Hierarchy
# ---------------------------------------------------------------------------

class TestMultiLevelDecompositionHierarchy:
    """Stress-test deep hierarchical decompositions (A-0 -> A0 -> A1 -> A11)."""

    def _build_deep_4level_model(self) -> tuple[Diagram, list[Diagram]]:
        """Constructs an interconnected 4-level IDEF0 model with stubs, tunnels, tildas, and streams."""
        # 1. Global Streams
        st_orders = Stream(id="st_orders", name="Customer Orders", legacy_id=101)
        st_rules = Stream(id="st_rules", name="Operational Guidelines", legacy_id=102)
        st_products = Stream(id="st_products", name="Finished Goods", legacy_id=103)
        st_staff = Stream(id="st_staff", name="Engineering Personnel", legacy_id=104)
        all_streams = [st_orders, st_rules, st_products, st_staff]

        # 2. Level 1: Context Diagram A-0
        ctx = Diagram(id="diag_ctx", title="Enterprise Operations", node_index="A-0", width=800.0, height=555.0)
        for s in all_streams:
            ctx.add_stream(s)

        b0 = ActivityBox(
            id="box_0",
            node_number="0",
            name="Operate Enterprise",
            bounds=FRectangle(150.0, 120.0, 220.0, 140.0),
            decomposition_id="diag_a0",
            background_color="#FFFFEB",
            foreground_color="#000000",
        )
        ctx.add_activity(b0)

        # Arrow entering box_0 with soft tunnel
        seg_ctx_in = ArrowSegment(
            id="seg_ctx_orders",
            stream_id="st_orders",
            stream_name="Customer Orders",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER, tunnel_type=TunnelType.SOFT),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_0"),
            points=[Point(20.0, 190.0), Point(150.0, 190.0)],
            show_text=True,
            text="Customer Orders",
            text_bounds=FRectangle(30.0, 170.0, 90.0, 16.0),
            show_tilda=True,
            tilda_pos=0.45,
            stroke_style=0,
            color="#000080",
        )
        ctx.add_segment(seg_ctx_in)

        # 3. Level 2: Top-level Decomposition A0
        a0 = Diagram(
            id="diag_a0",
            title="Enterprise Architecture",
            node_index="A0",
            parent_activity_id="box_0",
            width=800.0,
            height=555.0,
        )
        for s in all_streams:
            a0.add_stream(s)

        b1 = ActivityBox(id="box_a1", node_number="1", name="Inbound Logistics", bounds=FRectangle(80.0, 100.0, 160.0, 90.0), decomposition_id="diag_a1")
        b2 = ActivityBox(id="box_a2", node_number="2", name="Manufacturing", bounds=FRectangle(320.0, 220.0, 160.0, 90.0))
        a0.add_activity(b1)
        a0.add_activity(b2)

        # Boundary stub with dlevel crosspoint in A0
        cp_stub_a0 = Crosspoint(id="cp_stub_orders_a0", type=CrosspointType.ONE_IN, is_dlevel=True, in_segment_ids=["seg_a0_stub"], out_segment_ids=["seg_a0_int"])
        a0.add_crosspoint(cp_stub_a0)

        seg_a0_stub = ArrowSegment(
            id="seg_a0_stub",
            stream_id="st_orders",
            stream_name="Customer Orders",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_stub_orders_a0"),
            points=[Point(7.0, 145.0), Point(37.0, 145.0)],
            show_text=True,
            text="Customer Orders",
        )
        seg_a0_int = ArrowSegment(
            id="seg_a0_int",
            stream_id="st_orders",
            stream_name="Customer Orders",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT, crosspoint_id="cp_stub_orders_a0"),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="box_a1"),
            points=[Point(37.0, 145.0), Point(80.0, 145.0)],
        )
        a0.add_segment(seg_a0_stub)
        a0.add_segment(seg_a0_int)

        # 4. Level 3: Decomposition A1
        a1 = Diagram(
            id="diag_a1",
            title="Inbound Logistics Decomp",
            node_index="A1",
            parent_activity_id="box_a1",
            width=800.0,
            height=555.0,
        )
        for s in all_streams:
            a1.add_stream(s)

        b11 = ActivityBox(id="box_a11", node_number="1", name="Receiving Inspection", bounds=FRectangle(100.0, 100.0, 150.0, 80.0), decomposition_id="diag_a11")
        b12 = ActivityBox(id="box_a12", node_number="2", name="Warehousing", bounds=FRectangle(350.0, 200.0, 150.0, 80.0))
        a1.add_activity(b11)
        a1.add_activity(b12)

        # 5. Level 4: Deep Decomposition A11
        a11 = Diagram(
            id="diag_a11",
            title="Receiving Inspection Detailed Decomp",
            node_index="A11",
            parent_activity_id="box_a11",
            width=800.0,
            height=555.0,
        )
        for s in all_streams:
            a11.add_stream(s)

        b111 = ActivityBox(id="box_a111", node_number="1", name="Optical Scanning", bounds=FRectangle(120.0, 100.0, 140.0, 70.0))
        b112 = ActivityBox(id="box_a112", node_number="2", name="Defect Logging", bounds=FRectangle(350.0, 100.0, 140.0, 70.0))
        a11.add_activity(b111)
        a11.add_activity(b112)

        decomps = [a0, a1, a11]
        return ctx, decomps

    def test_deep_4level_roundtrip_flat_structure(self):
        """Verify 100% fidelity roundtrip of 4-level model when decompositions are on root diagram."""
        ctx, decomps = self._build_deep_4level_model()
        ctx.child_diagrams = decomps

        # 1. Serialize to JSON doc
        doc = diagram_to_json(ctx)
        is_valid, errors = validate_idef0_json(doc)
        assert is_valid, f"Validation errors on 4-level model: {errors}"
        assert len(doc["model"]["decompositions"]) == 3

        # 2. Deserialize back
        restored = diagram_from_json(doc)

        # 3. Verify high-level fidelity
        assert restored.id == ctx.id
        assert restored.node_index == "A-0"
        assert len(restored.child_diagrams) == 3

        # 4. Verify each level is queryable and intact
        d_a0 = restored.find_diagram_by_node("A0")
        assert d_a0 is not None
        assert d_a0.parent_activity_id == "box_0"
        assert len(d_a0.activities) == 2
        assert len(d_a0.segments) == 2
        assert len(d_a0.crosspoints) == 1
        assert d_a0.crosspoints[0].is_dlevel is True

        d_a1 = restored.find_diagram_by_node("A1")
        assert d_a1 is not None
        assert d_a1.parent_activity_id == "box_a1"
        assert len(d_a1.activities) == 2

        d_a11 = restored.find_diagram_by_node("A11")
        assert d_a11 is not None
        assert d_a11.parent_activity_id == "box_a11"
        assert len(d_a11.activities) == 2
        assert d_a11.activities[0].name == "Optical Scanning"

        # 5. Verify all_diagrams count
        all_d = restored.all_diagrams()
        assert len(all_d) == 4
        indices = [d.node_index for d in all_d]
        assert indices == ["A-0", "A0", "A1", "A11"]

        # 6. Verify stub geometry and tunnel preservation
        r_ctx_seg = restored.find_segment("seg_ctx_orders")
        assert r_ctx_seg is not None
        assert r_ctx_seg.start_port.tunnel_type == TunnelType.SOFT
        assert r_ctx_seg.show_tilda is True
        assert pytest.approx(r_ctx_seg.tilda_pos, 1e-4) == 0.45
        assert r_ctx_seg.text_bounds is not None
        assert pytest.approx(r_ctx_seg.text_bounds.x, 1e-4) == 30.0

    def test_nested_tree_decomposition_serialization_bug(self):
        """Empirically exposes data loss when building decomposition hierarchy as a tree:
        
        ctx -> a0 (in ctx.child_diagrams)
        a0 -> a1 (in a0.child_diagrams)
        a1 -> a11 (in a1.child_diagrams)
        
        Expected: All 4 diagrams are serialized and restored.
        Actual: Only A-0 and A0 are serialized; A1 and A11 are silently dropped.
        """
        ctx, (a0, a1, a11) = self._build_deep_4level_model()

        # Build natural hierarchy tree
        ctx.add_child_diagram(a0)
        a0.add_child_diagram(a1)
        a1.add_child_diagram(a11)

        assert len(ctx.all_diagrams()) == 4, "Initial tree must have 4 diagrams"

        # Save to disk and reload
        with tempfile.NamedTemporaryFile(suffix=".idef0.json", delete=False) as tmp:
            tmp_p = Path(tmp.name)
        try:
            save_json(ctx, tmp_p, validate=True)
            reloaded = load_json(tmp_p, validate=True)

            # This assertion fails because only A-0 and A0 exist in reloaded
            assert len(reloaded.all_diagrams()) == 4, (
                f"Data loss! Expected 4 diagrams, but got {len(reloaded.all_diagrams())}: "
                f"{[d.node_index for d in reloaded.all_diagrams()]}"
            )
        finally:
            if tmp_p.exists():
                tmp_p.unlink()


# ---------------------------------------------------------------------------
# Dimension 3: Git Diff Determinism & IEEE-754 Jitter Elimination
# ---------------------------------------------------------------------------

class TestGitDiffDeterminism:
    """Stress-test byte-level determinism across runs and randomized object permutations."""

    def test_permutation_invariance_and_byte_identity(self):
        """Verify that the JSON serializer output is 100% byte-identical regardless of insertion order."""
        fixed_meta = {
            "title": "Deterministic Test",
            "project_name": "Diff Project",
            "author": "Tester",
            "created_date": "2026-11-14T00:00:00Z",
            "revision_date": "2026-11-14T00:00:00Z",
        }

        def build_shuffled_diagram(seed: int) -> Diagram:
            rng = random.Random(seed)
            d = Diagram(id="d_det", title="Deterministic Test", node_index="A0", metadata=dict(fixed_meta))

            acts = [
                ActivityBox(f"box_{i}", str(i), f"Box {i}", FRectangle(100.0 * i, 100.0, 120.0, 80.0))
                for i in range(1, 6)
            ]
            rng.shuffle(acts)
            for a in acts:
                d.add_activity(a)

            segs = [
                ArrowSegment(
                    f"seg_{i}",
                    "st_1",
                    "Flow",
                    Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id=f"box_{i}"),
                    Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id=f"box_{i+1}"),
                    points=[Point(100.0 * i + 120.0, 140.0), Point(100.0 * (i + 1), 140.0)],
                )
                for i in range(1, 5)
            ]
            rng.shuffle(segs)
            for s in segs:
                d.add_segment(s)

            streams = [Stream(f"st_{i}", f"Stream {i}") for i in range(1, 4)]
            rng.shuffle(streams)
            for st in streams:
                d.add_stream(st)

            return d

        # Generate serialized strings across 10 random insertion permutations
        outputs = []
        for seed in range(10):
            diag = build_shuffled_diagram(seed)
            buf = io.StringIO()
            save_json(diag, buf, indent=2, validate=True)
            outputs.append(buf.getvalue())

        # All 10 outputs must be strictly byte-identical
        canonical = outputs[0]
        for idx, out in enumerate(outputs[1:], start=1):
            assert out == canonical, f"Permutation {idx} produced divergent JSON diff!"

    def test_float_rounding_eliminates_floating_flutter(self):
        """Verify that floating-point coordinates are deterministically formatted to 4 decimals."""
        d = Diagram(
            id="d_float",
            node_index="A0",
            metadata={"created_date": "2026-11-14T00:00:00Z", "revision_date": "2026-11-14T00:00:00Z"},
        )
        # Add box with float fluttering values
        d.add_activity(
            ActivityBox(
                id="b_f",
                node_number="1",
                name="Float Box",
                bounds=FRectangle(100.00000000000001, 200.1234567, 150.1000, 80.0),
            )
        )
        d.add_segment(
            ArrowSegment(
                id="s_f",
                stream_id="st",
                stream_name="Flow",
                start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
                end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
                points=[Point(100.00001, 200.99999), Point(300.0, 200.99999)],
                tilda_pos=0.123456,
            )
        )

        doc = diagram_to_json(d)
        box_bounds = doc["model"]["context_diagram"]["activities"][0]["bounds"]
        assert box_bounds["x"] == 100  # Clean integer
        assert box_bounds["y"] == 200.1235  # Rounded 4 decimals
        assert box_bounds["width"] == 150.1  # Stripped trailing zeros
        assert box_bounds["height"] == 80  # Clean integer

        seg = doc["model"]["context_diagram"]["segments"][0]
        assert seg["points"][0] == [100.0, 201.0]
        assert seg["tilda_pos"] == 0.1235


# ---------------------------------------------------------------------------
# Dimension 4: Cross-Format Bidirectional Conversion (RSF <-> JSON)
# ---------------------------------------------------------------------------

class TestCrossFormatConversion:
    """Stress-test lossless conversion between legacy RSF archives and native JSON."""

    RSF_SAMPLES = [
        "/home/username/Projects/ramus/build/tmp/test_diagram.rsf",
        "/home/username/Projects/ramus/build/tmp/bridge_test.rsf",
        "/home/username/Projects/ramus/build/tmp/mcp_test_diagram.rsf",
        "/home/username/Projects/ramus/build/tmp/example_cicd_pipeline.rsf",
        "/home/username/Projects/ramus/dest/doc/ru/Пример модели.rsf",
        "/home/username/Projects/ramus/dest/doc/ru/Model example.rsf",
        "/home/username/Projects/ramus/dest/doc/en/Enterprise activity.rsf",
    ]

    @pytest.mark.parametrize("rsf_path_str", RSF_SAMPLES)
    def test_rsf_to_json_to_rsf_fidelity(self, rsf_path_str: str):
        """Load RSF -> save to JSON -> load from JSON -> verify metamodel equivalence."""
        rsf_p = Path(rsf_path_str)
        if not rsf_p.exists():
            pytest.skip(f"Live RSF sample {rsf_p.name} not found")

        # 1. Load original RSF
        original_diag = load_rsf(rsf_p)
        assert len(original_diag.activities) > 0, f"Expected activities in {rsf_p.name}"

        # 2. Export to JSON file
        with tempfile.NamedTemporaryFile(suffix=".idef0.json", delete=False) as json_tmp:
            json_p = Path(json_tmp.name)
        with tempfile.NamedTemporaryFile(suffix=".rsf", delete=False) as rsf_tmp:
            rsf_out_p = Path(rsf_tmp.name)

        try:
            save_json(original_diag, json_p, validate=True)

            # 3. Load from JSON
            from_json_diag = load_json(json_p, validate=True)

            # 4. Compare Metamodel Entities
            assert len(from_json_diag.activities) == len(original_diag.activities)
            assert len(from_json_diag.segments) == len(original_diag.segments)
            assert len(from_json_diag.streams) == len(original_diag.streams)

            # Check activity bounds equivalence
            orig_acts = {a.id: a for a in original_diag.activities}
            for j_act in from_json_diag.activities:
                assert j_act.id in orig_acts
                o_act = orig_acts[j_act.id]
                assert j_act.name == o_act.name
                assert pytest.approx(j_act.bounds.x, 1e-4) == o_act.bounds.x
                assert pytest.approx(j_act.bounds.y, 1e-4) == o_act.bounds.y
                assert pytest.approx(j_act.bounds.width, 1e-4) == o_act.bounds.width
                assert pytest.approx(j_act.bounds.height, 1e-4) == o_act.bounds.height

            # Check arrow points and ports equivalence
            orig_segs = {s.id: s for s in original_diag.segments}
            for j_seg in from_json_diag.segments:
                assert j_seg.id in orig_segs
                o_seg = orig_segs[j_seg.id]
                assert j_seg.start_port.side == o_seg.start_port.side
                assert j_seg.start_port.connection_type == o_seg.start_port.connection_type
                assert j_seg.end_port.side == o_seg.end_port.side
                assert j_seg.end_port.connection_type == o_seg.end_port.connection_type
                assert len(j_seg.points) == len(o_seg.points)
                for p1, p2 in zip(j_seg.points, o_seg.points):
                    assert pytest.approx(p1.x, 1e-4) == p2.x
                    assert pytest.approx(p1.y, 1e-4) == p2.y

            # 5. Save back to RSF and re-load to test full cycle
            save_rsf(from_json_diag, rsf_out_p)
            reloaded_rsf_diag = load_rsf(rsf_out_p)
            assert len(reloaded_rsf_diag.activities) == len(original_diag.activities)
            assert len(reloaded_rsf_diag.segments) == len(original_diag.segments)
        finally:
            if json_p.exists():
                json_p.unlink()
            if rsf_out_p.exists():
                rsf_out_p.unlink()
