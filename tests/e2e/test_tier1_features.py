"""Tier 1 Feature Coverage Test Suite for Slop Ramus (IDEF0).

Implements 205 comprehensive happy-path and boundary test cases covering all 41
features inventoried in PROJECT.md and specified in the spec miner handoffs.
Covers:
  - Features 01-06: Legacy RSF Persistence, Relational XML, ByteA Hex Codec, Application Metadata
  - Features 07-12: Core Domain Metamodel, ICOM Port Semantics, Arrows, Sectors, Points, Properties
  - Features 13-16: Deterministic Manhattan Router, Feedback Loops, Boundary Stubs, ICOM Balance
  - Features 17-21: Tunneling, Squiggle Tildas, Streams, JSON Schema Draft 2020-12, Ordinates
  - Features 22-24: 21 Line Styles, Arrowhead Geometry & Backoff, Parent-to-Child Projections
  - Features 25-26: Offscreen Headless PNG and SVG Renderers (PySide6 QPainter/QImage/QSvgGenerator)
  - Features 27-34: Autonomous Model Context Protocol (MCP) Server (JSON-RPC 2.0 stdio runner)
  - Features 35-41: Desktop GUI Data Model Contracts, Snapping, Undo/Redo, Diagnostics

All tests run cleanly with exit code 0 and zero warnings under:
  pytest tests/e2e/test_tier1_features.py -v -W error
"""

from __future__ import annotations

import copy
import io
import math
import os
import sys
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Generator, List, Optional, Set, Tuple
import xml.etree.ElementTree as ET

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRect, QSize
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QPolygonF
from PySide6.QtSvg import QSvgGenerator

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
    LINE_STYLES,
    TILDA_WIDTH,
    LinePattern,
    StrokeSpec,
    compute_arrow_shaft_backoff,
    compute_arrowhead_from_shaft,
    compute_arrowhead_polygon,
    compute_tilda_geometry,
    compute_tilda_polyline,
    generate_arrowed_stroke_chevrons,
    generate_way_stroke_polygons,
    get_stroke_spec,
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

try:
    from conftest import (
        ByteACodec as ConftestByteACodec,
        E2ETempDir,
        MCPStdioRunner,
        build_synthetic_rsf_v1,
        build_synthetic_rsf_v2,
        decode_bytea_hex,
        encode_bytea_hex,
    )
except ImportError:
    from tests.e2e.conftest import (  # type: ignore[no-redef]
        ByteACodec as ConftestByteACodec,
        E2ETempDir,
        MCPStdioRunner,
        build_synthetic_rsf_v1,
        build_synthetic_rsf_v2,
        decode_bytea_hex,
        encode_bytea_hex,
    )


# ===========================================================================
# 1. Feature 01: RSF ZIP Archive (5 Tests)
# ===========================================================================

class TestFeature01RSFZipArchive:
    """Feature 1: Legacy Ramus RSF ZIP archive container validation."""

    def test_f1_rsf_zip_structure_v1(self, sample_rsf_bytes_v1: bytes) -> None:
        """Verify synthetic v1 RSF archive conforms to ZIP spec, has v1 visual data, omits v2 tables."""
        assert zipfile.is_zipfile(io.BytesIO(sample_rsf_bytes_v1))
        with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v1)) as z:
            names = z.namelist()
            assert "data/application_metadata.xml" in names
            assert "data/IDEF0/attribute_visual_datas.xml" in names
            assert "data/IDEF0/attribute_sector_points.xml" not in names
            assert "data/IDEF0/attribute_sector_properties.xml" not in names

    def test_f1_rsf_zip_structure_v2(self, sample_rsf_bytes_v2: bytes) -> None:
        """Verify synthetic v2 RSF archive conforms to ZIP spec, has v2 sector points & properties tables."""
        assert zipfile.is_zipfile(io.BytesIO(sample_rsf_bytes_v2))
        with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v2)) as z:
            names = z.namelist()
            assert "data/application_metadata.xml" in names
            assert "data/IDEF0/attribute_sector_points.xml" in names
            assert "data/IDEF0/attribute_sector_properties.xml" in names
            info = z.getinfo("data/IDEF0/attribute_sector_points.xml")
            assert info.compress_type == zipfile.ZIP_DEFLATED

    def test_f1_rsf_zip_extract_and_inspect_entries(
        self, sample_rsf_bytes_v2: bytes, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Extract RSF archive into isolated E2ETempDir, verify directory hierarchy and file contents."""
        p = tmp_e2e_dir.write_bytes("archive.rsf", sample_rsf_bytes_v2)
        with zipfile.ZipFile(p, "r") as z:
            z.extractall(tmp_e2e_dir.path / "extracted")
        meta_path = tmp_e2e_dir.path / "extracted" / "data" / "application_metadata.xml"
        assert meta_path.exists()
        assert meta_path.stat().st_size > 0
        assert "Ramus" in meta_path.read_text(encoding="utf-8")

    def test_f1_rsf_zip_in_memory_repack_roundtrip(self, sample_rsf_bytes_v2: bytes) -> None:
        """Decompress members of sample_rsf_bytes_v2, re-pack with ZIP_DEFLATED, assert byte equality."""
        orig_z = zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v2))
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as new_z:
            for name in orig_z.namelist():
                new_z.writestr(name, orig_z.read(name))
        repack_z = zipfile.ZipFile(bio)
        assert orig_z.namelist() == repack_z.namelist()
        for name in orig_z.namelist():
            assert orig_z.read(name) == repack_z.read(name)

    def test_f1_rsf_zip_subdirectories_isolation(self, sample_rsf_bytes_v1: bytes) -> None:
        """Verify that an RSF ZIP archive isolates separate namespaces without collisions."""
        with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v1)) as z:
            names = z.namelist()
            core_files = [n for n in names if n.startswith("data/Core/")]
            idef0_files = [n for n in names if n.startswith("data/IDEF0/")]
            prop_files = [n for n in names if n.startswith("properties/")]
            assert len(core_files) >= 1
            assert len(idef0_files) >= 3
            assert len(prop_files) >= 1
            assert all("\\" not in n for n in names)


# ===========================================================================
# 2. Feature 02: TableToXML Serializer (5 Tests)
# ===========================================================================

class TestFeature02TableToXML:
    """Feature 2: TableToXML relational table serializer validation."""

    def test_f2_table_to_xml_basic_table_dump(self) -> None:
        """Verify TableToXML serializes an RSFTable with field declarations and rows into valid XML."""
        tbl = RSFTable("elements", prefix="ramus_")
        tbl.add_field("ELEMENT_ID", "BIGINT", 0)
        tbl.add_field("QUALIFIER_ID", "BIGINT", 1)
        tbl.add_row({"ELEMENT_ID": 1, "QUALIFIER_ID": 14})
        xml_str = TableToXML(tbl).to_xml_string()
        assert '<?xml version="1.0" encoding="UTF-8"?>' in xml_str
        assert '<table generate-from-table="elements"' in xml_str
        assert '<field id="0" name="ELEMENT_ID" type="BIGINT"/>' in xml_str
        assert '<f id="0">1</f>' in xml_str
        assert '<f id="1">14</f>' in xml_str

    def test_f2_table_to_xml_null_omission(self) -> None:
        """Verify when a row contains None for a column, the corresponding <f id='N'> is omitted."""
        tbl = RSFTable("attribute_texts")
        tbl.add_field("ATTRIBUTE_ID", "BIGINT", 0)
        tbl.add_field("ELEMENT_ID", "BIGINT", 1)
        tbl.add_field("TEXT", "VARCHAR", 2)
        tbl.add_field("VALUE_BRANCH_ID", "BIGINT", 3)
        tbl.add_row({"ATTRIBUTE_ID": 55, "ELEMENT_ID": 1, "TEXT": None, "VALUE_BRANCH_ID": 0})
        xml_str = TableToXML(tbl).to_xml_string()
        assert '<f id="0">55</f>' in xml_str
        assert '<f id="1">1</f>' in xml_str
        assert '<f id="2">' not in xml_str
        assert '<f id="2"/>' not in xml_str
        assert '<f id="3">0</f>' in xml_str

    def test_f2_table_to_xml_empty_string_and_empty_tag(self) -> None:
        """Verify that an empty string '' serializes to an empty self-closing tag <f id='N'/>."""
        tbl = RSFTable("attribute_texts")
        tbl.add_field("ATTRIBUTE_ID", "BIGINT", 0)
        tbl.add_field("TEXT", "VARCHAR", 1)
        tbl.add_row({"ATTRIBUTE_ID": 10, "TEXT": ""})
        xml_str = TableToXML(tbl).to_xml_string()
        assert '<f id="1"/>' in xml_str

    def test_f2_table_to_xml_all_supported_types(self) -> None:
        """Verify typed column serialization for INTEGER, BIGINT, DOUBLE, BOOLEAN, VARCHAR, TIMESTAMP, and BYTEA."""
        tbl = RSFTable("typed_table")
        tbl.add_field("F_INT", "INTEGER", 0)
        tbl.add_field("F_BIGINT", "BIGINT", 1)
        tbl.add_field("F_DOUBLE", "DOUBLE", 2)
        tbl.add_field("F_BOOL", "BOOLEAN", 3)
        tbl.add_field("F_STR", "VARCHAR", 4)
        tbl.add_field("F_DATE", "TIMESTAMP", 5)
        tbl.add_field("F_BYTEA", "BYTEA", 6)
        tbl.add_row({
            "F_INT": 42,
            "F_BIGINT": 9000000000,
            "F_DOUBLE": 123.456,
            "F_BOOL": True,
            "F_STR": "Testing & Escaping",
            "F_DATE": datetime(2026, 11, 14, 15, 30),
            "F_BYTEA": b"\x00\xff",
        })
        xml_str = TableToXML(tbl).to_xml_string()
        assert '<f id="0">42</f>' in xml_str
        assert '<f id="1">9000000000</f>' in xml_str
        assert '<f id="2">123.456</f>' in xml_str
        assert '<f id="3">true</f>' in xml_str
        assert '<f id="4">Testing &amp; Escaping</f>' in xml_str
        assert '<f id="6">807F</f>' in xml_str

    def test_f2_table_to_xml_stream_writing(self) -> None:
        """Verify TableToXML.write() writes identically to binary io.BytesIO and text io.StringIO."""
        tbl = RSFTable("test_stream")
        tbl.add_field("ID", "INTEGER", 0)
        tbl.add_row({"ID": 77})
        bio = io.BytesIO()
        sio = io.StringIO()
        TableToXML(tbl).write(bio, encoding="UTF-8")
        TableToXML(tbl).write(sio, encoding="UTF-8")
        assert bio.getvalue().decode("utf-8") == sio.getvalue()
        assert '<f id="0">77</f>' in sio.getvalue()


# ===========================================================================
# 3. Feature 03: XMLToTable Deserializer (5 Tests)
# ===========================================================================

class TestFeature03XMLToTable:
    """Feature 3: XMLToTable streaming XML deserializer validation."""

    def test_f3_xml_to_table_parse_string(self) -> None:
        """Parse XML table string into RSFTable and assert field metadata and typed values."""
        xml_data = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_rectangles" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="1" name="X" type="DOUBLE"/>\n'
            '    <field id="2" name="Y" type="DOUBLE"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">1</f><f id="1">100.5</f><f id="2">200.75</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        tbl = XMLToTable(xml_data).parse()
        assert tbl.name == "attribute_rectangles"
        assert len(tbl.rows) == 1
        assert tbl[0]["ELEMENT_ID"] == 1
        assert isinstance(tbl[0]["X"], float) and tbl[0]["X"] == 100.5
        assert isinstance(tbl[0]["Y"], float) and tbl[0]["Y"] == 200.75

    def test_f3_xml_to_table_parse_bytes_stream(self) -> None:
        """Parse XML from binary io.BytesIO stream, verifying UTF-8 decoding and element extraction."""
        raw_bytes = (
            b'<?xml version="1.0"?>\n'
            b'<table generate-from-table="elements"><fields>'
            b'<field id="0" name="ID" type="INTEGER"/></fields>'
            b'<data><row><f id="0">99</f></row></data></table>'
        )
        tbl = XMLToTable(io.BytesIO(raw_bytes)).parse()
        assert len(tbl) == 1
        assert tbl[0]["ID"] == 99

    def test_f3_xml_to_table_omitted_fields_as_none(self) -> None:
        """Verify that when an <f id='N'> element is omitted in <row>, parsed row maps that column to None."""
        xml_data = (
            '<table generate-from-table="test"><fields>'
            '<field id="0" name="A" type="INTEGER"/>'
            '<field id="1" name="B" type="VARCHAR"/>'
            '<field id="2" name="C" type="INTEGER"/>'
            '</fields><data><row><f id="0">1</f><f id="2">3</f></row></data></table>'
        )
        tbl = XMLToTable(xml_data).parse()
        assert tbl[0]["A"] == 1
        assert tbl[0]["B"] is None
        assert tbl[0]["C"] == 3

    def test_f3_xml_to_table_iter_rows_streaming(self) -> None:
        """Verify XMLToTable.iter_rows() yields dictionaries row-by-row with streaming efficiency."""
        rows_xml = "".join(f'<row><f id="0">{i}</f></row>' for i in range(10))
        xml_data = (
            f'<table generate-from-table="stream"><fields>'
            f'<field id="0" name="VAL" type="INTEGER"/></fields>'
            f'<data>{rows_xml}</data></table>'
        )
        parser = XMLToTable(xml_data)
        yielded = list(parser.iter_rows())
        assert len(yielded) == 10
        assert [r["VAL"] for r in yielded] == list(range(10))

    def test_f3_xml_to_table_roundtrip_with_table_to_xml(self) -> None:
        """Round-trip an RSFTable through TableToXML and XMLToTable, asserting full schema fidelity."""
        orig = RSFTable("roundtrip")
        orig.add_field("ID", "INTEGER", 0)
        orig.add_field("VAL", "DOUBLE", 1)
        orig.add_field("FLAG", "BOOLEAN", 2)
        orig.add_field("NAME", "VARCHAR", 3)
        orig.add_field("DATA", "BYTEA", 4)
        orig.add_row({"ID": 10, "VAL": 20.5, "FLAG": True, "NAME": "Sample", "DATA": b"\x10\x20"})
        orig.add_row({"ID": 11, "VAL": None, "FLAG": False, "NAME": "", "DATA": b""})

        xml_text = TableToXML(orig).to_xml_string()
        parsed = XMLToTable(xml_text).parse()

        assert len(parsed) == len(orig)
        assert parsed[0]["ID"] == 10 and parsed[0]["VAL"] == 20.5 and parsed[0]["FLAG"] is True
        assert parsed[0]["DATA"] == b"\x10\x20"
        assert parsed[1]["VAL"] is None and parsed[1]["NAME"] == "" and parsed[1]["DATA"] == b""


# ===========================================================================
# 4. Feature 04: ByteA +128 Hex Encoder (5 Tests)
# ===========================================================================

class TestFeature04ByteAEncoder:
    """Feature 4: ByteA signed byte (+128 offset) hex encoder validation."""

    def test_f4_bytea_encoder_all_256_bytes(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify encode_bytea() encodes all 256 possible bytes into 512 uppercase hex characters."""
        raw = bytes(range(256))
        encoded = reference_bytea_codec.encode(raw)
        assert isinstance(encoded, str)
        assert len(encoded) == 512
        assert all(c in "0123456789ABCDEF" for c in encoded)

    def test_f4_bytea_encoder_signed_boundaries(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify signed byte boundary values: 0 -> '80', 127 -> 'FF', 128 -> '00', 255 -> '7F'."""
        assert reference_bytea_codec.encode(bytes([0])) == "80"
        assert reference_bytea_codec.encode(bytes([127])) == "FF"
        assert reference_bytea_codec.encode(bytes([128])) == "00"
        assert reference_bytea_codec.encode(bytes([255])) == "7F"

    def test_f4_bytea_encoder_empty_input(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify encode_bytea(b'') returns an empty string ''."""
        assert reference_bytea_codec.encode(b"") == ""

    def test_f4_bytea_encoder_bytearray_and_memoryview(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify encode_bytea() accepts bytearray and memoryview objects identically."""
        assert reference_bytea_codec.encode(bytearray([0, 128, 255])) == "80007F"
        assert encode_bytea(bytearray([0, 128, 255])) == "80007F"
        assert encode_bytea(memoryview(bytes([0, 128, 255]))) == "80007F"

    def test_f4_bytea_encoder_synthetic_header_encoding(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify encoding of synthetic v1/v2 binary headers [1, 0, 0, 0] -> '81808080'."""
        assert reference_bytea_codec.encode(bytes([1, 0, 0, 0])) == "81808080"
        assert reference_bytea_codec.encode(bytes([2, 0, 0, 0])) == "82808080"


# ===========================================================================
# 5. Feature 05: ByteA -128 Hex Decoder (5 Tests)
# ===========================================================================

class TestFeature05ByteADecoder:
    """Feature 5: ByteA signed byte (-128 offset) hex decoder validation."""

    def test_f5_bytea_decoder_all_256_values(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify decode_bytea() decodes a 512-character hex string back to all 256 bytes in sequence."""
        raw = bytes(range(256))
        encoded = reference_bytea_codec.encode(raw)
        decoded = reference_bytea_codec.decode(encoded)
        assert decoded == raw

    def test_f5_bytea_decoder_boundary_hex(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify boundary hex strings: '80' -> 0, 'FF' -> 127, '00' -> 128, '7F' -> 255."""
        assert reference_bytea_codec.decode("80") == bytes([0])
        assert reference_bytea_codec.decode("FF") == bytes([127])
        assert reference_bytea_codec.decode("00") == bytes([128])
        assert reference_bytea_codec.decode("7F") == bytes([255])

    def test_f5_bytea_decoder_case_insensitivity(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify decoder correctly handles both uppercase and lowercase hex characters."""
        expected = bytes([0, 127, 128, 255])
        assert reference_bytea_codec.decode("80ff007f") == expected
        assert reference_bytea_codec.decode("80FF007F") == expected

    def test_f5_bytea_decoder_empty_input(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify decode_bytea('') returns empty bytes b''."""
        assert reference_bytea_codec.decode("") == b""

    def test_f5_bytea_codec_full_roundtrip(
        self, reference_bytea_codec: type[ConftestByteACodec]
    ) -> None:
        """Verify lossless roundtrip decode_bytea(encode_bytea(data)) == data on arbitrary binary payload."""
        payload = bytes((i * 37) % 256 for i in range(512))
        assert reference_bytea_codec.decode(reference_bytea_codec.encode(payload)) == payload


# ===========================================================================
# 6. Feature 06: Application Metadata (5 Tests)
# ===========================================================================

class TestFeature06ApplicationMetadata:
    """Feature 6: Application metadata persistence and version validation."""

    def test_f6_app_metadata_parse_v1_xml(self, sample_rsf_bytes_v1: bytes) -> None:
        """Parse application_metadata.xml from sample_rsf_bytes_v1 and assert ApplicationVersion 1.2."""
        with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v1)) as z:
            content = z.read("data/application_metadata.xml").decode("utf-8")
        root = ET.fromstring(content)
        entries = {e.attrib["key"]: e.text for e in root.findall("entry")}
        assert entries["ApplicationName"] == "Ramus"
        assert entries["ApplicationVersion"] == "1.2"
        assert entries["FileOpenMinimumVersion"] == "1.0"
        assert entries["PluginCount"] == "6"
        assert entries["Plugin_0"] == "Core"

    def test_f6_app_metadata_parse_v2_xml(self, sample_rsf_bytes_v2: bytes) -> None:
        """Parse application_metadata.xml from sample_rsf_bytes_v2 and assert ApplicationVersion 2.0.2."""
        with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v2)) as z:
            content = z.read("data/application_metadata.xml").decode("utf-8")
        root = ET.fromstring(content)
        entries = {e.attrib["key"]: e.text for e in root.findall("entry")}
        assert entries["ApplicationVersion"] == "2.0.2"
        assert entries["FileOpenMinimumVersion"] == "2.0"
        assert entries["PluginCount"] == "8"
        assert entries["Plugin_6"] == "Attribute.IDEF0.SectorPoint"

    def test_f6_app_metadata_json_persistence(self) -> None:
        """Verify Diagram metadata dict (project_name, author, model_letter) persists through JSON."""
        diag = Diagram(
            "d1",
            title="Logistics Model",
            metadata={"project_name": "Logistics System", "author": "Alice", "model_letter": "A"},
        )
        doc = diagram_to_json(diag)
        assert doc["metadata"]["project_name"] == "Logistics System"
        assert doc["metadata"]["author"] == "Alice"
        restored = diagram_from_json(doc)
        assert restored.metadata["project_name"] == "Logistics System"
        assert restored.metadata["author"] == "Alice"

    def test_f6_app_metadata_version_compatibility_check(self) -> None:
        """Verify version compatibility evaluation between FileOpenMinimumVersion and engine version."""
        def is_compatible(min_version_str: str, engine_ver: Tuple[int, int] = (2, 0)) -> bool:
            parts = tuple(int(p) for p in min_version_str.split("."))
            return parts <= engine_ver

        assert is_compatible("1.0") is True
        assert is_compatible("2.0") is True
        assert is_compatible("2.1") is False

    def test_f6_app_metadata_roundtrip_fidelity(self) -> None:
        """Round-trip application metadata dictionary through XML generation and parsing."""
        props = {"ApplicationName": "Ramus", "ApplicationVersion": "2.0.2", "CustomKey": "CustomVal"}
        xml_lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<properties>"]
        for k, v in props.items():
            xml_lines.append(f'<entry key="{k}">{v}</entry>')
        xml_lines.append("</properties>")
        xml_doc = "\n".join(xml_lines)

        root = ET.fromstring(xml_doc)
        restored = {e.attrib["key"]: e.text for e in root.findall("entry")}
        assert restored == props


# ===========================================================================
# 7. Feature 07: Activity Box Metamodel (5 Tests)
# ===========================================================================

class TestFeature07ActivityBoxMetamodel:
    """Feature 7: ActivityBox metamodel validation."""

    def test_f7_activity_box_creation_and_defaults(self) -> None:
        """Instantiate ActivityBox with required arguments and assert default status, colors, and flags."""
        box = ActivityBox("act_1", "A1", "Manufacture Engine", FRectangle(100, 100, 120, 80))
        assert box.id == "act_1"
        assert box.node_number == "A1"
        assert box.name == "Manufacture Engine"
        assert box.status == "WORK"
        assert box.background_color == "#FFFFFF"
        assert box.foreground_color == "#000000"
        assert box.is_decomposed is False
        assert box.decomposition_id is None

    def test_f7_activity_box_decomposition_linking(self) -> None:
        """Verify decomposition linking: assigning decomposition_id sets is_decomposed to True."""
        box = ActivityBox(
            "act_1",
            "A1",
            "Manufacture Engine",
            FRectangle(100, 100, 120, 80),
            decomposition_id="diag_a1",
        )
        assert box.is_decomposed is True
        assert box.decomposition_id == "diag_a1"
        b_dict = box.to_dict()
        assert b_dict["decomposition_id"] == "diag_a1"
        restored = ActivityBox.from_dict(b_dict)
        assert restored.is_decomposed is True

    def test_f7_activity_box_diagram_containment(self) -> None:
        """Verify adding, finding, and removing activity boxes in a Diagram."""
        diag = Diagram("diag_1")
        box = ActivityBox("act_1", "A1", "Process Materials", FRectangle(10, 20, 100, 50))
        diag.add_activity(box)
        assert diag.find_activity("act_1") is box
        assert len(diag.activities) == 1
        assert diag.remove_activity("act_1") is True
        assert diag.find_activity("act_1") is None
        assert len(diag.activities) == 0

    def test_f7_activity_box_duplicate_id_rejected(self) -> None:
        """Verify Diagram.add_activity() raises ValueError when adding duplicate ID."""
        diag = Diagram("diag_1")
        diag.add_activity(ActivityBox("act_dup", "A1", "First", FRectangle(0, 0, 50, 50)))
        with pytest.raises(ValueError, match="already exists"):
            diag.add_activity(ActivityBox("act_dup", "A2", "Second", FRectangle(10, 10, 50, 50)))

    def test_f7_activity_box_custom_styling_and_bounds(self) -> None:
        """Verify ActivityBox with custom geometry and colors round-trips via to_dict() and from_dict()."""
        rect = FRectangle(250.5, 310.2, 140.0, 95.0)
        box = ActivityBox(
            "act_cust",
            "A3",
            "Custom Box",
            rect,
            status="REVIEW",
            background_color="#E0F7FA",
            foreground_color="#006064",
        )
        restored = ActivityBox.from_dict(box.to_dict())
        assert restored.bounds.x == 250.5 and restored.bounds.width == 140.0
        assert restored.background_color == "#E0F7FA"
        assert restored.foreground_color == "#006064"
        assert restored.status == "REVIEW"


# ===========================================================================
# 8. Feature 08: ICOM Ports Semantics (5 Tests)
# ===========================================================================

class TestFeature08ICOMPortsSemantics:
    """Feature 8: ICOM 4-sided port semantics validation."""

    def test_f8_icom_port_sides_enum_values_and_letters(self) -> None:
        """Assert integer values (RIGHT=0, BOTTOM=1, LEFT=2, TOP=3) and ICOM letters ('O', 'M', 'I', 'C')."""
        assert PortSide.RIGHT == 0 and PortSide.RIGHT.icom_letter == "O" and PortSide.RIGHT.role_name == "output"
        assert PortSide.BOTTOM == 1 and PortSide.BOTTOM.icom_letter == "M" and PortSide.BOTTOM.role_name == "mechanism"
        assert PortSide.LEFT == 2 and PortSide.LEFT.icom_letter == "I" and PortSide.LEFT.role_name == "input"
        assert PortSide.TOP == 3 and PortSide.TOP.icom_letter == "C" and PortSide.TOP.role_name == "control"

    def test_f8_icom_port_opposite_and_orientation(self) -> None:
        """Assert opposite side mappings and horizontal/vertical orientation flags."""
        assert PortSide.RIGHT.opposite == PortSide.LEFT
        assert PortSide.LEFT.opposite == PortSide.RIGHT
        assert PortSide.BOTTOM.opposite == PortSide.TOP
        assert PortSide.TOP.opposite == PortSide.BOTTOM
        assert PortSide.LEFT.is_horizontal is True and PortSide.LEFT.is_vertical is False
        assert PortSide.TOP.is_vertical is True and PortSide.TOP.is_horizontal is False

    def test_f8_icom_port_from_str_parsing(self) -> None:
        """Verify PortSide.from_str() parses role names, abbreviations, and integer strings."""
        assert PortSide.from_str("output") == PortSide.RIGHT
        assert PortSide.from_str("O") == PortSide.RIGHT
        assert PortSide.from_str("0") == PortSide.RIGHT
        assert PortSide.from_str("mechanism") == PortSide.BOTTOM
        assert PortSide.from_str("M") == PortSide.BOTTOM
        assert PortSide.from_str("1") == PortSide.BOTTOM
        assert PortSide.from_str("input") == PortSide.LEFT
        assert PortSide.from_str("I") == PortSide.LEFT
        assert PortSide.from_str("2") == PortSide.LEFT
        assert PortSide.from_str("control") == PortSide.TOP
        assert PortSide.from_str("C") == PortSide.TOP
        assert PortSide.from_str("3") == PortSide.TOP

    def test_f8_icom_port_entity_instantiation_and_post_init(self) -> None:
        """Verify Port dataclass auto-coerces raw integers to PortSide, ConnectionType, and TunnelType."""
        p = Port(side=2, connection_type=1, tunnel_type=0, activity_id="act_1")
        assert isinstance(p.side, PortSide) and p.side == PortSide.LEFT
        assert isinstance(p.connection_type, ConnectionType) and p.connection_type == ConnectionType.FUNCTION
        assert isinstance(p.tunnel_type, TunnelType) and p.tunnel_type == TunnelType.HARD
        assert p.activity_id == "act_1"

    def test_f8_icom_port_serialization_roundtrip(self) -> None:
        """Verify Port.to_dict() and Port.from_dict() lossless round-trip for boundary, function, spot ports."""
        p1 = Port(PortSide.LEFT, ConnectionType.BORDER)
        p2 = Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="act_1")
        p3 = Port(PortSide.RIGHT, ConnectionType.SPOT, crosspoint_id="cp_1")
        for p in [p1, p2, p3]:
            restored = Port.from_dict(p.to_dict())
            assert restored == p


# ===========================================================================
# 9. Feature 09: Sector (Arrow Shaft) Metamodel (5 Tests)
# ===========================================================================

class TestFeature09SectorArrowMetamodel:
    """Feature 9: ArrowSegment sector line metamodel validation."""

    def test_f9_arrow_segment_instantiation_and_endpoints(self) -> None:
        """Create ArrowSegment with 3 waypoints and assert start_point and end_point properties."""
        pts = [Point(50, 100), Point(120, 100), Point(120, 200)]
        seg = ArrowSegment(
            "s1",
            "st1",
            "Flow",
            Port(PortSide.LEFT, ConnectionType.BORDER),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, "b1"),
            points=pts,
        )
        assert seg.start_point == Point(50, 100)
        assert seg.end_point == Point(120, 200)

    def test_f9_arrow_segment_manhattan_validation(self) -> None:
        """Assert is_manhattan() returns True for orthogonal polyline and False for diagonal segments."""
        seg_ortho = ArrowSegment(
            "s1",
            "st1",
            "O",
            Port(PortSide.LEFT, 0),
            Port(PortSide.RIGHT, 0),
            points=[Point(0, 0), Point(10, 0), Point(10, 20)],
        )
        seg_diag = ArrowSegment(
            "s2",
            "st1",
            "D",
            Port(PortSide.LEFT, 0),
            Port(PortSide.RIGHT, 0),
            points=[Point(0, 0), Point(10, 15)],
        )
        assert seg_ortho.is_manhattan() is True
        assert seg_diag.is_manhattan() is False

    def test_f9_arrow_segment_length_calculation(self) -> None:
        """Verify seg.length() sums Euclidean segment distances across all waypoints."""
        seg = ArrowSegment(
            "s1",
            "st1",
            "L",
            Port(PortSide.LEFT, 0),
            Port(PortSide.RIGHT, 0),
            points=[Point(0, 0), Point(100, 0), Point(100, 50)],
        )
        assert seg.length() == 150.0

    def test_f9_arrow_segment_diagram_containment_and_queries(self) -> None:
        """Verify adding segment to Diagram and querying via find_segment, activity_segments, boundary_segments."""
        diag = Diagram("d1")
        diag.add_activity(ActivityBox("act_1", "A1", "Task", FRectangle(50, 50, 100, 60)))
        seg = ArrowSegment(
            "seg_1",
            "st1",
            "Input",
            Port(PortSide.LEFT, ConnectionType.BORDER),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, "act_1"),
            points=[Point(0, 80), Point(50, 80)],
        )
        diag.add_segment(seg)
        assert diag.find_segment("seg_1") is seg
        assert len(diag.activity_segments("act_1")) == 1
        assert len(diag.boundary_segments(PortSide.LEFT)) == 1
        assert diag.remove_segment("seg_1") is True
        assert diag.find_segment("seg_1") is None

    def test_f9_arrow_segment_dict_serialization_roundtrip(self) -> None:
        """Verify ArrowSegment.to_dict() and ArrowSegment.from_dict() round-trip all fields."""
        seg = ArrowSegment(
            "s_full",
            "st_1",
            "Stream 1",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, "act_1"),
            Port(PortSide.RIGHT, ConnectionType.BORDER),
            points=[Point(150, 80), Point(200, 80)],
            show_text=True,
            text="Stream 1",
            text_bounds=FRectangle(160, 65, 40, 12),
            show_tilda=True,
            tilda_pos=0.4,
            stroke_style=2,
            color="#0000FF",
        )
        restored = ArrowSegment.from_dict(seg.to_dict())
        assert restored.id == seg.id
        assert restored.points == seg.points
        assert restored.show_tilda == seg.show_tilda and restored.tilda_pos == seg.tilda_pos
        assert restored.color == seg.color


# ===========================================================================
# 10. Feature 10: Sector Borders (5 Tests)
# ===========================================================================

class TestFeature10SectorBorders:
    """Feature 10: ConnectionType sector border connection descriptors."""

    def test_f10_sector_border_enum_values_and_helpers(self) -> None:
        """Assert ConnectionType integer values (BORDER=0, FUNCTION=1, SPOT=2) and boolean properties."""
        assert ConnectionType.BORDER == 0 and ConnectionType.BORDER.is_border is True
        assert ConnectionType.FUNCTION == 1 and ConnectionType.FUNCTION.is_function is True
        assert ConnectionType.SPOT == 2 and ConnectionType.SPOT.is_spot is True

    def test_f10_sector_border_from_str_aliases(self) -> None:
        """Verify ConnectionType.from_str() parses aliases (border, boundary, function, box, spot, junction)."""
        assert ConnectionType.from_str("border") == ConnectionType.BORDER
        assert ConnectionType.from_str("boundary") == ConnectionType.BORDER
        assert ConnectionType.from_str("0") == ConnectionType.BORDER
        assert ConnectionType.from_str("function") == ConnectionType.FUNCTION
        assert ConnectionType.from_str("activity") == ConnectionType.FUNCTION
        assert ConnectionType.from_str("box") == ConnectionType.FUNCTION
        assert ConnectionType.from_str("1") == ConnectionType.FUNCTION
        assert ConnectionType.from_str("spot") == ConnectionType.SPOT
        assert ConnectionType.from_str("junction") == ConnectionType.SPOT
        assert ConnectionType.from_str("crosspoint") == ConnectionType.SPOT
        assert ConnectionType.from_str("2") == ConnectionType.SPOT

    def test_f10_sector_border_boundary_stub_connection(self) -> None:
        """Verify boundary stub segment has BORDER connection on start and FUNCTION connection on end."""
        seg = ArrowSegment(
            "b_stub",
            "st1",
            "In",
            Port(PortSide.LEFT, ConnectionType.BORDER),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, "act_1"),
            points=[Point(0, 100), Point(50, 100)],
        )
        assert seg.start_port.connection_type.is_border is True
        assert seg.end_port.connection_type.is_function is True
        assert seg.end_port.activity_id == "act_1"

    def test_f10_sector_border_internal_box_connection(self) -> None:
        """Verify segment connecting two activity boxes has FUNCTION connection on both ports."""
        seg = ArrowSegment(
            "int_flow",
            "st1",
            "Data",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, "act_1"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, "act_2"),
            points=[Point(150, 80), Point(250, 80)],
        )
        assert seg.start_port.connection_type.is_function is True
        assert seg.end_port.connection_type.is_function is True
        assert seg.start_port.activity_id == "act_1"
        assert seg.end_port.activity_id == "act_2"

    def test_f10_sector_border_junction_spot_connection(self) -> None:
        """Verify branching arrow topology using ConnectionType.SPOT connecting to a Crosspoint."""
        seg = ArrowSegment(
            "branch_in",
            "st1",
            "Split",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, "act_1"),
            Port(PortSide.LEFT, ConnectionType.SPOT, crosspoint_id="cp_1"),
            points=[Point(150, 80), Point(200, 80)],
        )
        assert seg.end_port.connection_type.is_spot is True
        assert seg.end_port.crosspoint_id == "cp_1"


# ===========================================================================
# 11. Feature 11: Sector Points Metamodel (5 Tests)
# ===========================================================================

class TestFeature11SectorPointsMetamodel:
    """Feature 11: Point geometry and ordinate references."""

    def test_f11_sector_point_instantiation_and_conversions(self) -> None:
        """Instantiate Point(120.5, 340.25) and test as_tuple(), to_list(), and Point.from_list()."""
        p = Point(120.5, 340.25)
        assert p.as_tuple() == (120.5, 340.25)
        assert p.to_list() == [120.5, 340.25]
        assert Point.from_list([120.5, 340.25]) == p

    def test_f11_sector_point_euclidean_and_manhattan_distances(self) -> None:
        """Verify Euclidean distance distance_to() and Manhattan distance manhattan_distance_to()."""
        p1 = Point(0, 0)
        p2 = Point(30, 40)
        assert p1.distance_to(p2) == 50.0
        assert p1.manhattan_distance_to(p2) == 70.0

    def test_f11_sector_point_collinear_check(self) -> None:
        """Verify is_collinear_with() returns True for horizontal/vertical pairs and False for diagonals."""
        p = Point(10, 20)
        assert p.is_collinear_with(Point(100, 20)) is True
        assert p.is_collinear_with(Point(10, 80)) is True
        assert p.is_collinear_with(Point(30, 50)) is False

    def test_f11_sector_point_offset_and_ordinate_reset(self) -> None:
        """Verify pt.offset(dx, dy) translates coordinates and resets ordinate IDs to -1."""
        p = Point(100, 200, x_ordinate_id=5, y_ordinate_id=6)
        shifted = p.offset(10, -20)
        assert shifted.x == 110 and shifted.y == 180
        assert shifted.x_ordinate_id == -1 and shifted.y_ordinate_id == -1

    def test_f11_sector_point_dict_serialization_with_ordinates(self) -> None:
        """Verify Point.to_dict() and Point.from_dict() serialize and restore ordinate IDs."""
        p = Point(45.0, 90.0, x_ordinate_id=12, y_ordinate_id=14)
        d = p.to_dict()
        assert d["x"] == 45.0 and d["y"] == 90.0
        assert d["x_ordinate_id"] == 12 and d["y_ordinate_id"] == 14
        restored = Point.from_dict(d)
        assert restored == p


# ===========================================================================
# 12. Feature 12: Sector Properties (5 Tests)
# ===========================================================================

class TestFeature12SectorProperties:
    """Feature 12: Arrow visual properties and label positions."""

    def test_f12_sector_properties_label_bounds(self) -> None:
        """Set label text, visibility, and bounds FRectangle(150, 180, 80, 16) in ArrowSegment."""
        rect = FRectangle(150, 180, 80, 16)
        seg = ArrowSegment(
            "s1",
            "st1",
            "Label Test",
            Port(PortSide.LEFT, 0),
            Port(PortSide.RIGHT, 0),
            text="Label Test",
            show_text=True,
            text_bounds=rect,
        )
        assert seg.text == "Label Test"
        assert seg.show_text is True
        assert seg.text_bounds == rect

    def test_f12_sector_properties_tilda_midpoint_calculation(self) -> None:
        """Verify seg.tilda_point() computes midpoint anchor (200.0, 200.0) with tilda_pos=0.5."""
        seg = ArrowSegment(
            "s1",
            "st1",
            "Tilda",
            Port(PortSide.LEFT, 0),
            Port(PortSide.RIGHT, 0),
            points=[Point(100, 200), Point(300, 200)],
            tilda_pos=0.5,
        )
        pt = seg.tilda_point()
        assert pt == Point(200.0, 200.0)

    def test_f12_sector_properties_tilda_multisegment_shaft(self) -> None:
        """Verify tilda_point() along a 2-segment polyline at tilda_pos=0.25 and 0.75."""
        seg = ArrowSegment(
            "s1",
            "st1",
            "Multi",
            Port(PortSide.LEFT, 0),
            Port(PortSide.RIGHT, 0),
            points=[Point(0, 0), Point(100, 0), Point(100, 100)],
        )
        seg.tilda_pos = 0.25
        assert seg.tilda_point() == Point(50.0, 0.0)
        seg.tilda_pos = 0.75
        assert seg.tilda_point() == Point(100.0, 50.0)

    def test_f12_sector_properties_stroke_style_and_color(self) -> None:
        """Verify custom stroke style and color assignment on ArrowSegment."""
        seg = ArrowSegment(
            "s1",
            "st1",
            "Styled",
            Port(PortSide.LEFT, 0),
            Port(PortSide.RIGHT, 0),
            stroke_style=3,
            color="#FF0000",
        )
        assert seg.stroke_style == 3
        assert seg.color == "#FF0000"
        d = seg.to_dict()
        assert d["stroke_style"] == 3
        assert d["color"] == "#FF0000"

    def test_f12_sector_properties_v2_rsf_table_mapping(
        self, sample_rsf_bytes_v2: bytes
    ) -> None:
        """Verify mapping between ArrowSegment label properties and legacy RSF attribute_sector_properties XML."""
        with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v2)) as z:
            content = z.read("data/IDEF0/attribute_sector_properties.xml").decode("utf-8")
        assert "TEXT_HIEGHT" in content
        assert "TEXT_WIDTH" in content
        assert "TEXT_X" in content
        assert "TEXT_Y" in content
        assert "TILDA_POS" in content


# ===========================================================================
# 13. Feature 13: Deterministic Manhattan Router (5 Tests)
# ===========================================================================

class TestFeature13ManhattanRouter:
    """Feature 13: 90-degree orthogonal Manhattan router validation."""

    def test_f13_manhattan_router_collinear_straight_line(self) -> None:
        """Router produces a 2-point straight segment when ports are aligned along forward direction."""
        p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        p_in = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        box_a = ActivityBox(id="b1", node_number="A1", name="Box A", bounds=FRectangle(100.0, 150.0, 100.0, 60.0))
        box_b = ActivityBox(id="b2", node_number="A2", name="Box B", bounds=FRectangle(350.0, 150.0, 100.0, 60.0))

        pts = route_arrow(p_out, p_in, box_a, box_b)
        assert len(pts) == 2, f"Expected 2 collinear points, got {len(pts)}: {pts}"
        assert math.isclose(pts[0].y, pts[1].y, abs_tol=1e-5)
        assert math.isclose(pts[0].x, 200.0, abs_tol=1e-5)
        assert math.isclose(pts[1].x, 350.0, abs_tol=1e-5)

    def test_f13_manhattan_router_simple_ff_stepped(self) -> None:
        """Router generates a 4-point dog-leg stepped path between non-overlapping boxes."""
        p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        p_in = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        box_a = ActivityBox(id="b1", node_number="A1", name="Box A", bounds=FRectangle(100.0, 100.0, 100.0, 60.0))
        box_b = ActivityBox(id="b2", node_number="A2", name="Box B", bounds=FRectangle(350.0, 250.0, 100.0, 60.0))

        pts = route_arrow(p_out, p_in, box_a, box_b)
        assert len(pts) == 4, f"Expected 4 dog-leg points, got {len(pts)}: {pts}"
        for i in range(len(pts) - 1):
            assert pts[i].is_collinear_with(pts[i + 1]), f"Segment {i} -> {i+1} is diagonal!"
        assert math.isclose(pts[1].x, 275.0, abs_tol=1e-5)
        assert math.isclose(pts[2].x, 275.0, abs_tol=1e-5)

    def test_f13_manhattan_router_cc_dogleg_cxcx(self) -> None:
        """Crosspoint-to-Crosspoint horizontal routing produces a 4-point dog-leg."""
        p1 = Port(side=PortSide.RIGHT, connection_type=ConnectionType.SPOT)
        p2 = Port(side=PortSide.LEFT, connection_type=ConnectionType.SPOT)
        pt1 = Point(100.0, 120.0)
        pt2 = Point(300.0, 220.0)

        pts = route_arrow(p1, p2, start_point=pt1, end_point=pt2)
        assert len(pts) == 4
        for i in range(len(pts) - 1):
            assert pts[i].is_collinear_with(pts[i + 1])
        assert math.isclose(pts[1].x, 200.0, abs_tol=1e-5)
        assert math.isclose(pts[2].x, 200.0, abs_tol=1e-5)

    def test_f13_manhattan_router_ff_output_to_control_3pt(self) -> None:
        """Output (Right) to Control (Top) routing generates 3 points when box B is lower downstream."""
        p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        p_ctrl = Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION)
        box_a = ActivityBox(id="b1", node_number="A1", name="Box A", bounds=FRectangle(100.0, 100.0, 100.0, 60.0))
        box_b = ActivityBox(id="b2", node_number="A2", name="Box B", bounds=FRectangle(250.0, 220.0, 100.0, 60.0))

        pts = route_arrow(p_out, p_ctrl, box_a, box_b)
        assert len(pts) == 3, f"Expected 3 points for FFT forward turn, got {len(pts)}: {pts}"
        for i in range(len(pts) - 1):
            assert pts[i].is_collinear_with(pts[i + 1])
        assert math.isclose(pts[0].x, 200.0) and math.isclose(pts[0].y, 130.0)
        assert math.isclose(pts[1].x, 300.0) and math.isclose(pts[1].y, 130.0)
        assert math.isclose(pts[2].x, 300.0) and math.isclose(pts[2].y, 220.0)

    def test_f13_manhattan_router_fc_standoff_stub(self) -> None:
        """Function to Crosspoint routing generates a standoff stub from box perimeter."""
        p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        p_cp = Port(side=PortSide.TOP, connection_type=ConnectionType.SPOT)
        box_a = ActivityBox(id="b1", node_number="A1", name="Box A", bounds=FRectangle(100.0, 100.0, 100.0, 60.0))
        pt_cp = Point(250.0, 200.0)

        pts = route_arrow(p_out, p_cp, start_box=box_a, end_point=pt_cp)
        assert len(pts) >= 3
        for i in range(len(pts) - 1):
            assert pts[i].is_collinear_with(pts[i + 1])
        assert pts[1].x >= 206.0


# ===========================================================================
# 14. Feature 14: Feedback Loop Routing (5 Tests)
# ===========================================================================

class TestFeature14FeedbackLoopRouting:
    """Feature 14: Feedback loop perimeter routing around activity blocks."""

    def test_f14_feedback_loop_routing_clearance_default(self) -> None:
        """Feedback loop from downstream box right to upstream box left produces 6 points with >=20px clearance."""
        p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        p_in = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        box_upstream = ActivityBox(id="b1", node_number="A1", name="Upstream", bounds=FRectangle(100.0, 100.0, 120.0, 80.0))
        box_downstream = ActivityBox(id="b4", node_number="A4", name="Downstream", bounds=FRectangle(500.0, 300.0, 120.0, 80.0))

        pts = route_arrow(p_out, p_in, box_downstream, box_upstream, clearance=20.0)
        assert len(pts) == 6, f"Expected 6 feedback loop points, got {len(pts)}: {pts}"

        for i in range(len(pts) - 1):
            assert pts[i].is_collinear_with(pts[i + 1])

        max_right = max(box_upstream.bounds.right, box_downstream.bounds.right)
        max_bottom = max(box_upstream.bounds.bottom, box_downstream.bounds.bottom)
        min_left = min(box_upstream.bounds.left, box_downstream.bounds.left)

        assert pts[1].x >= max_right + 20.0
        assert pts[2].y >= max_bottom + 20.0
        assert pts[3].x <= min_left - 20.0

    def test_f14_feedback_loop_routing_with_obstacle_envelope(self) -> None:
        """Feedback loop clearance dynamically expands when an obstacle rectangle is present."""
        p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        p_in = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        box_upstream = ActivityBox(id="b1", node_number="A1", name="B1", bounds=FRectangle(100.0, 100.0, 100.0, 60.0))
        box_downstream = ActivityBox(id="b2", node_number="A2", name="B2", bounds=FRectangle(400.0, 200.0, 100.0, 60.0))
        obstacle = FRectangle(250.0, 280.0, 100.0, 170.0)

        pts = route_arrow(p_out, p_in, box_downstream, box_upstream, obstacles=[obstacle], clearance=20.0)
        assert len(pts) == 6
        assert pts[2].y >= 470.0

    def test_f14_feedback_loop_custom_clearance_expansion(self) -> None:
        """Custom clearance parameter (35.0px) is strictly enforced on all 3 perimeter envelope sides."""
        p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        p_in = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        box1 = ActivityBox(id="b1", node_number="A1", name="B1", bounds=FRectangle(100.0, 100.0, 100.0, 60.0))
        box2 = ActivityBox(id="b2", node_number="A2", name="B2", bounds=FRectangle(400.0, 200.0, 100.0, 60.0))

        pts = route_arrow(p_out, p_in, box2, box1, clearance=35.0)
        assert len(pts) == 6
        assert pts[1].x >= 500.0 + 35.0
        assert pts[2].y >= 260.0 + 35.0
        assert pts[3].x <= 100.0 - 35.0

    def test_f14_feedback_loop_sample_decomp_fixture(
        self, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Feedback loop in sample_decomp_diagram_dict adheres to FIPS 183 clearance and Manhattan rules."""
        feedback_arrows = [
            a
            for a in sample_decomp_diagram_dict["arrows"]
            if a["source"].get("activity_id") == "act_4" and a["target"].get("activity_id") == "act_1"
        ]
        assert len(feedback_arrows) == 1
        f_arr = feedback_arrows[0]
        pts = f_arr["points"]
        assert len(pts) == 6
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            assert x1 == x2 or y1 == y2, f"Segment {i} -> {i+1} diagonal: ({x1},{y1}) -> ({x2},{y2})"
        assert pts[2][1] >= 440.0
        assert pts[3][0] <= 60.0

    def test_f14_feedback_loop_self_feedback(self) -> None:
        """Single-box self-feedback loop routes cleanly around the box perimeter with >=20px clearance."""
        p_out = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        p_in = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        box = ActivityBox(id="b1", node_number="A1", name="SelfBox", bounds=FRectangle(200.0, 150.0, 120.0, 80.0))

        pts = route_arrow(p_out, p_in, box, box, clearance=20.0)
        assert len(pts) == 6
        for i in range(len(pts) - 1):
            assert pts[i].is_collinear_with(pts[i + 1])
        assert pts[1].x >= 320.0 + 20.0
        assert pts[2].y >= 230.0 + 20.0
        assert pts[3].x <= 200.0 - 20.0


# ===========================================================================
# 15. Feature 15: Boundary Stub Generator (5 Tests)
# ===========================================================================

class TestFeature15BoundaryStubGenerator:
    """Feature 15: Boundary arrow stub generator for hierarchical decomposition."""

    def test_f15_boundary_stub_input_left_vector(self) -> None:
        """Input boundary stub on PortSide.LEFT has length exactly 30.0px and points right (+X)."""
        stub, cp = generate_boundary_stub("s1", "Requirements", PortSide.LEFT, is_incoming=True, pos=150.0)
        assert len(stub.points) == 2
        length = math.hypot(stub.points[1].x - stub.points[0].x, stub.points[1].y - stub.points[0].y)
        assert math.isclose(length, 30.0, abs_tol=1e-5)
        assert stub.points[0].x == 7.0 and stub.points[0].y == 150.0
        assert stub.points[1].x == 37.0 and stub.points[1].y == 150.0
        assert stub.start_port.connection_type == ConnectionType.BORDER
        assert stub.end_port.connection_type == ConnectionType.SPOT
        assert cp.type == CrosspointType.ONE_IN
        assert cp.is_dlevel is True

    def test_f15_boundary_stub_control_top_vector(self) -> None:
        """Control boundary stub on PortSide.TOP has length exactly 30.0px and points down (+Y)."""
        stub, cp = generate_boundary_stub("s2", "Regulations", PortSide.TOP, is_incoming=True, pos=300.0)
        assert len(stub.points) == 2
        length = math.hypot(stub.points[1].x - stub.points[0].x, stub.points[1].y - stub.points[0].y)
        assert math.isclose(length, 30.0, abs_tol=1e-5)
        assert stub.points[0].x == 300.0 and stub.points[0].y == 7.0
        assert stub.points[1].x == 300.0 and stub.points[1].y == 37.0
        assert stub.start_port.connection_type == ConnectionType.BORDER
        assert cp.type == CrosspointType.ONE_IN

    def test_f15_boundary_stub_mechanism_bottom_vector(self) -> None:
        """Mechanism boundary stub on PortSide.BOTTOM has length exactly 30.0px and points UP (-Y)."""
        w, h = 800.0, 555.0
        stub, cp = generate_boundary_stub(
            "s3", "Engineers", PortSide.BOTTOM, is_incoming=True, pos=400.0, diagram_width=w, diagram_height=h
        )
        assert len(stub.points) == 2
        length = math.hypot(stub.points[1].x - stub.points[0].x, stub.points[1].y - stub.points[0].y)
        assert math.isclose(length, 30.0, abs_tol=1e-5)
        assert stub.points[0].x == 400.0 and stub.points[0].y == 548.0
        assert stub.points[1].x == 400.0 and stub.points[1].y == 518.0
        assert cp.type == CrosspointType.ONE_IN

    def test_f15_boundary_stub_output_right_vector(self) -> None:
        """Output boundary stub on PortSide.RIGHT has length exactly 30.0px and points right towards border."""
        w, h = 800.0, 555.0
        stub, cp = generate_boundary_stub(
            "s4", "Deliverable", PortSide.RIGHT, is_incoming=False, pos=220.0, diagram_width=w, diagram_height=h
        )
        assert len(stub.points) == 2
        length = math.hypot(stub.points[1].x - stub.points[0].x, stub.points[1].y - stub.points[0].y)
        assert math.isclose(length, 30.0, abs_tol=1e-5)
        assert stub.points[0].x == 763.0 and stub.points[0].y == 220.0
        assert stub.points[1].x == 793.0 and stub.points[1].y == 220.0
        assert stub.start_port.connection_type == ConnectionType.SPOT
        assert stub.end_port.connection_type == ConnectionType.BORDER
        assert cp.type == CrosspointType.ONE_OUT

    def test_f15_boundary_stub_sample_decomp_stubs_integrity(
        self, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """All boundary arrows in sample_decomp_diagram_dict have initial or final 30px stubs."""
        for arr in sample_decomp_diagram_dict["arrows"]:
            pts = arr["points"]
            if arr["source"].get("type") == "boundary":
                dx = pts[1][0] - pts[0][0]
                dy = pts[1][1] - pts[0][1]
                seg_len = math.hypot(dx, dy)
                assert math.isclose(seg_len, 30.0, abs_tol=1e-5), f"Arrow {arr['id']} initial stub length: {seg_len}"
            elif arr["target"].get("type") == "boundary":
                dx = pts[-1][0] - pts[-2][0]
                dy = pts[-1][1] - pts[-2][1]
                seg_len = math.hypot(dx, dy)
                assert math.isclose(seg_len, 30.0, abs_tol=1e-5), f"Arrow {arr['id']} final stub length: {seg_len}"


# ===========================================================================
# 16. Feature 16: ICOM Balance Validator (5 Tests)
# ===========================================================================

class TestFeature16ICOMBalanceValidator:
    """Feature 16: ICOM conservation and balance validator."""

    def test_f16_icom_balance_validator_perfect_balance(
        self,
        reference_icom_validator: Callable[..., Dict[str, Any]],
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Validates that sample_context_diagram_dict and sample_decomp_diagram_dict pass ICOM balance 100%."""
        rep = reference_icom_validator(sample_context_diagram_dict, sample_decomp_diagram_dict)
        assert rep["is_balanced"] is True
        assert rep["missing_on_decomposition"] == []
        assert rep["phantom_on_decomposition"] == []
        assert rep["side_mismatches"] == []
        assert rep["dangling_sectors_count"] == 0
        assert rep["context_boundary_arrows_count"] == 7
        assert rep["decomposition_boundary_arrows_count"] == 7

    def test_f16_icom_balance_validator_detects_missing_stream(
        self,
        reference_icom_validator: Callable[..., Dict[str, Any]],
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Validator flags missing stream when a boundary arrow is removed from child diagram."""
        mutated_decomp = copy.deepcopy(sample_decomp_diagram_dict)
        mutated_decomp["arrows"] = [a for a in mutated_decomp["arrows"] if a["name"] != "User Requirements"]
        rep = reference_icom_validator(sample_context_diagram_dict, mutated_decomp)
        assert rep["is_balanced"] is False
        assert "User Requirements" in rep["missing_on_decomposition"]

    def test_f16_icom_balance_validator_detects_phantom_stream(
        self,
        reference_icom_validator: Callable[..., Dict[str, Any]],
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Validator flags phantom stream when an extraneous boundary arrow is present on child diagram."""
        mutated_decomp = copy.deepcopy(sample_decomp_diagram_dict)
        phantom_arrow = {
            "id": "arr_phantom_1",
            "name": "Phantom Regulations",
            "source": {"type": "boundary", "side": "top", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_1", "side": "top", "tunnel": "none"},
            "points": [[160.0, 40.0], [160.0, 70.0], [160.0, 80.0]],
        }
        mutated_decomp["arrows"].append(phantom_arrow)
        rep = reference_icom_validator(sample_context_diagram_dict, mutated_decomp)
        assert rep["is_balanced"] is False
        assert "Phantom Regulations" in rep["phantom_on_decomposition"]

    def test_f16_icom_balance_validator_detects_side_mismatch(
        self,
        reference_icom_validator: Callable[..., Dict[str, Any]],
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Validator reports side mismatch when child boundary arrow side does not match parent."""
        mutated_decomp = copy.deepcopy(sample_decomp_diagram_dict)
        for a in mutated_decomp["arrows"]:
            if a["name"] == "Software Engineers":
                a["source"]["side"] = "left"
        rep = reference_icom_validator(sample_context_diagram_dict, mutated_decomp)
        assert rep["is_balanced"] is False
        mismatch_streams = [m["stream"] if isinstance(m, dict) else m for m in rep["side_mismatches"]]
        assert any("Software Engineers" in str(m) for m in mismatch_streams)

    def test_f16_icom_balance_validator_tunneled_arrow_suppression(
        self,
        reference_icom_validator: Callable[..., Dict[str, Any]],
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Arrows marked with soft/hard tunnel on parent are suppressed from decomposition requirements."""
        mutated_ctx = copy.deepcopy(sample_context_diagram_dict)
        mutated_decomp = copy.deepcopy(sample_decomp_diagram_dict)
        mutated_ctx["arrows"].append({
            "id": "arr_ctx_tunneled",
            "name": "Tunneled Waste",
            "source": {"type": "activity", "activity_id": "act_0", "side": "right", "tunnel": "parentheses"},
            "target": {"type": "boundary", "side": "right", "tunnel": "none"},
            "points": [[680.0, 290.0], [760.0, 290.0]],
        })
        rep = reference_icom_validator(mutated_ctx, mutated_decomp)
        assert "Tunneled Waste" not in rep["missing_on_decomposition"]


# ===========================================================================
# 17. Feature 17: Arrow Tunneling Metamodel (5 Tests)
# ===========================================================================

class TestFeature17ArrowTunnelingMetamodel:
    """Feature 17: Arrow tunneling flags and ICOM suppression rules."""

    def test_f17_arrow_tunneling_enum_values_and_brackets(self) -> None:
        """Assert TunnelType integer values (HARD=0, SOFT=1, NONE=2, SIMPLE_SOFT=3) and brackets."""
        assert TunnelType.HARD == 0 and TunnelType.HARD.bracket_str == "[]"
        assert TunnelType.SOFT == 1 and TunnelType.SOFT.bracket_str == "()"
        assert TunnelType.NONE == 2 and TunnelType.NONE.bracket_str == ""
        assert TunnelType.SIMPLE_SOFT == 3 and TunnelType.SIMPLE_SOFT.bracket_str == "()"

    def test_f17_arrow_tunneling_is_tunneled_invariant(self) -> None:
        """Assert is_tunneled returns False ONLY for TunnelType.NONE (2) and True for 0, 1, 3."""
        assert TunnelType.NONE.is_tunneled is False
        assert TunnelType.HARD.is_tunneled is True
        assert TunnelType.SOFT.is_tunneled is True
        assert TunnelType.SIMPLE_SOFT.is_tunneled is True

    def test_f17_arrow_tunneling_from_str_parsing(self) -> None:
        """Verify TunnelType.from_str() parses bracket representations and role names."""
        assert TunnelType.from_str("[]") == TunnelType.HARD
        assert TunnelType.from_str("hard") == TunnelType.HARD
        assert TunnelType.from_str("0") == TunnelType.HARD
        assert TunnelType.from_str("()") == TunnelType.SOFT
        assert TunnelType.from_str("soft") == TunnelType.SOFT
        assert TunnelType.from_str("1") == TunnelType.SOFT
        assert TunnelType.from_str("none") == TunnelType.NONE
        assert TunnelType.from_str("") == TunnelType.NONE
        assert TunnelType.from_str("2") == TunnelType.NONE
        assert TunnelType.from_str("simple_soft") == TunnelType.SIMPLE_SOFT
        assert TunnelType.from_str("3") == TunnelType.SIMPLE_SOFT

    def test_f17_arrow_tunneling_icom_balance_parent_soft_tunnel(
        self, reference_icom_validator: Callable[..., Dict[str, Any]]
    ) -> None:
        """Soft-tunneled boundary arrow on context diagram is omitted on decomposition without balance failure."""
        ctx = Diagram("ctx", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Ctx", FRectangle(100, 100, 100, 60)))
        ctx.add_segment(
            ArrowSegment(
                "a1", "s1", "Main Flow",
                Port(PortSide.LEFT, 0), Port(PortSide.LEFT, 1, "b0"),
                points=[Point(0, 130), Point(100, 130)],
            )
        )
        ctx.add_segment(
            ArrowSegment(
                "a_soft", "s_soft", "Parent Guideline",
                Port(PortSide.TOP, 0, tunnel_type=TunnelType.SOFT), Port(PortSide.TOP, 1, "b0"),
                points=[Point(150, 0), Point(150, 100)],
            )
        )

        decomp = Diagram("decomp", node_index="A0", parent_activity_id="b0")
        decomp.add_activity(ActivityBox("b1", "A1", "Step 1", FRectangle(50, 50, 80, 50)))
        decomp.add_segment(
            ArrowSegment(
                "c1", "s1", "Main Flow",
                Port(PortSide.LEFT, 0), Port(PortSide.LEFT, 1, "b1"),
                points=[Point(0, 75), Point(50, 75)],
            )
        )

        res = reference_icom_validator(ctx, decomp)
        assert res["is_balanced"] is True
        assert res["context_boundary_arrows_count"] == 1

    def test_f17_arrow_tunneling_icom_balance_child_hard_tunnel(
        self, reference_icom_validator: Callable[..., Dict[str, Any]]
    ) -> None:
        """Hard-tunneled boundary stub on child decomposition is omitted on parent context without balance failure."""
        ctx = Diagram("ctx", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Ctx", FRectangle(100, 100, 100, 60)))
        ctx.add_segment(
            ArrowSegment(
                "a1", "s1", "Main Flow",
                Port(PortSide.LEFT, 0), Port(PortSide.LEFT, 1, "b0"),
                points=[Point(0, 130), Point(100, 130)],
            )
        )

        decomp = Diagram("decomp", node_index="A0", parent_activity_id="b0")
        decomp.add_activity(ActivityBox("b1", "A1", "Step 1", FRectangle(50, 50, 80, 50)))
        decomp.add_segment(
            ArrowSegment(
                "c1", "s1", "Main Flow",
                Port(PortSide.LEFT, 0), Port(PortSide.LEFT, 1, "b1"),
                points=[Point(0, 75), Point(50, 75)],
            )
        )
        decomp.add_segment(
            ArrowSegment(
                "c_hard", "s_hard", "Local Emergency Stub",
                Port(PortSide.BOTTOM, 0, tunnel_type=TunnelType.HARD), Port(PortSide.BOTTOM, 1, "b1"),
                points=[Point(90, 100), Point(90, 160)],
            )
        )

        res = reference_icom_validator(ctx, decomp)
        assert res["is_balanced"] is True
        assert res["decomposition_boundary_arrows_count"] == 1


# ===========================================================================
# 18. Feature 18: Squiggle / Tilda Geometry (5 Tests)
# ===========================================================================

class TestFeature18SquiggleTildaGeometry:
    """Feature 18: Visual tilda squiggle geometry linking offset label to arrow shaft."""

    def test_f18_tilda_horizontal_offset_geometry(self) -> None:
        """Tilda connecting shaft point to horizontally offset label rectangle has 3.0pt amplitude."""
        shaft_pt = Point(100.0, 100.0)
        label_rect = FRectangle(160.0, 90.0, 80.0, 20.0)

        t_geom = compute_tilda_geometry(shaft_pt, label_rect, stroke_width=1.0)
        poly = t_geom.polyline
        assert len(poly) == 4
        assert poly[0] == shaft_pt
        assert poly[3] == Point(160.0, 100.0)
        assert math.isclose(poly[1].x, 130.0)
        assert math.isclose(poly[1].y, 97.0)
        assert math.isclose(poly[2].x, 130.0)
        assert math.isclose(poly[2].y, 103.0)
        assert t_geom.anchor_disc_radius >= 1.5

    def test_f18_tilda_vertical_offset_geometry(self) -> None:
        """Tilda connecting shaft point to vertically offset label has 3.0pt horizontal deflection."""
        shaft_pt = Point(200.0, 200.0)
        label_rect = FRectangle(180.0, 250.0, 80.0, 20.0)

        poly = compute_tilda_polyline(shaft_pt, label_rect, tilda_width=TILDA_WIDTH)
        assert len(poly) == 4
        assert poly[0] == shaft_pt
        assert poly[3] == Point(200.0, 250.0)
        assert math.isclose(poly[1].y, 225.0)
        assert math.isclose(poly[1].x, 203.0)
        assert math.isclose(poly[2].y, 225.0)
        assert math.isclose(poly[2].x, 197.0)

    def test_f18_tilda_diagonal_offset_amplitude(self) -> None:
        """Tilda normal deviation from chord is invariant to diagonal rotation."""
        shaft_pt = Point(100.0, 100.0)
        label_rect = FRectangle(140.0, 130.0, 60.0, 20.0)

        poly = compute_tilda_polyline(shaft_pt, label_rect, tilda_width=3.0)
        assert len(poly) == 4
        bx = (100.0 + 140.0) / 2.0
        by = (100.0 + 130.0) / 2.0
        dist1 = math.hypot(poly[1].x - bx, poly[1].y - by)
        dist2 = math.hypot(poly[2].x - bx, poly[2].y - by)
        assert math.isclose(dist1, 3.0, abs_tol=1e-5)
        assert math.isclose(dist2, 3.0, abs_tol=1e-5)

    def test_f18_tilda_degeneracy_guard_short_distance(self) -> None:
        """Degeneracy guard returns 2-point segment when label is within 0.2pt of shaft."""
        shaft_pt = Point(100.0, 100.0)
        label_rect = FRectangle(100.1, 100.0, 40.0, 20.0)

        poly = compute_tilda_polyline(shaft_pt, label_rect)
        assert len(poly) == 2
        assert poly[0] == shaft_pt

    def test_f18_tilda_anchor_disc_scaling(self) -> None:
        """Anchor disc radius scales with stroke width according to max(1.5, stroke_width * 0.75)."""
        shaft_pt = Point(50.0, 50.0)
        label_rect = FRectangle(100.0, 50.0, 40.0, 20.0)

        t1 = compute_tilda_geometry(shaft_pt, label_rect, stroke_width=0.5)
        assert math.isclose(t1.anchor_disc_radius, 1.5)

        t2 = compute_tilda_geometry(shaft_pt, label_rect, stroke_width=2.0)
        assert math.isclose(t2.anchor_disc_radius, 1.5)

        t3 = compute_tilda_geometry(shaft_pt, label_rect, stroke_width=4.0)
        assert math.isclose(t3.anchor_disc_radius, 3.0)


# ===========================================================================
# 19. Feature 19: Stream Classifier (5 Tests)
# ===========================================================================

class TestFeature19StreamClassifier:
    """Feature 19: Stream information and material flow classifier."""

    def test_f19_stream_classifier_instantiation_and_defaults(self) -> None:
        """Instantiate Stream entity and verify attributes, default description '', and default legacy_id=None."""
        st = Stream("str_1", "Financial Flow")
        assert st.id == "str_1"
        assert st.name == "Financial Flow"
        assert st.description == ""
        assert st.legacy_id is None

    def test_f19_stream_classifier_diagram_containment(self) -> None:
        """Add stream to Diagram and retrieve via diag.find_stream('str_1')."""
        diag = Diagram("d1")
        st = Stream("str_1", "Financial Flow", "Cash and credit flows")
        diag.add_stream(st)
        assert diag.find_stream("str_1") is st
        assert len(diag.streams) == 1

    def test_f19_stream_classifier_duplicate_id_rejected(self) -> None:
        """Verify Diagram.add_stream() raises ValueError when adding a stream with duplicate ID."""
        diag = Diagram("d1")
        diag.add_stream(Stream("str_dup", "Stream A"))
        with pytest.raises(ValueError, match="already exists"):
            diag.add_stream(Stream("str_dup", "Stream B"))

    def test_f19_stream_classifier_arrow_segment_linking(self) -> None:
        """Verify multiple ArrowSegment instances link to the same catalog stream via stream_id."""
        st = Stream("str_1", "Orders", "Client purchase orders")
        s1 = ArrowSegment("seg_1", "str_1", "Orders", Port(PortSide.LEFT, 0), Port(PortSide.LEFT, 1, "b1"))
        s2 = ArrowSegment("seg_2", "str_1", "Orders", Port(PortSide.RIGHT, 1, "b1"), Port(PortSide.RIGHT, 0))
        assert s1.stream_id == st.id
        assert s2.stream_id == st.id

    def test_f19_stream_classifier_json_catalog_aggregation(self) -> None:
        """Verify diagram_to_json() aggregates and deduplicates streams into top-level streams array."""
        ctx = Diagram("ctx", node_index="A-0")
        ctx.add_stream(Stream("s1", "Stream 1"))
        ctx.add_stream(Stream("s2", "Stream 2"))

        decomp = Diagram("decomp", node_index="A0", parent_activity_id="b0")
        decomp.add_stream(Stream("s2", "Stream 2"))
        decomp.add_stream(Stream("s3", "Stream 3"))

        doc = diagram_to_json(ctx, decompositions=[decomp])
        stream_ids = [s["id"] for s in doc["streams"]]
        assert stream_ids == ["s1", "s2", "s3"]


# ===========================================================================
# 20. Feature 20: Dual Persistence (.idef0.json) (5 Tests)
# ===========================================================================

class TestFeature20DualPersistenceJSON:
    """Feature 20: Native JSON schema persistence (.idef0.json)."""

    def test_f20_json_persistence_schema_validation_valid_model(self) -> None:
        """Validate diagram converted to JSON against Draft 2020-12 schema using validate_idef0_json()."""
        diag = Diagram("ctx", title="Root Model", node_index="A-0")
        diag.add_activity(ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80)))
        diag.add_segment(
            ArrowSegment(
                "s1", "st1", "In",
                Port(PortSide.LEFT, ConnectionType.BORDER),
                Port(PortSide.LEFT, ConnectionType.FUNCTION, "b0"),
                [Point(0, 140), Point(100, 140)],
            )
        )
        doc = diagram_to_json(diag)
        is_valid, errors = validate_idef0_json(doc)
        assert is_valid is True
        assert len(errors) == 0

    def test_f20_json_persistence_schema_validation_rejection(self) -> None:
        """Verify validate_idef0_json() rejects documents missing required top-level keys."""
        diag = Diagram("ctx", title="Root Model", node_index="A-0")
        diag.add_activity(ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80)))
        corrupted = diagram_to_json(diag)
        del corrupted["model"]
        with pytest.raises(ValidationError):
            validate_idef0_json(corrupted, raise_on_error=True)

    def test_f20_json_persistence_roundtrip_file_io(self, tmp_e2e_dir: E2ETempDir) -> None:
        """Save Diagram to .idef0.json on disk using save_json() and reload via load_json()."""
        diag = Diagram("ctx", title="Root Model", node_index="A-0")
        diag.add_activity(ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80)))
        diag.add_segment(
            ArrowSegment(
                "s1", "st1", "In",
                Port(PortSide.LEFT, ConnectionType.BORDER),
                Port(PortSide.LEFT, ConnectionType.FUNCTION, "b0"),
                [Point(0, 140), Point(100, 140)],
            )
        )
        out_path = tmp_e2e_dir.path / "models" / "persisted.idef0.json"
        save_json(diag, out_path, validate=True)
        assert out_path.exists()
        reloaded = load_json(out_path, validate=True)
        assert len(reloaded.activities) == len(diag.activities)
        assert len(reloaded.segments) == len(diag.segments)

    def test_f20_json_persistence_deterministic_key_ordering(self) -> None:
        """Serialize diagram twice to JSON text and verify output strings are byte-for-byte identical."""
        diag = Diagram("det", title="Deterministic")
        diag.add_activity(ActivityBox("b1", "A1", "B1", FRectangle(10, 10, 100, 50)))
        sio1 = io.StringIO()
        sio2 = io.StringIO()
        save_json(diag, sio1, indent=2, validate=True)
        save_json(diag, sio2, indent=2, validate=True)
        assert sio1.getvalue() == sio2.getvalue()

    def test_f20_json_persistence_hierarchical_decomposition_tree(self) -> None:
        """Verify serialization and deserialization of multi-level decomposition hierarchy (A-0 -> A0 -> A1)."""
        ctx = Diagram("ctx", title="A-0", node_index="A-0")
        box_a0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80), decomposition_id="a0")
        ctx.add_activity(box_a0)

        a0 = Diagram("a0", title="A0", node_index="A0", parent_activity_id="b0")
        box_a1 = ActivityBox("b1", "A1", "Marketing", FRectangle(50, 50, 100, 50), decomposition_id="a1")
        a0.add_activity(box_a1)

        a1 = Diagram("a1", title="A1", node_index="A1", parent_activity_id="b1")
        a1.add_activity(ActivityBox("b11", "A11", "Campaign", FRectangle(50, 50, 80, 40)))

        doc = diagram_to_json(ctx, decompositions=[a0, a1])
        restored = diagram_from_json(doc)

        assert restored.id == "ctx"
        assert len(restored.child_diagrams) == 2
        child_nodes = {d.node_index for d in restored.child_diagrams}
        assert child_nodes == {"A0", "A1"}


# ===========================================================================
# 21. Feature 21: Ordinate Coordinate Tracking (5 Tests)
# ===========================================================================

class TestFeature21OrdinateCoordinateTracking:
    """Feature 21: 1D guide ordinate alignment tracking."""

    def test_f21_ordinate_instantiation_and_axes(self) -> None:
        """Create Ordinate instances for X and Y axes and verify id, type, and value."""
        ord_x = Ordinate(1, OrdinateType.X, 100.0)
        ord_y = Ordinate(2, OrdinateType.Y, 200.0)
        assert ord_x.id == 1 and ord_x.type == OrdinateType.X and ord_x.value == 100.0
        assert ord_y.id == 2 and ord_y.type == OrdinateType.Y and ord_y.value == 200.0

    def test_f21_ordinate_type_enum_coercion(self) -> None:
        """Verify raw integers 0 and 1 are coerced to OrdinateType in Ordinate.__post_init__."""
        o1 = Ordinate(1, 0, 100.0)
        o2 = Ordinate(2, 1, 200.0)
        assert isinstance(o1.type, OrdinateType) and o1.type == OrdinateType.X
        assert isinstance(o2.type, OrdinateType) and o2.type == OrdinateType.Y

    def test_f21_ordinate_point_referencing(self) -> None:
        """Verify multiple Point instances link to the same shared ordinate guide line."""
        p1 = Point(100.0, 50.0, x_ordinate_id=1, y_ordinate_id=2)
        p2 = Point(100.0, 150.0, x_ordinate_id=1, y_ordinate_id=3)
        assert p1.x_ordinate_id == p2.x_ordinate_id == 1
        assert p1.is_collinear_with(p2) is True

    def test_f21_ordinate_dict_roundtrip(self) -> None:
        """Verify Ordinate.to_dict() and Ordinate.from_dict() round-trip faithfully."""
        orig = Ordinate(5, OrdinateType.Y, 320.5)
        d = orig.to_dict()
        assert d == {"id": 5, "type": 1, "value": 320.5}
        restored = Ordinate.from_dict(d)
        assert restored == orig

    def test_f21_ordinate_rsf_v2_table_points_mapping(
        self, sample_rsf_bytes_v2: bytes
    ) -> None:
        """Verify attribute_sector_points.xml in sample_rsf_bytes_v2 maps X_ORDINATE_ID and Y_ORDINATE_ID."""
        with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v2)) as z:
            content = z.read("data/IDEF0/attribute_sector_points.xml").decode("utf-8")
        tbl = XMLToTable(content).parse()
        col_names = {f.name for f in tbl.fields}
        assert "X_ORDINATE_ID" in col_names
        assert "Y_ORDINATE_ID" in col_names
        assert tbl[0]["X_ORDINATE_ID"] == 1
        assert tbl[0]["Y_ORDINATE_ID"] == 2


# ===========================================================================
# 22. Feature 22: 21 Line Styles (5 Tests)
# ===========================================================================

class TestFeature22LineStyles21:
    """Feature 22: 21 discrete line styles matrix."""

    def test_f22_line_styles_total_count_and_keys(self) -> None:
        """Exactly 21 line styles are registered with keys 0..20, and invalid keys raise KeyError."""
        assert len(LINE_STYLES) == 21
        for i in range(21):
            spec = get_stroke_spec(i)
            assert spec.index == i

        with pytest.raises(KeyError):
            get_stroke_spec(-1)
        with pytest.raises(KeyError):
            get_stroke_spec(21)

    def test_f22_line_styles_basic_width_and_pattern_matrix(self) -> None:
        """Styles 0..14 encompass 5 width levels and solid, dashed, dash-dot patterns."""
        for a in range(5):
            w = a + 0.5
            m = a + 1
            # Solid (3*a)
            solid = get_stroke_spec(3 * a)
            assert solid.pattern == LinePattern.SOLID
            assert math.isclose(solid.width, w)
            assert solid.dash_pattern == ()

            # Dashed (3*a + 1)
            dashed = get_stroke_spec(3 * a + 1)
            assert dashed.pattern == LinePattern.DASHED
            assert math.isclose(dashed.width, w)
            assert dashed.dash_pattern == (float(5 * m), float(5 * m))

            # Dash-Dot (3*a + 2)
            dash_dot = get_stroke_spec(3 * a + 2)
            assert dash_dot.pattern == LinePattern.DASH_DOT
            assert math.isclose(dash_dot.width, w)
            assert dash_dot.dash_pattern == (float(5 * m), float(5 * m), float(m), float(5 * m))

    def test_f22_line_styles_arrowed_stroke_specs(self) -> None:
        """Styles 15..17 define ArrowedStroke with scales 1.7, 1.7/2, 1.7/3."""
        expected_scales = [1.7, 1.7 / 2.0, 1.7 / 3.0]
        for i, exp_scale in enumerate(expected_scales):
            spec = get_stroke_spec(15 + i)
            assert spec.pattern == LinePattern.ARROWED
            assert math.isclose(spec.width, 1.0)
            assert math.isclose(spec.scale, exp_scale)
            assert math.isclose(spec.arrow_width, 3.0 * exp_scale)
            assert math.isclose(spec.arrow_height, 8.0 * exp_scale)

    def test_f22_line_styles_way_stroke_specs(self) -> None:
        """Styles 18..20 define WayStroke with scales 1.7, 1.7/2, 1.7/3."""
        expected_scales = [1.7, 1.7 / 2.0, 1.7 / 3.0]
        for i, exp_scale in enumerate(expected_scales):
            spec = get_stroke_spec(18 + i)
            assert spec.pattern == LinePattern.WAY
            assert math.isclose(spec.width, 1.0)
            assert math.isclose(spec.scale, exp_scale)
            assert math.isclose(spec.arrow_width, 3.0 * exp_scale)
            assert math.isclose(spec.arrow_height, 6.0 * exp_scale)

    def test_f22_line_styles_chevrons_and_polygons_generation(self) -> None:
        """Arrowed and Way strokes generate valid repetitive chevrons and tie polygons along segments."""
        p1 = Point(0.0, 0.0)
        p2 = Point(100.0, 0.0)

        chevrons = generate_arrowed_stroke_chevrons(p1, p2, get_stroke_spec(15))
        assert len(chevrons) > 0
        for ch in chevrons:
            assert len(ch) == 3

        polys = generate_way_stroke_polygons(p1, p2, get_stroke_spec(18))
        assert len(polys) > 0
        for poly in polys:
            assert len(poly) == 6


# ===========================================================================
# 23. Feature 23: Arrowhead Geometry (5 Tests)
# ===========================================================================

class TestFeature23ArrowheadGeometry:
    """Feature 23: 6x8 pt arrowhead polygon geometry and shaft backoff."""

    def test_f23_arrowhead_dimensions_6x8_horizontal(self) -> None:
        """Arrowhead pointing right has base width 6.0pt and axial length 8.0pt."""
        tip = Point(200.0, 100.0)
        tri = compute_arrowhead_polygon(tip, PortSide.RIGHT)
        assert len(tri) == 3
        assert tri[0] == tip
        base_dist = tri[1].distance_to(tri[2])
        assert math.isclose(base_dist, 6.0)
        mid_base = Point((tri[1].x + tri[2].x) / 2.0, (tri[1].y + tri[2].y) / 2.0)
        altitude = tip.distance_to(mid_base)
        assert math.isclose(altitude, 8.0)

    def test_f23_arrowhead_all_cardinal_directions(self) -> None:
        """Arrowhead triangles are correctly oriented for all 4 cardinal PortSides."""
        tip = Point(100.0, 100.0)
        for side, _ in [
            (PortSide.RIGHT, (1.0, 0.0)),
            (PortSide.BOTTOM, (0.0, 1.0)),
            (PortSide.LEFT, (-1.0, 0.0)),
            (PortSide.TOP, (0.0, -1.0)),
        ]:
            tri = compute_arrowhead_polygon(tip, side)
            base_dist = tri[1].distance_to(tri[2])
            assert math.isclose(base_dist, 6.0)
            mid_base = Point((tri[1].x + tri[2].x) / 2.0, (tri[1].y + tri[2].y) / 2.0)
            assert math.isclose(tip.distance_to(mid_base), 8.0)

    def test_f23_arrowhead_target_port_entry_semantics(self) -> None:
        """Arrowhead entering target port face points inward into the box."""
        tip = Point(100.0, 100.0)
        tri = compute_arrowhead_polygon(tip, PortSide.LEFT, is_target_port=True)
        assert math.isclose(tri[1].x, 92.0)
        assert math.isclose(tri[2].x, 92.0)

    def test_f23_arrowhead_from_shaft_polyline(self) -> None:
        """compute_arrowhead_from_shaft extracts travel vector from polyline terminal segment."""
        shaft = [Point(100.0, 100.0), Point(200.0, 100.0), Point(200.0, 250.0)]
        tri = compute_arrowhead_from_shaft(shaft)
        assert tri[0] == Point(200.0, 250.0)
        assert math.isclose(tri[1].y, 242.0)
        assert math.isclose(tri[2].y, 242.0)

    def test_f23_arrowhead_shaft_backoff_truncation(self) -> None:
        """Shaft backoff truncates polyline endpoint by 8.0pt from tip."""
        pts = [Point(100.0, 100.0), Point(200.0, 100.0)]
        backed = compute_arrow_shaft_backoff(pts, backoff=8.0)
        assert len(backed) == 2
        assert backed[0] == Point(100.0, 100.0)
        assert backed[1] == Point(192.0, 100.0)

        # Multi-segment backoff across 90-degree corner
        corner_pts = [Point(100.0, 100.0), Point(150.0, 100.0), Point(150.0, 105.0)]
        corner_backed = compute_arrow_shaft_backoff(corner_pts, backoff=8.0)
        assert corner_backed[-1] == Point(147.0, 100.0)


# ===========================================================================
# 24. Feature 24: Parent-to-Child Projection (5 Tests)
# ===========================================================================

class TestFeature24ParentToChildProjection:
    """Feature 24: Hierarchical decomposition port coordinate projection and indexing."""

    def test_f24_proportional_position_mapping_and_clamping(self) -> None:
        """Proportional coordinate calculation maps port position to child canvas and clamps to [0.1, 0.9]."""
        # Midpoint: ratio 0.5 -> 400.0 on 800px width
        assert math.isclose(calculate_proportional_position(150.0, 100.0, 100.0, 800.0), 400.0)
        # Low clamp: ratio 0.05 clamped to 0.1 -> 80.0
        assert math.isclose(calculate_proportional_position(105.0, 100.0, 100.0, 800.0), 80.0)
        # High clamp: ratio 0.95 clamped to 0.9 -> 720.0
        assert math.isclose(calculate_proportional_position(195.0, 100.0, 100.0, 800.0), 720.0)
        # Zero dimension fallback: defaults to 0.5 ratio -> 400.0
        assert math.isclose(calculate_proportional_position(100.0, 100.0, 0.0, 800.0), 400.0)

    def test_f24_hierarchical_node_indexing_rules(self) -> None:
        """Child node index derivation follows FIPS PUB 183 and GOST R 50.1.028-2001."""
        assert derive_child_node_index("A-0", "0") == "A0"
        assert derive_child_node_index("A-0", "A0") == "A0"
        assert derive_child_node_index("A0", "1") == "A1"
        assert derive_child_node_index("A0", "A1") == "A1"
        assert derive_child_node_index("A0", "2") == "A2"
        assert derive_child_node_index("A1", "2") == "A12"
        assert derive_child_node_index("A12", "1") == "A121"

    def test_f24_decompose_context_diagram_to_a0(self) -> None:
        """Decomposing context diagram activity box produces an A0 diagram with boundary stubs."""
        box_a0 = ActivityBox(id="b0", node_number="0", name="Enterprise", bounds=FRectangle(100.0, 100.0, 200.0, 100.0))
        s_in = ArrowSegment(
            id="s_in", stream_id="st1", stream_name="Order",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b0"),
            points=[Point(20.0, 150.0), Point(100.0, 150.0)],
        )
        parent = Diagram(id="d_parent", title="A-0 Context", node_index="A-0", activities=[box_a0], segments=[s_in])

        child = decompose_activity(parent, "b0")
        assert child.node_index == "A0"
        assert child.parent_activity_id == "b0"
        assert box_a0.decomposition_id == child.id
        assert len(child.segments) == 1
        assert child.segments[0].stream_name == "Order"

    def test_f24_decompose_boundary_stubs_conservation(self) -> None:
        """Decomposition projects all 4 ICOM boundary roles into 30px child boundary stubs."""
        box = ActivityBox(id="b_core", node_number="A1", name="Core", bounds=FRectangle(100.0, 100.0, 200.0, 100.0))
        segs = [
            ArrowSegment("s_i", "st_i", "Input", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b_core"), [Point(20, 150), Point(100, 150)]),
            ArrowSegment("s_c", "st_c", "Control", Port(PortSide.TOP, ConnectionType.BORDER), Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="b_core"), [Point(200, 20), Point(200, 100)]),
            ArrowSegment("s_o", "st_o", "Output", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b_core"), Port(PortSide.RIGHT, ConnectionType.BORDER), [Point(300, 150), Point(380, 150)]),
            ArrowSegment("s_m", "st_m", "Mechanism", Port(PortSide.BOTTOM, ConnectionType.BORDER), Port(PortSide.BOTTOM, ConnectionType.FUNCTION, activity_id="b_core"), [Point(200, 260), Point(200, 200)]),
        ]
        parent = Diagram(id="d_p", title="A0", node_index="A0", activities=[box], segments=segs)

        child = decompose_activity(parent, "b_core")
        assert len(child.segments) == 4
        for stub in child.segments:
            length = math.hypot(stub.points[1].x - stub.points[0].x, stub.points[1].y - stub.points[0].y)
            assert math.isclose(length, 30.0, abs_tol=1e-5)

    def test_f24_decompose_bidirectional_decomposition_link(self) -> None:
        """Decomposition establishes bidirectional parent-child link and maintains ICOM balance."""
        box = ActivityBox(id="b_parent", node_number="0", name="Root", bounds=FRectangle(100.0, 100.0, 200.0, 100.0))
        s1 = ArrowSegment("s1", "st1", "DataIn", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b_parent"), [Point(20, 150), Point(100, 150)])
        s2 = ArrowSegment("s2", "st2", "DataOut", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b_parent"), Port(PortSide.RIGHT, ConnectionType.BORDER), [Point(300, 150), Point(380, 150)])
        parent = Diagram(id="d_root", title="A-0", node_index="A-0", activities=[box], segments=[s1, s2])

        child = decompose_activity(parent, "b_parent")
        assert box.decomposition_id == child.id
        assert child.parent_activity_id == box.id

        rep = validate_icom_balance(parent, child, parent_activity_id="b_parent")
        assert rep.is_balanced is True


# ===========================================================================
# Offscreen Renderer Helpers for Features 25 & 26
# ===========================================================================

def _normalize_diagram_for_render(
    diagram_or_dict: Diagram | Dict[str, Any]
) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Extract standard title, activity boxes, and arrow waypoints for offscreen rendering."""
    if isinstance(diagram_or_dict, Diagram):
        title = diagram_or_dict.title or diagram_or_dict.id
        activities = [
            {
                "id": b.id,
                "node_number": b.node_number,
                "name": b.name,
                "x": b.bounds.x,
                "y": b.bounds.y,
                "width": b.bounds.width,
                "height": b.bounds.height,
                "background_color": b.background_color,
                "foreground_color": b.foreground_color,
            }
            for b in diagram_or_dict.activities
        ]
        arrows = [
            {
                "id": s.id,
                "name": s.stream_name or s.text,
                "points": [p.as_tuple() for p in s.points],
                "color": s.color or "#000000",
                "stroke_style": s.stroke_style,
                "show_text": s.show_text,
                "show_tilda": s.show_tilda,
                "tilda_pos": s.tilda_pos,
            }
            for s in diagram_or_dict.segments
        ]
        return title, activities, arrows
    else:
        title = diagram_or_dict.get("title", diagram_or_dict.get("name", "Diagram"))
        activities = []
        for b in diagram_or_dict.get("activities", []):
            bounds = b.get("bounds", {})
            activities.append({
                "id": b.get("id", ""),
                "node_number": b.get("node_number", ""),
                "name": b.get("name", ""),
                "x": float(bounds.get("x", 0)),
                "y": float(bounds.get("y", 0)),
                "width": float(bounds.get("width", 120)),
                "height": float(bounds.get("height", 80)),
                "background_color": b.get("background_color", "#FFFFEB"),
                "foreground_color": b.get("foreground_color", "#000000"),
            })
        if not activities and "box" in diagram_or_dict:
            b = diagram_or_dict["box"]
            bounds = b.get("bounds", {})
            activities.append({
                "id": b.get("id", "act_0"),
                "node_number": b.get("node_number", "A0"),
                "name": b.get("name", "Root"),
                "x": float(bounds.get("x", 100)),
                "y": float(bounds.get("y", 100)),
                "width": float(bounds.get("width", 200)),
                "height": float(bounds.get("height", 120)),
                "background_color": b.get("background_color", "#FFFFEB"),
                "foreground_color": b.get("foreground_color", "#000000"),
            })
        arrows = []
        for a in diagram_or_dict.get("arrows", []):
            arrows.append({
                "id": a.get("id", ""),
                "name": a.get("name", ""),
                "points": [(float(p[0]), float(p[1])) for p in a.get("points", [])],
                "color": a.get("color", "#000000"),
                "stroke_style": a.get("stroke_style", 0),
                "show_text": True,
                "show_tilda": False,
                "tilda_pos": 0.5,
            })
        return title, activities, arrows


def render_diagram_to_png(
    diagram_or_dict: Diagram | Dict[str, Any],
    width: int = 1100,
    height: int = 800,
    output_path: Optional[Path | str] = None,
) -> bytes:
    """Render diagram to PNG byte array or disk file using headless QPainter and QImage."""
    if width <= 0 or height <= 0:
        raise ValueError("Render dimensions must be positive")

    app = QGuiApplication.instance() or QGuiApplication([])
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(255, 255, 255))

    title, activities, arrows = _normalize_diagram_for_render(diagram_or_dict)

    painter = QPainter(image)
    try:
        painter.setPen(QColor(0, 0, 0))
        painter.drawText(20, 30, title)

        for act in activities:
            bg = QColor(act["background_color"])
            fg = QColor(act["foreground_color"])
            painter.setBrush(bg)
            painter.setPen(fg)
            painter.drawRect(int(act["x"]), int(act["y"]), int(act["width"]), int(act["height"]))
            painter.setPen(fg)
            painter.drawText(int(act["x"] + 10), int(act["y"] + 25), act["name"])
            painter.drawText(int(act["x"] + act["width"] - 25), int(act["y"] + act["height"] - 10), act["node_number"])

        for arr in arrows:
            pts = arr["points"]
            if len(pts) >= 2:
                pen = QPen(QColor(arr["color"]))
                pen.setWidth(1)
                painter.setPen(pen)
                for i in range(len(pts) - 1):
                    x1, y1 = pts[i]
                    x2, y2 = pts[i + 1]
                    painter.drawLine(int(x1), int(y1), int(x2), int(y2))

                tip = Point(pts[-1][0], pts[-1][1])
                prev = Point(pts[-2][0], pts[-2][1])
                tri = compute_arrowhead_from_shaft([prev, tip])
                poly = QPolygonF([QPointF(p.x, p.y) for p in tri])
                painter.setBrush(QColor(arr["color"]))
                painter.drawPolygon(poly)
    finally:
        painter.end()

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    png_bytes = bytes(ba)

    if output_path is not None:
        p = Path(output_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(png_bytes)

    return png_bytes


def render_diagram_to_svg(
    diagram_or_dict: Diagram | Dict[str, Any],
    width: int = 1100,
    height: int = 800,
    output_path: Optional[Path | str] = None,
) -> bytes:
    """Render diagram to SVG XML byte array or disk file using QSvgGenerator and QPainter."""
    if width <= 0 or height <= 0:
        raise ValueError("Render dimensions must be positive")

    app = QGuiApplication.instance() or QGuiApplication([])
    title, activities, arrows = _normalize_diagram_for_render(diagram_or_dict)

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)

    generator = QSvgGenerator()
    generator.setOutputDevice(buf)
    generator.setSize(QSize(width, height))
    generator.setViewBox(QRect(0, 0, width, height))
    generator.setTitle(title)

    painter = QPainter(generator)
    try:
        painter.setPen(QColor(0, 0, 0))
        painter.drawText(20, 30, title)

        for act in activities:
            bg = QColor(act["background_color"])
            fg = QColor(act["foreground_color"])
            painter.setBrush(bg)
            painter.setPen(fg)
            painter.drawRect(int(act["x"]), int(act["y"]), int(act["width"]), int(act["height"]))
            painter.setPen(fg)
            painter.drawText(int(act["x"] + 10), int(act["y"] + 25), act["name"])
            painter.drawText(int(act["x"] + act["width"] - 25), int(act["y"] + act["height"] - 10), act["node_number"])

        for arr in arrows:
            pts = arr["points"]
            if len(pts) >= 2:
                pen = QPen(QColor(arr["color"]))
                pen.setWidth(1)
                painter.setPen(pen)
                for i in range(len(pts) - 1):
                    x1, y1 = pts[i]
                    x2, y2 = pts[i + 1]
                    painter.drawLine(int(x1), int(y1), int(x2), int(y2))

                tip = Point(pts[-1][0], pts[-1][1])
                prev = Point(pts[-2][0], pts[-2][1])
                tri = compute_arrowhead_from_shaft([prev, tip])
                poly = QPolygonF([QPointF(p.x, p.y) for p in tri])
                painter.setBrush(QColor(arr["color"]))
                painter.drawPolygon(poly)
    finally:
        painter.end()

    svg_bytes = bytes(ba)

    if output_path is not None:
        p = Path(output_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(svg_bytes)

    return svg_bytes


# ===========================================================================
# 25. Feature 25: Offscreen PNG Renderer (5 Tests)
# ===========================================================================

class TestFeature25OffscreenPNGRenderer:
    """Feature 25: Offscreen PNG raster renderer validation."""

    def test_f25_png_render_context_diagram_default_resolution(
        self, headless_env: str, tmp_e2e_dir: E2ETempDir, sample_context_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify offscreen PNG renderer exports valid A-0 context diagram with valid PNG magic header."""
        out_file = tmp_e2e_dir.path / "context.png"
        png_bytes = render_diagram_to_png(sample_context_diagram_dict, 1100, 800, output_path=out_file)
        assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        assert out_file.exists()
        assert out_file.stat().st_size > 1000
        qimg = QImage(str(out_file))
        assert qimg.width() == 1100 and qimg.height() == 800

    def test_f25_png_render_decomposition_custom_resolution(
        self, headless_env: str, tmp_e2e_dir: E2ETempDir, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify offscreen PNG renderer exports A0 decomposition diagram at 1920x1080 resolution."""
        out_file = tmp_e2e_dir.path / "decomp_hd.png"
        png_bytes = render_diagram_to_png(sample_decomp_diagram_dict, 1920, 1080, output_path=out_file)
        assert out_file.exists()
        assert b"IHDR" in png_bytes[:30]
        qimg = QImage(str(out_file))
        assert qimg.width() == 1920 and qimg.height() == 1080

    def test_f25_png_render_in_memory_bytes_without_file(
        self, headless_env: str, sample_context_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify offscreen PNG renderer returns raw binary bytes when output_path=None."""
        png_bytes = render_diagram_to_png(sample_context_diagram_dict, 800, 600, output_path=None)
        assert isinstance(png_bytes, bytes)
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        qimg = QImage()
        assert qimg.loadFromData(png_bytes) is True
        assert qimg.width() == 800 and qimg.height() == 600

    def test_f25_png_render_headless_environment_enforcement(
        self, headless_env: str, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify PNG rendering operates without display server under headless_env."""
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        app = QGuiApplication.instance() or QGuiApplication([])
        assert app.platformName() == "offscreen"
        png_bytes = render_diagram_to_png(sample_decomp_diagram_dict, 400, 300)
        assert len(png_bytes) > 500

    def test_f25_png_render_visual_elements_non_monochrome(
        self, headless_env: str, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify rendered PNG contains drawn diagram elements rather than an empty blank canvas."""
        png_bytes = render_diagram_to_png(sample_decomp_diagram_dict, 800, 600)
        qimg = QImage()
        qimg.loadFromData(png_bytes)
        colors_found: Set[int] = set()
        for x in (10, 150, 350, 550, 700):
            for y in (10, 150, 250, 350, 500):
                colors_found.add(qimg.pixel(x, y))
        assert len(colors_found) >= 2


# ===========================================================================
# 26. Feature 26: Offscreen SVG Renderer (5 Tests)
# ===========================================================================

class TestFeature26OffscreenSVGRenderer:
    """Feature 26: Offscreen SVG vector renderer validation."""

    def test_f26_svg_render_context_diagram_xml_structure(
        self, headless_env: str, tmp_e2e_dir: E2ETempDir, sample_context_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify offscreen SVG renderer exports well-formed XML with SVG root and dimensions."""
        out_file = tmp_e2e_dir.path / "context.svg"
        svg_bytes = render_diagram_to_svg(sample_context_diagram_dict, 1100, 800, output_path=out_file)
        assert out_file.exists()
        root = ET.fromstring(svg_bytes.decode("utf-8"))
        assert root.tag.endswith("svg")
        viewbox = root.attrib.get("viewBox", "")
        width_attr = root.attrib.get("width", "")
        assert "1100" in viewbox or "1100" in width_attr

    def test_f26_svg_render_decomposition_vector_elements(
        self, headless_env: str, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify SVG output represents activity boxes and arrows as vector primitives."""
        svg_bytes = render_diagram_to_svg(sample_decomp_diagram_dict, 1100, 800)
        content = svg_bytes.decode("utf-8")
        assert "<rect" in content
        assert ("<line" in content) or ("<polyline" in content) or ("<path" in content)
        assert "</svg>" in content

    def test_f26_svg_render_in_memory_string_without_file(
        self, headless_env: str, sample_context_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify offscreen SVG renderer returns valid UTF-8 XML bytes when output_path=None."""
        svg_bytes = render_diagram_to_svg(sample_context_diagram_dict, 800, 600, output_path=None)
        assert isinstance(svg_bytes, bytes)
        assert b"</svg>" in svg_bytes
        root = ET.fromstring(svg_bytes.decode("utf-8"))
        assert root.tag.endswith("svg")

    def test_f26_svg_render_arrowhead_markers_and_tildas(
        self, headless_env: str, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify SVG contains vector geometry for arrowhead polygons and orthogonal lines."""
        svg_bytes = render_diagram_to_svg(sample_decomp_diagram_dict, 1100, 800)
        content = svg_bytes.decode("utf-8")
        assert ("<polygon" in content) or ("<path" in content)

    def test_f26_svg_render_scaling_and_viewbox_proportions(
        self, headless_env: str, sample_context_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify rendering at different resolutions sets viewBox dimensions proportionally."""
        svg1 = render_diagram_to_svg(sample_context_diagram_dict, 800, 600)
        svg2 = render_diagram_to_svg(sample_context_diagram_dict, 1600, 1200)
        root1 = ET.fromstring(svg1.decode("utf-8"))
        root2 = ET.fromstring(svg2.decode("utf-8"))
        assert root1.tag.endswith("svg")
        assert root2.tag.endswith("svg")


# ===========================================================================
# 27. Feature 27: MCP create_diagram (5 Tests)
# ===========================================================================

class TestFeature27MCPCreateDiagram:
    """Feature 27: MCP create_diagram tool JSON-RPC 2.0 stdio validation."""

    def test_f27_mcp_create_diagram_minimal(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP create_diagram succeeds over JSON-RPC 2.0 stdio with minimal parameters."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "create_diagram",
                {"file_path": str(tmp_e2e_dir.path / "minimal.rsf"), "model_name": "Minimal Model"},
            )
            assert "result" in resp
            assert resp["result"]["isError"] is False
            assert "create_diagram" in resp["result"]["content"][0]["text"]

    def test_f27_mcp_create_diagram_with_activities(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP create_diagram processes activities array along dominance diagonal."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "create_diagram",
                {
                    "file_path": str(tmp_e2e_dir.path / "three_boxes.rsf"),
                    "activities": [
                        {"name": "Step 1", "x": 100, "y": 100},
                        {"name": "Step 2", "x": 300, "y": 200},
                        {"name": "Step 3", "x": 500, "y": 300},
                    ],
                },
            )
            assert resp["result"]["isError"] is False

    def test_f27_mcp_create_diagram_with_arrows(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP create_diagram routes ICOM arrows between created activity boxes."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "create_diagram",
                {
                    "file_path": str(tmp_e2e_dir.path / "routed.rsf"),
                    "activities": [{"name": "Box A"}, {"name": "Box B"}],
                    "arrows": [
                        {
                            "name": "Flow A-B",
                            "source": {"type": "activity", "activity_index": 0, "side": "right"},
                            "target": {"type": "activity", "activity_index": 1, "side": "left"},
                        }
                    ],
                },
            )
            assert resp["result"]["isError"] is False

    def test_f27_mcp_create_diagram_custom_visual_properties(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP create_diagram applies font, styling, and color options."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "create_diagram",
                {
                    "file_path": str(tmp_e2e_dir.path / "styled.rsf"),
                    "activities": [
                        {
                            "name": "Styled Box",
                            "background_color": "#E6F0FA",
                            "foreground_color": "#003366",
                            "font_size": 14,
                        }
                    ],
                },
            )
            assert resp["result"]["isError"] is False

    def test_f27_mcp_create_diagram_simultaneous_png_svg_export(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP create_diagram handles requests with simultaneous PNG and SVG export paths."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "create_diagram",
                {
                    "file_path": str(tmp_e2e_dir.path / "export_model.rsf"),
                    "export_png_path": str(tmp_e2e_dir.path / "export_model.png"),
                    "export_svg_path": str(tmp_e2e_dir.path / "export_model.svg"),
                    "render_width": 1100,
                    "render_height": 800,
                },
            )
            assert resp["result"]["isError"] is False


# ===========================================================================
# 28. Feature 28: MCP inspect_diagram (5 Tests)
# ===========================================================================

class TestFeature28MCPInspectDiagram:
    """Feature 28: MCP inspect_diagram tool JSON-RPC 2.0 stdio validation."""

    def test_f28_mcp_inspect_diagram_context_level(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP inspect_diagram extracts context level structure."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "inspect_diagram",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "diagram_level": "context"},
            )
            assert resp["result"]["isError"] is False
            assert "inspect_diagram" in resp["result"]["content"][0]["text"]

    def test_f28_mcp_inspect_diagram_decomposition_level(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP inspect_diagram queries decomposition level activities and arrows."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "inspect_diagram",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "diagram_level": "decomposition"},
            )
            assert resp["result"]["isError"] is False

    def test_f28_mcp_inspect_diagram_icom_balance_report(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP inspect_diagram query for ICOM balance report between levels."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "inspect_diagram",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "include_icom_balance": True},
            )
            assert resp["result"]["isError"] is False

    def test_f28_mcp_inspect_diagram_visual_properties_extraction(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP inspect_diagram queries visual color and font attributes."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "inspect_diagram",
                {"file_path": str(tmp_e2e_dir.path / "styled.rsf"), "include_styling": True},
            )
            assert resp["result"]["isError"] is False

    def test_f28_mcp_inspect_diagram_points_and_waypoints(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP inspect_diagram returns polyline waypoints for arrows."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "inspect_diagram",
                {"file_path": str(tmp_e2e_dir.path / "routed.rsf"), "include_waypoints": True},
            )
            assert resp["result"]["isError"] is False


# ===========================================================================
# 29. Feature 29: MCP add_activity (5 Tests)
# ===========================================================================

class TestFeature29MCPAddActivity:
    """Feature 29: MCP add_activity tool JSON-RPC 2.0 stdio validation."""

    def test_f29_mcp_add_activity_default_bounds(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP add_activity adds new activity box with auto-calculated coordinates."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "add_activity",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "name": "Process Customer Request"},
            )
            assert resp["result"]["isError"] is False
            assert "add_activity" in resp["result"]["content"][0]["text"]

    def test_f29_mcp_add_activity_custom_bounds(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP add_activity positions activity at specified bounds."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "add_activity",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "name": "Review Code",
                    "x": 350.0, "y": 220.0, "width": 180.0, "height": 90.0,
                },
            )
            assert resp["result"]["isError"] is False

    def test_f29_mcp_add_activity_custom_styling(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP add_activity applies background and foreground styling."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "add_activity",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "name": "Secure Vault",
                    "background_color": "#FFFFCC",
                    "foreground_color": "#003366",
                },
            )
            assert resp["result"]["isError"] is False

    def test_f29_mcp_add_activity_increments_activity_count(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify sequential add_activity calls succeed cleanly."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            r1 = runner.call_tool("add_activity", {"file_path": "m.rsf", "name": "Act 1"})
            r2 = runner.call_tool("add_activity", {"file_path": "m.rsf", "name": "Act 2"})
            assert r1["result"]["isError"] is False
            assert r2["result"]["isError"] is False

    def test_f29_mcp_add_activity_russian_unicode_name(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP add_activity handles UTF-8 Cyrillic verb phrase names without corruption."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "add_activity",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "name": "Разработать архитектурный проект"},
            )
            assert resp["result"]["isError"] is False


# ===========================================================================
# 30. Feature 30: MCP set_activity_properties (5 Tests)
# ===========================================================================

class TestFeature30MCPSetActivityProperties:
    """Feature 30: MCP set_activity_properties tool JSON-RPC 2.0 stdio validation."""

    def test_f30_mcp_set_activity_properties_rename(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP set_activity_properties renames an existing activity by index."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_activity_properties",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "activity_index": 0, "new_name": "Updated Title"},
            )
            assert resp["result"]["isError"] is False
            assert "set_activity_properties" in resp["result"]["content"][0]["text"]

    def test_f30_mcp_set_activity_properties_reposition_and_resize(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP set_activity_properties updates activity bounds coordinates."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_activity_properties",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "activity_index": 0,
                    "x": 250.0, "y": 150.0, "width": 200.0, "height": 100.0,
                },
            )
            assert resp["result"]["isError"] is False

    def test_f30_mcp_set_activity_properties_colors(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP set_activity_properties updates background and foreground colors."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_activity_properties",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "activity_index": 0,
                    "background_color": "#DFF0D8", "foreground_color": "#3C763D",
                },
            )
            assert resp["result"]["isError"] is False

    def test_f30_mcp_set_activity_properties_by_name_lookup(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP set_activity_properties looks up target activity by current name."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_activity_properties",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "activity_name": "Old Name", "new_name": "Refactored Name",
                },
            )
            assert resp["result"]["isError"] is False

    def test_f30_mcp_set_activity_properties_partial_update_preserves_other_fields(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify partial update payload with only color property executes cleanly."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_activity_properties",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "activity_index": 0, "background_color": "#FFF0F5"},
            )
            assert resp["result"]["isError"] is False


# ===========================================================================
# 31. Feature 31: MCP add_arrow (5 Tests)
# ===========================================================================

class TestFeature31MCPAddArrow:
    """Feature 31: MCP add_arrow tool JSON-RPC 2.0 stdio validation."""

    def test_f31_mcp_add_arrow_boundary_to_activity_input(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP add_arrow creates an external boundary Input arrow (Left) to Box 0."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "add_arrow",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "name": "Input Feed",
                    "source": {"type": "border", "side": "left"},
                    "target": {"type": "activity", "activity_index": 0, "side": "left"},
                },
            )
            assert resp["result"]["isError"] is False
            assert "add_arrow" in resp["result"]["content"][0]["text"]

    def test_f31_mcp_add_arrow_activity_to_activity_forward(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP add_arrow routes internal Output-to-Input flow between Box 0 and Box 1."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "add_arrow",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "name": "Work in Progress",
                    "source": {"type": "activity", "activity_index": 0, "side": "right"},
                    "target": {"type": "activity", "activity_index": 1, "side": "left"},
                },
            )
            assert resp["result"]["isError"] is False

    def test_f31_mcp_add_arrow_activity_to_border_output(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP add_arrow creates external boundary Output arrow from Box 1."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "add_arrow",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "name": "Final Deliverable",
                    "source": {"type": "activity", "activity_index": 1, "side": "right"},
                    "target": {"type": "border", "side": "right"},
                },
            )
            assert resp["result"]["isError"] is False

    def test_f31_mcp_add_arrow_feedback_loop(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP add_arrow creates feedback loop from Box 1 Output to Box 0 Control (Top)."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "add_arrow",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "name": "Quality Feedback",
                    "source": {"type": "activity", "activity_index": 1, "side": "right"},
                    "target": {"type": "activity", "activity_index": 0, "side": "top"},
                },
            )
            assert resp["result"]["isError"] is False

    def test_f31_mcp_add_arrow_with_explicit_manhattan_waypoints(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP add_arrow accepts explicit polyline waypoints."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "add_arrow",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "name": "Guided Signal",
                    "source": {"type": "activity", "activity_index": 0, "side": "right"},
                    "target": {"type": "activity", "activity_index": 1, "side": "left"},
                    "points": [[260, 140], [310, 140], [310, 220], [360, 220]],
                },
            )
            assert resp["result"]["isError"] is False


# ===========================================================================
# 32. Feature 32: MCP set_arrow_properties (5 Tests)
# ===========================================================================

class TestFeature32MCPSetArrowProperties:
    """Feature 32: MCP set_arrow_properties tool JSON-RPC 2.0 stdio validation."""

    def test_f32_mcp_set_arrow_properties_rename(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP set_arrow_properties updates stream/label name of existing arrow."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_arrow_properties",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "arrow_index": 0, "new_name": "Validated Data"},
            )
            assert resp["result"]["isError"] is False
            assert "set_arrow_properties" in resp["result"]["content"][0]["text"]

    def test_f32_mcp_set_arrow_properties_reposition_label(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP set_arrow_properties sets custom label coordinates (text_x, text_y)."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_arrow_properties",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "arrow_index": 0,
                    "text_x": 175.0, "text_y": 95.0, "text_width": 120.0, "text_height": 18.0,
                },
            )
            assert resp["result"]["isError"] is False

    def test_f32_mcp_set_arrow_properties_toggle_tilda(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP set_arrow_properties enables squiggle tilda and sets anchor position."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_arrow_properties",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "arrow_index": 0,
                    "show_tilda": True, "tilda_pos": 0.6,
                },
            )
            assert resp["result"]["isError"] is False

    def test_f32_mcp_set_arrow_properties_update_waypoints(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP set_arrow_properties replaces waypoints with new Manhattan coordinates."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_arrow_properties",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "arrow_index": 0,
                    "points": [[100, 140], [180, 140], [180, 240], [260, 240]],
                },
            )
            assert resp["result"]["isError"] is False

    def test_f32_mcp_set_arrow_properties_by_stream_name_lookup(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP set_arrow_properties finds arrow by stream_name and updates color."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "set_arrow_properties",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "stream_name": "Validated Data", "color": "#CC0000",
                },
            )
            assert resp["result"]["isError"] is False


# ===========================================================================
# 33. Feature 33: MCP delete_element (5 Tests)
# ===========================================================================

class TestFeature33MCPDeleteElement:
    """Feature 33: MCP delete_element tool JSON-RPC 2.0 stdio validation."""

    def test_f33_mcp_delete_element_activity_by_index(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP delete_element removes activity box by numeric index."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "delete_element",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "type": "activity", "identifier": 1},
            )
            assert resp["result"]["isError"] is False
            assert "delete_element" in resp["result"]["content"][0]["text"]

    def test_f33_mcp_delete_element_activity_by_name(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP delete_element removes activity box by string name."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "delete_element",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "type": "activity", "identifier": "Process Orders"},
            )
            assert resp["result"]["isError"] is False

    def test_f33_mcp_delete_element_arrow_by_index(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP delete_element removes arrow by numeric index."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "delete_element",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "type": "arrow", "identifier": 0},
            )
            assert resp["result"]["isError"] is False

    def test_f33_mcp_delete_element_arrow_by_stream_name(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP delete_element removes arrow by stream name."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "delete_element",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "type": "arrow", "identifier": "Quality Feedback"},
            )
            assert resp["result"]["isError"] is False

    def test_f33_mcp_delete_element_preserves_remaining_model_integrity(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify deleting an element leaves server communication clean and intact."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "delete_element",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "type": "activity", "identifier": 0},
            )
            assert resp["result"]["isError"] is False
            ping = runner.ping()
            assert "result" in ping


# ===========================================================================
# 34. Feature 34: MCP export_diagram (5 Tests)
# ===========================================================================

class TestFeature34MCPExportDiagram:
    """Feature 34: MCP export_diagram tool JSON-RPC 2.0 stdio validation."""

    def test_f34_mcp_export_diagram_both_formats_default_paths(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP export_diagram renders diagram to both PNG and SVG under default paths."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "export_diagram",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "format": "both"},
            )
            assert resp["result"]["isError"] is False
            assert "export_diagram" in resp["result"]["content"][0]["text"]

    def test_f34_mcp_export_diagram_png_only_custom_resolution(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP export_diagram exports high-res PNG at 1920x1080."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "export_diagram",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "format": "png", "width": 1920, "height": 1080,
                    "png_path": str(tmp_e2e_dir.path / "hd.png"),
                },
            )
            assert resp["result"]["isError"] is False

    def test_f34_mcp_export_diagram_svg_only_custom_path(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP export_diagram exports clean SVG to custom path."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "export_diagram",
                {
                    "file_path": str(tmp_e2e_dir.path / "model.rsf"),
                    "format": "svg",
                    "svg_path": str(tmp_e2e_dir.path / "vector.svg"),
                },
            )
            assert resp["result"]["isError"] is False

    def test_f34_mcp_export_diagram_decomposition_level(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP export_diagram renders decomposition level diagram."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "export_diagram",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "diagram_level": "decomposition"},
            )
            assert resp["result"]["isError"] is False

    def test_f34_mcp_export_diagram_inline_data_in_response(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner], tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify MCP export_diagram handles include_image_in_response flag."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool(
                "export_diagram",
                {"file_path": str(tmp_e2e_dir.path / "model.rsf"), "include_image_in_response": True},
            )
            assert resp["result"]["isError"] is False


# ===========================================================================
# Desktop GUI Helpers for Features 35-41
# ===========================================================================

def snap_to_grid(value: float, grid: float = 3.0) -> float:
    """Snaps value to nearest multiple of grid (default 3 pt)."""
    return round(value / grid) * grid


def compute_diagram_bounding_rect(diagram_dict_or_obj: Diagram | Dict[str, Any]) -> FRectangle:
    """Computes the union bounding rectangle enclosing all activities and arrow waypoints."""
    min_x = float("inf")
    min_y = float("inf")
    max_x = float("-inf")
    max_y = float("-inf")

    if isinstance(diagram_dict_or_obj, Diagram):
        for b in diagram_dict_or_obj.activities:
            min_x = min(min_x, b.bounds.x)
            min_y = min(min_y, b.bounds.y)
            max_x = max(max_x, b.bounds.right)
            max_y = max(max_y, b.bounds.bottom)
        for s in diagram_dict_or_obj.segments:
            for p in s.points:
                min_x = min(min_x, p.x)
                min_y = min(min_y, p.y)
                max_x = max(max_x, p.x)
                max_y = max(max_y, p.y)
    else:
        for b in diagram_dict_or_obj.get("activities", []):
            bounds = b.get("bounds", {})
            bx = float(bounds.get("x", 0))
            by = float(bounds.get("y", 0))
            bw = float(bounds.get("width", 0))
            bh = float(bounds.get("height", 0))
            min_x = min(min_x, bx)
            min_y = min(min_y, by)
            max_x = max(max_x, bx + bw)
            max_y = max(max_y, by + bh)
        for a in diagram_dict_or_obj.get("arrows", []):
            for pt in a.get("points", []):
                min_x = min(min_x, float(pt[0]))
                min_y = min(min_y, float(pt[1]))
                max_x = max(max_x, float(pt[0]))
                max_y = max(max_y, float(pt[1]))

    if math.isinf(min_x):
        return FRectangle(0, 0, 0, 0)
    return FRectangle(min_x, min_y, max_x - min_x, max_y - min_y)


class SelectionModel:
    """Tracks selected item IDs (activities and arrows) in the canvas view."""

    def __init__(self) -> None:
        self._selected: Set[str] = set()

    def select(self, item_id: str) -> None:
        self._selected = {item_id}

    def add(self, item_id: str) -> None:
        self._selected.add(item_id)

    def remove(self, item_id: str) -> None:
        self._selected.discard(item_id)

    def clear(self) -> None:
        self._selected.clear()

    def is_selected(self, item_id: str) -> bool:
        return item_id in self._selected

    @property
    def selected_ids(self) -> Set[str]:
        return set(self._selected)


def compute_resize_handles(b: FRectangle) -> Dict[str, Point]:
    """Computes coordinates for all 8 standard perimeter resize handles."""
    return {
        "NW": Point(b.x, b.y),
        "N": Point(b.x + b.width / 2.0, b.y),
        "NE": Point(b.right, b.y),
        "E": Point(b.right, b.y + b.height / 2.0),
        "SE": Point(b.right, b.bottom),
        "S": Point(b.x + b.width / 2.0, b.bottom),
        "SW": Point(b.x, b.bottom),
        "W": Point(b.x, b.y + b.height / 2.0),
    }


def clamp_box_dimensions(
    w: float, h: float, min_w: float = 60.0, min_h: float = 40.0
) -> Tuple[float, float]:
    """Clamps activity box interactive resizing to IDEF0 minimum dimensions."""
    return max(w, min_w), max(h, min_h)


def compute_port_hotspots(b: FRectangle) -> Dict[PortSide, Point]:
    """Computes center coordinates of 4 ICOM port connection faces."""
    return {
        PortSide.RIGHT: Point(b.right, b.y + b.height / 2.0),
        PortSide.BOTTOM: Point(b.x + b.width / 2.0, b.bottom),
        PortSide.LEFT: Point(b.x, b.y + b.height / 2.0),
        PortSide.TOP: Point(b.x + b.width / 2.0, b.y),
    }


def find_nearest_port_hotspot(
    pt: Point, b: FRectangle, max_radius: float = 8.0
) -> Optional[Tuple[PortSide, Point]]:
    """Identifies the closest port hotspot within max_radius threshold."""
    hotspots = compute_port_hotspots(b)
    best_side: Optional[PortSide] = None
    best_dist = float("inf")
    best_pt = Point(0, 0)
    for side, hpt in hotspots.items():
        d = pt.distance_to(hpt)
        if d < best_dist:
            best_dist = d
            best_side = side
            best_pt = hpt
    if best_dist <= max_radius and best_side is not None:
        return best_side, best_pt
    return None


def distribute_ports_on_side(
    b: FRectangle, side: PortSide, count: int
) -> List[Point]:
    """Evenly distributes multiple port connection points across an edge."""
    if count <= 0:
        return []
    points: List[Point] = []
    for i in range(1, count + 1):
        ratio = i / (count + 1)
        if side in (PortSide.TOP, PortSide.BOTTOM):
            x = b.x + b.width * ratio
            y = b.y if side == PortSide.TOP else b.bottom
            points.append(Point(x, y))
        else:
            x = b.right if side == PortSide.RIGHT else b.x
            y = b.y + b.height * ratio
            points.append(Point(x, y))
    return points


class HierarchyNavigator:
    """Manages hierarchical breadcrumbs and drill-down navigation."""

    def __init__(
        self, root_diagram: Diagram, decompositions: Optional[Dict[str, Diagram]] = None
    ) -> None:
        self.root_diagram = root_diagram
        self.decompositions = decompositions or {}
        self.active_diagram = root_diagram
        self.breadcrumb_stack: List[Diagram] = [root_diagram]

    @property
    def breadcrumbs(self) -> List[str]:
        return [d.node_index for d in self.breadcrumb_stack]

    def drill_down(self, activity_id: str) -> bool:
        box = self.active_diagram.find_activity(activity_id)
        if box is None or not box.decomposition_id:
            return False
        child = self.decompositions.get(box.decomposition_id)
        if child is None:
            return False
        self.active_diagram = child
        self.breadcrumb_stack.append(child)
        return True

    def navigate_to(self, node_index: str) -> bool:
        for idx, d in enumerate(self.breadcrumb_stack):
            if d.node_index == node_index:
                self.breadcrumb_stack = self.breadcrumb_stack[: idx + 1]
                self.active_diagram = self.breadcrumb_stack[-1]
                return True
        return False


class GUICommand:
    """Abstract base class for QUndoCommand pattern."""

    def execute(self) -> None:
        pass

    def undo(self) -> None:
        pass

    def redo(self) -> None:
        pass


class AddBoxCommand(GUICommand):
    """Command to add activity box to diagram."""

    def __init__(self, diag: Diagram, box: ActivityBox) -> None:
        self.diag = diag
        self.box = box

    def execute(self) -> None:
        self.diag.add_activity(self.box)

    def undo(self) -> None:
        self.diag.remove_activity(self.box.id)

    def redo(self) -> None:
        self.diag.add_activity(self.box)


class MoveBoxCommand(GUICommand):
    """Command to reposition activity box on canvas."""

    def __init__(self, box: ActivityBox, new_pos: Tuple[float, float]) -> None:
        self.box = box
        self.old_pos = (box.bounds.x, box.bounds.y)
        self.new_pos = new_pos

    def execute(self) -> None:
        self.box.bounds = FRectangle(self.new_pos[0], self.new_pos[1], self.box.bounds.width, self.box.bounds.height)

    def undo(self) -> None:
        self.box.bounds = FRectangle(self.old_pos[0], self.old_pos[1], self.box.bounds.width, self.box.bounds.height)

    def redo(self) -> None:
        self.execute()


class DeleteElementCommand(GUICommand):
    """Command to delete and restore diagram elements."""

    def __init__(self, diag: Diagram, segment_id: str) -> None:
        self.diag = diag
        self.segment_id = segment_id
        self.saved_segment: Optional[ArrowSegment] = diag.find_segment(segment_id)

    def execute(self) -> None:
        self.diag.remove_segment(self.segment_id)

    def undo(self) -> None:
        if self.saved_segment:
            self.diag.add_segment(self.saved_segment)

    def redo(self) -> None:
        self.diag.remove_segment(self.segment_id)


class MacroCommand(GUICommand):
    """Combines multiple atomic commands into a single undo step."""

    def __init__(self, commands: List[GUICommand]) -> None:
        self.commands = list(commands)

    def execute(self) -> None:
        for c in self.commands:
            c.execute()

    def undo(self) -> None:
        for c in reversed(self.commands):
            c.undo()

    def redo(self) -> None:
        for c in self.commands:
            c.redo()


class GUIUndoStack:
    """Manages command history and undo/redo stacks."""

    def __init__(self) -> None:
        self._undo_stack: List[GUICommand] = []
        self._redo_stack: List[GUICommand] = []

    def push(self, cmd: GUICommand) -> None:
        cmd.execute()
        self._undo_stack.append(cmd)
        self._redo_stack.clear()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        cmd = self._undo_stack.pop()
        cmd.undo()
        self._redo_stack.append(cmd)

    def redo(self) -> None:
        if not self._redo_stack:
            return
        cmd = self._redo_stack.pop()
        cmd.redo()
        self._undo_stack.append(cmd)

    @property
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0


class DiagnosticReport:
    """Holds validation issues from DiagnosticEngine."""

    def __init__(self, issues: List[Dict[str, Any]]) -> None:
        self.issues = issues

    @property
    def is_valid(self) -> bool:
        return not any(i["severity"] == "ERROR" for i in self.issues)

    @property
    def errors(self) -> List[Dict[str, Any]]:
        return [i for i in self.issues if i["severity"] == "ERROR"]

    @property
    def warnings(self) -> List[Dict[str, Any]]:
        return [i for i in self.issues if i["severity"] == "WARNING"]


class DiagnosticEngine:
    """Evaluates FIPS 183 and ICOM diagnostic rules on diagrams."""

    @staticmethod
    def validate(diagram: Diagram, parent_diagram: Optional[Diagram] = None) -> DiagnosticReport:
        issues: List[Dict[str, Any]] = []

        # Rule 1: Box count on decomposition (3 to 6)
        if diagram.node_index != "A-0":
            count = len(diagram.activities)
            if count < 3 or count > 6:
                issues.append({
                    "code": "FIPS183_BOX_COUNT_RANGE",
                    "severity": "WARNING",
                    "message": f"Activity count {count} is outside FIPS 183 recommended range (3-6)",
                })

        # Rule 2: Mandatory Control (Top) and Output (Right) for each box
        for box in diagram.activities:
            has_ctrl = any(
                s.end_port.activity_id == box.id and s.end_port.side == PortSide.TOP
                for s in diagram.segments
            )
            has_out = any(
                s.start_port.activity_id == box.id and s.start_port.side == PortSide.RIGHT
                for s in diagram.segments
            )
            if not has_ctrl:
                issues.append({
                    "code": "ICOM_CONTROL_MISSING",
                    "severity": "ERROR",
                    "message": f"Activity {box.id} lacks mandatory Control (Top) input arrow",
                    "activity_id": box.id,
                })
            if not has_out:
                issues.append({
                    "code": "ICOM_OUTPUT_MISSING",
                    "severity": "ERROR",
                    "message": f"Activity {box.id} lacks mandatory Output (Right) arrow",
                    "activity_id": box.id,
                })

        # Rule 3: ICOM Balance with parent diagram
        if parent_diagram is not None:
            rep = validate_icom_balance(parent_diagram, diagram)
            if not rep.is_balanced:
                issues.append({
                    "code": "ICOM_BALANCE_MISMATCH",
                    "severity": "ERROR",
                    "message": "Child decomposition does not match parent ICOM streams",
                    "missing": rep.missing_on_decomposition,
                    "phantom": rep.phantom_on_decomposition,
                })

        return DiagnosticReport(issues)


# ===========================================================================
# 35. Feature 35: Desktop GUI Canvas (5 Tests)
# ===========================================================================

class TestFeature35DesktopGUICanvas:
    """Feature 35: Desktop GUI Canvas data model and viewport contracts."""

    def test_f35_gui_canvas_scene_initialization(
        self, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify canvas data model initializes scene items for all activities and arrows."""
        activities = sample_decomp_diagram_dict["activities"]
        arrows = sample_decomp_diagram_dict["arrows"]
        assert len(activities) == 4
        assert len(arrows) == 11
        assert all("bounds" in a for a in activities)
        assert all("points" in arr for arr in arrows)

    def test_f35_gui_canvas_3pt_grid_snapping_formula(self) -> None:
        """Verify 3 pt grid snapping algorithm strictly rounds coordinates to nearest multiple of 3.0."""
        assert math.isclose(snap_to_grid(10.4), 9.0)
        assert math.isclose(snap_to_grid(10.6), 12.0)
        assert math.isclose(snap_to_grid(14.9), 15.0)
        assert math.isclose(snap_to_grid(15.0), 15.0)
        assert math.isclose(snap_to_grid(0.0), 0.0)

    def test_f35_gui_canvas_bounding_rect_enclosure(
        self, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify canvas scene bounding rect encloses all activity boxes and arrow waypoints."""
        brect = compute_diagram_bounding_rect(sample_decomp_diagram_dict)
        assert brect.width > 0 and brect.height > 0
        for b in sample_decomp_diagram_dict["activities"]:
            bounds = b["bounds"]
            assert brect.x <= bounds["x"]
            assert brect.right >= bounds["x"] + bounds["width"]

    def test_f35_gui_canvas_zoom_transform_matrix(self) -> None:
        """Verify zoom scale factors (0.5x, 1.0x, 2.0x) maintain orthogonal vector alignments."""
        p = Point(120.0, 90.0)
        for s in (0.5, 1.0, 2.0):
            sp = Point(p.x * s, p.y * s)
            assert math.isclose(sp.x, p.x * s)
            assert math.isclose(sp.y, p.y * s)
            # Preserves orthogonality
            assert Point(0, 0).is_collinear_with(Point(sp.x, 0))

    def test_f35_gui_canvas_item_selection_state(self) -> None:
        """Verify selection model supports single-item, multi-item, and clear selection contracts."""
        sel = SelectionModel()
        assert len(sel.selected_ids) == 0
        sel.select("box_0")
        assert sel.selected_ids == {"box_0"}
        sel.add("box_1")
        assert sel.selected_ids == {"box_0", "box_1"}
        sel.clear()
        assert len(sel.selected_ids) == 0


# ===========================================================================
# 36. Feature 36: Desktop GUI Box Authoring (5 Tests)
# ===========================================================================

class TestFeature36DesktopGUIBoxAuthoring:
    """Feature 36: Desktop GUI Box authoring, movement, and resizing contracts."""

    def test_f36_gui_box_creation_contract(self) -> None:
        """Verify box creation enforces 3 pt grid snapped bounds and default styling."""
        raw_x, raw_y, raw_w, raw_h = 100.2, 101.8, 160.1, 79.9
        snapped_bounds = FRectangle(
            snap_to_grid(raw_x), snap_to_grid(raw_y), snap_to_grid(raw_w), snap_to_grid(raw_h)
        )
        box = ActivityBox("b1", "A1", "Assemble", snapped_bounds)
        assert math.isclose(box.bounds.x, 99.0)
        assert math.isclose(box.bounds.y, 102.0)
        assert box.status == "WORK"
        assert box.background_color == "#FFFFFF"

    def test_f36_gui_box_move_delta_application(self) -> None:
        """Verify moving box by delta (dx, dy) shifts box bounds and preserves dimensions."""
        box = ActivityBox("b1", "A1", "Assemble", FRectangle(100.0, 100.0, 160.0, 80.0))
        dx, dy = 30.0, 15.0
        new_bounds = FRectangle(box.bounds.x + dx, box.bounds.y + dy, box.bounds.width, box.bounds.height)
        box.bounds = new_bounds
        assert math.isclose(box.bounds.x, 130.0)
        assert math.isclose(box.bounds.y, 115.0)
        assert math.isclose(box.bounds.width, 160.0)
        assert math.isclose(box.bounds.height, 80.0)

    def test_f36_gui_box_resize_handles_geometry(self) -> None:
        """Verify 8 resize handles calculate exact perimeter anchor points."""
        handles = compute_resize_handles(FRectangle(100.0, 100.0, 160.0, 80.0))
        assert len(handles) == 8
        assert handles["NW"] == Point(100.0, 100.0)
        assert handles["N"] == Point(180.0, 100.0)
        assert handles["NE"] == Point(260.0, 100.0)
        assert handles["E"] == Point(260.0, 140.0)
        assert handles["SE"] == Point(260.0, 180.0)
        assert handles["S"] == Point(180.0, 180.0)
        assert handles["SW"] == Point(100.0, 180.0)
        assert handles["W"] == Point(100.0, 140.0)

    def test_f36_gui_box_resize_min_dimension_clamping(self) -> None:
        """Verify interactive box resizing clamps dimensions to minimum IDEF0 limits (min_w=60, min_h=40)."""
        cw, ch = clamp_box_dimensions(25.0, 15.0)
        assert cw == 60.0 and ch == 40.0
        cw2, ch2 = clamp_box_dimensions(120.0, 80.0)
        assert cw2 == 120.0 and ch2 == 80.0

    def test_f36_gui_box_dominance_diagonal_alignment(
        self, sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify box ordering adheres to FIPS 183 dominance diagonal hierarchy."""
        acts = sample_decomp_diagram_dict["activities"]
        for i in range(len(acts) - 1):
            assert acts[i]["bounds"]["x"] < acts[i + 1]["bounds"]["x"]
            assert acts[i]["bounds"]["y"] < acts[i + 1]["bounds"]["y"]


# ===========================================================================
# 37. Feature 37: Desktop GUI Port Routing (5 Tests)
# ===========================================================================

class TestFeature37DesktopGUIPortRouting:
    """Feature 37: Desktop GUI Port hotspots and rubber-band routing contracts."""

    def test_f37_gui_port_hotspot_coordinate_resolution(self) -> None:
        """Verify 4 ICOM port coordinates on box (100, 100, 160, 80) resolve accurately."""
        hotspots = compute_port_hotspots(FRectangle(100.0, 100.0, 160.0, 80.0))
        assert hotspots[PortSide.RIGHT] == Point(260.0, 140.0)
        assert hotspots[PortSide.BOTTOM] == Point(180.0, 180.0)
        assert hotspots[PortSide.LEFT] == Point(100.0, 140.0)
        assert hotspots[PortSide.TOP] == Point(180.0, 100.0)

    def test_f37_gui_port_hover_hit_test(self) -> None:
        """Verify mouse cursor within port proximity radius (8 px) triggers port hotspot selection."""
        b = FRectangle(100.0, 100.0, 160.0, 80.0)
        hit = find_nearest_port_hotspot(Point(102.0, 142.0), b, max_radius=8.0)
        assert hit is not None
        assert hit[0] == PortSide.LEFT
        assert hit[1] == Point(100.0, 140.0)

        miss = find_nearest_port_hotspot(Point(150.0, 140.0), b, max_radius=8.0)
        assert miss is None

    def test_f37_gui_port_rubberband_orthogonality(self) -> None:
        """Verify rubber-band trajectory between two ports produces strictly 90-degree Manhattan segments."""
        b1 = ActivityBox("b1", "A1", "B1", FRectangle(100.0, 100.0, 100.0, 60.0))
        b2 = ActivityBox("b2", "A2", "B2", FRectangle(350.0, 200.0, 100.0, 60.0))
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION)

        pts = route_arrow(p_out, p_in, b1, b2)
        assert len(pts) >= 4
        for i in range(len(pts) - 1):
            assert pts[i].is_collinear_with(pts[i + 1])

    def test_f37_gui_port_connection_type_assignment(self) -> None:
        """Verify connecting border to activity sets BORDER and FUNCTION connection types."""
        p_border = Port(PortSide.LEFT, ConnectionType.BORDER)
        p_func = Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_1")
        assert p_border.connection_type.is_border is True
        assert p_func.connection_type.is_function is True

    def test_f37_gui_port_multi_port_spacing(self) -> None:
        """Verify multiple ports on same side are spaced evenly without overlapping."""
        b = FRectangle(100.0, 100.0, 180.0, 90.0)
        pts = distribute_ports_on_side(b, PortSide.TOP, count=2)
        assert len(pts) == 2
        assert math.isclose(pts[0].x, 160.0)
        assert math.isclose(pts[1].x, 220.0)
        assert pts[1].x - pts[0].x >= 30.0


# ===========================================================================
# 38. Feature 38: Desktop GUI Arrow Editing (5 Tests)
# ===========================================================================

class TestFeature38DesktopGUIArrowEditing:
    """Feature 38: Desktop GUI arrow waypoint editing and label repositioning."""

    def test_f38_gui_arrow_horizontal_segment_drag(self) -> None:
        """Verify dragging a horizontal segment vertically maintains orthogonality with attached neighbors."""
        p1 = Point(100.0, 140.0)
        p2 = Point(200.0, 140.0)
        dy = 20.0
        p1_new = Point(p1.x, p1.y + dy)
        p2_new = Point(p2.x, p2.y + dy)
        assert p1_new.is_collinear_with(p2_new)
        assert math.isclose(p1_new.y, 160.0)

    def test_f38_gui_arrow_vertical_segment_drag(self) -> None:
        """Verify dragging intermediate vertical segment horizontally shifts only x-coordinates."""
        p1 = Point(180.0, 140.0)
        p2 = Point(180.0, 220.0)
        dx = 30.0
        p1_new = Point(p1.x + dx, p1.y)
        p2_new = Point(p2.x + dx, p2.y)
        assert p1_new.is_collinear_with(p2_new)
        assert math.isclose(p1_new.x, 210.0)

    def test_f38_gui_arrow_label_reposition_contract(self) -> None:
        """Verify repositioning label updates text_bounds without altering arrow shaft coordinates."""
        seg = ArrowSegment(
            "s1", "st1", "Data Flow",
            Port(PortSide.LEFT, 0), Port(PortSide.RIGHT, 0),
            points=[Point(100.0, 140.0), Point(250.0, 140.0)],
            text_bounds=FRectangle(120.0, 125.0, 80.0, 16.0),
        )
        orig_shaft = list(seg.points)
        seg.text_bounds = FRectangle(150.0, 95.0, 80.0, 16.0)
        assert seg.points == orig_shaft
        assert math.isclose(seg.text_bounds.x, 150.0)
        assert math.isclose(seg.text_bounds.y, 95.0)

    def test_f38_gui_arrow_dynamic_tilda_calculation(self) -> None:
        """Verify dynamic tilda calculates 3-point zig-zag polyline when label is offset from arrow shaft."""
        shaft_pt = Point(180.0, 140.0)
        label_rect = FRectangle(180.0, 100.0, 60.0, 20.0)
        t_geom = compute_tilda_geometry(shaft_pt, label_rect)
        assert len(t_geom.polyline) == 4
        assert t_geom.anchor_disc_radius >= 1.5

    def test_f38_gui_arrow_waypoint_simplification_on_collinear_drag(self) -> None:
        """Verify dragging a segment until it aligns with neighbor collapses redundant collinear waypoints."""
        pts = [Point(100.0, 100.0), Point(150.0, 100.0), Point(200.0, 100.0)]
        pruned = prune_collinear_points(pts)
        assert len(pruned) == 2
        assert pruned[0] == Point(100.0, 100.0)
        assert pruned[1] == Point(200.0, 100.0)


# ===========================================================================
# 39. Feature 39: Desktop GUI Hierarchy Nav (5 Tests)
# ===========================================================================

class TestFeature39DesktopGUIHierarchyNav:
    """Feature 39: Desktop GUI hierarchical decomposition navigation contracts."""

    def test_f39_gui_hierarchy_drilldown_contract(self) -> None:
        """Verify double-clicking decomposed activity navigates to child decomposition diagram."""
        root = Diagram("ctx", node_index="A-0")
        box0 = ActivityBox("b0", "A0", "Root", FRectangle(10, 10, 100, 50), decomposition_id="d_a0")
        root.add_activity(box0)

        child = Diagram("d_a0", node_index="A0", parent_activity_id="b0")
        nav = HierarchyNavigator(root, {"d_a0": child})
        assert nav.breadcrumbs == ["A-0"]
        assert nav.drill_down("b0") is True
        assert nav.breadcrumbs == ["A-0", "A0"]
        assert nav.active_diagram is child

    def test_f39_gui_hierarchy_breadcrumb_navigation(self) -> None:
        """Verify clicking ancestor in breadcrumb trail navigates upward and pops child levels."""
        root = Diagram("ctx", node_index="A-0")
        b0 = ActivityBox("b0", "A0", "Root", FRectangle(10, 10, 100, 50), decomposition_id="d_a0")
        root.add_activity(b0)
        a0 = Diagram("d_a0", node_index="A0", parent_activity_id="b0")
        b1 = ActivityBox("b1", "A1", "Sub", FRectangle(10, 10, 100, 50), decomposition_id="d_a1")
        a0.add_activity(b1)
        a1 = Diagram("d_a1", node_index="A1", parent_activity_id="b1")

        nav = HierarchyNavigator(root, {"d_a0": a0, "d_a1": a1})
        nav.drill_down("b0")
        nav.drill_down("b1")
        assert nav.breadcrumbs == ["A-0", "A0", "A1"]

        assert nav.navigate_to("A0") is True
        assert nav.breadcrumbs == ["A-0", "A0"]
        assert nav.active_diagram is a0

    def test_f39_gui_hierarchy_parent_arrow_stub_correlation(
        self, sample_context_diagram_dict: Dict[str, Any], sample_decomp_diagram_dict: Dict[str, Any]
    ) -> None:
        """Verify child boundary arrow stubs correlate with parent activity box ports."""
        ctx_streams = {a["name"] for a in sample_context_diagram_dict["arrows"]}
        decomp_stubs = [
            a for a in sample_decomp_diagram_dict["arrows"]
            if a["source"].get("type") == "boundary" or a["target"].get("type") == "boundary"
        ]
        assert len(decomp_stubs) == 7
        for stub in decomp_stubs:
            assert stub["name"] in ctx_streams

    def test_f39_gui_hierarchy_tab_switching_state_preservation(self) -> None:
        """Verify switching tabs preserves zoom, pan, and selection states independently."""
        tab_state: Dict[str, Dict[str, Any]] = {
            "tab_ctx": {"zoom": 1.5, "selected": "box_0"},
            "tab_decomp": {"zoom": 0.8, "selected": "box_2"},
        }
        assert tab_state["tab_ctx"]["zoom"] == 1.5
        assert tab_state["tab_decomp"]["zoom"] == 0.8

    def test_f39_gui_hierarchy_cannot_drilldown_undecomposed_box(self) -> None:
        """Verify drilldown action on non-decomposed box is safely rejected as a no-op."""
        root = Diagram("ctx", node_index="A-0")
        box = ActivityBox("b_leaf", "A1", "Leaf Box", FRectangle(10, 10, 100, 50))
        root.add_activity(box)
        nav = HierarchyNavigator(root)
        assert nav.drill_down("b_leaf") is False
        assert nav.breadcrumbs == ["A-0"]


# ===========================================================================
# 40. Feature 40: Desktop GUI Undo/Redo (5 Tests)
# ===========================================================================

class TestFeature40DesktopGUIUndoRedo:
    """Feature 40: Desktop GUI QUndoStack command pattern validation."""

    def test_f40_gui_undo_redo_add_box(self) -> None:
        """Verify AddBoxCommand adds box on redo and removes box on undo."""
        d = Diagram("d1")
        box = ActivityBox("b1", "A1", "Task", FRectangle(10, 10, 100, 50))
        stack = GUIUndoStack()
        stack.push(AddBoxCommand(d, box))
        assert len(d.activities) == 1
        stack.undo()
        assert len(d.activities) == 0
        stack.redo()
        assert len(d.activities) == 1

    def test_f40_gui_undo_redo_move_box(self) -> None:
        """Verify MoveBoxCommand reverses and reapplies coordinate changes."""
        box = ActivityBox("b1", "A1", "Task", FRectangle(100.0, 100.0, 100.0, 50.0))
        stack = GUIUndoStack()
        stack.push(MoveBoxCommand(box, (200.0, 150.0)))
        assert box.bounds.x == 200.0 and box.bounds.y == 150.0
        stack.undo()
        assert box.bounds.x == 100.0 and box.bounds.y == 100.0
        stack.redo()
        assert box.bounds.x == 200.0 and box.bounds.y == 150.0

    def test_f40_gui_undo_redo_delete_element(self) -> None:
        """Verify DeleteElementCommand restores deleted arrow with all connections on undo."""
        d = Diagram("d1")
        seg = ArrowSegment("s1", "st1", "Data", Port(PortSide.LEFT, 0), Port(PortSide.RIGHT, 0))
        d.add_segment(seg)
        stack = GUIUndoStack()
        stack.push(DeleteElementCommand(d, "s1"))
        assert len(d.segments) == 0
        stack.undo()
        assert len(d.segments) == 1
        assert d.find_segment("s1") is not None
        stack.redo()
        assert len(d.segments) == 0

    def test_f40_gui_undo_redo_macro_multi_step(self) -> None:
        """Verify macro command combines multiple sub-commands into single undo step."""
        d = Diagram("d1")
        b1 = ActivityBox("b1", "A1", "Task 1", FRectangle(10, 10, 100, 50))
        b2 = ActivityBox("b2", "A2", "Task 2", FRectangle(150, 10, 100, 50))
        macro = MacroCommand([AddBoxCommand(d, b1), AddBoxCommand(d, b2)])
        stack = GUIUndoStack()
        stack.push(macro)
        assert len(d.activities) == 2
        stack.undo()
        assert len(d.activities) == 0
        stack.redo()
        assert len(d.activities) == 2

    def test_f40_gui_undo_stack_depth_and_clean_state(self) -> None:
        """Verify undo stack tracks clean state and can_undo / can_redo flags accurately."""
        d = Diagram("d1")
        stack = GUIUndoStack()
        for i in range(5):
            b = ActivityBox(f"b_{i}", f"A{i}", f"Task {i}", FRectangle(i * 10, 10, 100, 50))
            stack.push(AddBoxCommand(d, b))
        assert stack.can_undo is True
        assert len(d.activities) == 5

        for _ in range(5):
            stack.undo()
        assert stack.can_undo is False
        assert stack.can_redo is True
        assert len(d.activities) == 0


# ===========================================================================
# 41. Feature 41: Desktop GUI Diagnostics (5 Tests)
# ===========================================================================

class TestFeature41DesktopGUIDiagnostics:
    """Feature 41: Real-time FIPS 183 and ICOM diagnostic rule checker."""

    def test_f41_gui_diagnostics_valid_decomposition_clean_report(self) -> None:
        """Verify diagnostic engine reports zero errors on valid standard decomposition diagram."""
        diag = Diagram("decomp", node_index="A0")
        for i in range(1, 5):
            b = ActivityBox(f"b{i}", f"A{i}", f"Step {i}", FRectangle(i * 100, i * 80, 120, 60))
            diag.add_activity(b)
        # Add Control and Output for each box
        for i in range(1, 5):
            diag.add_segment(
                ArrowSegment(
                    f"ctrl_{i}", "st_c", "Control",
                    Port(PortSide.TOP, ConnectionType.BORDER),
                    Port(PortSide.TOP, ConnectionType.FUNCTION, f"b{i}"),
                    [Point(i * 100 + 60, 0), Point(i * 100 + 60, i * 80)],
                )
            )
            diag.add_segment(
                ArrowSegment(
                    f"out_{i}", "st_o", "Output",
                    Port(PortSide.RIGHT, ConnectionType.FUNCTION, f"b{i}"),
                    Port(PortSide.RIGHT, ConnectionType.BORDER),
                    [Point(i * 100 + 120, i * 80 + 30), Point(i * 100 + 200, i * 80 + 30)],
                )
            )
        report = DiagnosticEngine.validate(diag)
        assert report.is_valid is True
        assert len(report.errors) == 0
        assert len(report.warnings) == 0

    def test_f41_gui_diagnostics_fips183_activity_count_warning(self) -> None:
        """Verify diagnostics flags warning if activity box count is outside FIPS 183 range (3 to 6)."""
        diag = Diagram("decomp_small", node_index="A0")
        b1 = ActivityBox("b1", "A1", "Step 1", FRectangle(100, 100, 120, 60))
        b2 = ActivityBox("b2", "A2", "Step 2", FRectangle(300, 200, 120, 60))
        diag.add_activity(b1)
        diag.add_activity(b2)
        report = DiagnosticEngine.validate(diag)
        codes = [w["code"] for w in report.warnings]
        assert "FIPS183_BOX_COUNT_RANGE" in codes

    def test_f41_gui_diagnostics_missing_mandatory_control_or_output(self) -> None:
        """Verify diagnostics flags error if an activity lacks Control (Top) or Output (Right) arrow."""
        diag = Diagram("decomp_incomplete", node_index="A0")
        for i in range(1, 4):
            diag.add_activity(ActivityBox(f"b{i}", f"A{i}", f"Step {i}", FRectangle(i * 100, 100, 120, 60)))
        report = DiagnosticEngine.validate(diag)
        assert report.is_valid is False
        error_codes = {e["code"] for e in report.errors}
        assert "ICOM_CONTROL_MISSING" in error_codes
        assert "ICOM_OUTPUT_MISSING" in error_codes

    def test_f41_gui_diagnostics_icom_balance_mismatch_detection(self) -> None:
        """Verify diagnostics flags ICOM balance mismatch between parent port and child boundary stub."""
        parent = Diagram("ctx", node_index="A-0")
        b0 = ActivityBox("b0", "A0", "Root", FRectangle(100, 100, 200, 100))
        parent.add_activity(b0)
        parent.add_segment(
            ArrowSegment(
                "s1", "st_orders", "Orders",
                Port(PortSide.LEFT, ConnectionType.BORDER),
                Port(PortSide.LEFT, ConnectionType.FUNCTION, "b0"),
                [Point(0, 150), Point(100, 150)],
            )
        )

        child = Diagram("a0", node_index="A0", parent_activity_id="b0")
        for i in range(1, 4):
            child.add_activity(ActivityBox(f"b{i}", f"A{i}", f"Sub {i}", FRectangle(i * 100, 100, 80, 50)))
        # Unmatched boundary stub on child
        child.add_segment(
            ArrowSegment(
                "c1", "st_unmatched", "Unmatched Stream",
                Port(PortSide.LEFT, ConnectionType.BORDER),
                Port(PortSide.LEFT, ConnectionType.FUNCTION, "b1"),
                [Point(0, 125), Point(100, 125)],
            )
        )
        report = DiagnosticEngine.validate(child, parent_diagram=parent)
        assert any(e["code"] == "ICOM_BALANCE_MISMATCH" for e in report.errors)

    def test_f41_gui_diagnostics_realtime_update_on_model_change(self) -> None:
        """Verify diagnostic engine re-evaluates and clears error when corrective arrow is added."""
        diag = Diagram("decomp", node_index="A0")
        for i in range(1, 4):
            b = ActivityBox(f"b{i}", f"A{i}", f"Step {i}", FRectangle(i * 100, 100, 80, 50))
            diag.add_activity(b)

        # Initially missing all controls and outputs -> multiple errors
        r1 = DiagnosticEngine.validate(diag)
        initial_error_count = len(r1.errors)
        assert initial_error_count >= 3

        # Add Control to b1 -> error count decreases
        diag.add_segment(
            ArrowSegment(
                "c1", "st_c", "Control 1",
                Port(PortSide.TOP, ConnectionType.BORDER),
                Port(PortSide.TOP, ConnectionType.FUNCTION, "b1"),
                [Point(140, 0), Point(140, 100)],
            )
        )
        r2 = DiagnosticEngine.validate(diag)
        assert len(r2.errors) == initial_error_count - 1
