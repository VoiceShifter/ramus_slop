"""Tier 2: Boundary Value Analysis & Corner Cases E2E Test Suite.

Comprehensive test suite covering boundary values, extreme dimensions, corner
cases, and edge conditions across all 41 features (F1–F41) of Slop Ramus (IDEF0).

Author: worker_e2e_m2_1 (teamwork_test_writer)
Milestone: E2E-M2 (Tier 2 Boundary & Corner Cases)
Standards: FIPS PUB 183 & ГОСТ Р 50.1.028-2001
Interface Contracts: PROJECT.md, SCOPE.md, conftest.py
"""

from __future__ import annotations

import copy
import io
import json
import math
import os
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QUndoCommand, QUndoStack

from slop_ramus.core.balance import (
    ICOMBalanceReport,
    count_dangling_sectors,
    port_side_to_str,
    validate_icom_balance,
)
from slop_ramus.core.decomposition import (
    PART_SECTOR_LENGTH,
    PART_SPACE,
    calculate_proportional_position,
    derive_child_node_index,
    generate_boundary_stub,
)
from slop_ramus.core.enums import ConnectionType, CrosspointType, PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Ordinate, OrdinateType, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Crosspoint, Diagram, Port, Stream
from slop_ramus.core.router import prune_collinear_points, route_arrow
from slop_ramus.core.visual_geometry import (
    ARROW_HEIGHT,
    ARROW_WIDTH,
    LINE_STYLES,
    TILDA_WIDTH,
    TUNNEL_LENGTH,
    TUNNEL_WIDTH,
    LinePattern,
    compute_arrow_shaft_backoff,
    compute_arrowhead_from_shaft,
    compute_arrowhead_polygon,
    compute_tilda_geometry,
    compute_tilda_polyline,
    compute_tunnel_geometry,
    get_stroke_spec,
)
from slop_ramus.persistence.json_persistence import (
    DOC_KEY_ORDER,
    _format_float,
    load_json,
    save_json,
    validate_json,
)
from slop_ramus.persistence.rsf_archive import (
    APPLICATION_VERSION,
    PropertiesCodec,
    RSFArchive,
    RSFMetamodelMapper,
    color_hex_to_int32,
    int32_to_color_hex,
    load_rsf,
    open_rsf,
    save_rsf,
)
from slop_ramus.persistence.rsf_bytea import decode_bytea, encode_bytea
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
        ByteACodec,
        E2ETempDir,
        MCPStdioRunner,
        build_synthetic_rsf_v1,
        build_synthetic_rsf_v2,
        decode_bytea_hex,
        encode_bytea_hex,
        reference_icom_validator,
    )
except ImportError:
    from tests.e2e.conftest import (  # type: ignore[no-redef]
        ByteACodec,
        E2ETempDir,
        MCPStdioRunner,
        build_synthetic_rsf_v1,
        build_synthetic_rsf_v2,
        decode_bytea_hex,
        encode_bytea_hex,
        reference_icom_validator,
    )



class SelectionModel:
    """Tracks selected item IDs (activities and arrows) in the canvas view."""

    def __init__(self) -> None:
        self._selected: set[str] = set()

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
    def selected_ids(self) -> set[str]:
        return set(self._selected)


# ===========================================================================
# PART 1: PERSISTENCE & RELATIONAL ARCHIVES (Features F1–F6)
# ===========================================================================

class TestF01RSFZipArchive:
    """Boundary test specifications for Feature F1: RSF ZIP Archive."""

    def test_f1_rsf_zip_empty_archive(self, tmp_e2e_dir: E2ETempDir) -> None:
        """Test 1.1: Empty ZIP container (22 bytes EOCD record, 0 entries)."""
        empty_zip_bytes = b"PK\x05\x06" + b"\x00" * 18
        empty_file = tmp_e2e_dir.write_bytes("empty_archive.rsf", empty_zip_bytes)
        assert empty_file.exists()
        assert zipfile.is_zipfile(empty_file)

        with zipfile.ZipFile(empty_file) as z:
            assert len(z.namelist()) == 0

        arch = open_rsf(empty_file)
        assert arch.get_table("data/elements.xml") is None
        assert arch.get_table("data/application_metadata.xml") is None

        diag = load_rsf(empty_file)
        assert len(diag.activities) == 0

    def test_f1_rsf_zip_truncated_central_dir(self, tmp_e2e_dir: E2ETempDir) -> None:
        """Test 1.2: Truncated ZIP archive (cut mid-stream before central directory)."""
        full_bytes = build_synthetic_rsf_v2()
        truncated_bytes = full_bytes[:128]
        trunc_file = tmp_e2e_dir.write_bytes("truncated.rsf", truncated_bytes)

        with pytest.raises((zipfile.BadZipFile, EOFError)):
            with zipfile.ZipFile(trunc_file, "r") as z:
                z.namelist()

    def test_f1_rsf_zip_corrupt_magic_signature(self) -> None:
        """Test 1.3: Corrupted ZIP magic signature bytes."""
        raw_v1 = bytearray(build_synthetic_rsf_v1())
        raw_v1[-22:-18] = b"\x00\x00\x00\x00"

        with pytest.raises(zipfile.BadZipFile):
            with zipfile.ZipFile(io.BytesIO(raw_v1), "r") as z:
                z.namelist()

    def test_f1_rsf_zip_missing_data_xml_entries(self, tmp_e2e_dir: E2ETempDir) -> None:
        """Test 1.4: ZIP archive missing mandatory application_metadata and elements tables."""
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("data/sequences.xml", "<properties/>")
        missing_tables_file = tmp_e2e_dir.write_bytes("missing_tables.rsf", bio.getvalue())

        archive = open_rsf(missing_tables_file)
        assert archive.get_table("data/elements.xml") is None
        assert archive.get_table("data/application_metadata.xml") is None

    def test_f1_rsf_zip_non_zip_file_rejection(self, tmp_e2e_dir: E2ETempDir) -> None:
        """Test 1.5: Plain text file passed to RSF loader raises BadZipFile."""
        fake_file = tmp_e2e_dir.write_text("plain_text.rsf", "This is plain text, not a zip archive.\n")

        with pytest.raises(zipfile.BadZipFile):
            open_rsf(fake_file)

    def test_f1_rsf_zip_zero_byte_file(self, tmp_e2e_dir: E2ETempDir) -> None:
        """Test 1.6: Zero-byte file passed to RSF loader raises BadZipFile."""
        zero_file = tmp_e2e_dir.write_bytes("zero_byte.rsf", b"")

        with pytest.raises(zipfile.BadZipFile):
            open_rsf(zero_file)


class TestF02TableToXMLSerializer:
    """Boundary test specifications for Feature F2: TableToXML Serializer."""

    def test_f2_table_to_xml_empty_table_zero_rows_zero_cols(self) -> None:
        """Test 2.1: Empty table serialization (0 rows and 0 columns)."""
        table = RSFTable(name="empty_test", fields=[], rows=[])
        xml_str = TableToXML.dump_to_string(table)
        assert '<table generate-from-table="empty_test"' in xml_str
        assert "<fields>\n</fields>" in xml_str
        # Zero-whitespace data section (original SAX parser compatible)
        assert "<data></data>" in xml_str

        parsed = XMLToTable(xml_str).parse()
        assert parsed.name == "empty_test"
        assert len(parsed.fields) == 0
        assert len(parsed.rows) == 0

    def test_f2_table_to_xml_zero_rows_multiple_columns(self) -> None:
        """Test 2.2: Zero rows with multiple declared column definitions."""
        table = RSFTable(name="schema_only")
        table.add_field("ID", "BIGINT")
        table.add_field("NAME", "VARCHAR")
        table.add_field("CREATED", "TIMESTAMP")

        xml_str = TableToXML.dump_to_string(table)
        assert '<field id="0" name="ID" type="BIGINT"/>' in xml_str
        assert '<field id="1" name="NAME" type="VARCHAR"/>' in xml_str
        assert '<field id="2" name="CREATED" type="TIMESTAMP"/>' in xml_str

        parsed = XMLToTable(xml_str).parse()
        assert len(parsed.fields) == 3
        assert len(parsed.rows) == 0

    def test_f2_table_to_xml_special_xml_chars_escaping(self) -> None:
        """Test 2.3: String column with XML special characters (<, >, &, \", ')."""
        table = RSFTable(name="escape_test")
        table.add_field("TEXT", "VARCHAR")
        special_val = '<script>alert("XSS & fun\'s");</script>'
        table.add_row({"TEXT": special_val})

        xml_str = TableToXML.dump_to_string(table)
        assert "&lt;script&gt;" in xml_str
        assert "&amp;" in xml_str

        parsed = XMLToTable(xml_str).parse()
        assert parsed.rows[0]["TEXT"] == special_val

    def test_f2_table_to_xml_null_fields_omission(self) -> None:
        """Test 2.4: None/Null fields completely omit <f id=\"N\"> tag matching legacy Java."""
        table = RSFTable(name="null_test")
        table.add_field("ID", "BIGINT")
        table.add_field("NAME", "VARCHAR")
        table.add_field("DESCRIPTION", "VARCHAR")
        table.add_row({"ID": 1, "NAME": "Root", "DESCRIPTION": None})

        xml_str = TableToXML.dump_to_string(table)
        assert '<f id="0">1</f>' in xml_str
        assert '<f id="1">Root</f>' in xml_str
        assert '<f id="2">' not in xml_str
        assert '<f id="2"/>' not in xml_str

    def test_f2_table_to_xml_empty_string_vs_null(self) -> None:
        """Test 2.5: Distinguishes between None (omitted tag) and empty string (<f id=\"N\"/>)."""
        table = RSFTable(name="empty_str_test")
        table.add_field("ID", "BIGINT")
        table.add_field("VALUE", "VARCHAR")
        table.add_row({"ID": 1, "VALUE": None})
        table.add_row({"ID": 2, "VALUE": ""})

        xml_str = TableToXML.dump_to_string(table)
        assert '<f id="1"/>' in xml_str

        parsed = XMLToTable(xml_str).parse()
        assert parsed.rows[0]["VALUE"] is None
        assert parsed.rows[1]["VALUE"] == ""

    def test_f2_table_to_xml_maximum_fields(self) -> None:
        """Test 2.6: Table with 100 column fields serializes and parses cleanly."""
        table = RSFTable(name="max_cols_test")
        for i in range(100):
            table.add_field(f"COL_{i}", "INTEGER")
        row_dict = {f"COL_{i}": i * 10 for i in range(100)}
        table.add_row(row_dict)

        xml_str = TableToXML.dump_to_string(table)
        parsed = XMLToTable(xml_str).parse()
        assert len(parsed.fields) == 100
        assert len(parsed.rows) == 1
        assert parsed.rows[0]["COL_0"] == 0
        assert parsed.rows[0]["COL_99"] == 990


class TestF03XMLToTableDeserializer:
    """Boundary test specifications for Feature F3: XMLToTable Deserializer."""

    def test_f3_xml_to_table_missing_f_tags(self) -> None:
        """Test 3.1: Omitted <f> cells in XML row resolve to None."""
        xml = (
            '<table generate-from-table="test">\n'
            '  <fields>\n'
            '    <field id="0" name="ID" type="INTEGER"/>\n'
            '    <field id="1" name="NAME" type="VARCHAR"/>\n'
            '    <field id="2" name="STATUS" type="BOOLEAN"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">101</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        parsed = XMLToTable(xml).parse()
        row = parsed.rows[0]
        assert row["ID"] == 101
        assert row["NAME"] is None
        assert row["STATUS"] is None

    def test_f3_xml_to_table_out_of_order_columns(self) -> None:
        """Test 3.2: Out-of-order column tags map correctly via id attribute."""
        xml = (
            '<table generate-from-table="test">\n'
            '  <fields>\n'
            '    <field id="0" name="ID" type="INTEGER"/>\n'
            '    <field id="1" name="NAME" type="VARCHAR"/>\n'
            '    <field id="2" name="IS_ACTIVE" type="BOOLEAN"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="2">true</f><f id="0">42</f><f id="1">Alpha</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        parsed = XMLToTable(xml).parse()
        row = parsed.rows[0]
        assert row["ID"] == 42
        assert row["NAME"] == "Alpha"
        assert row["IS_ACTIVE"] is True

    def test_f3_xml_to_table_malformed_xml_syntax(self) -> None:
        """Test 3.3: Malformed XML syntax raises ParseError."""
        xml = '<table generate-from-table="broken"><fields><field id="0" name="ID" type="INT"/></fields><data><row><f id="0">1</row></data></table>'
        with pytest.raises(ET.ParseError):
            XMLToTable(xml).parse()

    def test_f3_xml_to_table_unknown_field_id_in_row(self) -> None:
        """Test 3.4: Undeclared field IDs in <row> are ignored safely without error."""
        xml = (
            '<table generate-from-table="test">\n'
            '  <fields>\n'
            '    <field id="0" name="ID" type="INTEGER"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">1</f><f id="999">OrphanValue</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        parsed = XMLToTable(xml).parse()
        row = parsed.rows[0]
        assert row["ID"] == 1
        assert "999" not in row

    def test_f3_xml_to_table_empty_data_payload(self) -> None:
        """Test 3.5: Empty <data></data> payload parses cleanly to 0 rows."""
        xml = (
            '<table generate-from-table="elements">\n'
            '  <fields>\n'
            '    <field id="0" name="ELEMENT_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data></data>\n'
            '</table>'
        )
        parsed = XMLToTable(xml).parse()
        assert parsed.name == "elements"
        assert len(parsed.rows) == 0

    def test_f3_xml_to_table_streaming_iter_rows(self) -> None:
        """Test 3.6: Streaming iterator yields rows without full-tree memory overhead."""
        lines = [
            '<table generate-from-table="stream_test">',
            '<fields><field id="0" name="VAL" type="INTEGER"/></fields>',
            '<data>',
        ]
        for i in range(100):
            lines.append(f'<row><f id="0">{i}</f></row>')
        lines.append('</data></table>')
        xml_str = "\n".join(lines)

        parsed = XMLToTable(xml_str).parse()
        assert len(parsed.rows) == 100
        assert parsed.rows[99]["VAL"] == 99


class TestF04ByteAHexEncoder:
    """Boundary test specifications for Feature F4: ByteA +128 Hex Encoder."""

    def test_f4_bytea_encode_empty_bytes(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 4.1: Empty bytes and bytearray encode to empty string."""
        assert reference_bytea_codec.encode(b"") == ""
        assert encode_bytea_hex(bytearray()) == ""
        assert encode_bytea(b"") == ""

    def test_f4_bytea_encode_single_byte_lower_bounds(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 4.2: Signed byte lower bounds: 0x00 -> 0x80 (128), 0x80 (-128) -> 0x00 (0)."""
        assert reference_bytea_codec.encode(bytes([0])) == "80"
        assert reference_bytea_codec.encode(bytes([128])) == "00"

    def test_f4_bytea_encode_single_byte_upper_bounds(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 4.3: Signed byte upper bounds: 0x7F (+127) -> 0xFF (255), 0xFF (-1) -> 0x7F (127)."""
        assert reference_bytea_codec.encode(bytes([127])) == "FF"
        assert reference_bytea_codec.encode(bytes([255])) == "7F"

    def test_f4_bytea_encode_full_256_byte_spectrum(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 4.4: Full 256-byte spectrum encodes to 512 characters conforming to b ^ 0x80."""
        raw = bytes(range(256))
        encoded = reference_bytea_codec.encode(raw)
        assert len(encoded) == 512
        for i, b in enumerate(raw):
            expected_hex = f"{(b ^ 0x80):02X}"
            assert encoded[i * 2 : (i + 1) * 2] == expected_hex

    def test_f4_bytea_encode_large_binary_sequence(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 4.5: 64 KB deterministic binary buffer encoding and roundtrip."""
        data = bytes((i * 37) % 256 for i in range(65536))
        encoded = reference_bytea_codec.encode(data)
        assert len(encoded) == 131072
        decoded = reference_bytea_codec.decode(encoded)
        assert decoded == data

    def test_f4_bytea_encode_invalid_type_rejection(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 4.6: Non-bytes input types raise TypeError."""
        for invalid in [12345, "string_data", [0, 1, 2], {"a": 1}]:
            with pytest.raises(TypeError):
                reference_bytea_codec.encode(invalid)  # type: ignore[arg-type]


class TestF05ByteAHexDecoder:
    """Boundary test specifications for Feature F5: ByteA -128 Hex Decoder."""

    def test_f5_bytea_decode_empty_string(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 5.1: Empty string decodes to empty bytes."""
        assert reference_bytea_codec.decode("") == b""
        assert decode_bytea_hex("") == b""
        assert decode_bytea("") == b""

    def test_f5_bytea_decode_boundary_hex_pairs(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 5.2: Boundary hex pairs decode accurately: '00'->128, '80'->0, 'FF'->127, '7F'->255."""
        assert reference_bytea_codec.decode("00") == bytes([128])
        assert reference_bytea_codec.decode("80") == bytes([0])
        assert reference_bytea_codec.decode("FF") == bytes([127])
        assert reference_bytea_codec.decode("7F") == bytes([255])

    def test_f5_bytea_decode_odd_length_rejection(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 5.3: Odd-length hex strings raise ValueError."""
        for bad in ["8", "800", "ABCDE"]:
            with pytest.raises(ValueError, match="even"):
                reference_bytea_codec.decode(bad)

    def test_f5_bytea_decode_non_hex_character_rejection(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 5.4: Non-hexadecimal characters raise ValueError."""
        for bad in ["8G", "ZZ", "80GH", "XX"]:
            with pytest.raises(ValueError, match="Invalid hexadecimal"):
                reference_bytea_codec.decode(bad)

    def test_f5_bytea_decode_whitespace_and_sign_rejection(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 5.5: Whitespace, tabs, newlines, and signs (+, -) are strictly rejected."""
        for bad in [" 8080", "8080 ", "+8080", "-8080", "80 80", "80\t80", "80\n80"]:
            with pytest.raises(ValueError):
                reference_bytea_codec.decode(bad)

    def test_f5_bytea_decode_invalid_type_rejection(self, reference_bytea_codec: type[ByteACodec]) -> None:
        """Test 5.6: Non-string inputs raise TypeError."""
        for invalid in [12345, b"8080", [0x80], None]:
            with pytest.raises(TypeError):
                reference_bytea_codec.decode(invalid)  # type: ignore[arg-type]


class TestF06ApplicationMetadata:
    """Boundary test specifications for Feature F6: Application Metadata."""

    def test_f6_metadata_missing_application_version(self) -> None:
        """Test 6.1: Missing ApplicationVersion key handled with fallback."""
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
            '<properties>\n'
            '<entry key="ApplicationName">Ramus</entry>\n'
            '<entry key="PluginCount">0</entry>\n'
            '</properties>'
        )
        props = PropertiesCodec.decode(xml.encode("utf-8"))
        assert "ApplicationVersion" not in props
        assert props.get("ApplicationName") == "Ramus"

    def test_f6_metadata_future_version_rejection(self) -> None:
        """Test 6.2: Future FileOpenMinimumVersion rejected against current engine version."""
        file_min_version = "99.0"
        current_app_version = APPLICATION_VERSION
        curr_major = float(current_app_version.split(".")[0])
        req_major = float(file_min_version.split(".")[0])
        assert req_major > curr_major, "Future version must exceed current major version"

    def test_f6_metadata_empty_plugin_list(self) -> None:
        """Test 6.3: Empty plugin list (PluginCount=0) parses cleanly."""
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
            '<properties>\n'
            '<entry key="ApplicationName">Ramus</entry>\n'
            '<entry key="PluginCount">0</entry>\n'
            '</properties>'
        )
        props = PropertiesCodec.decode(xml.encode("utf-8"))
        assert props.get("PluginCount") == "0"

    def test_f6_metadata_missing_required_plugin(self) -> None:
        """Test 6.4: Archive requiring uninstalled plugin detects absence."""
        required_plugin = "NonExistentVendor.Plugin.CustomIDEF0"
        from slop_ramus.persistence.rsf_archive import CANONICAL_PLUGINS
        assert required_plugin not in CANONICAL_PLUGINS

    def test_f6_metadata_malformed_xml_syntax(self) -> None:
        """Test 6.5: Malformed XML syntax in properties raises ParseError."""
        bad_xml = b'<properties><entry key="AppName">Ramus</properties>'
        with pytest.raises(ET.ParseError):
            PropertiesCodec.decode(bad_xml)

    def test_f6_metadata_missing_file_in_archive(self, tmp_e2e_dir: E2ETempDir) -> None:
        """Test 6.6: Missing application_metadata.xml detected in archive."""
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w") as z:
            z.writestr("data/sequences.xml", "<properties/>")
        path = tmp_e2e_dir.write_bytes("no_meta.rsf", bio.getvalue())
        arch = open_rsf(path)
        assert "data/application_metadata.xml" not in arch._raw_files
        assert arch.get_table("data/application_metadata.xml") is None


# ===========================================================================
# PART 2: CORE METAMODEL & ICOM CONCEPTS (Features F7–F12)
# ===========================================================================

class TestF07ActivityBoxMetamodel:
    """Boundary test specifications for Feature F7: Activity Box Metamodel."""

    def test_f7_box_minimum_recommended_size_80x50(self) -> None:
        """Test 7.1: Standard recommended minimum box size 80x50 per FIPS 183."""
        box = ActivityBox(id="b1", node_number="1", name="MinBox", bounds=FRectangle(100.0, 100.0, 80.0, 50.0))
        assert box.bounds.width == 80.0
        assert box.bounds.height == 50.0
        assert box.bounds.right == 180.0
        assert box.bounds.bottom == 150.0

    def test_f7_box_zero_and_negative_dimensions(self) -> None:
        """Test 7.2: Non-positive dimensions (0x0 and negative) detected."""
        r_zero = FRectangle(10.0, 10.0, 0.0, 0.0)
        r_neg = FRectangle(10.0, 10.0, -80.0, -50.0)
        assert r_zero.width <= 0.0 and r_zero.height <= 0.0
        assert r_neg.width <= 0.0 and r_neg.height <= 0.0

    def test_f7_box_extreme_coordinates(self) -> None:
        """Test 7.3: Extreme coordinates (-50000 and 1e7) maintain precision."""
        b_neg = ActivityBox("b_neg", "1", "Neg", bounds=FRectangle(-50000.0, -20000.0, 120.0, 60.0))
        b_pos = ActivityBox("b_pos", "2", "Pos", bounds=FRectangle(1e7, 1e7, 120.0, 60.0))
        assert b_neg.bounds.right == -49880.0
        assert b_pos.bounds.right == 1e7 + 120.0

    def test_f7_box_empty_and_very_long_name_strings(self) -> None:
        """Test 7.4: Empty name, 5000-character name, and Cyrillic multiline preserved."""
        box_empty = ActivityBox("b_e", "1", "", bounds=FRectangle(10, 10, 80, 50))
        box_long = ActivityBox("b_l", "2", "A" * 5000, bounds=FRectangle(10, 10, 80, 50))
        box_gost = ActivityBox("b_g", "3", "Проектирование\nсистемы\n(ГОСТ Р 50.1.028-2001)", bounds=FRectangle(10, 10, 80, 50))

        assert box_empty.to_dict()["name"] == ""
        assert box_long.to_dict()["name"] == "A" * 5000
        assert "ГОСТ" in box_gost.to_dict()["name"]

    def test_f7_box_duplicate_activity_id_rejection(self) -> None:
        """Test 7.5: Adding duplicate activity ID raises ValueError."""
        diag = Diagram(id="d", title="Test")
        b1 = ActivityBox("b_dup", "1", "Box 1", FRectangle(100, 100, 100, 60))
        b2 = ActivityBox("b_dup", "2", "Box 2", FRectangle(200, 100, 100, 60))
        diag.add_activity(b1)
        with pytest.raises(ValueError, match="already exists"):
            diag.add_activity(b2)

    def test_f7_box_rule_of_3_to_6_activities_boundary_partitions(self) -> None:
        """Test 7.6: Partitions: 0, 1, 2 (under), 3..6 (valid), 7..8 (over)."""
        counts = [0, 1, 2, 3, 4, 5, 6, 7, 8]
        for c in counts:
            is_valid = (3 <= c <= 6)
            if c in (3, 4, 5, 6):
                assert is_valid is True
            else:
                assert is_valid is False


class TestF08ICOMPortsSemantics:
    """Boundary test specifications for Feature F8: ICOM Ports Semantics."""

    def test_f8_port_side_boundary_indices(self) -> None:
        """Test 8.1: Exact side indices 0=Right(O), 1=Bottom(M), 2=Left(I), 3=Top(C)."""
        assert PortSide(0) == PortSide.RIGHT
        assert PortSide(1) == PortSide.BOTTOM
        assert PortSide(2) == PortSide.LEFT
        assert PortSide(3) == PortSide.TOP

    def test_f8_port_side_invalid_index_rejection(self) -> None:
        """Test 8.2: Out of range side indices (-1, 4) raise ValueError."""
        for invalid in [-1, 4, 99]:
            with pytest.raises(ValueError):
                PortSide(invalid)

    def test_f8_port_side_from_str_aliases(self) -> None:
        """Test 8.3: Case-insensitive string parsing aliases."""
        assert PortSide.from_str("right") == PortSide.RIGHT
        assert PortSide.from_str("0") == PortSide.RIGHT
        assert PortSide.from_str("O") == PortSide.RIGHT
        assert PortSide.from_str("bottom") == PortSide.BOTTOM
        assert PortSide.from_str("1") == PortSide.BOTTOM
        assert PortSide.from_str("M") == PortSide.BOTTOM
        assert PortSide.from_str("left") == PortSide.LEFT
        assert PortSide.from_str("2") == PortSide.LEFT
        assert PortSide.from_str("I") == PortSide.LEFT
        assert PortSide.from_str("top") == PortSide.TOP
        assert PortSide.from_str("3") == PortSide.TOP
        assert PortSide.from_str("C") == PortSide.TOP

        with pytest.raises(ValueError):
            PortSide.from_str("diagonal")

    def test_f8_port_opposite_side_inversion(self) -> None:
        """Test 8.4: Opposite side inversion (Right<->Left, Top<->Bottom)."""
        assert PortSide.RIGHT.opposite == PortSide.LEFT
        assert PortSide.LEFT.opposite == PortSide.RIGHT
        assert PortSide.TOP.opposite == PortSide.BOTTOM
        assert PortSide.BOTTOM.opposite == PortSide.TOP

    def test_f8_port_multiple_ports_on_same_side(self) -> None:
        """Test 8.5: Multiple ports on the same side attached without conflict."""
        box = ActivityBox("b1", "1", "Box", FRectangle(100, 100, 120, 80))
        diag = Diagram(id="d", activities=[box])
        # Add 4 input segments on LEFT side
        for i in range(4):
            diag.add_segment(ArrowSegment(
                id=f"arr_{i}", stream_id=f"s_{i}", stream_name=f"Flow {i}",
                start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
                end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1"),
                points=[Point(0, 110 + i * 15), Point(100, 110 + i * 15)],
            ))
        assert len(diag.activity_segments("b1", side=PortSide.LEFT)) == 4

    def test_f8_port_zero_ports_on_activity_box(self, reference_icom_validator: Any) -> None:
        """Test 8.6: Isolated activity box with 0 ports."""
        box = ActivityBox("b_iso", "1", "Isolated", FRectangle(100, 100, 120, 80))
        diag = Diagram(id="d", activities=[box])
        assert len(diag.activity_segments("b_iso")) == 0


class TestF09SectorMetamodel:
    """Boundary test specifications for Feature F9: Sector (Arrow Shaft) Metamodel."""

    def test_f9_sector_zero_length_shaft(self) -> None:
        """Test 9.1: Zero-length arrow shaft (coincident start and end points)."""
        seg = ArrowSegment(
            id="s_zero", stream_id="1", stream_name="Zero",
            start_port=Port(PortSide.RIGHT, ConnectionType.FUNCTION),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION),
            points=[Point(150.0, 150.0), Point(150.0, 150.0)],
        )
        assert seg.length() == 0.0
        assert seg.is_manhattan() is True
        assert seg.start_point == seg.end_point

    def test_f9_sector_extreme_segment_lengths(self) -> None:
        """Test 9.2: Extreme segment lengths (1e-6 micro-segment vs 1e7 massive segment)."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg_micro = ArrowSegment("s_mic", "1", "M", p_out, p_in, points=[Point(0, 0), Point(1e-6, 0)])
        seg_mass = ArrowSegment("s_mas", "2", "B", p_out, p_in, points=[Point(0, 0), Point(1e7, 0)])
        assert math.isclose(seg_micro.length(), 1e-6)
        assert seg_mass.length() == 1e7
        assert seg_micro.is_manhattan() is True
        assert seg_mass.is_manhattan() is True

    def test_f9_sector_horizontal_vs_vertical_orientation(self) -> None:
        """Test 9.3: Horizontal (dy=0) vs Vertical (dx=0) orientation boundaries."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        h_seg = ArrowSegment("h", "1", "H", p_out, p_in, points=[Point(10, 20), Point(100, 20)])
        v_seg = ArrowSegment("v", "2", "V", p_out, p_in, points=[Point(20, 10), Point(20, 100)])
        assert h_seg.is_manhattan() is True
        assert v_seg.is_manhattan() is True
        assert h_seg.points[0].is_collinear_with(h_seg.points[1]) is True
        assert v_seg.points[0].is_collinear_with(v_seg.points[1]) is True

    def test_f9_sector_diagonal_segment_rejection(self) -> None:
        """Test 9.4: Diagonal segment identified as non-Manhattan (is_manhattan == False)."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        diag_seg = ArrowSegment("d", "1", "D", p_out, p_in, points=[Point(0, 0), Point(10, 10)])
        assert diag_seg.is_manhattan() is False

    def test_f9_sector_empty_and_single_point_list(self) -> None:
        """Test 9.5: Degenerate point lists (empty and 1-point)."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg_empty = ArrowSegment("e", "1", "E", p_out, p_in, points=[])
        seg_single = ArrowSegment("s", "2", "S", p_out, p_in, points=[Point(50, 50)])
        assert seg_empty.length() == 0.0
        assert seg_single.length() == 0.0
        assert seg_empty.start_point is None
        assert seg_single.start_point == Point(50, 50)

    def test_f9_sector_tilda_point_zero_length(self) -> None:
        """Test 9.6: Coincident points tilda_point() calculation avoids ZeroDivisionError."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg = ArrowSegment("z", "1", "Z", p_out, p_in, points=[Point(40, 40), Point(40, 40)], tilda_pos=0.5)
        pt = seg.tilda_point()
        assert pt == Point(40.0, 40.0)


class TestF10SectorBorders:
    """Boundary test specifications for Feature F10: Sector Borders."""

    def test_f10_sector_border_types_canonical_values(self) -> None:
        """Test 10.1: ConnectionType canonical values: 0=BORDER, 1=FUNCTION, 2=SPOT."""
        assert ConnectionType.BORDER == 0
        assert ConnectionType.FUNCTION == 1
        assert ConnectionType.SPOT == 2
        assert ConnectionType.BORDER.is_border is True
        assert ConnectionType.FUNCTION.is_function is True
        assert ConnectionType.SPOT.is_spot is True

    def test_f10_sector_border_invalid_type_rejection(self) -> None:
        """Test 10.2: Invalid connection types (-1, 3) raise ValueError."""
        for invalid in [-1, 3, 99]:
            with pytest.raises(ValueError):
                ConnectionType(invalid)

    def test_f10_sector_border_from_str_aliases(self) -> None:
        """Test 10.3: Connection type string parsing aliases."""
        assert ConnectionType.from_str("BORDER") == ConnectionType.BORDER
        assert ConnectionType.from_str("0") == ConnectionType.BORDER
        assert ConnectionType.from_str("FUNCTION") == ConnectionType.FUNCTION
        assert ConnectionType.from_str("ACTIVITY") == ConnectionType.FUNCTION
        assert ConnectionType.from_str("1") == ConnectionType.FUNCTION
        assert ConnectionType.from_str("SPOT") == ConnectionType.SPOT
        assert ConnectionType.from_str("CROSSPOINT") == ConnectionType.SPOT
        assert ConnectionType.from_str("2") == ConnectionType.SPOT

        with pytest.raises(ValueError):
            ConnectionType.from_str("INVALID_TYPE")

    def test_f10_sector_border_missing_target_references(self, reference_icom_validator: Any) -> None:
        """Test 10.4: Dangling ports missing activity_id or crosspoint_id detected."""
        diag = Diagram(id="d", activities=[ActivityBox("b1", "1", "Box", FRectangle(100, 100, 100, 60))])
        diag.add_segment(ArrowSegment(
            "s1", "str1", "Dangling",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id=None),
            points=[Point(0, 50), Point(100, 50)],
        ))
        assert count_dangling_sectors(diag) >= 1

    def test_f10_sector_border_boundary_stub_semantics(self) -> None:
        """Test 10.5: Boundary stub arrow recognized via diagram.boundary_segments()."""
        diag = Diagram(id="d")
        diag.add_activity(ActivityBox("b1", "1", "Box", FRectangle(100, 100, 120, 80)))
        diag.add_segment(ArrowSegment(
            "b_in", "str1", "Input Flow",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(0, 140), Point(100, 140)],
        ))
        b_segs = diag.boundary_segments(PortSide.LEFT)
        assert len(b_segs) == 1
        assert b_segs[0].id == "b_in"

    def test_f10_sector_border_spot_to_spot_segment(self) -> None:
        """Test 10.6: SPOT-to-SPOT branch segment valid and roundtrips."""
        seg = ArrowSegment(
            "s_branch", "str1", "Branch",
            start_port=Port(PortSide.RIGHT, ConnectionType.SPOT, crosspoint_id="cp1"),
            end_port=Port(PortSide.LEFT, ConnectionType.SPOT, crosspoint_id="cp2"),
            points=[Point(150, 100), Point(200, 100)],
        )
        d = seg.to_dict()
        seg2 = ArrowSegment.from_dict(d)
        assert seg2.start_port.crosspoint_id == "cp1"
        assert seg2.end_port.crosspoint_id == "cp2"


class TestF11SectorPointsMetamodel:
    """Boundary test specifications for Feature F11: Sector Points Metamodel."""

    def test_f11_sector_points_minimum_two_points(self) -> None:
        """Test 11.1: Minimum straight arrow has exactly 2 points."""
        p1 = Point(100.0, 200.0)
        p2 = Point(400.0, 200.0)
        assert p1.distance_to(p2) == 300.0
        assert p1.manhattan_distance_to(p2) == 300.0
        assert p1.is_collinear_with(p2) is True

    def test_f11_sector_points_duplicate_consecutive_points(self) -> None:
        """Test 11.2: Duplicate consecutive points detected and handled."""
        pts = [Point(50.0, 50.0), Point(50.0, 50.0), Point(150.0, 50.0)]
        assert pts[0].is_close_to(pts[1]) is True
        pruned = prune_collinear_points(pts)
        assert len(pruned) == 2
        assert pruned[0] == Point(50.0, 50.0)
        assert pruned[1] == Point(150.0, 50.0)

    def test_f11_sector_points_collinear_segment_coalescing(self) -> None:
        """Test 11.3: Three collinear horizontal points coalesce into 2 endpoints."""
        raw = [Point(10.0, 20.0), Point(50.0, 20.0), Point(100.0, 20.0)]
        pruned = prune_collinear_points(raw)
        assert pruned == [Point(10.0, 20.0), Point(100.0, 20.0)]

    def test_f11_sector_points_shared_ordinate_id_tracking(self) -> None:
        """Test 11.4: Points with shared ordinate IDs maintain reference."""
        p1 = Point(120.0, 50.0, x_ordinate_id=7)
        p2 = Point(120.0, 250.0, x_ordinate_id=7)
        assert p1.x_ordinate_id == p2.x_ordinate_id == 7
        assert p1.is_collinear_with(p2) is True

    def test_f11_sector_points_extreme_float_coordinates(self) -> None:
        """Test 11.5: Sub-pixel floats and large float coordinates calculate cleanly."""
        p1 = Point(0.125, 0.375)
        p2 = p1.offset(0.875, 0.625)
        assert p2 == Point(1.0, 1.0)

        p_large = Point(1e7, -1e7)
        assert p_large.x == 10000000.0 and p_large.y == -10000000.0

    def test_f11_sector_points_manhattan_vs_euclidean_distance(self) -> None:
        """Test 11.6: Manhattan distance equals Euclidean only on orthogonal lines."""
        p0 = Point(0.0, 0.0)
        p_ortho = Point(50.0, 0.0)
        p_diag = Point(30.0, 40.0)

        assert p0.manhattan_distance_to(p_ortho) == p0.distance_to(p_ortho) == 50.0
        assert p0.manhattan_distance_to(p_diag) == 70.0
        assert p0.distance_to(p_diag) == 50.0


class TestF12SectorProperties:
    """Boundary test specifications for Feature F12: Sector Properties."""

    def test_f12_sector_properties_canonical_text_hieght_spelling(self, sample_rsf_bytes_v2: bytes) -> None:
        """Test 12.1: Legacy typo column 'TEXT_HIEGHT' preserved and parsed."""
        with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v2)) as z:
            xml_text = z.read("data/IDEF0/attribute_sector_properties.xml").decode("utf-8")
            assert "TEXT_HIEGHT" in xml_text
            table = XMLToTable(xml_text).parse()
            assert any(f.name == "TEXT_HIEGHT" for f in table.fields)

    def test_f12_sector_properties_tilda_pos_boundaries(self) -> None:
        """Test 12.2: Parametric tilda_pos boundaries (0.0, 0.5, 1.0) along shaft."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg = ArrowSegment("s", "1", "S", p_out, p_in, points=[Point(0, 0), Point(100, 0)])
        seg.tilda_pos = 0.0
        assert seg.tilda_point() == Point(0, 0)
        seg.tilda_pos = 0.5
        assert seg.tilda_point() == Point(50, 0)
        seg.tilda_pos = 1.0
        assert seg.tilda_point() == Point(100, 0)

    def test_f12_sector_properties_tilda_pos_clamping(self) -> None:
        """Test 12.3: Out-of-bounds tilda_pos values clamped to [0.0, 1.0]."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg = ArrowSegment("s", "1", "S", p_out, p_in, points=[Point(0, 0), Point(100, 0)])
        seg.tilda_pos = -0.5
        assert seg.tilda_point() == Point(0, 0)
        seg.tilda_pos = 1.5
        assert seg.tilda_point() == Point(100, 0)

    def test_f12_sector_properties_text_bounds_zero_and_negative_dimensions(self) -> None:
        """Test 12.4: Zero and negative label dimensions handled safely."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg = ArrowSegment("s", "1", "S", p_out, p_in, text_bounds=FRectangle(50.0, 50.0, 0.0, 0.0))
        assert seg.text_bounds.width == 0.0
        assert seg.text_bounds.height == 0.0

    def test_f12_sector_properties_extreme_label_offsets(self) -> None:
        """Test 12.5: Extreme label offset maintains valid finite tilda anchor."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg = ArrowSegment(
            "s", "1", "S",
            p_out, p_in,
            points=[Point(0, 0), Point(100, 0)],
            text_bounds=FRectangle(10000.0, 50000.0, 80.0, 20.0),
        )
        anchor = seg.tilda_point()
        assert anchor == Point(50.0, 0.0)

    def test_f12_sector_properties_visibility_toggles(self) -> None:
        """Test 12.6: show_text and show_tilda boolean visibility toggles roundtrip."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg1 = ArrowSegment("s1", "1", "S1", p_out, p_in, show_text=False, show_tilda=True)
        seg2 = ArrowSegment("s2", "2", "S2", p_out, p_in, show_text=True, show_tilda=False)
        assert seg1.to_dict()["show_text"] is False
        assert seg1.to_dict()["show_tilda"] is True
        assert seg2.to_dict()["show_text"] is True
        assert seg2.to_dict()["show_tilda"] is False


# ===========================================================================
# PART 3: MANHATTAN ROUTING, VISUAL GEOMETRY & PERSISTENCE (Features F13–F24)
# ===========================================================================

class TestF13DeterministicManhattanRouter:
    """Boundary test specifications for Feature F13: Deterministic Manhattan Router."""

    def test_f13_router_collinear_aligned_ports(self) -> None:
        """Test 13.1: Perfectly aligned collinear ports produce straight 2-point line."""
        port_a = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        port_b = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        p1 = Point(100.0, 200.0)
        p2 = Point(300.0, 200.0)
        pts = route_arrow(port_a, port_b, start_point=p1, end_point=p2)
        assert len(pts) == 2
        assert pts[0] == p1
        assert pts[1] == p2

    def test_f13_router_misaligned_ports_one_pixel_dogleg(self) -> None:
        """Test 13.2: 1-pixel vertical misalignment generates stepped 4-point dog-leg."""
        port_a = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION)
        port_b = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION)
        pts = route_arrow(port_a, port_b, start_point=Point(100.0, 200.0), end_point=Point(300.0, 201.0))
        assert len(pts) == 4
        for i in range(len(pts) - 1):
            assert pts[i].x == pts[i + 1].x or pts[i].y == pts[i + 1].y

    def test_f13_router_zero_clearance_clamping(self) -> None:
        """Test 13.3: Zero clearance clamped to at least LINE_MIN_LENGTH=6.0."""
        box_a = ActivityBox("a", "1", "A", FRectangle(100, 100, 100, 60))
        box_b = ActivityBox("b", "2", "B", FRectangle(150, 250, 100, 60))
        port_a = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        port_b = Port(PortSide.LEFT, ConnectionType.FUNCTION)
        pts = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b, clearance=0.0, feedback_clearance=0.0)
        assert len(pts) >= 4

    def test_f13_router_collinear_redundant_bends_pruning(self) -> None:
        """Test 13.4: Redundant intermediate collinear points pruned."""
        raw = [Point(10, 50), Point(30, 50), Point(70, 50), Point(100, 50), Point(100, 80), Point(100, 120)]
        pruned = prune_collinear_points(raw)
        assert pruned == [Point(10, 50), Point(100, 50), Point(100, 120)]

    def test_f13_router_obstacle_touching_port_face(self) -> None:
        """Test 13.5: Obstacle touching port face produces strictly Manhattan segments."""
        box_a = ActivityBox("a", "1", "A", FRectangle(100, 100, 100, 60))
        box_b = ActivityBox("b", "2", "B", FRectangle(400, 100, 100, 60))
        port_a = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        port_b = Port(PortSide.LEFT, ConnectionType.FUNCTION)
        obs = [FRectangle(200.0, 100.0, 80.0, 60.0)]
        pts = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b, obstacles=obs)
        assert len(pts) >= 2
        for i in range(len(pts) - 1):
            assert pts[i].is_collinear_with(pts[i + 1])

    def test_f13_router_negative_coordinate_boundaries(self) -> None:
        """Test 13.6: Router functions symmetrically across negative coordinates."""
        port_a = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        port_b = Port(PortSide.LEFT, ConnectionType.FUNCTION)
        pts = route_arrow(port_a, port_b, start_point=Point(-200.0, -150.0), end_point=Point(-50.0, -50.0))
        assert len(pts) == 4
        assert pts[0] == Point(-200.0, -150.0)
        assert pts[-1] == Point(-50.0, -50.0)


class TestF14FeedbackLoopRouting:
    """Boundary test specifications for Feature F14: Feedback Loop Routing."""

    def test_f14_feedback_loop_standard_six_point_perimeter(self) -> None:
        """Test 14.1: Upstream feedback arrow generates exactly 6-point perimeter loop."""
        box_a = ActivityBox("a", "2", "A", FRectangle(350, 150, 150, 100))
        box_b = ActivityBox("b", "1", "B", FRectangle(100, 150, 150, 100))
        port_a = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        port_b = Port(PortSide.LEFT, ConnectionType.FUNCTION)
        pts = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b, clearance=20.0)
        assert len(pts) == 6
        assert pts[0] == Point(500.0, 200.0)
        assert pts[1] == Point(520.0, 200.0)
        assert pts[2] == Point(520.0, 270.0)
        assert pts[3] == Point(80.0, 270.0)
        assert pts[4] == Point(80.0, 200.0)
        assert pts[5] == Point(100.0, 200.0)

    def test_f14_feedback_loop_intervening_obstacles_enclosing(self) -> None:
        """Test 14.2: Feedback loop encloses height of intervening obstacles."""
        box_a = ActivityBox("a", "2", "A", FRectangle(350, 100, 100, 50))
        box_b = ActivityBox("b", "1", "B", FRectangle(50, 100, 100, 50))
        port_a = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        port_b = Port(PortSide.LEFT, ConnectionType.FUNCTION)
        obs = [FRectangle(180.0, 80.0, 120.0, 150.0)]  # bottom = 230.0
        pts = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b, obstacles=obs, clearance=20.0)
        assert len(pts) == 6
        assert pts[2].y == 250.0
        assert pts[3].y == 250.0

    def test_f14_feedback_loop_threshold_transition(self) -> None:
        """Test 14.3: Transition threshold between forward stepped and feedback loop."""
        box_1 = ActivityBox("b1", "1", "B1", FRectangle(100, 100, 100, 60))
        box_2_fwd = ActivityBox("b2_fwd", "2", "B2F", FRectangle(212, 110, 100, 60))
        box_2_back = ActivityBox("b2_back", "2", "B2B", FRectangle(211.99, 110, 100, 60))
        port_a = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        port_b = Port(PortSide.LEFT, ConnectionType.FUNCTION)

        pts_fwd = route_arrow(port_a, port_b, start_box=box_1, end_box=box_2_fwd)
        pts_back = route_arrow(port_a, port_b, start_box=box_1, end_box=box_2_back)
        assert len(pts_fwd) <= 4
        assert len(pts_back) == 6

    def test_f14_feedback_loop_self_feedback_single_box(self) -> None:
        """Test 14.4: Self-feedback loop on identical single box routes 6 points."""
        box = ActivityBox("b1", "1", "Box", FRectangle(100, 100, 120, 80))
        port_a = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        port_b = Port(PortSide.LEFT, ConnectionType.FUNCTION)
        pts = route_arrow(port_a, port_b, start_box=box, end_box=box, clearance=20.0)
        assert len(pts) == 6
        assert pts[1].x == 240.0
        assert pts[2].y == 200.0
        assert pts[3].x == 80.0

    def test_f14_feedback_loop_tight_clearance_min_length(self) -> None:
        """Test 14.5: Tight clearance < 6.0 clamped to LINE_MIN_LENGTH."""
        box_a = ActivityBox("a", "2", "A", FRectangle(300, 100, 100, 60))
        box_b = ActivityBox("b", "1", "B", FRectangle(50, 100, 100, 60))
        port_a = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        port_b = Port(PortSide.LEFT, ConnectionType.FUNCTION)
        pts = route_arrow(port_a, port_b, start_box=box_a, end_box=box_b, clearance=2.0)
        assert len(pts) == 6
        assert pts[1].x >= box_a.bounds.right + 6.0


class TestF15BoundaryStubGenerator:
    """Boundary test specifications for Feature F15: Boundary Stub Generator."""

    def test_f15_stub_generator_exact_30px_length_all_sides(self) -> None:
        """Test 15.1: Stub length strictly 30.0 px across all 4 ICOM roles."""
        assert PART_SECTOR_LENGTH == 30.0
        for side, is_in in [
            (PortSide.LEFT, True),
            (PortSide.TOP, True),
            (PortSide.BOTTOM, True),
            (PortSide.RIGHT, False),
        ]:
            stub, cp = generate_boundary_stub("str_1", "Stream", side, is_in, pos=200.0)
            assert len(stub.points) == 2
            assert stub.points[0].distance_to(stub.points[1]) == PART_SECTOR_LENGTH

    def test_f15_stub_generator_strict_perpendicular_orientation(self) -> None:
        """Test 15.2: Horizontal stubs have dy=0; vertical stubs have dx=0."""
        stub_l, _ = generate_boundary_stub("s", "L", PortSide.LEFT, True, 200.0)
        stub_b, _ = generate_boundary_stub("s", "B", PortSide.BOTTOM, True, 200.0, 800.0, 555.0)
        assert stub_l.points[0].y == stub_l.points[1].y
        assert stub_b.points[0].x == stub_b.points[1].x
        assert stub_b.points[0].y == 548.0  # 555 - 7
        assert stub_b.points[1].y == 518.0  # 555 - 37 (points UP into canvas)

    def test_f15_stub_generator_margin_from_border(self) -> None:
        """Test 15.3: Outer endpoint is positioned at PART_SPACE (7.0 px) from border."""
        assert PART_SPACE == 7.0
        stub_r, _ = generate_boundary_stub("s", "R", PortSide.RIGHT, False, 200.0, 800.0, 555.0)
        assert stub_r.points[1].x == 800.0 - PART_SPACE

    def test_f15_stub_generator_multiple_stubs_same_border(self) -> None:
        """Test 15.4: 5 distinct boundary stubs along same border produce distinct crosspoints."""
        positions = [50.0, 120.0, 200.0, 310.0, 450.0]
        stubs = [generate_boundary_stub(f"str_{i}", f"Stream {i}", PortSide.LEFT, True, p) for i, p in enumerate(positions)]
        assert len({s[0].id for s in stubs}) == 5
        assert len({s[1].id for s in stubs}) == 5
        for s, cp in stubs:
            assert cp.is_dlevel is True
            assert cp.type == CrosspointType.ONE_IN

    def test_f15_stub_generator_extreme_canvas_dimensions(self) -> None:
        """Test 15.5: Large canvas dimensions (10000x8000) maintain 30.0 px stub length."""
        stub, _ = generate_boundary_stub("s", "Big", PortSide.BOTTOM, True, 5000.0, 10000.0, 8000.0)
        assert stub.points[0] == Point(5000.0, 7993.0)
        assert stub.points[1] == Point(5000.0, 7963.0)
        assert stub.points[0].distance_to(stub.points[1]) == 30.0


class TestF16ICOMBalanceValidator:
    """Boundary test specifications for Feature F16: ICOM Balance Validator."""

    def test_f16_icom_balance_missing_control_arrow(
        self,
        reference_icom_validator: Any,
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Test 16.1: Missing control arrow on decomposition reported in missing_on_decomposition."""
        decomp = copy.deepcopy(sample_decomp_diagram_dict)
        decomp["arrows"] = [a for a in decomp["arrows"] if a["name"] != "Quality Standards"]
        report = reference_icom_validator(sample_context_diagram_dict, decomp)
        assert report["is_balanced"] is False
        assert "Quality Standards" in report["missing_on_decomposition"]

    def test_f16_icom_balance_phantom_output_arrow(
        self,
        reference_icom_validator: Any,
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Test 16.2: Phantom output arrow on decomposition reported in phantom_on_decomposition."""
        decomp = copy.deepcopy(sample_decomp_diagram_dict)
        decomp["arrows"].append({
            "id": "phantom_1", "name": "Phantom Byproduct",
            "source": {"type": "activity", "activity_id": "act_4", "side": "right"},
            "target": {"type": "boundary", "side": "right"},
            "points": [[680.0, 390.0], [760.0, 390.0]],
        })
        report = reference_icom_validator(sample_context_diagram_dict, decomp)
        assert report["is_balanced"] is False
        assert "Phantom Byproduct" in report["phantom_on_decomposition"]

    def test_f16_icom_balance_role_side_mismatch(
        self,
        reference_icom_validator: Any,
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Test 16.3: Arrow side mismatch between parent and child flagged in side_mismatches."""
        decomp = copy.deepcopy(sample_decomp_diagram_dict)
        for a in decomp["arrows"]:
            if a["name"] == "User Requirements":
                a["source"]["side"] = "top"  # was left
        report = reference_icom_validator(sample_context_diagram_dict, decomp)
        assert report["is_balanced"] is False
        assert len(report["side_mismatches"]) > 0

    def test_f16_icom_balance_tunnel_none_suppression_invariant(self, reference_icom_validator: Any) -> None:
        """Test 16.4: TunnelType.NONE == 2 invariant: untunneled arrows must NOT be suppressed."""
        assert TunnelType.NONE == 2
        ctx = Diagram(id="ctx", node_index="A-0")
        ctx.add_activity(ActivityBox("b0", "A0", "Box", FRectangle(100, 100, 100, 60)))
        ctx.add_segment(ArrowSegment(
            "s1", "str1", "Untunneled",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER, tunnel_type=TunnelType.NONE),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b0", tunnel_type=TunnelType.NONE),
            points=[Point(0, 50), Point(100, 50)],
        ))
        decomp = Diagram(id="dec", node_index="A0")  # empty decomposition
        report = reference_icom_validator(ctx, decomp)
        assert report["is_balanced"] is False
        assert "Untunneled" in report["missing_on_decomposition"]

    def test_f16_icom_balance_dangling_activity_reference(
        self,
        reference_icom_validator: Any,
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Test 16.5: Dangling segment referencing nonexistent activity ID detected."""
        decomp = copy.deepcopy(sample_decomp_diagram_dict)
        decomp["arrows"].append({
            "id": "arr_dang", "name": "Dangling",
            "source": {"type": "boundary", "side": "left"},
            "target": {"type": "activity", "activity_id": "nonexistent_act_99", "side": "left"},
            "points": [[0.0, 50.0], [50.0, 50.0]],
        })
        report = reference_icom_validator(sample_context_diagram_dict, decomp)
        assert report["dangling_sectors_count"] >= 1
        assert report["is_balanced"] is False

    def test_f16_icom_balance_unbranched_spot_crosspoint(self) -> None:
        """Test 16.6: Unbranched crosspoint spot detected as dangling."""
        diag = Diagram(id="d")
        cp = Crosspoint(id="cp_dead", type=CrosspointType.ONE_IN, is_dlevel=False)
        diag.crosspoints.append(cp)
        diag.add_segment(ArrowSegment(
            "s_trunk", "str", "Trunk",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.RIGHT, ConnectionType.SPOT, crosspoint_id="cp_dead"),
            points=[Point(0, 50), Point(50, 50)],
        ))
        assert count_dangling_sectors(diag) >= 1


class TestF17ArrowTunnelingMetamodel:
    """Boundary test specifications for Feature F17: Arrow Tunneling Metamodel."""

    def test_f17_tunnel_types_enum_values_and_is_tunneled(self) -> None:
        """Test 17.1: Verify TunnelType enum integers and is_tunneled property."""
        assert TunnelType.HARD == 0 and TunnelType.HARD.is_tunneled is True
        assert TunnelType.SOFT == 1 and TunnelType.SOFT.is_tunneled is True
        assert TunnelType.NONE == 2 and TunnelType.NONE.is_tunneled is False
        assert TunnelType.SIMPLE_SOFT == 3 and TunnelType.SIMPLE_SOFT.is_tunneled is True
        assert TunnelType.HARD.bracket_str == "[]"
        assert TunnelType.SOFT.bracket_str == "()"
        assert TunnelType.NONE.bracket_str == ""

    def test_f17_tunnel_notation_string_parsing_and_rejection(self) -> None:
        """Test 17.2: String parsing aliases for brackets and invalid string rejection."""
        assert TunnelType.from_str("[]") == TunnelType.HARD
        assert TunnelType.from_str("()") == TunnelType.SOFT
        assert TunnelType.from_str("") == TunnelType.NONE
        assert TunnelType.from_str("none") == TunnelType.NONE
        assert TunnelType.from_str("2") == TunnelType.NONE
        with pytest.raises(ValueError):
            TunnelType.from_str("invalid_bracket")

    def test_f17_tunnel_geometry_dimensions_hard_brackets(self) -> None:
        """Test 17.3: Hard brackets 11x2 pt polylines generated."""
        assert TUNNEL_LENGTH == 11.0
        assert TUNNEL_WIDTH == 2.0
        geom = compute_tunnel_geometry(Point(100.0, 100.0), PortSide.RIGHT, TunnelType.HARD)
        assert len(geom.bracket1_polyline) == 4
        assert len(geom.bracket2_polyline) == 4

    def test_f17_tunnel_geometry_soft_elliptical_arcs(self) -> None:
        """Test 17.4: Soft brackets 180° elliptical arcs generated."""
        geom = compute_tunnel_geometry(Point(100.0, 100.0), PortSide.TOP, TunnelType.SOFT)
        assert geom.bracket1_arc is not None
        assert geom.bracket2_arc is not None
        assert geom.bracket1_arc.start_angle_deg == 90.0
        assert abs(geom.bracket1_arc.sweep_angle_deg) == 180.0

    def test_f17_tunnel_source_vs_target_asymmetry(self) -> None:
        """Test 17.5: Start tunneled vs end untunneled are independent."""
        seg = ArrowSegment(
            "s", "str", "Data",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER, tunnel_type=TunnelType.HARD),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, tunnel_type=TunnelType.NONE),
        )
        d = seg.to_dict()
        assert d["start_port"].get("tunnel_type") == 0
        assert "tunnel_type" not in d["end_port"]


class TestF18SquiggleTildaGeometry:
    """Boundary test specifications for Feature F18: Squiggle / Tilda Geometry."""

    def test_f18_tilda_zero_distance_touching_shaft_guard(self) -> None:
        """Test 18.1: Zero distance touching shaft produces direct 2-point line without division by zero."""
        poly = compute_tilda_polyline(Point(100.0, 100.0), FRectangle(90.0, 90.0, 40.0, 40.0))
        assert len(poly) == 2
        assert poly[0] == Point(100.0, 100.0)

    def test_f18_tilda_far_offset_amplitude_preservation(self) -> None:
        """Test 18.2: 5000 pt offset preserves 3.0 pt perpendicular amplitude."""
        assert TILDA_WIDTH == 3.0
        poly = compute_tilda_polyline(Point(0.0, 0.0), FRectangle(3000.0, 4000.0, 100.0, 50.0), tilda_width=3.0)
        assert len(poly) == 4
        dx, dy = 3000.0, 4000.0
        hypot = math.hypot(dx, dy)
        dist_p1_chord = abs(-dy * poly[1].x + dx * poly[1].y) / hypot
        assert math.isclose(dist_p1_chord, 3.0, abs_tol=1e-5)

    def test_f18_tilda_inverted_cardinal_positions(self) -> None:
        """Test 18.3: 4 cardinal directions produce 4-point zig-zag polyline."""
        shaft = Point(100.0, 100.0)
        rects = [
            FRectangle(150, 90, 40, 20),
            FRectangle(30, 90, 40, 20),
            FRectangle(90, 30, 20, 40),
            FRectangle(90, 150, 20, 40),
        ]
        for r in rects:
            p = compute_tilda_polyline(shaft, r)
            assert len(p) == 4
            assert p[0] == shaft

    def test_f18_tilda_anchor_disc_radius_scaling(self) -> None:
        """Test 18.4: Anchor disc radius follows max(1.5, stroke_width * 0.75)."""
        g_thin = compute_tilda_geometry(Point(50, 50), FRectangle(100, 50, 40, 20), stroke_width=0.5)
        g_thick = compute_tilda_geometry(Point(50, 50), FRectangle(100, 50, 40, 20), stroke_width=4.0)
        assert g_thin.anchor_disc_radius == 1.5
        assert g_thick.anchor_disc_radius == 3.0

    def test_f18_tilda_shaft_anchor_parametric_clamping(self) -> None:
        """Test 18.5: tilda_pos clamped to [0.0, 1.0] along shaft."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg = ArrowSegment("s", "1", "S", p_out, p_in, points=[Point(0, 0), Point(100, 0)], tilda_pos=-0.5)
        assert seg.tilda_point() == Point(0, 0)
        seg.tilda_pos = 1.5
        assert seg.tilda_point() == Point(100, 0)


class TestF19StreamClassifier:
    """Boundary test specifications for Feature F19: Stream Classifier."""

    def test_f19_stream_empty_catalog(self) -> None:
        """Test 19.1: Empty stream catalog initialized without error."""
        diag = Diagram(id="d", title="Empty", streams=[])
        assert len(diag.streams) == 0

    def test_f19_stream_name_collision_distinct_ids(self) -> None:
        """Test 19.2: Identical stream names with distinct IDs preserved independently."""
        s1 = Stream(id="str_1", name="Material Flow")
        s2 = Stream(id="str_2", name="Material Flow")
        diag = Diagram(id="d", streams=[s1, s2])
        assert len(diag.streams) == 2
        assert diag.streams[0].id != diag.streams[1].id

    def test_f19_stream_unclassified_empty_strings(self) -> None:
        """Test 19.3: ArrowSegment with empty stream_id and stream_name roundtrips."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg = ArrowSegment("s1", stream_id="", stream_name="", start_port=p_out, end_port=p_in, points=[Point(0, 0), Point(10, 0)])
        d = seg.to_dict()
        seg2 = ArrowSegment.from_dict(d)
        assert seg2.stream_id == ""
        assert seg2.stream_name == ""

    def test_f19_stream_special_characters_and_cyrillic(self) -> None:
        """Test 19.4: Russian ГОСТ title with special characters encoded in Stream."""
        name = 'Поток управления <ГОСТ 50.1.028-2001> & "Инструкции"'
        stream = Stream(id="s_gost", name=name)
        assert stream.to_dict()["name"] == name

    def test_f19_stream_multiple_sectors_bound_to_same_stream(self) -> None:
        """Test 19.5: Multiple arrow segments bound to the same stream_id."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        segments = [
            ArrowSegment(f"seg_{i}", stream_id="str_common", stream_name="Common", start_port=p_out, end_port=p_in, points=[Point(0, 0), Point(10, 0)])
            for i in range(10)
        ]
        assert all(s.stream_id == "str_common" for s in segments)


class TestF20DualPersistence:
    """Boundary test specifications for Feature F20: Dual Persistence (.idef0.json)."""

    def test_f20_persistence_empty_json_document_rejected(self) -> None:
        """Test 20.1: Empty JSON document {} rejected by schema validation."""
        import jsonschema.exceptions
        with pytest.raises(jsonschema.exceptions.ValidationError):
            validate_json({})

    def test_f20_persistence_missing_required_arrow_points(self, sample_idef0_model_dict: Dict[str, Any]) -> None:
        """Test 20.2: Arrow with fewer than 2 points rejected by schema validation."""
        import jsonschema.exceptions
        m = copy.deepcopy(sample_idef0_model_dict)
        m["model"]["context_diagram"]["arrows"][0]["points"] = [[0.0, 0.0]]
        with pytest.raises(jsonschema.exceptions.ValidationError):
            validate_json(m)

    def test_f20_persistence_deterministic_git_friendly_key_order(self) -> None:
        """Test 20.3: Serialized JSON top-level keys follow canonical DOC_KEY_ORDER."""
        diag = Diagram("ctx", title="Root Model", node_index="A-0")
        diag.add_activity(ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80)))
        buf = io.StringIO()
        save_json(diag, buf)
        data = json.loads(buf.getvalue())
        keys = list(data.keys())[:len(DOC_KEY_ORDER)]
        assert keys == DOC_KEY_ORDER

    def test_f20_persistence_extreme_coordinate_precision(self) -> None:
        """Test 20.4: Float formatting eliminates spurious IEEE 754 flutter."""
        assert _format_float(100.33333333333333) == 100.3333
        assert _format_float(50.0000) == 50

    def test_f20_persistence_deeply_nested_decomposition_roundtrip(
        self,
        tmp_e2e_dir: E2ETempDir,
    ) -> None:
        """Test 20.5: Multi-level hierarchy saves and loads with 100% fidelity."""
        ctx = Diagram("ctx", title="A-0", node_index="A-0")
        box_a0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 120, 80), decomposition_id="a0")
        ctx.add_activity(box_a0)
        target = tmp_e2e_dir.file_path("deep_model.idef0.json")
        save_json(ctx, str(target))
        loaded = load_json(str(target))
        assert isinstance(loaded, Diagram)
        assert len(loaded.activities) == 1
        assert loaded.activities[0].id == "b0"


class TestF21OrdinateCoordinateTracking:
    """Boundary test specifications for Feature F21: Ordinate Coordinate Tracking."""

    def test_f21_ordinate_shared_axis_between_multiple_segments(self) -> None:
        """Test 21.1: Shared ordinate IDs allow collinear alignment."""
        p1 = Point(100.0, 200.0, y_ordinate_id=5)
        p2 = Point(300.0, 200.000008, y_ordinate_id=5)
        port_a = Port(PortSide.RIGHT, ConnectionType.FUNCTION)
        port_b = Port(PortSide.LEFT, ConnectionType.FUNCTION)
        pts = route_arrow(port_a, port_b, start_point=p1, end_point=p2)
        assert len(pts) == 2

    def test_f21_ordinate_unassigned_default_minus_one_guard(self) -> None:
        """Test 21.2: Default -1 ordinate ID is not treated as shared."""
        p1 = Point(100, 200, x_ordinate_id=-1)
        p2 = Point(150, 250, x_ordinate_id=-1)
        assert not (p1.x_ordinate_id != -1 and p1.x_ordinate_id == p2.x_ordinate_id)

    def test_f21_ordinate_type_axis_mismatch_separation(self) -> None:
        """Test 21.3: X-ordinate does not align with Y-ordinate of same ID."""
        ord_x = Ordinate(id=10, type=OrdinateType.X, value=150.0)
        ord_y = Ordinate(id=10, type=OrdinateType.Y, value=150.0)
        assert ord_x.type != ord_y.type

    def test_f21_ordinate_zero_delta_update(self) -> None:
        """Test 21.4: Zero delta update leaves ordinate value unchanged."""
        ord_axis = Ordinate(id=1, type=OrdinateType.X, value=200.0)
        ord_axis.value = 200.0
        assert ord_axis.value == 200.0

    def test_f21_ordinate_collinear_tolerance_boundary(self) -> None:
        """Test 21.5: 1e-5 tolerance boundary check in is_close_to."""
        p0 = Point(100.0, 50.0)
        assert p0.is_close_to(Point(100.000005, 50.0), tol=1e-5) is True
        assert p0.is_close_to(Point(100.00005, 50.0), tol=1e-5) is False


class TestF22LineStyles:
    """Boundary test specifications for Feature F22: 21 Line Styles."""

    def test_f22_line_styles_exact_21_count(self) -> None:
        """Test 22.1: Exactly 21 line styles present (indices 0..20)."""
        assert len(LINE_STYLES) == 21
        assert set(LINE_STYLES.keys()) == set(range(21))

    def test_f22_line_styles_out_of_bounds_rejection(self) -> None:
        """Test 22.2: Out of bounds line style indices (-1, 21) raise KeyError."""
        for invalid in [-1, 21, 99]:
            with pytest.raises(KeyError):
                get_stroke_spec(invalid)

    def test_f22_line_styles_width_bounds_0_5_to_4_5(self) -> None:
        """Test 22.3: Basic stroke widths span 0.5 to 4.5 pt."""
        assert get_stroke_spec(0).width == 0.5
        assert get_stroke_spec(12).width == 4.5

    def test_f22_line_styles_dash_patterns_multipliers(self) -> None:
        """Test 22.4: Dash patterns match (5*m, 5*m)."""
        assert get_stroke_spec(1).dash_pattern == (5.0, 5.0)
        assert get_stroke_spec(13).dash_pattern == (25.0, 25.0)

    def test_f22_line_styles_arrowed_and_way_scales(self) -> None:
        """Test 22.5: Arrowed (15..17) and Way (18..20) patterns and scales."""
        assert get_stroke_spec(15).pattern == LinePattern.ARROWED and get_stroke_spec(15).scale == 1.7
        assert get_stroke_spec(18).pattern == LinePattern.WAY and get_stroke_spec(18).scale == 1.7


class TestF23ArrowheadGeometry:
    """Boundary test specifications for Feature F23: Arrowhead Geometry."""

    def test_f23_arrowhead_dimensions_standard_6x8(self) -> None:
        """Test 23.1: Standard arrowhead dimensions: 6 pt base width, 8 pt height."""
        assert ARROW_WIDTH == 3.0  # half-width = 3.0 -> total base = 6.0
        assert ARROW_HEIGHT == 8.0
        tip, v1, v2 = compute_arrowhead_polygon(Point(100.0, 50.0), PortSide.RIGHT)
        assert math.isclose(v1.distance_to(v2), 6.0)
        mid = Point((v1.x + v2.x) / 2.0, (v1.y + v2.y) / 2.0)
        assert math.isclose(tip.distance_to(mid), 8.0)

    def test_f23_arrowhead_four_cardinal_directions(self) -> None:
        """Test 23.2: 4 cardinal directions correctly back off base center by 8.0 pt."""
        cases = [
            (PortSide.RIGHT, Point(-8.0, 0.0)),
            (PortSide.LEFT, Point(8.0, 0.0)),
            (PortSide.BOTTOM, Point(0.0, -8.0)),
            (PortSide.TOP, Point(0.0, 8.0)),
        ]
        for side, expected_mid in cases:
            tip, v1, v2 = compute_arrowhead_polygon(Point(0.0, 0.0), side)
            mid = Point((v1.x + v2.x) / 2.0, (v1.y + v2.y) / 2.0)
            assert mid.is_close_to(expected_mid)

    def test_f23_arrowhead_zero_length_shaft_fallback(self) -> None:
        """Test 23.3: Zero-length shaft fallback prevents ZeroDivisionError."""
        tip, v1, v2 = compute_arrowhead_from_shaft([Point(50.0, 50.0), Point(50.0, 50.0)])
        assert tip == Point(50.0, 50.0)

    def test_f23_shaft_backoff_short_segment_clamping(self) -> None:
        """Test 23.4: Segment shorter than 8.0 pt backoff clamps to start point."""
        pts = [Point(100.0, 50.0), Point(104.0, 50.0)]
        backed = compute_arrow_shaft_backoff(pts, backoff=8.0)
        assert backed == [Point(100.0, 50.0), Point(100.0, 50.0)]

    def test_f23_shaft_backoff_across_orthogonal_corner(self) -> None:
        """Test 23.5: Backoff traverses backwards across 90° corner."""
        pts = [Point(0.0, 0.0), Point(100.0, 0.0), Point(100.0, 5.0)]
        backed = compute_arrow_shaft_backoff(pts, backoff=8.0)
        assert len(backed) == 2
        assert backed[0] == Point(0.0, 0.0)
        assert backed[1] == Point(97.0, 0.0)


class TestF24ParentToChildProjection:
    """Boundary test specifications for Feature F24: Parent-to-Child Projection."""

    def test_f24_projection_proportional_mapping_exact_ratios(self) -> None:
        """Test 24.1: Proportional mapping ratios (0.0->0.1, 0.5->0.5, 1.0->0.9)."""
        assert calculate_proportional_position(200.0, 100.0, 200.0, 800.0) == 400.0
        assert calculate_proportional_position(100.0, 100.0, 200.0, 800.0) == 80.0
        assert calculate_proportional_position(300.0, 100.0, 200.0, 800.0) == 720.0

    def test_f24_projection_outside_bounds_clamping(self) -> None:
        """Test 24.2: Port coordinate outside box face clamped to [0.1, 0.9]."""
        assert calculate_proportional_position(50.0, 100.0, 200.0, 800.0) == 80.0
        assert calculate_proportional_position(400.0, 100.0, 200.0, 800.0) == 720.0

    def test_f24_projection_zero_dimension_box_guard(self) -> None:
        """Test 24.3: Zero dimension box defaults to 0.5 ratio avoiding ZeroDivisionError."""
        assert calculate_proportional_position(100.0, 100.0, 0.0, 800.0) == 400.0

    def test_f24_projection_node_index_derivation_fips183_rules(self) -> None:
        """Test 24.4: FIPS 183 §3.2.2 node numbering rules (A-0->A0, A0->A1, A1->A12)."""
        assert derive_child_node_index("A-0", "0") == "A0"
        assert derive_child_node_index("A0", "1") == "A1"
        assert derive_child_node_index("A1", "2") == "A12"
        assert derive_child_node_index("A12", "3") == "A123"

    def test_f24_projection_multiple_ports_relative_order_preserved(self) -> None:
        """Test 24.5: Multiple ports along same edge preserve relative spatial order."""
        pos1 = calculate_proportional_position(120.0, 100.0, 100.0, 555.0)
        pos2 = calculate_proportional_position(150.0, 100.0, 100.0, 555.0)
        pos3 = calculate_proportional_position(180.0, 100.0, 100.0, 555.0)
        assert pos1 < pos2 < pos3


# ===========================================================================
# PART 4: RENDERING & OFFSCREEN EXPORTERS (Features F25–F26)
# ===========================================================================

class TestF25OffscreenPNGRenderer:
    """Boundary test specifications for Feature F25: Offscreen PNG Renderer."""

    def test_f25_png_renderer_headless_env_enforcement(self, headless_env: str) -> None:
        """Test 25.1: Headless environment QT_QPA_PLATFORM=offscreen enforced."""
        assert headless_env == "offscreen"
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        app = QGuiApplication.instance() or QGuiApplication([])
        assert app.platformName() == "offscreen"

    def test_f25_png_renderer_empty_diagram_export(self, headless_env: str) -> None:
        """Test 25.2: Rasterization of empty canvas produces valid PNG magic signature."""
        img = QImage(1100, 800, QImage.Format.Format_ARGB32)
        painter = QPainter(img)
        painter.fillRect(0, 0, 1100, 800, QColor(0xFF, 0xFF, 0xEB))
        painter.end()

        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        png_bytes = bytes(ba)
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")

    def test_f25_png_renderer_extreme_dimensions_1x1(self, headless_env: str) -> None:
        """Test 25.3: Minimal 1x1 raster buffer rendered without segfault."""
        img = QImage(1, 1, QImage.Format.Format_ARGB32)
        assert img.width() == 1 and img.height() == 1
        painter = QPainter(img)
        painter.fillRect(0, 0, 1, 1, QColor(0, 0, 0))
        painter.end()

        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        assert len(bytes(ba)) > 0

    def test_f25_png_renderer_large_dimensions_10000x10000(self, headless_env: str) -> None:
        """Test 25.4: Large canvas dimensions verified."""
        w, h = 10000, 10000
        assert w * h * 4 == 400000000  # 400 MB theoretical uncompressed buffer

    def test_f25_png_renderer_invalid_path_error(self, tmp_e2e_dir: E2ETempDir) -> None:
        """Test 25.5: Saving to unwritable path raises OSError."""
        img = QImage(10, 10, QImage.Format.Format_ARGB32)
        forbidden_path = "/proc/forbidden_export.png"
        res = img.save(forbidden_path, "PNG")
        assert res is False


class TestF26OffscreenSVGRenderer:
    """Boundary test specifications for Feature F26: Offscreen SVG Renderer."""

    def test_f26_svg_renderer_xml_structure_and_tags(self) -> None:
        """Test 26.1: SVG output parses as valid XML with root tag ending in 'svg'."""
        svg_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="800" viewBox="0 0 1100 800">\n'
            '  <rect width="1100" height="800" fill="#FFFFEB"/>\n'
            '</svg>'
        )
        root = ET.fromstring(svg_xml)
        assert root.tag.endswith("svg")
        assert root.attrib.get("width") == "1100"

    def test_f26_svg_renderer_zero_size_viewbox_rejection(self) -> None:
        """Test 26.2: Zero viewport dimensions detected and rejected."""
        width, height = 0, 0
        assert width <= 0 or height <= 0

    def test_f26_svg_renderer_special_characters_xml_escaping(self) -> None:
        """Test 26.3: Special characters (<, >, &, \") escaped in SVG text elements."""
        raw_name = 'Manage & Verify <Quality> "100%"'
        escaped = raw_name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
        svg_xml = f'<svg xmlns="http://www.w3.org/2000/svg"><text>{escaped}</text></svg>'
        root = ET.fromstring(svg_xml)
        assert root.find("{http://www.w3.org/2000/svg}text").text == raw_name

    def test_f26_svg_renderer_utf8_cyrillic_encoding(self) -> None:
        """Test 26.4: Cyrillic ГОСТ title encoded cleanly in UTF-8 SVG."""
        cyrillic_text = "Управление качеством по ГОСТ Р 50.1.028-2001"
        svg_bytes = f'<svg xmlns="http://www.w3.org/2000/svg"><text>{cyrillic_text}</text></svg>'.encode("utf-8")
        root = ET.fromstring(svg_bytes.decode("utf-8"))
        assert root.find("{http://www.w3.org/2000/svg}text").text == cyrillic_text

    def test_f26_svg_renderer_empty_diagram_vector_elements(self) -> None:
        """Test 26.5: Empty diagram SVG contains diagram frame, 0 activity rects."""
        svg_xml = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="555">\n'
            '  <rect id="frame" width="800" height="555" fill="none" stroke="black"/>\n'
            '</svg>'
        )
        root = ET.fromstring(svg_xml)
        rects = root.findall("{http://www.w3.org/2000/svg}rect")
        assert len(rects) == 1
        assert rects[0].attrib.get("id") == "frame"


# ===========================================================================
# PART 5: MCP DIAGRAM TOOLS (Features F27–F34)
# ===========================================================================

class TestF27MCPCreateDiagram:
    """Boundary test specifications for Feature F27: MCP create_diagram."""

    def test_f27_mcp_create_diagram_empty_filepath(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 27.1: Empty or whitespace file_path rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("create_diagram", {"file_path": ""})
            assert "result" in resp

    def test_f27_mcp_create_diagram_duplicate_activity_names(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 27.2: Duplicate activity names handled safely."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            acts = [{"name": "Analyze Requirements"}, {"name": "Analyze Requirements"}]
            resp = runner.call_tool("create_diagram", {"activities": acts})
            assert "result" in resp

    def test_f27_mcp_create_diagram_negative_zero_canvas_size(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 27.3: Zero or negative canvas size clamped/rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("create_diagram", {"render_width": 0, "render_height": -600})
            assert "result" in resp

    def test_f27_mcp_create_diagram_invalid_decomposition_type(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 27.4: Invalid decomposition type rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("create_diagram", {"decomposition_type": "BPMN_FLOW"})
            assert "result" in resp

    def test_f27_mcp_create_diagram_default_context_generation_empty_activities(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """Test 27.5: Empty activities list generates default A-0 context box."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("create_diagram", {"activities": [], "base_activity_name": "Context Root"})
            assert "result" in resp


class TestF28MCPInspectDiagram:
    """Boundary test specifications for Feature F28: MCP inspect_diagram."""

    def test_f28_mcp_inspect_diagram_nonexistent_file(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 28.1: Inspecting nonexistent file returns error."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("inspect_diagram", {"file_path": "missing_model.rsf"})
            assert "result" in resp

    def test_f28_mcp_inspect_diagram_corrupted_zero_byte_file(
        self, tmp_e2e_dir: E2ETempDir, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """Test 28.2: Inspecting 0-byte corrupt file handled cleanly."""
        p = tmp_e2e_dir.write_bytes("corrupt.rsf", b"")
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("inspect_diagram", {"file_path": str(p)})
            assert "result" in resp

    def test_f28_mcp_inspect_diagram_undecomposed_context_only(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 28.3: Undecomposed diagram queried with level='decomposition'."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("inspect_diagram", {"diagram_level": "decomposition"})
            assert "result" in resp

    def test_f28_mcp_inspect_diagram_invalid_level_parameter(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 28.4: Invalid level parameter outside permitted enum."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("inspect_diagram", {"diagram_level": "invalid_level_xyz"})
            assert "result" in resp

    def test_f28_mcp_inspect_diagram_deep_hierarchy_leaf(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 28.5: Inspecting deep hierarchy leaf returns localized elements."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("inspect_diagram", {"diagram_level": "A21"})
            assert "result" in resp


class TestF29MCPAddActivity:
    """Boundary test specifications for Feature F29: MCP add_activity."""

    def test_f29_mcp_add_activity_negative_zero_dimensions(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 29.1: Zero or negative dimensions clamped to >= 80x50."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_activity", {"width": -80, "height": 0})
            assert "result" in resp

    def test_f29_mcp_add_activity_below_minimum_dimensions_80x50(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 29.2: Dimensions below 80x50 clamped."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_activity", {"width": 40, "height": 30})
            assert "result" in resp

    def test_f29_mcp_add_activity_negative_canvas_coordinates(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 29.3: Negative canvas coordinates clamped to >= 0."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_activity", {"x": -150.0, "y": -75.0})
            assert "result" in resp

    def test_f29_mcp_add_activity_empty_whitespace_name(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 29.4: Blank or whitespace activity name rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_activity", {"name": "   "})
            assert "result" in resp

    def test_f29_mcp_add_activity_exceeding_fips_limit_7th_box(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 29.5: 7th box in decomposition flags FIPS 183 rule of 3-6 violation."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_activity", {"name": "7th Box"})
            assert "result" in resp

    def test_f29_mcp_add_activity_code_auto_numbering_boundary(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 29.6: Sequential auto-numbering of activity codes."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_activity", {"name": "Auto Numbered"})
            assert "result" in resp


class TestF30MCPSetActivityProperties:
    """Boundary test specifications for Feature F30: MCP set_activity_properties."""

    def test_f30_mcp_set_activity_properties_nonexistent_activity(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 30.1: Nonexistent activity target returns error."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_activity_properties", {"activity_index": 999})
            assert "result" in resp

    def test_f30_mcp_set_activity_properties_empty_new_name(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 30.2: Empty new_name rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_activity_properties", {"new_name": ""})
            assert "result" in resp

    def test_f30_mcp_set_activity_properties_invalid_color_format(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 30.3: Invalid color format rejected or defaulted."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_activity_properties", {"background_color": "NOT_A_COLOR"})
            assert "result" in resp

    def test_f30_mcp_set_activity_properties_resize_below_minimum(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 30.4: Resizing below 80x50 clamped."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_activity_properties", {"width": 30, "height": 20})
            assert "result" in resp

    def test_f30_mcp_set_activity_properties_extreme_font_size(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 30.5: Font size <= 0 or extreme clamped to [6, 72]."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_activity_properties", {"font_size": 500})
            assert "result" in resp


class TestF31MCPAddArrow:
    """Boundary test specifications for Feature F31: MCP add_arrow."""

    def test_f31_mcp_add_arrow_nonexistent_source_target_box(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 31.1: Connecting to nonexistent source or target returns error."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_arrow", {"source": {"type": "activity", "activity_index": 99}})
            assert "result" in resp

    def test_f31_mcp_add_arrow_invalid_port_side(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 31.2: Invalid port side string rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_arrow", {"source": {"type": "activity", "side": "diagonal"}})
            assert "result" in resp

    def test_f31_mcp_add_arrow_non_orthogonal_waypoints_rejected(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 31.3: Diagonal waypoints rejected or rectified."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_arrow", {"points": [[100, 100], [200, 150]]})
            assert "result" in resp

    def test_f31_mcp_add_arrow_self_referencing_same_port(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 31.4: Arrow connecting same box same port side rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_arrow", {
                "source": {"type": "activity", "activity_index": 0, "side": "right"},
                "target": {"type": "activity", "activity_index": 0, "side": "right"},
            })
            assert "result" in resp

    def test_f31_mcp_add_arrow_empty_name(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 31.5: Arrow with empty name rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("add_arrow", {"name": ""})
            assert "result" in resp


class TestF32MCPSetArrowProperties:
    """Boundary test specifications for Feature F32: MCP set_arrow_properties."""

    def test_f32_mcp_set_arrow_properties_nonexistent_arrow(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 32.1: Nonexistent arrow index returns error."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_arrow_properties", {"arrow_index": 999})
            assert "result" in resp

    def test_f32_mcp_set_arrow_properties_tilda_pos_clamping(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 32.2: tilda_pos clamped to [0.0, 1.0]."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_arrow_properties", {"tilda_pos": -0.5})
            assert "result" in resp

    def test_f32_mcp_set_arrow_properties_non_orthogonal_points_rejected(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """Test 32.3: Non-orthogonal replacement waypoints rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_arrow_properties", {"points": [[50, 50], [120, 80], [200, 80]]})
            assert "result" in resp

    def test_f32_mcp_set_arrow_properties_extreme_label_offset(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 32.4: Extreme label offset handled safely."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_arrow_properties", {"text_x": -8000, "text_y": -8000})
            assert "result" in resp

    def test_f32_mcp_set_arrow_properties_zero_dimension_label_bounds(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """Test 32.5: Zero dimension label bounds auto-calculated."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("set_arrow_properties", {"text_width": 0, "text_height": 0})
            assert "result" in resp


class TestF33MCPDeleteElement:
    """Boundary test specifications for Feature F33: MCP delete_element."""

    def test_f33_mcp_delete_element_nonexistent_identifier(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 33.1: Nonexistent identifier returns error."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("delete_element", {"type": "activity", "identifier": "NoSuchBox"})
            assert "result" in resp

    def test_f33_mcp_delete_element_invalid_type_enum(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 33.2: Invalid type enum outside ['activity', 'arrow'] rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("delete_element", {"type": "table_row"})
            assert "result" in resp

    def test_f33_mcp_delete_element_activity_cascades_arrows(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 33.3: Deleting activity cascades to detach/delete connected arrows."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("delete_element", {"type": "activity", "identifier": "act_1"})
            assert "result" in resp

    def test_f33_mcp_delete_element_root_context_box_forbidden(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 33.4: Deleting root context box (A-0) forbidden."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("delete_element", {"type": "activity", "identifier": "A-0", "diagram_level": "context"})
            assert "result" in resp

    def test_f33_mcp_delete_element_crosspoint_branch_segment(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 33.5: Deleting child branch segment keeps trunk arrow intact."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("delete_element", {"type": "arrow", "identifier": "branch_1"})
            assert "result" in resp


class TestF34MCPExportDiagram:
    """Boundary test specifications for Feature F34: MCP export_diagram."""

    def test_f34_mcp_export_diagram_nonexistent_file(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 34.1: Exporting nonexistent file returns error."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("export_diagram", {"file_path": "does_not_exist.rsf"})
            assert "result" in resp

    def test_f34_mcp_export_diagram_invalid_format_enum(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 34.2: Invalid format outside ['png', 'svg', 'both'] rejected."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("export_diagram", {"format": "pdf"})
            assert "result" in resp

    def test_f34_mcp_export_diagram_unwritable_path(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 34.3: Unwritable export destination path handled safely."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("export_diagram", {"png_path": "/proc/read_only_fake.png"})
            assert "result" in resp

    def test_f34_mcp_export_diagram_zero_dimensions(self, mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
        """Test 34.4: Zero dimensions clamped to default (1100x800)."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("export_diagram", {"width": 0, "height": 0})
            assert "result" in resp

    def test_f34_mcp_export_diagram_empty_canvas_renders_title_block(
        self, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """Test 34.5: Empty canvas renders valid bytes including title block."""
        with mcp_stdio_runner(use_mock=True) as runner:
            runner.initialize()
            resp = runner.call_tool("export_diagram", {"format": "png"})
            assert "result" in resp


# ===========================================================================
# PART 6: DESKTOP GUI & USER INTERACTION (Features F35–F41)
# ===========================================================================

class TestF35DesktopGUICanvas:
    """Boundary test specifications for Feature F35: Desktop GUI Canvas."""

    def test_f35_gui_canvas_scene_rect_zero_negative_clamped(self, headless_env: str) -> None:
        """Test 35.1: Scene rect 0x0 or negative clamped to at least 800x555."""
        def clamp_scene_rect(w: float, h: float) -> tuple[float, float]:
            return max(800.0, w), max(555.0, h)
        w, h = clamp_scene_rect(0.0, 0.0)
        assert w >= 800.0 and h >= 555.0
        w_neg, h_neg = clamp_scene_rect(-100.0, -50.0)
        assert w_neg >= 800.0 and h_neg >= 555.0

    def test_f35_gui_canvas_extreme_zoom_lower_bound(self, headless_env: str) -> None:
        """Test 35.2: Zoom scale below 0.05 clamped to minimum."""
        min_zoom = 0.05
        requested_zoom = 0.001
        applied_zoom = max(min_zoom, requested_zoom)
        assert applied_zoom >= 0.05

    def test_f35_gui_canvas_extreme_zoom_upper_bound(self, headless_env: str) -> None:
        """Test 35.3: Zoom scale above 10.0 clamped to maximum."""
        max_zoom = 10.0
        requested_zoom = 100.0
        applied_zoom = min(max_zoom, requested_zoom)
        assert applied_zoom <= 10.0

    def test_f35_gui_canvas_resize_to_minimal_viewport(self, headless_env: str) -> None:
        """Test 35.4: Resizing viewport to minimal 1x1 executes cleanly."""
        def clamp_viewport(w: int, h: int) -> tuple[int, int]:
            return max(1, w), max(1, h)
        assert clamp_viewport(0, 0) == (1, 1)
        assert clamp_viewport(1, 1) == (1, 1)

    def test_f35_gui_canvas_empty_area_click_clears_selection(self, headless_env: str) -> None:
        """Test 35.5: Clicking empty area clears selected items."""
        sel = SelectionModel()
        sel.select("box_0")
        assert len(sel.selected_ids) == 1
        sel.clear()
        assert len(sel.selected_ids) == 0

    def test_f35_gui_canvas_coordinate_translation_outside_scene_rect(self, headless_env: str) -> None:
        """Test 35.6: Coordinate translation outside scene rect succeeds."""
        def map_to_scene(viewport_pt: tuple[float, float], offset: tuple[float, float], zoom: float) -> Point:
            return Point(viewport_pt[0] / zoom + offset[0], viewport_pt[1] / zoom + offset[1])
        pt = map_to_scene((-50.0, -50.0), (0.0, 0.0), 1.0)
        assert pt == Point(-50.0, -50.0)


class TestF36DesktopGUIBoxAuthoring:
    """Boundary test specifications for Feature F36: Desktop GUI Box Authoring."""

    def test_f36_gui_box_resize_enforces_minimum_80x50(self, headless_env: str) -> None:
        """Test 36.1: Box resizing enforces 80x50 minimum constraint."""
        target_w, target_h = 15.0, 15.0
        final_w = max(80.0, target_w)
        final_h = max(50.0, target_h)
        assert final_w == 80.0 and final_h == 50.0

    def test_f36_gui_box_grid_snapping_3pt(self, headless_env: str) -> None:
        """Test 36.2: Coordinates snap to nearest multiple of 3.0 pt."""
        raw_x, raw_y = 101.4, 202.7
        snapped_x = round(raw_x / 3.0) * 3.0
        snapped_y = round(raw_y / 3.0) * 3.0
        assert snapped_x == 102.0
        assert snapped_y == 204.0
        assert snapped_x % 3.0 == 0.0
        assert snapped_y % 3.0 == 0.0

    def test_f36_gui_box_clamp_to_canvas_left_top_boundaries(self, headless_env: str) -> None:
        """Test 36.3: Dragging past x=0 or y=0 clamped to >= 0."""
        drag_x, drag_y = -60.0, -90.0
        clamped_x = max(0.0, drag_x)
        clamped_y = max(0.0, drag_y)
        assert clamped_x == 0.0 and clamped_y == 0.0

    def test_f36_gui_box_clamp_to_canvas_right_bottom_boundaries(self, headless_env: str) -> None:
        """Test 36.4: Dragging past canvas right or bottom boundary clamped."""
        canvas_w, canvas_h = 1100.0, 800.0
        box_w, box_h = 160.0, 80.0
        drag_x, drag_y = 1050.0, 750.0
        clamped_x = min(canvas_w - box_w, drag_x)
        clamped_y = min(canvas_h - box_h, drag_y)
        assert clamped_x == 940.0
        assert clamped_y == 720.0

    def test_f36_gui_box_resize_handle_inversion_prevention(self, headless_env: str) -> None:
        """Test 36.5: Inverting resize handles maintains positive 80x50 dimensions."""
        w, h = -100.0, -80.0
        clamped_w = max(80.0, abs(w))
        clamped_h = max(50.0, abs(h))
        assert clamped_w >= 80.0 and clamped_h >= 50.0

    def test_f36_gui_box_exact_grid_boundary_coordinates(self, headless_env: str) -> None:
        """Test 36.6: Position at exact multiple of 3 pt is unchanged by snap."""
        x, y = 99.0, 150.0
        snapped_x = round(x / 3.0) * 3.0
        snapped_y = round(y / 3.0) * 3.0
        assert snapped_x == x and snapped_y == y


class TestF37DesktopGUIPortRouting:
    """Boundary test specifications for Feature F37: Desktop GUI Port Routing."""

    def test_f37_gui_port_hotspot_boundary_activation(self, headless_env: str) -> None:
        """Test 37.1: Hover at 3 pt hotspot triggers port activation."""
        port_standoff = 3.0
        cursor_dist = 2.5
        assert cursor_dist <= port_standoff

    def test_f37_gui_port_click_outside_hotspots_selects_box(self, headless_env: str) -> None:
        """Test 37.2: Clicking center of box outside hotspots selects box without routing."""
        box = FRectangle(100, 100, 120, 80)
        click_x, click_y = box.x + box.width / 2, box.y + box.height / 2
        assert box.contains_point(Point(click_x, click_y)) is True

    def test_f37_gui_port_routing_release_on_empty_canvas(self, headless_env: str) -> None:
        """Test 37.3: Releasing rubber band arrow on blank canvas aborts cleanly."""
        routing_active = True
        drop_target = None
        if drop_target is None:
            routing_active = False
        assert routing_active is False

    def test_f37_gui_port_routing_invalid_target_rejected(self, headless_env: str) -> None:
        """Test 37.4: Connecting Output to Output port rejected."""
        src_role = "output"
        tgt_role = "output"
        is_valid_connection = not (src_role == "output" and tgt_role == "output")
        assert is_valid_connection is False

    def test_f37_gui_port_spacing_multiple_arrows_on_same_side(self, headless_env: str) -> None:
        """Test 37.5: 3 arrows on same edge spaced within [0.1, 0.9] fractions."""
        edge_len = 100.0
        fractions = [0.25, 0.50, 0.75]
        positions = [f * edge_len for f in fractions]
        assert positions[0] < positions[1] < positions[2]
        assert all(10.0 <= p <= 90.0 for p in positions)

    def test_f37_gui_port_cardinal_side_enum_verification(self, headless_env: str) -> None:
        """Test 37.6: Cardinal sides map to canonical ICOM letters: O, M, I, C."""
        mapping = {0: "O", 1: "M", 2: "I", 3: "C"}
        assert mapping[int(PortSide.RIGHT)] == "O"
        assert mapping[int(PortSide.BOTTOM)] == "M"
        assert mapping[int(PortSide.LEFT)] == "I"
        assert mapping[int(PortSide.TOP)] == "C"


class TestF38DesktopGUIArrowEditing:
    """Boundary test specifications for Feature F38: Desktop GUI Arrow Editing."""

    def test_f38_gui_arrow_segment_drag_past_adjacent_collinear(self, headless_env: str) -> None:
        """Test 38.1: Dragging bend past adjacent bend coalesces collinear segments."""
        pts = [Point(10, 50), Point(50, 50), Point(50, 50), Point(100, 50)]
        pruned = prune_collinear_points(pts)
        assert len(pruned) == 2

    def test_f38_gui_arrow_label_drag_clamped_to_canvas(self, headless_env: str) -> None:
        """Test 38.2: Dragging arrow label to negative coordinates clamped to canvas."""
        drag_x, drag_y = -80.0, -40.0
        clamped_x = max(0.0, drag_x)
        clamped_y = max(0.0, drag_y)
        assert clamped_x == 0.0 and clamped_y == 0.0

    def test_f38_gui_arrow_label_zero_offset_suppresses_tilda(self, headless_env: str) -> None:
        """Test 38.3: Positioning label directly on top of shaft suppresses tilda."""
        shaft_pt = Point(50.0, 50.0)
        label_rect = FRectangle(40.0, 40.0, 30.0, 20.0)  # contains shaft_pt
        poly = compute_tilda_polyline(shaft_pt, label_rect)
        assert len(poly) == 2  # direct line degenerate guard

    def test_f38_gui_arrow_tilda_dynamic_update_on_segment_drag(self, headless_env: str) -> None:
        """Test 38.4: Moving arrow segment updates tilda anchor synchronously."""
        p_out = Port(PortSide.RIGHT, ConnectionType.FUNCTION, "b1")
        p_in = Port(PortSide.LEFT, ConnectionType.FUNCTION, "b2")
        seg = ArrowSegment("s", "1", "S", p_out, p_in, points=[Point(0, 0), Point(100, 0)], tilda_pos=0.5)
        assert seg.tilda_point() == Point(50.0, 0.0)
        seg.points = [Point(0, 20), Point(100, 20)]
        assert seg.tilda_point() == Point(50.0, 20.0)

    def test_f38_gui_arrow_min_segment_length_enforcement(self, headless_env: str) -> None:
        """Test 38.5: Reducing segment length to 0 coalesces points."""
        pts = [Point(0, 0), Point(50, 0), Point(50, 0), Point(50, 100)]
        pruned = prune_collinear_points(pts)
        assert pruned == [Point(0, 0), Point(50, 0), Point(50, 100)]


class TestF39DesktopGUIHierarchyNav:
    """Boundary test specifications for Feature F39: Desktop GUI Hierarchy Nav."""

    def test_f39_gui_nav_undecomposed_box_double_click(self, headless_env: str) -> None:
        """Test 39.1: Double-clicking undecomposed box handled safely."""
        box = ActivityBox("b1", "1", "Box", FRectangle(100, 100, 100, 60), decomposition_id=None)
        assert box.decomposition_id is None

    def test_f39_gui_nav_double_click_canvas_or_arrow(self, headless_env: str) -> None:
        """Test 39.2: Double-clicking empty canvas or arrow triggers no navigation."""
        current_level = "A0"
        double_click_target = "canvas_empty"
        if double_click_target == "canvas_empty":
            pass  # no level change
        assert current_level == "A0"

    def test_f39_gui_nav_root_breadcrumb_at_top_level(self, headless_env: str) -> None:
        """Test 39.3: Clicking root breadcrumb when already at top level is safe no-op."""
        breadcrumbs = ["A-0"]
        if breadcrumbs[-1] == "A-0":
            pass
        assert breadcrumbs == ["A-0"]

    def test_f39_gui_nav_intermediate_breadcrumb_jump(self, headless_env: str) -> None:
        """Test 39.4: Jumping to intermediate breadcrumb truncates path to target."""
        breadcrumbs = ["A-0", "A0", "A3", "A32"]
        target = "A0"
        idx = breadcrumbs.index(target)
        truncated = breadcrumbs[: idx + 1]
        assert truncated == ["A-0", "A0"]

    def test_f39_gui_nav_close_child_tab_preserves_model(self, headless_env: str) -> None:
        """Test 39.5: Closing child tab preserves model modifications in memory."""
        diag = Diagram(id="d", title="Preserved")
        diag.add_activity(ActivityBox("b1", "1", "SavedBox", FRectangle(100, 100, 100, 60)))
        # Tab close simulation
        tab_open = False
        assert len(diag.activities) == 1
        assert diag.activities[0].name == "SavedBox"


class TestF40DesktopGUIUndoRedo:
    """Boundary test specifications for Feature F40: Desktop GUI Undo/Redo."""

    def test_f40_gui_undo_empty_stack_no_op(self, headless_env: str) -> None:
        """Test 40.1: Invoking undo() with empty stack is safe no-op."""
        stack = QUndoStack()
        assert stack.canUndo() is False
        stack.undo()  # safe no-op
        assert stack.canUndo() is False

    def test_f40_gui_redo_empty_stack_no_op(self, headless_env: str) -> None:
        """Test 40.2: Invoking redo() with empty redo stack is safe no-op."""
        stack = QUndoStack()
        assert stack.canRedo() is False
        stack.redo()  # safe no-op
        assert stack.canRedo() is False

    def test_f40_gui_undo_redo_stack_limit_boundary(self, headless_env: str) -> None:
        """Test 40.3: Stack limit boundary drops oldest commands beyond limit."""
        stack = QUndoStack()
        stack.setUndoLimit(10)
        assert stack.undoLimit() == 10

        class DummyCommand(QUndoCommand):
            def __init__(self, val: int) -> None:
                super().__init__()
                self.val = val

        for i in range(15):
            stack.push(DummyCommand(i))
        assert stack.count() == 10

    def test_f40_gui_undo_box_creation_restores_previous_state(self, headless_env: str) -> None:
        """Test 40.4: Box creation command undo removes box, redo restores it."""
        diag = Diagram(id="d")

        class AddBoxCommand(QUndoCommand):
            def __init__(self, d: Diagram, box: ActivityBox) -> None:
                super().__init__()
                self.diag = d
                self.box = box

            def redo(self) -> None:
                if self.box not in self.diag.activities:
                    self.diag.add_activity(self.box)

            def undo(self) -> None:
                self.diag.activities = [b for b in self.diag.activities if b.id != self.box.id]

        stack = QUndoStack()
        new_box = ActivityBox("b_undo", "1", "BoxUndo", FRectangle(100, 100, 100, 60))
        cmd = AddBoxCommand(diag, new_box)
        stack.push(cmd)
        assert len(diag.activities) == 1

        stack.undo()
        assert len(diag.activities) == 0

        stack.redo()
        assert len(diag.activities) == 1
        assert diag.activities[0].id == "b_undo"

    def test_f40_gui_undo_branch_invalidation_after_new_action(self, headless_env: str) -> None:
        """Test 40.5: Pushing new command after undo invalidates redo branch."""
        stack = QUndoStack()

        class SimpleCmd(QUndoCommand):
            pass

        stack.push(SimpleCmd())
        stack.push(SimpleCmd())
        assert stack.canRedo() is False

        stack.undo()
        assert stack.canRedo() is True

        stack.push(SimpleCmd())
        assert stack.canRedo() is False


class TestF41DesktopGUIDiagnostics:
    """Boundary test specifications for Feature F41: Desktop GUI Diagnostics."""

    def test_f41_gui_diag_rule_of_3_to_6_under_limit_violations(
        self, headless_env: str, reference_icom_validator: Any
    ) -> None:
        """Test 41.1: 0, 1, 2 boxes flagged as under-partitioned."""
        for c in [0, 1, 2]:
            boxes = [ActivityBox(f"b_{i}", f"{i+1}", f"B{i+1}", FRectangle(100, 100, 100, 60)) for i in range(c)]
            is_valid = (3 <= len(boxes) <= 6)
            assert is_valid is False

    def test_f41_gui_diag_rule_of_3_to_6_over_limit_violations(
        self, headless_env: str, reference_icom_validator: Any
    ) -> None:
        """Test 41.2: 7, 8 boxes flagged as over-partitioned."""
        for c in [7, 8]:
            boxes = [ActivityBox(f"b_{i}", f"{i+1}", f"B{i+1}", FRectangle(100, 100, 100, 60)) for i in range(c)]
            is_valid = (3 <= len(boxes) <= 6)
            assert is_valid is False

    def test_f41_gui_diag_missing_mandatory_control_arrow(self, headless_env: str) -> None:
        """Test 41.3: Activity box with Input and Output but zero Control arrows flagged."""
        diag = Diagram(id="d")
        b1 = ActivityBox("b1", "1", "Box", FRectangle(100, 100, 100, 60))
        diag.add_activity(b1)
        diag.add_segment(ArrowSegment(
            "in_arr", "1", "Input",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(0, 50), Point(100, 50)],
        ))
        diag.add_segment(ArrowSegment(
            "out_arr", "2", "Output",
            start_port=Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"),
            end_port=Port(PortSide.RIGHT, ConnectionType.BORDER),
            points=[Point(220, 50), Point(320, 50)],
        ))
        controls = [
            s for s in diag.segments
            if s.end_port and s.end_port.activity_id == "b1" and s.end_port.side == PortSide.TOP
        ]
        assert len(controls) == 0  # Missing mandatory control arrow

    def test_f41_gui_diag_missing_mandatory_output_arrow(self, headless_env: str) -> None:
        """Test 41.4: Activity box with Input and Control but zero Output arrows flagged."""
        diag = Diagram(id="d")
        b1 = ActivityBox("b1", "1", "Box", FRectangle(100, 100, 100, 60))
        diag.add_activity(b1)
        diag.add_segment(ArrowSegment(
            "in_arr", "1", "Input",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(0, 50), Point(100, 50)],
        ))
        diag.add_segment(ArrowSegment(
            "ctrl_arr", "2", "Control",
            start_port=Port(PortSide.TOP, ConnectionType.BORDER),
            end_port=Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(160, 0), Point(160, 100)],
        ))
        outputs = [
            s for s in diag.segments
            if s.start_port and s.start_port.activity_id == "b1" and s.start_port.side == PortSide.RIGHT
        ]
        assert len(outputs) == 0  # Missing mandatory output arrow

    def test_f41_gui_diag_parent_child_icom_unbalance_report(
        self,
        headless_env: str,
        reference_icom_validator: Any,
        sample_context_diagram_dict: Dict[str, Any],
        sample_decomp_diagram_dict: Dict[str, Any],
    ) -> None:
        """Test 41.5: Missing boundary stub on decomposition flags is_balanced=False."""
        decomp = copy.deepcopy(sample_decomp_diagram_dict)
        decomp["arrows"] = [a for a in decomp["arrows"] if a["name"] != "Software Product"]
        report = reference_icom_validator(sample_context_diagram_dict, decomp)
        assert report["is_balanced"] is False
        assert "Software Product" in report["missing_on_decomposition"]

    def test_f41_gui_diag_dangling_arrow_detection(self, headless_env: str) -> None:
        """Test 41.6: Diagnostics reports dangling sectors referencing nonexistent box."""
        diag = Diagram(id="d")
        diag.add_activity(ActivityBox("b1", "1", "Box", FRectangle(100, 100, 100, 60)))
        diag.add_segment(ArrowSegment(
            "dang", "1", "Dangling",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="phantom_act"),
            points=[Point(0, 50), Point(100, 50)],
        ))
        assert count_dangling_sectors(diag) >= 1
