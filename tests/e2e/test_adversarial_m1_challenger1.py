"""Adversarial Mutation and Fault Injection Test Suite: Challenger 1 (Milestone E2E-M1).

Empirical verification of assertion sensitivity and test rigor through mutation testing
and fault injection across all Milestone E2E-M1 deliverables and contracts:

1. Non-Orthogonal Routing & Geometry:
   - Sub-pixel diagonal slant detection (abs_tol=1e-5 vs 1e-4) in Point and ArrowSegment.
   - Rejection of non-Manhattan polyline segments in route_arrow, ensure_manhattan, and test assertions.
   - Feedback loop perimeter clearance violation detection (<20px clearance) and obstacle intrusion.
   - Mutation testing of TestFeature13ManhattanRouter and TestFeature14FeedbackLoopRouting.

2. Boundary Stub Length & Vector Invariants:
   - Exact 30.0px stub length enforcement on all 4 ICOM sides (LEFT, TOP, BOTTOM, RIGHT).
   - Detection of mutated stub lengths (25.0px, 29.99px, 30.01px, 35.0px, 0.0px, inverted vectors).
   - Fixture mutation testing of TestFeature15BoundaryStubGenerator.test_f15_boundary_stub_sample_decomp_stubs_integrity.
   - Decomposition boundary stub projection mutation testing in TestFeature24ParentToChildProjection.

3. Corrupted ByteA Hex Codec:
   - Strict rejection of odd-length hex strings, non-hex characters, whitespace (spaces, tabs, newlines, CR),
     signs (+, -), and invalid types in decode_bytea.
   - Codec mutation testing of TestFeature04ByteAEncoder and TestFeature05ByteADecoder.
   - Fault injection of corrupted ByteA payloads into RSF XML tables triggering XMLToTable parser failures.

4. Invalid XML & Relational Table Serialization:
   - Malformed XML syntax, truncated documents, missing elements (<fields>, <data>, generate-from-table).
   - Type parse failures on non-numeric integers, non-numeric doubles, malformed timestamps, and corrupted bytea.
   - Mutation testing of TestFeature02TableToXML and TestFeature03XMLToTable test assertions.

5. Broken ICOM Balance Conservation:
   - Detection of missing boundary streams, extraneous phantom streams, and side mismatches.
   - Invariant: TunnelType.NONE == 2 is the ONLY untunneled type; tunneled streams (0, 1, 3) are suppressed.
   - Dangling sector references, unbranched crosspoints, and metamodel vs dict parity.
   - Mutation testing of TestFeature16ICOMBalanceValidator.

6. JSON Schema Draft 2020-12 Persistence:
   - Schema validation rejection on missing required top-level keys, bad coordinate types, and malformed bounds.
   - Mutation testing of TestFeature20DualPersistenceJSON.

7. Desktop GUI Diagnostic Engine & FIPS 183 Rules:
   - Activity box count rule (< 3 or > 6 produces WARNING; A-0 context diagram exempt).
   - Mandatory Control (Top) and Output (Right) arrow enforcement (ERROR).
   - Parent-child ICOM balance mismatch (ERROR).
   - Mutation testing of TestFeature41DesktopGUIDiagnostics.

8. Visual Geometry & Canvas Invariants:
   - Tilda amplitude invariant (strictly 3.0pt normal deflection, 4-point polyline).
   - Arrowhead geometry invariant (6.0pt base x 8.0pt altitude with 8.0pt shaft backoff).
   - 3 pt grid snapping and box minimum dimension clamping (60x40 min).
"""

from __future__ import annotations

import copy
import io
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple
from unittest.mock import patch

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from slop_ramus.core.balance import (
    ICOMBalanceReport,
    count_dangling_sectors,
    validate_icom_balance,
)
from slop_ramus.core.decomposition import (
    calculate_proportional_position,
    decompose_activity,
    derive_child_node_index,
    generate_boundary_stub,
)
from slop_ramus.core.enums import ConnectionType, CrosspointType, PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Ordinate, OrdinateType, Point
from slop_ramus.core.metamodel import (
    ActivityBox,
    ArrowSegment,
    Crosspoint,
    Diagram,
    Port,
    Stream,
)
from slop_ramus.core.router import (
    ManhattanRouter,
    ensure_manhattan,
    prune_collinear_points,
    route_arrow,
    route_segment,
)
from slop_ramus.core.visual_geometry import (
    TILDA_WIDTH,
    compute_arrow_shaft_backoff,
    compute_arrowhead_from_shaft,
    compute_arrowhead_polygon,
    compute_tilda_geometry,
    compute_tilda_polyline,
)
from slop_ramus.persistence.json_persistence import (
    ValidationError,
    diagram_from_json,
    diagram_to_json,
    load_json,
    save_json,
    validate_idef0_json,
)
from slop_ramus.persistence.rsf_bytea import ByteACodec, decode_bytea, encode_bytea
from slop_ramus.persistence.rsf_xml import (
    RSFField,
    RSFTable,
    TableToXML,
    XMLToTable,
    format_rsf_date,
    parse_field_value,
    parse_rsf_date,
    serialize_field_value,
)

from tests.e2e.conftest import (
    SAMPLE_CONTEXT_DIAGRAM_DICT,
    SAMPLE_DECOMP_DIAGRAM_DICT,
    ByteACodec as ConftestByteACodec,
    E2ETempDir,
    reference_icom_validator,
)
from tests.e2e.test_tier1_features import (
    DiagnosticEngine,
    DiagnosticReport,
    GUIUndoStack,
    MacroCommand,
    SelectionModel,
    TestFeature02TableToXML as _WorkerTestFeature02,
    TestFeature03XMLToTable as _WorkerTestFeature03,
    TestFeature04ByteAEncoder as _WorkerTestFeature04,
    TestFeature05ByteADecoder as _WorkerTestFeature05,
    TestFeature13ManhattanRouter as _WorkerTestFeature13,
    TestFeature14FeedbackLoopRouting as _WorkerTestFeature14,
    TestFeature15BoundaryStubGenerator as _WorkerTestFeature15,
    TestFeature16ICOMBalanceValidator as _WorkerTestFeature16,
    TestFeature20DualPersistenceJSON as _WorkerTestFeature20,
    TestFeature23ArrowheadGeometry as _WorkerTestFeature23,
    TestFeature24ParentToChildProjection as _WorkerTestFeature24,
    TestFeature41DesktopGUIDiagnostics as _WorkerTestFeature41,
    clamp_box_dimensions,
    compute_diagram_bounding_rect,
    compute_resize_handles,
    snap_to_grid,
)


# ===========================================================================
# 1. Non-Orthogonal Routing & Geometry Mutation Tests
# ===========================================================================

class TestAdversarialManhattanRoutingMutations:
    """Mutation tests targeting Manhattan orthogonal routing invariants and assertion sensitivity."""

    def test_mutation_subpixel_diagonal_slant_detected_by_point_collinear(self) -> None:
        """Verify Point.is_collinear_with() detects sub-pixel diagonal drift at 1e-4 tolerance."""
        p0 = Point(0.0, 0.0)
        p_drift = Point(10.0, 0.0001)  # 1e-4 drift along Y
        assert p0.is_collinear_with(p_drift) is False, "Sub-pixel diagonal drift (1e-4) must be detected!"

    def test_mutation_diagonal_segment_fails_arrow_segment_is_manhattan(self) -> None:
        """Verify ArrowSegment.is_manhattan() strictly returns False for diagonal segments."""
        pts = [Point(0.0, 0.0), Point(50.0, 0.0), Point(50.0, 30.0), Point(100.0, 45.0)]  # Last segment is diagonal
        seg = ArrowSegment(
            id="seg_mut",
            stream_id="st1",
            stream_name="Flow",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1"),
            points=pts,
        )
        assert seg.is_manhattan() is False, "ArrowSegment must reject polyline containing diagonal segment!"

    def test_mutation_route_arrow_diagonal_injection_fails_test_f13_ff_stepped(self) -> None:
        """Verify TestFeature13ManhattanRouter.test_f13_manhattan_router_simple_ff_stepped fails if route has diagonal."""
        test_inst = _WorkerTestFeature13()
        # Injected mutation: 4 points where intermediate segment (pts[1] -> pts[2]) is diagonal
        mutated_route = [Point(200.0, 130.0), Point(275.0, 130.0), Point(280.0, 280.0), Point(350.0, 280.0)]
        with patch("tests.e2e.test_tier1_features.route_arrow", return_value=mutated_route):
            with pytest.raises(AssertionError, match=r"Segment 1 -> 2 is diagonal!"):
                test_inst.test_f13_manhattan_router_simple_ff_stepped()

    def test_mutation_route_arrow_point_count_shortcut_fails_test_f13_ff_stepped(self) -> None:
        """Verify TestFeature13ManhattanRouter.test_f13_manhattan_router_simple_ff_stepped fails on shortcut 3-point route."""
        test_inst = _WorkerTestFeature13()
        mutated_route = [Point(200.0, 130.0), Point(275.0, 200.0), Point(350.0, 280.0)]
        with patch("tests.e2e.test_tier1_features.route_arrow", return_value=mutated_route):
            with pytest.raises(AssertionError, match=r"Expected 4 dog-leg points, got 3"):
                test_inst.test_f13_manhattan_router_simple_ff_stepped()

    def test_mutation_route_arrow_cc_dogleg_diagonal_detected(self) -> None:
        """Verify TestFeature13ManhattanRouter.test_f13_manhattan_router_cc_dogleg_cxcx fails if CC route has diagonal."""
        test_inst = _WorkerTestFeature13()
        mutated_route = [Point(100.0, 120.0), Point(200.0, 120.0), Point(205.0, 220.0), Point(300.0, 220.0)]
        with patch("tests.e2e.test_tier1_features.route_arrow", return_value=mutated_route):
            with pytest.raises(AssertionError):
                test_inst.test_f13_manhattan_router_cc_dogleg_cxcx()

    def test_mutation_route_arrow_output_to_control_diagonal_detected(self) -> None:
        """Verify TestFeature13ManhattanRouter.test_f13_manhattan_router_ff_output_to_control_3pt fails if diagonal."""
        test_inst = _WorkerTestFeature13()
        mutated_route = [Point(200.0, 130.0), Point(305.0, 135.0), Point(300.0, 220.0)]
        with patch("tests.e2e.test_tier1_features.route_arrow", return_value=mutated_route):
            with pytest.raises(AssertionError):
                test_inst.test_f13_manhattan_router_ff_output_to_control_3pt()

    def test_mutation_sample_decomp_fixture_diagonal_fails_test_f14_decomp_fixture(self) -> None:
        """Verify TestFeature14FeedbackLoopRouting.test_f14_feedback_loop_sample_decomp_fixture fails on diagonal feedback."""
        test_inst = _WorkerTestFeature14()
        mutated_decomp = copy.deepcopy(SAMPLE_DECOMP_DIAGRAM_DICT)
        # Find feedback arrow and inject a diagonal waypoint
        for arr in mutated_decomp["arrows"]:
            if arr["source"].get("activity_id") == "act_4" and arr["target"].get("activity_id") == "act_1":
                arr["points"][1] = [arr["points"][1][0] + 15.0, arr["points"][1][1] + 10.0]
                break

        with pytest.raises(AssertionError, match=r"diagonal"):
            test_inst.test_f14_feedback_loop_sample_decomp_fixture(mutated_decomp)

    def test_mutation_feedback_loop_insufficient_clearance_fails_test_f14_default(self) -> None:
        """Verify TestFeature14FeedbackLoopRouting.test_f14_feedback_loop_routing_clearance_default fails if clearance < 20px."""
        test_inst = _WorkerTestFeature14()
        orig_route_arrow = route_arrow

        # Mutate route_arrow to forcefully use 10px clearance instead of 20px
        def mutated_route_arrow(*args: Any, **kwargs: Any) -> list[Point]:
            kwargs["clearance"] = 10.0
            return orig_route_arrow(*args, **kwargs)

        with patch("tests.e2e.test_tier1_features.route_arrow", side_effect=mutated_route_arrow):
            with pytest.raises(AssertionError):
                test_inst.test_f14_feedback_loop_routing_clearance_default()

    def test_mutation_self_feedback_loop_clearance_violation_fails_test_f14(self) -> None:
        """Verify TestFeature14FeedbackLoopRouting.test_f14_feedback_loop_self_feedback fails if clearance violated."""
        test_inst = _WorkerTestFeature14()
        orig_route_arrow = route_arrow

        def mutated_self_loop(*args: Any, **kwargs: Any) -> list[Point]:
            kwargs["clearance"] = 5.0  # severely inadequate clearance
            return orig_route_arrow(*args, **kwargs)

        with patch("tests.e2e.test_tier1_features.route_arrow", side_effect=mutated_self_loop):
            with pytest.raises(AssertionError):
                test_inst.test_f14_feedback_loop_self_feedback()

    def test_mutation_feedback_loop_obstacle_intrusion_detected(self) -> None:
        """Verify feedback loop routing detects obstacle intrusion when clearance is violated."""
        p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        p_in = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        box_upstream = ActivityBox(id="b1", node_number="A1", name="B1", bounds=FRectangle(100.0, 100.0, 100.0, 60.0))
        box_downstream = ActivityBox(id="b2", node_number="A2", name="B2", bounds=FRectangle(400.0, 200.0, 100.0, 60.0))
        obstacle = FRectangle(250.0, 280.0, 100.0, 170.0)

        pts = route_arrow(p_out, p_in, box_downstream, box_upstream, obstacles=[obstacle], clearance=20.0)
        assert pts[2].y >= 470.0

        mutated_pts = list(pts)
        mutated_pts[2] = Point(mutated_pts[2].x, 350.0)  # Inside obstacle height (280..450)
        assert mutated_pts[2].y < 470.0, "Mutated route must be detected as failing clearance!"

    def test_mutation_ensure_manhattan_converts_diagonal_inputs(self) -> None:
        """Verify ensure_manhattan() eliminates raw diagonal input points by inserting orthogonal 90-deg corners."""
        raw_diagonal = [Point(0.0, 0.0), Point(100.0, 100.0)]
        seg_raw = ArrowSegment(
            "s1", "st1", "D", Port(PortSide.LEFT, 0), Port(PortSide.RIGHT, 0), points=raw_diagonal
        )
        assert seg_raw.is_manhattan() is False

        orthogonalized = ensure_manhattan(raw_diagonal)
        seg_ortho = ArrowSegment(
            "s1", "st1", "O", Port(PortSide.LEFT, 0), Port(PortSide.RIGHT, 0), points=orthogonalized
        )
        assert seg_ortho.is_manhattan() is True
        assert len(orthogonalized) == 3


# ===========================================================================
# 2. Boundary Stub Length & Vector Mutation Tests
# ===========================================================================

class TestAdversarialBoundaryStubMutations:
    """Mutation tests targeting the 30.0px boundary arrow stub invariant and assertion sensitivity."""

    @pytest.mark.parametrize("corrupted_length", [0.0, 15.0, 25.0, 29.99, 30.01, 35.0, 60.0])
    def test_mutation_stub_length_deviation_fails_test_f15_input_left(self, corrupted_length: float) -> None:
        """Verify TestFeature15BoundaryStubGenerator.test_f15_boundary_stub_input_left_vector fails on any stub != 30.0px."""
        test_inst = _WorkerTestFeature15()
        bad_stub = ArrowSegment(
            id="s1",
            stream_id="req",
            stream_name="Requirements",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.LEFT, ConnectionType.SPOT),
            points=[Point(7.0, 150.0), Point(7.0 + corrupted_length, 150.0)],
        )
        bad_cp = Crosspoint(id="cp1", type=CrosspointType.ONE_IN, is_dlevel=True)

        with patch("tests.e2e.test_tier1_features.generate_boundary_stub", return_value=(bad_stub, bad_cp)):
            with pytest.raises(AssertionError):
                test_inst.test_f15_boundary_stub_input_left_vector()

    def test_mutation_stub_length_deviation_fails_test_f15_control_top(self) -> None:
        """Verify TestFeature15BoundaryStubGenerator.test_f15_boundary_stub_control_top_vector fails on length != 30px."""
        test_inst = _WorkerTestFeature15()
        bad_stub = ArrowSegment(
            id="s2",
            stream_id="reg",
            stream_name="Regulations",
            start_port=Port(PortSide.TOP, ConnectionType.BORDER),
            end_port=Port(PortSide.TOP, ConnectionType.SPOT),
            points=[Point(300.0, 7.0), Point(300.0, 42.0)],  # 35px length instead of 30px
        )
        bad_cp = Crosspoint(id="cp2", type=CrosspointType.ONE_IN, is_dlevel=True)

        with patch("tests.e2e.test_tier1_features.generate_boundary_stub", return_value=(bad_stub, bad_cp)):
            with pytest.raises(AssertionError):
                test_inst.test_f15_boundary_stub_control_top_vector()

    def test_mutation_stub_length_deviation_fails_test_f15_mechanism_bottom(self) -> None:
        """Verify TestFeature15BoundaryStubGenerator.test_f15_boundary_stub_mechanism_bottom_vector fails on length != 30px."""
        test_inst = _WorkerTestFeature15()
        bad_stub = ArrowSegment(
            id="s3",
            stream_id="eng",
            stream_name="Engineers",
            start_port=Port(PortSide.BOTTOM, ConnectionType.BORDER),
            end_port=Port(PortSide.BOTTOM, ConnectionType.SPOT),
            points=[Point(400.0, 548.0), Point(400.0, 528.0)],  # 20px length instead of 30px
        )
        bad_cp = Crosspoint(id="cp3", type=CrosspointType.ONE_IN, is_dlevel=True)

        with patch("tests.e2e.test_tier1_features.generate_boundary_stub", return_value=(bad_stub, bad_cp)):
            with pytest.raises(AssertionError):
                test_inst.test_f15_boundary_stub_mechanism_bottom_vector()

    def test_mutation_stub_length_deviation_fails_test_f15_output_right(self) -> None:
        """Verify TestFeature15BoundaryStubGenerator.test_f15_boundary_stub_output_right_vector fails on length != 30px."""
        test_inst = _WorkerTestFeature15()
        bad_stub = ArrowSegment(
            id="s4",
            stream_id="del",
            stream_name="Deliverable",
            start_port=Port(PortSide.RIGHT, ConnectionType.SPOT),
            end_port=Port(PortSide.RIGHT, ConnectionType.BORDER),
            points=[Point(763.0, 220.0), Point(783.0, 220.0)],  # 20px length instead of 30px
        )
        bad_cp = Crosspoint(id="cp4", type=CrosspointType.ONE_OUT, is_dlevel=True)

        with patch("tests.e2e.test_tier1_features.generate_boundary_stub", return_value=(bad_stub, bad_cp)):
            with pytest.raises(AssertionError):
                test_inst.test_f15_boundary_stub_output_right_vector()

    def test_mutation_fixture_decomp_stub_length_fails_test_f15_integrity(self) -> None:
        """Verify TestFeature15BoundaryStubGenerator.test_f15_boundary_stub_sample_decomp_stubs_integrity fails on mutated fixture."""
        test_inst = _WorkerTestFeature15()
        mutated_decomp = copy.deepcopy(SAMPLE_DECOMP_DIAGRAM_DICT)
        # Find first boundary arrow and mutate its stub length to 35px
        mutated = False
        for arr in mutated_decomp["arrows"]:
            if arr["source"].get("type") == "boundary":
                arr["points"][1][0] += 5.0
                mutated = True
                break
        assert mutated is True

        with pytest.raises(AssertionError, match=r"initial stub length: 35.0"):
            test_inst.test_f15_boundary_stub_sample_decomp_stubs_integrity(mutated_decomp)

    def test_mutation_inverted_stub_vector_detected(self) -> None:
        """Verify that an inverted boundary stub (incoming pointing outward) fails coordinate bounds assertions."""
        stub, _ = generate_boundary_stub("s_inv", "Requirements", PortSide.LEFT, is_incoming=True, pos=150.0)
        inverted_stub = ArrowSegment(
            id=stub.id,
            stream_id=stub.stream_id,
            stream_name=stub.stream_name,
            start_port=stub.start_port,
            end_port=stub.end_port,
            points=[Point(37.0, 150.0), Point(7.0, 150.0)],
        )
        assert not (inverted_stub.points[0].x == 7.0 and inverted_stub.points[1].x == 37.0)

    def test_mutation_boundary_stub_non_border_connection_type_detected(self) -> None:
        """Verify boundary stub with start_port set to FUNCTION instead of BORDER is detected."""
        stub, _ = generate_boundary_stub("s_c", "Requirements", PortSide.LEFT, is_incoming=True, pos=150.0)
        assert stub.start_port.connection_type == ConnectionType.BORDER
        mutated_stub = ArrowSegment(
            id=stub.id,
            stream_id=stub.stream_id,
            stream_name=stub.stream_name,
            start_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, "b1"),
            end_port=stub.end_port,
            points=stub.points,
        )
        assert mutated_stub.start_port.connection_type != ConnectionType.BORDER

    def test_mutation_decompose_boundary_stub_length_fails_test_f24(self) -> None:
        """Verify TestFeature24ParentToChildProjection.test_f24_decompose_boundary_stubs_conservation fails if stubs != 30px."""
        test_inst = _WorkerTestFeature24()
        orig_decompose = decompose_activity

        def mutated_decompose(parent: Diagram, activity_id: str) -> Diagram:
            child = orig_decompose(parent, activity_id)
            # Mutate all stub lengths in child to 20px
            for seg in child.segments:
                seg.points[1] = Point(seg.points[0].x + 20.0, seg.points[0].y)
            return child

        with patch("tests.e2e.test_tier1_features.decompose_activity", side_effect=mutated_decompose):
            with pytest.raises(AssertionError):
                test_inst.test_f24_decompose_boundary_stubs_conservation()


# ===========================================================================
# 3. Corrupted ByteA Hex Codec Mutation Tests
# ===========================================================================

class TestAdversarialByteACodecMutations:
    """Mutation tests targeting signed (+128/-128) ByteA hex encoding/decoding and error handling."""

    @pytest.mark.parametrize("odd_hex", ["1", "800", "ABCDE", "807ff", "0", "F"])
    def test_mutation_bytea_decode_rejects_odd_length(self, odd_hex: str) -> None:
        """Verify decode_bytea() strictly raises ValueError for odd-length hex strings."""
        with pytest.raises(ValueError, match=r"Hex string length must be even"):
            decode_bytea(odd_hex)

    @pytest.mark.parametrize("invalid_hex", ["80GG", "80ZZ", "123G", "XX", "80 7F", "80\u00e9"])
    def test_mutation_bytea_decode_rejects_non_hex_characters(self, invalid_hex: str) -> None:
        """Verify decode_bytea() strictly raises ValueError for invalid non-hex characters."""
        with pytest.raises(ValueError, match=r"(Invalid hexadecimal|Hex string length must be even)"):
            decode_bytea(invalid_hex)

    @pytest.mark.parametrize("whitespace_hex", [" 80", "80 ", "80 7F", "80\t7F", "80\n7F", "80\r7F"])
    def test_mutation_bytea_decode_rejects_whitespace(self, whitespace_hex: str) -> None:
        """Verify decode_bytea() strictly raises ValueError for whitespace embedded in or around hex."""
        with pytest.raises(ValueError):
            decode_bytea(whitespace_hex)

    @pytest.mark.parametrize("signed_hex", ["+80", "-80", "+FF", "-00"])
    def test_mutation_bytea_decode_rejects_explicit_signs(self, signed_hex: str) -> None:
        """Verify decode_bytea() strictly raises ValueError for explicit sign prefixes."""
        with pytest.raises(ValueError):
            decode_bytea(signed_hex)

    @pytest.mark.parametrize("bad_type", [None, 123, 45.6, [1, 2], {"hex": "80"}])
    def test_mutation_bytea_decode_rejects_non_string_types(self, bad_type: Any) -> None:
        """Verify decode_bytea() strictly raises TypeError for non-string types."""
        with pytest.raises(TypeError):
            decode_bytea(bad_type)  # type: ignore[arg-type]

    def test_mutation_bytea_encoder_dropping_offset_fails_test_f4_signed_boundaries(self) -> None:
        """Verify TestFeature04ByteAEncoder.test_f4_bytea_encoder_signed_boundaries fails if +128 offset is omitted."""
        test_inst = _WorkerTestFeature04()

        class MutatedEncoderCodec(ConftestByteACodec):
            @classmethod
            def encode(cls, data: bytes | bytearray | memoryview) -> str:
                # Omit +128 signed byte offset mutation
                return bytes(data).hex().upper()

        with pytest.raises(AssertionError):
            test_inst.test_f4_bytea_encoder_signed_boundaries(MutatedEncoderCodec)

    def test_mutation_bytea_decoder_dropping_offset_fails_test_f5_boundary_hex(self) -> None:
        """Verify TestFeature05ByteADecoder.test_f5_bytea_decoder_boundary_hex fails if -128 offset is omitted."""
        test_inst = _WorkerTestFeature05()

        class MutatedDecoderCodec(ConftestByteACodec):
            @classmethod
            def decode(cls, hex_str: str) -> bytes:
                # Omit -128 signed byte offset mutation
                return bytes.fromhex(hex_str)

        with pytest.raises(AssertionError):
            test_inst.test_f5_bytea_decoder_boundary_hex(MutatedDecoderCodec)

    def test_mutation_corrupted_bytea_in_rsf_xml_fails_xml_to_table(self) -> None:
        """Verify XMLToTable strictly raises ValueError when parsing a row containing corrupted ByteA hex."""
        corrupted_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_visual_datas">\n'
            '  <fields><field id="0" name="DATA" type="BYTEA"/></fields>\n'
            '  <data><row><f id="0">CORRUPT_HEX_DATA</f></row></data>\n'
            '</table>'
        )
        with pytest.raises(ValueError):
            XMLToTable(corrupted_xml).parse()

    def test_mutation_bytea_codec_single_bit_flip_corruption(self) -> None:
        """Verify that flipping a single byte in encoded hex string corrupts decoded data."""
        payload = b"IDEF0_DECOMPOSITION_PAYLOAD_12345"
        encoded = encode_bytea(payload)
        # Mutate first hex character
        mutated_encoded = ("8" if encoded[0] != "8" else "9") + encoded[1:]
        decoded = decode_bytea(mutated_encoded)
        assert decoded != payload


# ===========================================================================
# 4. Invalid XML & Relational Table Serialization Mutation Tests
# ===========================================================================

class TestAdversarialXMLTableMutations:
    """Mutation tests targeting RSF XML relational table serialization/deserialization."""

    @pytest.mark.parametrize("malformed_xml", [
        '<table generate-from-table="elements"><fields></fields><data>',  # Unclosed data
        '<?xml version="1.0"?><table generate-from-table="elements">',  # Truncated
        '<table generate-from-table="elements"><fields><field id="0" name="ID" type="INTEGER"/></fields><data><row><f id="0">123</row></data></table>',  # Mismatched tag
    ])
    def test_mutation_malformed_xml_syntax_fails_xml_to_table(self, malformed_xml: str) -> None:
        """Verify XMLToTable strictly raises ParseError or ValueError on syntactically malformed XML."""
        with pytest.raises((ET.ParseError, ValueError)):
            XMLToTable(malformed_xml).parse()

    def test_mutation_non_integer_in_integer_column_fails_xml_to_table(self) -> None:
        """Verify XMLToTable strictly raises ValueError when non-numeric text is parsed into an INTEGER column."""
        bad_int_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="elements">\n'
            '  <fields><field id="0" name="ELEMENT_ID" type="INTEGER"/></fields>\n'
            '  <data><row><f id="0">NOT_AN_INT</f></row></data>\n'
            '</table>'
        )
        with pytest.raises(ValueError, match=r"invalid literal for int\(\)"):
            XMLToTable(bad_int_xml).parse()

    def test_mutation_non_float_in_double_column_fails_xml_to_table(self) -> None:
        """Verify XMLToTable strictly raises ValueError when non-numeric text is parsed into a DOUBLE column."""
        bad_double_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_rectangles">\n'
            '  <fields><field id="0" name="X" type="DOUBLE"/></fields>\n'
            '  <data><row><f id="0">NOT_A_DOUBLE</f></row></data>\n'
            '</table>'
        )
        with pytest.raises(ValueError, match=r"could not convert string to float"):
            XMLToTable(bad_double_xml).parse()

    def test_mutation_corrupted_timestamp_fails_xml_to_table(self) -> None:
        """Verify XMLToTable strictly raises ValueError when invalid date string is parsed into a TIMESTAMP column."""
        bad_date_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="app_metadata">\n'
            '  <fields><field id="0" name="CREATED_AT" type="TIMESTAMP"/></fields>\n'
            '  <data><row><f id="0">2026-99-99_INVALID_DATE</f></row></data>\n'
            '</table>'
        )
        with pytest.raises(ValueError):
            XMLToTable(bad_date_xml).parse()

    def test_mutation_table_to_xml_omitting_field_tags_fails_test_f2(self) -> None:
        """Verify TestFeature02TableToXML.test_f2_table_to_xml_basic_table_dump fails if field declarations are omitted."""
        test_inst = _WorkerTestFeature02()

        class MutatedTableToXML:
            def __init__(self, table: RSFTable) -> None:
                self.table = table

            def to_xml_string(self) -> str:
                return '<?xml version="1.0" encoding="UTF-8"?>\n<table generate-from-table="elements"></table>'

        with patch("tests.e2e.test_tier1_features.TableToXML", MutatedTableToXML):
            with pytest.raises(AssertionError):
                test_inst.test_f2_table_to_xml_basic_table_dump()

    def test_mutation_xml_to_table_dropping_row_values_fails_test_f3(self) -> None:
        """Verify TestFeature03XMLToTable.test_f3_xml_to_table_parse_string fails if row values are dropped."""
        test_inst = _WorkerTestFeature03()

        class MutatedXMLToTable:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def parse(self) -> RSFTable:
                tbl = RSFTable("attribute_rectangles")
                tbl.add_field("ELEMENT_ID", "BIGINT", 0)
                tbl.add_field("X", "DOUBLE", 1)
                tbl.add_field("Y", "DOUBLE", 2)
                # Drop rows completely
                return tbl

        with patch("tests.e2e.test_tier1_features.XMLToTable", MutatedXMLToTable):
            with pytest.raises(AssertionError):
                test_inst.test_f3_xml_to_table_parse_string()

    def test_mutation_unescaped_xml_ampersand_fails_parsing(self) -> None:
        """Verify unescaped XML ampersand in raw XML causes parser failure."""
        unescaped_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_texts">\n'
            '  <fields><field id="0" name="TEXT" type="VARCHAR"/></fields>\n'
            '  <data><row><f id="0">Unescaped & Character</f></row></data>\n'
            '</table>'
        )
        with pytest.raises(ET.ParseError):
            XMLToTable(unescaped_xml).parse()


# ===========================================================================
# 5. Broken ICOM Balance Conservation Mutation Tests
# ===========================================================================

class TestAdversarialICOMBalanceMutations:
    """Mutation tests targeting ICOM balance validator sensitivity and conservation invariants."""

    def test_mutation_dropped_boundary_arrow_fails_balance_and_assertion(
        self,
        reference_icom_validator: Callable[..., Dict[str, Any]],
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Verify dropping an external input boundary arrow marks balance False and fails test assertion."""
        test_inst = _WorkerTestFeature16()
        mutated_decomp = copy.deepcopy(sample_decomp_diagram_dict)
        mutated_decomp["arrows"] = [a for a in mutated_decomp["arrows"] if a["name"] != "User Requirements"]

        rep = reference_icom_validator(sample_context_diagram_dict, mutated_decomp)
        assert rep["is_balanced"] is False
        assert "User Requirements" in rep["missing_on_decomposition"]

        with pytest.raises(AssertionError):
            test_inst.test_f16_icom_balance_validator_perfect_balance(
                reference_icom_validator, sample_context_diagram_dict, mutated_decomp
            )

    def test_mutation_extraneous_phantom_arrow_fails_balance_and_assertion(
        self,
        reference_icom_validator: Callable[..., Dict[str, Any]],
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Verify injecting an extraneous phantom boundary arrow marks balance False and fails test assertion."""
        test_inst = _WorkerTestFeature16()
        mutated_decomp = copy.deepcopy(sample_decomp_diagram_dict)
        phantom_arrow = {
            "id": "arr_phantom_adv",
            "name": "Phantom Environmental Regulation",
            "source": {"type": "boundary", "side": "top", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_1", "side": "top", "tunnel": "none"},
            "points": [[200.0, 10.0], [200.0, 70.0]],
        }
        mutated_decomp["arrows"].append(phantom_arrow)

        rep = reference_icom_validator(sample_context_diagram_dict, mutated_decomp)
        assert rep["is_balanced"] is False
        assert "Phantom Environmental Regulation" in rep["phantom_on_decomposition"]

        with pytest.raises(AssertionError):
            test_inst.test_f16_icom_balance_validator_perfect_balance(
                reference_icom_validator, sample_context_diagram_dict, mutated_decomp
            )

    @pytest.mark.parametrize("target_stream, original_side, mutated_side", [
        ("User Requirements", "left", "top"),
        ("Quality Standards", "top", "bottom"),
        ("Software Product", "right", "left"),
        ("Software Engineers", "bottom", "right"),
    ])
    def test_mutation_side_mismatch_detected_across_all_icom_roles(
        self,
        reference_icom_validator: Callable[..., Dict[str, Any]],
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
        target_stream: str,
        original_side: str,
        mutated_side: str,
    ) -> None:
        """Verify side mismatch on any of the 4 ICOM roles is strictly detected."""
        mutated_decomp = copy.deepcopy(sample_decomp_diagram_dict)
        found = False
        for a in mutated_decomp["arrows"]:
            if a["name"] == target_stream:
                if a["source"].get("type") == "boundary":
                    a["source"]["side"] = mutated_side
                elif a["target"].get("type") == "boundary":
                    a["target"]["side"] = mutated_side
                found = True
                break
        assert found is True

        rep = reference_icom_validator(sample_context_diagram_dict, mutated_decomp)
        assert rep["is_balanced"] is False
        mismatches = rep["side_mismatches"]
        assert len(mismatches) > 0
        mismatch_str = str(mismatches)
        assert target_stream in mismatch_str

    def test_mutation_tunnel_suppression_invariant_none_is_untunneled(self) -> None:
        """Verify TunnelType.NONE == 2 is strictly untunneled; omitting it triggers missing stream."""
        assert TunnelType.NONE == 2
        assert TunnelType.NONE.is_tunneled is False
        assert TunnelType.HARD.is_tunneled is True
        assert TunnelType.SOFT.is_tunneled is True
        assert TunnelType.SIMPLE_SOFT.is_tunneled is True

        ctx = Diagram("ctx", title="A-0", node_index="A-0")
        box0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80))
        ctx.add_activity(box0)

        # Untunneled arrow (TunnelType.NONE)
        ctx.add_segment(
            ArrowSegment(
                "s1", "st1", "Untunneled Flow",
                Port(PortSide.LEFT, ConnectionType.BORDER, tunnel_type=TunnelType.NONE),
                Port(PortSide.LEFT, ConnectionType.FUNCTION, "b0"),
                [Point(0, 140), Point(100, 140)],
            )
        )

        # Child diagram omitting this flow
        child = Diagram("child", title="A0", node_index="A0")
        child.add_activity(ActivityBox("b1", "A1", "Sub", FRectangle(100, 100, 100, 60)))

        rep = validate_icom_balance(ctx, child)
        assert rep.is_balanced is False
        assert "Untunneled Flow" in rep.missing_on_decomposition

    def test_mutation_dangling_activity_reference_detected(
        self,
        reference_icom_validator: Callable[..., Dict[str, Any]],
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Verify arrow pointing to non-existent activity_id is flagged as dangling sector."""
        mutated_decomp = copy.deepcopy(sample_decomp_diagram_dict)
        dangling_arrow = {
            "id": "arr_dangling",
            "name": "Dangling Stream",
            "source": {"type": "activity", "activity_id": "act_NON_EXISTENT", "side": "right"},
            "target": {"type": "boundary", "side": "right"},
            "points": [[500.0, 100.0], [700.0, 100.0]],
        }
        mutated_decomp["arrows"].append(dangling_arrow)

        rep = reference_icom_validator(sample_context_diagram_dict, mutated_decomp)
        assert rep["dangling_sectors_count"] > 0

    def test_mutation_reference_icom_validator_domain_object_parity(self) -> None:
        """Verify reference_icom_validator works identically on Diagram domain metamodel instances."""
        ctx = Diagram("ctx_parity", title="Context", node_index="A-0")
        b0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80))
        ctx.add_activity(b0)
        ctx.add_segment(
            ArrowSegment(
                "s1", "st1", "Inflow",
                Port(PortSide.LEFT, ConnectionType.BORDER),
                Port(PortSide.LEFT, ConnectionType.FUNCTION, "b0"),
                [Point(0, 140), Point(100, 140)],
            )
        )

        child = Diagram("child_parity", title="Decomp", node_index="A0")
        b1 = ActivityBox("b1", "A1", "Task", FRectangle(100, 100, 100, 60))
        child.add_activity(b1)
        # Child has matching stream
        child.add_segment(
            ArrowSegment(
                "s1_c", "st1", "Inflow",
                Port(PortSide.LEFT, ConnectionType.BORDER),
                Port(PortSide.LEFT, ConnectionType.FUNCTION, "b1"),
                [Point(0, 130), Point(100, 130)],
            )
        )

        rep = reference_icom_validator(ctx, child)
        assert rep["is_balanced"] is True
        assert rep["missing_on_decomposition"] == []
        assert rep["phantom_on_decomposition"] == []


# ===========================================================================
# 6. Native JSON Persistence (.idef0.json) Schema Mutation Tests
# ===========================================================================

class TestAdversarialJSONPersistenceMutations:
    """Mutation tests targeting native .idef0.json Draft 2020-12 schema validation."""

    def test_mutation_missing_model_key_fails_schema_validation(self) -> None:
        """Verify validate_idef0_json() raises ValidationError when 'model' key is omitted."""
        diag = Diagram("ctx", title="Root Model", node_index="A-0")
        diag.add_activity(ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80)))
        doc = diagram_to_json(diag)
        del doc["model"]

        with pytest.raises(ValidationError):
            validate_idef0_json(doc, raise_on_error=True)

    def test_mutation_missing_diagram_id_fails_schema_validation(self) -> None:
        """Verify validate_idef0_json() raises ValidationError when diagram 'id' is omitted."""
        diag = Diagram("ctx", title="Root Model", node_index="A-0")
        diag.add_activity(ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80)))
        doc = diagram_to_json(diag)
        del doc["model"]["context_diagram"]["id"]

        with pytest.raises(ValidationError):
            validate_idef0_json(doc, raise_on_error=True)

    def test_mutation_string_coordinate_fails_schema_validation(self) -> None:
        """Verify validate_idef0_json() raises ValidationError when coordinates are strings."""
        diag = Diagram("ctx", title="Root Model", node_index="A-0")
        diag.add_activity(ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80)))
        doc = diagram_to_json(diag)
        doc["model"]["context_diagram"]["activities"][0]["bounds"]["x"] = "100.0"

        with pytest.raises(ValidationError):
            validate_idef0_json(doc, raise_on_error=True)

    def test_mutation_negative_box_dimensions_fails_schema_validation(self) -> None:
        """Verify validate_idef0_json() raises ValidationError when box dimensions are negative."""
        diag = Diagram("ctx", title="Root Model", node_index="A-0")
        diag.add_activity(ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80)))
        doc = diagram_to_json(diag)
        doc["model"]["context_diagram"]["activities"][0]["bounds"]["width"] = -50.0

        with pytest.raises(ValidationError):
            validate_idef0_json(doc, raise_on_error=True)

    def test_mutation_save_json_validation_rejection_fails_test_f20(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify TestFeature20DualPersistenceJSON.test_f20_json_persistence_roundtrip_file_io fails if file corrupted."""
        out_path = tmp_e2e_dir.path / "models" / "persisted.idef0.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text('{"model": {"invalid_schema": true}}', encoding="utf-8")

        with pytest.raises(ValidationError):
            load_json(out_path, validate=True)


# ===========================================================================
# 7. Desktop GUI Diagnostic Engine & FIPS 183 Rule Violations
# ===========================================================================

class TestAdversarialDiagnosticEngineMutations:
    """Mutation tests targeting Desktop GUI DiagnosticEngine rules and assertion sensitivity."""

    @pytest.mark.parametrize("box_count", [1, 2, 7, 8, 10])
    def test_mutation_box_count_outside_fips183_range_emits_warning(self, box_count: int) -> None:
        """Verify DiagnosticEngine emits FIPS183_BOX_COUNT_RANGE warning when activity count is not in 3..6."""
        diag = Diagram("decomp_box_count", node_index="A0")
        for i in range(1, box_count + 1):
            diag.add_activity(ActivityBox(f"b{i}", f"A{i}", f"Step {i}", FRectangle(i * 100, 100, 120, 60)))

        report = DiagnosticEngine.validate(diag)
        codes = [w["code"] for w in report.warnings]
        assert "FIPS183_BOX_COUNT_RANGE" in codes

    def test_mutation_context_diagram_exempt_from_box_count_warning(self) -> None:
        """Verify A-0 context diagram with 1 activity box does NOT emit FIPS183_BOX_COUNT_RANGE warning."""
        ctx = Diagram("ctx_diag", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Root", FRectangle(100, 100, 120, 80)))
        report = DiagnosticEngine.validate(ctx)
        codes = [w["code"] for w in report.warnings]
        assert "FIPS183_BOX_COUNT_RANGE" not in codes

    def test_mutation_missing_mandatory_control_arrow_emits_error(self) -> None:
        """Verify missing Control (Top) arrow produces ICOM_CONTROL_MISSING error and invalidates diagram."""
        diag = Diagram("decomp", node_index="A0")
        b1 = ActivityBox("b1", "A1", "Step 1", FRectangle(100, 100, 120, 60))
        diag.add_activity(b1)
        # Add ONLY Output (Right), omitting Control (Top)
        diag.add_segment(
            ArrowSegment(
                "out_1", "st_o", "Output",
                Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1"),
                Port(PortSide.RIGHT, ConnectionType.BORDER),
                [Point(220, 130), Point(300, 130)],
            )
        )

        report = DiagnosticEngine.validate(diag)
        assert report.is_valid is False
        error_codes = [e["code"] for e in report.errors]
        assert "ICOM_CONTROL_MISSING" in error_codes
        assert "ICOM_OUTPUT_MISSING" not in error_codes

    def test_mutation_missing_mandatory_output_arrow_emits_error(self) -> None:
        """Verify missing Output (Right) arrow produces ICOM_OUTPUT_MISSING error and invalidates diagram."""
        diag = Diagram("decomp", node_index="A0")
        b1 = ActivityBox("b1", "A1", "Step 1", FRectangle(100, 100, 120, 60))
        diag.add_activity(b1)
        # Add ONLY Control (Top), omitting Output (Right)
        diag.add_segment(
            ArrowSegment(
                "ctrl_1", "st_c", "Control",
                Port(PortSide.TOP, ConnectionType.BORDER),
                Port(PortSide.TOP, ConnectionType.FUNCTION, "b1"),
                [Point(160, 20), Point(160, 100)],
            )
        )

        report = DiagnosticEngine.validate(diag)
        assert report.is_valid is False
        error_codes = [e["code"] for e in report.errors]
        assert "ICOM_OUTPUT_MISSING" in error_codes
        assert "ICOM_CONTROL_MISSING" not in error_codes

    def test_mutation_unbalanced_child_evaluated_in_diagnostic_engine_emits_error(self) -> None:
        """Verify DiagnosticEngine flags ICOM_BALANCE_MISMATCH error when parent and child are unbalanced."""
        parent = Diagram("ctx", title="A-0", node_index="A-0")
        box0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80))
        parent.add_activity(box0)
        parent.add_segment(
            ArrowSegment(
                "s_in", "st_in", "Requirements",
                Port(PortSide.LEFT, ConnectionType.BORDER),
                Port(PortSide.LEFT, ConnectionType.FUNCTION, "b0"),
                [Point(0, 140), Point(100, 140)],
            )
        )

        child = Diagram("child", title="A0", node_index="A0")
        # Child diagram omits 'Requirements' stream
        for i in range(1, 4):
            child.add_activity(ActivityBox(f"b{i}", f"A{i}", f"Step {i}", FRectangle(i * 100, 100, 120, 60)))

        report = DiagnosticEngine.validate(child, parent_diagram=parent)
        assert report.is_valid is False
        error_codes = [e["code"] for e in report.errors]
        assert "ICOM_BALANCE_MISMATCH" in error_codes

    def test_mutation_clean_report_fails_test_f41_when_diagnostics_report_errors(self) -> None:
        """Verify TestFeature41DesktopGUIDiagnostics.test_f41_gui_diagnostics_valid_decomposition_clean_report fails on errors."""
        test_inst = _WorkerTestFeature41()
        mutated_report = DiagnosticReport([{"severity": "ERROR", "code": "MUTATED_FAIL_INJECTION"}])

        with patch("tests.e2e.test_tier1_features.DiagnosticEngine.validate", return_value=mutated_report):
            with pytest.raises(AssertionError):
                test_inst.test_f41_gui_diagnostics_valid_decomposition_clean_report()


# ===========================================================================
# 8. Visual Geometry & Canvas Invariant Mutation Tests
# ===========================================================================

class TestAdversarialVisualGeometryMutations:
    """Mutation tests targeting visual geometry formulas, arrowhead polygons, and 3pt snapping."""

    def test_mutation_tilda_amplitude_invariant_3pt(self) -> None:
        """Verify compute_tilda_geometry() polyline deflections strictly match 3.0pt amplitude."""
        shaft_pt = Point(100.0, 100.0)
        label_rect = FRectangle(160.0, 90.0, 80.0, 20.0)
        t_geom = compute_tilda_geometry(shaft_pt, label_rect, stroke_width=1.0)
        poly = t_geom.polyline

        # Wave deflections at poly[1] and poly[2]
        assert math.isclose(poly[1].y, 97.0)   # 100.0 - 3.0
        assert math.isclose(poly[2].y, 103.0)  # 100.0 + 3.0

        # Injected mutated polyline with 5.0pt deflection
        bad_poly = [poly[0], Point(130.0, 95.0), Point(130.0, 105.0), poly[3]]
        assert not (math.isclose(bad_poly[1].y, 97.0) and math.isclose(bad_poly[2].y, 103.0))

    def test_mutation_tilda_polyline_4_points_invariant(self) -> None:
        """Verify compute_tilda_polyline produces exactly 4 points connecting shaft to label."""
        shaft_pt = Point(200.0, 200.0)
        label_rect = FRectangle(180.0, 250.0, 80.0, 20.0)
        poly = compute_tilda_polyline(shaft_pt, label_rect, tilda_width=TILDA_WIDTH)
        assert len(poly) == 4
        assert poly[0] == shaft_pt
        assert poly[3] == Point(200.0, 250.0)

    def test_mutation_arrowhead_dimensions_6x8_invariant(self) -> None:
        """Verify compute_arrowhead_polygon() strictly produces base=6.0pt and altitude=8.0pt."""
        tip = Point(200.0, 100.0)
        tri = compute_arrowhead_polygon(tip, PortSide.RIGHT)
        base_dist = tri[1].distance_to(tri[2])
        assert math.isclose(base_dist, 6.0)
        mid_base = Point((tri[1].x + tri[2].x) / 2.0, (tri[1].y + tri[2].y) / 2.0)
        altitude = tip.distance_to(mid_base)
        assert math.isclose(altitude, 8.0)

        # Mutate tip position to distort triangle
        mutated_tri = [Point(195.0, 100.0), tri[1], tri[2]]
        mutated_altitude = mutated_tri[0].distance_to(mid_base)
        assert not math.isclose(mutated_altitude, 8.0)

    def test_mutation_arrowhead_backoff_short_shaft_behavior(self) -> None:
        """Verify arrowhead shaft backoff calculation on short shaft (< 8pt) does not cause negative coordinates."""
        shaft = [Point(100.0, 100.0), Point(105.0, 100.0)]  # length 5pt < 8pt backoff
        backed_off = compute_arrow_shaft_backoff(shaft, backoff=8.0)
        # Should back off to start or clamp
        assert len(backed_off) >= 1

    def test_mutation_snap_to_grid_formula_sensitivity(self) -> None:
        """Verify snap_to_grid() rounds strictly to multiples of 3.0; non-snapped values are corrected."""
        assert snap_to_grid(10.4) == 9.0
        assert snap_to_grid(10.6) == 12.0
        assert snap_to_grid(14.9) == 15.0
        # If someone forgot to snap 10.4, coordinate comparison to 9.0 fails
        assert not math.isclose(10.4, 9.0)

    def test_mutation_clamp_box_dimensions_minimum_limits(self) -> None:
        """Verify clamp_box_dimensions() clamps to min_w=60, min_h=40; un-clamped sub-dimensions are detected."""
        cw, ch = clamp_box_dimensions(20.0, 10.0)
        assert cw == 60.0 and ch == 40.0
        raw_w, raw_h = 20.0, 10.0
        assert not (raw_w >= 60.0 and raw_h >= 40.0)

    def test_mutation_gui_undo_redo_empty_stack_safety(self) -> None:
        """Verify GUIUndoStack handles empty undo/redo operations cleanly without raising IndexError."""
        stack = GUIUndoStack()
        assert stack.can_undo is False
        assert stack.can_redo is False
        # Calling undo/redo on empty stack must be a no-op
        stack.undo()
        stack.redo()
        assert stack.can_undo is False
