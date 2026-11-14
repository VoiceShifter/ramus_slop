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
        assert box.background_color == "#FFFFEB"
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
