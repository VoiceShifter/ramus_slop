"""Adversarial Stress Test Suite: Challenger 1 (Iteration 2).

Empirical verification and stress testing of:
1. `reference_icom_validator` with pure-Python domain objects:
   - Preservation of ConnectionType.BORDER == 0
   - Preservation of PortSide.RIGHT == 0
   - Invariant: TunnelType.NONE == 2 is untunneled
   - Proper exclusion of tunneled arrows (HARD=0, SOFT=1, SIMPLE_SOFT=3)
   - Detection of missing, phantom, side mismatch, and dangling arrows
   - Complex topologies (feedback, internal, pass-through, multi-box decompositions)
2. `ByteACodec.decode`:
   - Strict rejection of all whitespace characters (spaces, tabs, newlines, CR, form feeds, unicode spaces)
   - Strict rejection of signs (+, -)
   - Strict rejection of odd lengths, invalid non-hex characters, prefixes, type mismatches
   - Exact round-trip fidelity for all 256 byte values and large payloads
3. `sample_rsf_bytes_v1` & `sample_rsf_bytes_v2`:
   - Pure in-memory synthetic ZIP archive creation with zero disk dependencies
   - Conformance of archive directory layout and table XML schemas
   - Decodability of embedded ByteA VARBINARY payloads
   - Validation of application metadata
"""

from __future__ import annotations

import io
import os
import zipfile
import xml.etree.ElementTree as ET
from unittest.mock import patch
import pytest

from slop_ramus.core.enums import ConnectionType, PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from tests.e2e.conftest import (
    ByteACodec,
    build_synthetic_rsf_v1,
    build_synthetic_rsf_v2,
    reference_icom_validator,
    sample_rsf_bytes_v1,
    sample_rsf_bytes_v2,
)


# ===========================================================================
# 1. Adversarial Tests for reference_icom_validator with Domain Objects
# ===========================================================================

class TestAdversarialReferenceICOMValidator:
    """Stress tests for reference_icom_validator handling domain metamodel objects."""

    def test_connection_type_border_zero_preservation(self) -> None:
        """Verify ConnectionType.BORDER == 0 is strictly preserved and not dropped."""
        assert ConnectionType.BORDER == 0

        ctx = Diagram(id="ctx_0", title="Context", node_index="A-0")
        b0 = ActivityBox(id="b0", node_number="A0", name="Context Box", bounds=FRectangle(100, 100, 120, 80))
        ctx.add_activity(b0)

        # Output arrow: start is FUNCTION (1), end is BORDER (0)
        ctx.add_segment(ArrowSegment("arr_out", "s_out", "Output Flow",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(220, 140), Point(320, 140)]))

        decomp = Diagram(id="dec_0", title="Decomposition", node_index="A0", parent_activity_id="b0")
        b1 = ActivityBox(id="b1", node_number="A1", name="Sub Box", bounds=FRectangle(60, 60, 80, 50))
        decomp.add_activity(b1)

        decomp.add_segment(ArrowSegment("c_out", "s_out", "Output Flow",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(140, 85), Point(320, 85)]))

        res = reference_icom_validator(ctx, decomp)
        assert res["is_balanced"] is True
        assert res["context_boundary_arrows_count"] == 1
        assert res["decomposition_boundary_arrows_count"] == 1
        assert res["missing_on_decomposition"] == []
        assert res["phantom_on_decomposition"] == []
        assert res["side_mismatches"] == []
        assert res["dangling_sectors_count"] == 0

    def test_port_side_right_zero_preservation(self) -> None:
        """Verify PortSide.RIGHT == 0 is mapped to 'right' and not dropped or marked unknown."""
        assert PortSide.RIGHT == 0

        ctx = Diagram(id="ctx_right", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Box", FRectangle(10, 10, 50, 50)))
        ctx.add_segment(ArrowSegment("s1", "stream1", "RightStream",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(60, 35), Point(100, 35)]))

        decomp = Diagram(id="dec_right", node_index="A0")
        decomp.add_activity(ActivityBox("b1", "A1", "SubBox", FRectangle(10, 10, 50, 50)))
        decomp.add_segment(ArrowSegment("s2", "stream1", "RightStream",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(60, 35), Point(100, 35)]))

        res = reference_icom_validator(ctx, decomp)
        assert res["is_balanced"] is True
        assert res["context_boundary_arrows_count"] == 1
        assert res["decomposition_boundary_arrows_count"] == 1

    @pytest.mark.parametrize("tun_val", [TunnelType.NONE, 2, "none", "2"])
    def test_tunnel_type_none_two_untunneled(self, tun_val: any) -> None:
        """Verify TunnelType.NONE == 2 is treated as untunneled across types and representations."""
        assert TunnelType.NONE == 2

        ctx = Diagram(id="ctx_none", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Box", FRectangle(10, 10, 50, 50)))
        ctx.add_segment(ArrowSegment("s1", "stream1", "FlowNone",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER, tunnel_type=tun_val),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0", tunnel_type=tun_val),
            points=[Point(0, 35), Point(10, 35)]))

        decomp = Diagram(id="dec_none", node_index="A0")
        decomp.add_activity(ActivityBox("b1", "A1", "SubBox", FRectangle(10, 10, 50, 50)))
        decomp.add_segment(ArrowSegment("s2", "stream1", "FlowNone",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER, tunnel_type=tun_val),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1", tunnel_type=tun_val),
            points=[Point(0, 35), Point(10, 35)]))

        res = reference_icom_validator(ctx, decomp)
        assert res["context_boundary_arrows_count"] == 1
        assert res["decomposition_boundary_arrows_count"] == 1
        assert res["is_balanced"] is True

    @pytest.mark.parametrize("tun_val", [
        TunnelType.HARD, TunnelType.SOFT, TunnelType.SIMPLE_SOFT,
        0, 1, 3, "hard", "soft", "simple_soft", "[]", "()"
    ])
    def test_tunnel_types_tunneled_exclusion(self, tun_val: any) -> None:
        """Verify all tunneled bracket types are excluded from boundary tracking."""
        ctx = Diagram(id="ctx_tun", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Box", FRectangle(10, 10, 50, 50)))
        ctx.add_segment(ArrowSegment("s1", "stream1", "TunneledFlow",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER, tunnel_type=tun_val),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(0, 35), Point(10, 35)]))

        decomp = Diagram(id="dec_tun", node_index="A0")
        decomp.add_activity(ActivityBox("b1", "A1", "SubBox", FRectangle(10, 10, 50, 50)))

        res = reference_icom_validator(ctx, decomp)
        # Because arrow is tunneled on context, it must not be expected on decomposition
        assert res["context_boundary_arrows_count"] == 0
        assert res["is_balanced"] is True

    def test_missing_on_decomposition_multiple(self) -> None:
        """Verify multiple missing arrows are correctly collected in missing_on_decomposition."""
        ctx = Diagram(id="ctx_m", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Box", FRectangle(10, 10, 50, 50)))
        ctx.add_segment(ArrowSegment("a1", "s1", "Stream1",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(0, 20), Point(10, 20)]))
        ctx.add_segment(ArrowSegment("a2", "s2", "Stream2",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(25, 0), Point(25, 10)]))
        ctx.add_segment(ArrowSegment("a3", "s3", "Stream3",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(60, 25), Point(100, 25)]))

        # Decomp diagram contains only Stream1
        decomp = Diagram(id="dec_m", node_index="A0")
        decomp.add_activity(ActivityBox("b1", "A1", "SubBox", FRectangle(10, 10, 50, 50)))
        decomp.add_segment(ArrowSegment("c1", "s1", "Stream1",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(0, 20), Point(10, 20)]))

        res = reference_icom_validator(ctx, decomp)
        assert res["is_balanced"] is False
        assert set(res["missing_on_decomposition"]) == {"Stream2", "Stream3"}
        assert res["phantom_on_decomposition"] == []
        assert res["side_mismatches"] == []

    def test_phantom_on_decomposition_multiple(self) -> None:
        """Verify multiple unexpected decomposition boundary arrows are reported as phantom."""
        ctx = Diagram(id="ctx_p", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Box", FRectangle(10, 10, 50, 50)))
        ctx.add_segment(ArrowSegment("a1", "s1", "Stream1",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(0, 20), Point(10, 20)]))

        decomp = Diagram(id="dec_p", node_index="A0")
        decomp.add_activity(ActivityBox("b1", "A1", "SubBox", FRectangle(10, 10, 50, 50)))
        decomp.add_segment(ArrowSegment("c1", "s1", "Stream1",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(0, 20), Point(10, 20)]))
        decomp.add_segment(ArrowSegment("c2", "s2", "ExtraPhantomA",
            start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(25, 100), Point(25, 60)]))
        decomp.add_segment(ArrowSegment("c3", "s3", "ExtraPhantomB",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(60, 25), Point(100, 25)]))

        res = reference_icom_validator(ctx, decomp)
        assert res["is_balanced"] is False
        assert set(res["phantom_on_decomposition"]) == {"ExtraPhantomA", "ExtraPhantomB"}
        assert res["missing_on_decomposition"] == []

    @pytest.mark.parametrize("side_ctx,side_decomp,str_ctx,str_decomp", [
        (PortSide.RIGHT, PortSide.TOP, "right", "top"),
        (PortSide.LEFT, PortSide.BOTTOM, "left", "bottom"),
        (PortSide.TOP, PortSide.LEFT, "top", "left"),
        (PortSide.BOTTOM, PortSide.RIGHT, "bottom", "right"),
    ])
    def test_side_mismatches_all_combinations(
        self, side_ctx: PortSide, side_decomp: PortSide, str_ctx: str, str_decomp: str
    ) -> None:
        """Verify side mismatch detection across distinct ICOM orientations."""
        ctx = Diagram(id="ctx_sm", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Box", FRectangle(10, 10, 50, 50)))
        ctx.add_segment(ArrowSegment("a1", "s1", "MismatchedFlow",
            start_port=Port(side=side_ctx, connection_type=ConnectionType.BORDER),
            end_port=Port(side=side_ctx, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(0, 0), Point(10, 10)]))

        decomp = Diagram(id="dec_sm", node_index="A0")
        decomp.add_activity(ActivityBox("b1", "A1", "SubBox", FRectangle(10, 10, 50, 50)))
        decomp.add_segment(ArrowSegment("c1", "s1", "MismatchedFlow",
            start_port=Port(side=side_decomp, connection_type=ConnectionType.BORDER),
            end_port=Port(side=side_decomp, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(0, 0), Point(10, 10)]))

        res = reference_icom_validator(ctx, decomp)
        assert res["is_balanced"] is False
        expected_msg = f"MismatchedFlow (Context: {str_ctx}, Decomp: {str_decomp})"
        assert expected_msg in res["side_mismatches"]

    @pytest.mark.parametrize("dangling_port_kwargs", [
        {"start_port": None},
        {"end_port": None},
        {"start_port": Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id=None)},
        {"end_port": Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="")},
        {"start_port": Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="unregistered_act")},
        {"end_port": Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="phantom_box")},
    ])
    def test_dangling_detection_domain_objects(self, dangling_port_kwargs: dict) -> None:
        """Verify detection of dangling sectors under various invalid or missing port connections."""
        ctx = Diagram(id="ctx_d", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Box", FRectangle(10, 10, 50, 50)))
        ctx.add_segment(ArrowSegment("a1", "s1", "ValidFlow",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(0, 20), Point(10, 20)]))

        decomp = Diagram(id="dec_d", node_index="A0")
        decomp.add_activity(ActivityBox("b1", "A1", "SubBox", FRectangle(10, 10, 50, 50)))
        # Add valid flow to match context
        decomp.add_segment(ArrowSegment("c1", "s1", "ValidFlow",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(0, 20), Point(10, 20)]))

        # Build dangling arrow segment
        base_start = Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER)
        base_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1")
        start_p = dangling_port_kwargs.get("start_port", base_start)
        end_p = dangling_port_kwargs.get("end_port", base_end)

        dangling_seg = ArrowSegment("dang_seg", "sdang", "DanglingFlow",
            start_port=start_p,
            end_port=end_p,
            points=[Point(0, 0), Point(10, 10)])
        decomp.add_segment(dangling_seg)

        res = reference_icom_validator(ctx, decomp)
        assert res["is_balanced"] is False
        assert res["dangling_sectors_count"] >= 1

    def test_complex_idef0_decomposition_topology(self) -> None:
        """Verify full 4-role ICOM decomposition with internal cross-box connections and feedback."""
        ctx = Diagram(id="ctx_full", node_index="A-0")
        b0 = ActivityBox("b0", "A0", "Parent Activity", FRectangle(100, 100, 140, 100))
        ctx.add_activity(b0)

        # 4 ICOM boundary arrows on parent
        ctx.add_segment(ArrowSegment("in_1", "stream_in", "Raw Materials",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(0, 150), Point(100, 150)]))
        ctx.add_segment(ArrowSegment("ctrl_1", "stream_ctrl", "Quality Specs",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(170, 0), Point(170, 100)]))
        ctx.add_segment(ArrowSegment("out_1", "stream_out", "Finished Product",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(240, 150), Point(350, 150)]))
        ctx.add_segment(ArrowSegment("mech_1", "stream_mech", "Assembly Robot",
            start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(170, 200), Point(170, 280)]))

        # Child decomposition with 3 boxes
        decomp = Diagram(id="dec_full", node_index="A0", parent_activity_id="b0")
        b1 = ActivityBox("b1", "A1", "Prepare", FRectangle(50, 80, 80, 50))
        b2 = ActivityBox("b2", "A2", "Assemble", FRectangle(180, 140, 80, 50))
        b3 = ActivityBox("b3", "A3", "Inspect", FRectangle(300, 200, 80, 50))
        decomp.add_activity(b1)
        decomp.add_activity(b2)
        decomp.add_activity(b3)

        # Boundary stubs on child
        decomp.add_segment(ArrowSegment("c_in", "stream_in", "Raw Materials",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(0, 105), Point(50, 105)]))
        decomp.add_segment(ArrowSegment("c_ctrl", "stream_ctrl", "Quality Specs",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b3"),
            points=[Point(340, 0), Point(340, 200)]))
        decomp.add_segment(ArrowSegment("c_out", "stream_out", "Finished Product",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b3"),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(380, 225), Point(450, 225)]))
        decomp.add_segment(ArrowSegment("c_mech", "stream_mech", "Assembly Robot",
            start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="b2"),
            points=[Point(220, 190), Point(220, 280)]))

        # Internal flows: b1 -> b2, b2 -> b3, and feedback loop b3 -> b1
        decomp.add_segment(ArrowSegment("int_1", "s_prep", "Prepared Batch",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b2"),
            points=[Point(130, 105), Point(150, 105), Point(150, 165), Point(180, 165)]))
        decomp.add_segment(ArrowSegment("int_2", "s_asm", "Assembled Unit",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b2"),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b3"),
            points=[Point(260, 165), Point(280, 165), Point(280, 225), Point(300, 225)]))
        decomp.add_segment(ArrowSegment("int_fb", "s_rework", "Rework Order",
            start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="b3"),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(340, 250), Point(340, 270), Point(30, 270), Point(30, 60), Point(90, 60), Point(90, 80)]))

        res = reference_icom_validator(ctx, decomp)
        assert res["is_balanced"] is True
        assert res["context_boundary_arrows_count"] == 4
        assert res["decomposition_boundary_arrows_count"] == 4
        assert res["missing_on_decomposition"] == []
        assert res["phantom_on_decomposition"] == []
        assert res["side_mismatches"] == []
        assert res["dangling_sectors_count"] == 0

    def test_empty_diagrams_handling(self) -> None:
        """Verify behavior when both diagrams are empty or None."""
        res_none = reference_icom_validator(None, None)
        assert res_none["is_balanced"] is False

        ctx_empty = Diagram(id="ctx_emp", node_index="A-0")
        dec_empty = Diagram(id="dec_emp", node_index="A0")
        res_emp = reference_icom_validator(ctx_empty, dec_empty)
        assert res_emp["is_balanced"] is True
        assert res_emp["context_boundary_arrows_count"] == 0
        assert res_emp["decomposition_boundary_arrows_count"] == 0


# ===========================================================================
# 2. Adversarial Tests for ByteACodec.decode Strict Hex Validation
# ===========================================================================

class TestAdversarialByteACodec:
    """Stress tests for ByteACodec with strict hex constraints."""

    @pytest.mark.parametrize("bad_ws", [
        " 80", "80 ", " 80 ", "8 0",
        "\t80", "80\t", "8\t0", "\t80\t",
        "\n80", "80\n", "8\n0", "\n80\n",
        "\r80", "80\r", "\r\n80", "80\r\n",
        "\f80", "80\f", "\v80", "80\v",
        "\u00a080", "80\u00a0", "\u200280", "80\u2003",
    ])
    def test_strict_hex_rejection_whitespace(self, bad_ws: str) -> None:
        """Verify any whitespace character in hex string triggers ValueError."""
        with pytest.raises(ValueError):
            ByteACodec.decode(bad_ws)

    @pytest.mark.parametrize("bad_sign", [
        "+8", "-8", "+800", "-800", "+00", "-00", "8+", "8-", "80+0", "80-0",
        "++80", "--80", "+-80", "-+80",
    ])
    def test_strict_hex_rejection_signs(self, bad_sign: str) -> None:
        """Verify plus and minus signs are rejected with ValueError."""
        with pytest.raises(ValueError):
            ByteACodec.decode(bad_sign)

    @pytest.mark.parametrize("odd_len", [
        "0", "8", "F", "800", "12345", "ABCDE", "8" * 101
    ])
    def test_strict_hex_rejection_odd_lengths(self, odd_len: str) -> None:
        """Verify odd-length hex strings raise ValueError."""
        with pytest.raises(ValueError, match="length must be even"):
            ByteACodec.decode(odd_len)

    @pytest.mark.parametrize("bad_chars", [
        "0x80", "0X80", "8G", "ZZ", "#800", "80..", "80;;", "80!!", "80$$",
        "80@0", "80/0", "80:0", "80`0", "80{0", "80\x000"
    ])
    def test_strict_hex_rejection_invalid_chars(self, bad_chars: str) -> None:
        """Verify non-hex characters trigger ValueError."""
        with pytest.raises(ValueError, match="Invalid hexadecimal"):
            ByteACodec.decode(bad_chars)

    @pytest.mark.parametrize("non_str", [
        None, 123, 45.6, True, False, b"80", [80], {"hex": "80"}, (80,)
    ])
    def test_strict_hex_rejection_type_errors(self, non_str: any) -> None:
        """Verify non-str arguments raise TypeError."""
        with pytest.raises(TypeError, match="Expected str"):
            ByteACodec.decode(non_str)

    def test_full_256_byte_roundtrip(self) -> None:
        """Verify all 256 byte values correctly encode and decode."""
        raw = bytes(range(256))
        encoded = ByteACodec.encode(raw)
        assert len(encoded) == 512
        decoded = ByteACodec.decode(encoded)
        assert decoded == raw

    def test_hex_case_insensitivity(self) -> None:
        """Verify uppercase, lowercase, and mixed-case hex strings decode identically."""
        raw = b"\x00\x01\x7f\x80\xfe\xff"
        enc_upper = ByteACodec.encode(raw)
        enc_lower = enc_upper.lower()
        enc_mixed = "".join(c.lower() if i % 2 == 0 else c.upper() for i, c in enumerate(enc_upper))

        assert ByteACodec.decode(enc_upper) == raw
        assert ByteACodec.decode(enc_lower) == raw
        assert ByteACodec.decode(enc_mixed) == raw

    def test_empty_string_handling(self) -> None:
        """Verify empty string decodes to empty bytes and empty bytes encodes to empty string."""
        assert ByteACodec.decode("") == b""
        assert ByteACodec.encode(b"") == ""

    def test_large_payload_stress(self) -> None:
        """Verify large random payload (100KB) encodes and decodes with 100% fidelity."""
        payload = os.urandom(100_000)
        enc = ByteACodec.encode(payload)
        dec = ByteACodec.decode(enc)
        assert dec == payload


# ===========================================================================
# 3. Adversarial Tests for sample_rsf_bytes_v1 & sample_rsf_bytes_v2
# ===========================================================================

class TestAdversarialSyntheticRSF:
    """Stress tests confirming synthetic in-memory RSF archives."""

    def test_synthetic_rsf_v1_zip_structure(self) -> None:
        """Verify sample_rsf_bytes_v1 contains valid ZIP entries for legacy v1 format."""
        data = sample_rsf_bytes_v1.__wrapped__()
        assert isinstance(data, bytes)
        assert len(data) > 0

        with zipfile.ZipFile(io.BytesIO(data), "r") as z:
            names = set(z.namelist())
            expected_v1 = {
                "data/application_metadata.xml",
                "data/sequences.xml",
                "data/elements.xml",
                "data/Core/attribute_texts.xml",
                "data/IDEF0/attribute_rectangles.xml",
                "data/IDEF0/attribute_sectors.xml",
                "data/IDEF0/attribute_sector_borders.xml",
                "data/IDEF0/attribute_visual_datas.xml",
                "properties/idef0.xml",
            }
            assert expected_v1.issubset(names)
            # v1 must NOT contain v2 point/property XMLs
            assert "data/IDEF0/attribute_sector_points.xml" not in names
            assert "data/IDEF0/attribute_sector_properties.xml" not in names

    def test_synthetic_rsf_v2_zip_structure(self) -> None:
        """Verify sample_rsf_bytes_v2 contains valid ZIP entries for modern v2 format."""
        data = sample_rsf_bytes_v2.__wrapped__()
        assert isinstance(data, bytes)
        assert len(data) > 0

        with zipfile.ZipFile(io.BytesIO(data), "r") as z:
            names = set(z.namelist())
            expected_v2 = {
                "data/application_metadata.xml",
                "data/sequences.xml",
                "data/elements.xml",
                "data/Core/attribute_texts.xml",
                "data/IDEF0/attribute_rectangles.xml",
                "data/IDEF0/attribute_sectors.xml",
                "data/IDEF0/attribute_sector_borders.xml",
                "data/IDEF0/attribute_sector_points.xml",
                "data/IDEF0/attribute_sector_properties.xml",
                "data/IDEF0/attribute_visual_datas.xml",
                "properties/idef0.xml",
            }
            assert expected_v2.issubset(names)

    def test_synthetic_rsf_zero_filesystem_access(self) -> None:
        """Verify synthetic RSF generation makes zero filesystem read/open calls."""
        def forbid_open(*args, **kwargs):
            raise AssertionError(f"Unexpected filesystem access: {args}")

        with patch("builtins.open", side_effect=forbid_open):
            v1 = sample_rsf_bytes_v1.__wrapped__()
            v2 = sample_rsf_bytes_v2.__wrapped__()

        assert len(v1) > 0
        assert len(v2) > 0

    def test_synthetic_rsf_all_xml_validity(self) -> None:
        """Verify all XML files in both v1 and v2 archives are well-formed XML."""
        for label, data in [("v1", sample_rsf_bytes_v1.__wrapped__()), ("v2", sample_rsf_bytes_v2.__wrapped__())]:
            with zipfile.ZipFile(io.BytesIO(data), "r") as z:
                for fn in z.namelist():
                    if fn.endswith(".xml"):
                        xml_bytes = z.read(fn)
                        try:
                            root = ET.fromstring(xml_bytes)
                            assert root is not None, f"Failed parsing {fn} in {label}"
                        except ET.ParseError as e:
                            pytest.fail(f"Malformed XML in {label} archive ({fn}): {e}")

    def test_synthetic_rsf_bytea_payload_decoding(self) -> None:
        """Verify ByteA payloads in attribute_visual_datas.xml decode cleanly."""
        for label, data in [("v1", sample_rsf_bytes_v1.__wrapped__()), ("v2", sample_rsf_bytes_v2.__wrapped__())]:
            with zipfile.ZipFile(io.BytesIO(data), "r") as z:
                xml_content = z.read("data/IDEF0/attribute_visual_datas.xml")
                root = ET.fromstring(xml_content)
                found_data = False
                for row in root.findall(".//row"):
                    for f in row.findall("f"):
                        if f.attrib.get("id") == "1":
                            hex_str = f.text
                            decoded = ByteACodec.decode(hex_str)
                            assert len(decoded) > 0
                            found_data = True
                assert found_data, f"No ByteA data found in {label} attribute_visual_datas.xml"

    def test_synthetic_rsf_metadata_entries(self) -> None:
        """Verify application_metadata.xml entries match legacy Ramus specifications."""
        for label, data in [("v1", sample_rsf_bytes_v1.__wrapped__()), ("v2", sample_rsf_bytes_v2.__wrapped__())]:
            with zipfile.ZipFile(io.BytesIO(data), "r") as z:
                meta_bytes = z.read("data/application_metadata.xml")
                root = ET.fromstring(meta_bytes)
                entries = {e.attrib.get("key"): e.text for e in root.findall("entry")}
                assert entries.get("ApplicationName") == "Ramus"
                assert "ApplicationVersion" in entries
                assert "FileOpenMinimumVersion" in entries
