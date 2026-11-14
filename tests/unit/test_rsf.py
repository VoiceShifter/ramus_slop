"""Comprehensive unit tests for Ramus RSF Dual Persistence Engine.

Tests cover:
1. ByteA signed (+128/-128 offset) hex codec
2. Java short English date formatting and parsing
3. Relational XML table serialization (TableToXML) and parsing (XMLToTable)
4. RSF ZIP archive packaging, metadata, sequence counters, and V1/V2 loading/saving
"""
from __future__ import annotations

from datetime import datetime
import io
from pathlib import Path
import tempfile
import pytest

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
    Stream,
)
from slop_ramus.persistence.rsf_archive import (
    PropertiesCodec,
    RSFArchive,
    color_hex_to_int32,
    int32_to_color_hex,
    load_rsf,
    open_rsf,
    save_rsf,
)
from slop_ramus.persistence.rsf_bytea import (
    ByteACodec,
    decode_bytea,
    decode_bytea_hex,
    encode_bytea,
    encode_bytea_hex,
)
from slop_ramus.persistence.rsf_xml import (
    RSFField,
    RSFTable,
    TableToXML,
    XMLToTable,
    format_rsf_date,
    parse_rsf_date,
    parse_rsf_table,
    serialize_rsf_table,
)


# ===========================================================================
# 1. ByteA Codec Unit Tests
# ===========================================================================

def test_bytea_known_vectors():
    """Verify exact parity with legacy Ramus Java TableToXML.java and XMLToTable.java."""
    assert encode_bytea(b"\x00") == "80"
    assert encode_bytea(b"\x80") == "00"
    assert encode_bytea(b"\x7F") == "FF"
    assert encode_bytea(b"\xFF") == "7F"

    assert decode_bytea("80") == b"\x00"
    assert decode_bytea("00") == b"\x80"
    assert decode_bytea("FF") == b"\x7F"
    assert decode_bytea("7F") == b"\xFF"


def test_bytea_all_256_bytes_roundtrip():
    """Verify lossless roundtrip across all 256 possible byte values."""
    all_bytes = bytes(range(256))
    encoded = encode_bytea(all_bytes)
    assert len(encoded) == 512
    decoded = decode_bytea(encoded)
    assert decoded == all_bytes


def test_bytea_empty_and_types():
    """Test empty inputs, bytearray, memoryview, and uppercase/lowercase tolerance."""
    assert encode_bytea(b"") == ""
    assert decode_bytea("") == b""

    # bytearray and memoryview
    ba = bytearray(b"\x01\x02\x03")
    assert encode_bytea(ba) == "818283"
    mv = memoryview(b"\x10\x20")
    assert encode_bytea(mv) == "90A0"

    # Lowercase hex decoding
    assert decode_bytea("818283".lower()) == b"\x01\x02\x03"
    assert decode_bytea("90a0") == b"\x10\x20"

    # Codec class and aliases
    assert ByteACodec.encode(b"\x00") == "80"
    assert ByteACodec.decode("80") == b"\x00"
    assert encode_bytea_hex(b"\x00") == "80"
    assert decode_bytea_hex("80") == b"\x00"


def test_bytea_error_handling():
    """Test invalid types, odd lengths, and illegal characters raise errors."""
    with pytest.raises(TypeError):
        encode_bytea("not bytes")  # type: ignore

    with pytest.raises(TypeError):
        decode_bytea(12345)  # type: ignore

    with pytest.raises(ValueError, match="even"):
        decode_bytea("123")

    with pytest.raises(ValueError, match="Invalid hexadecimal"):
        decode_bytea("ZZ")


# ===========================================================================
# 2. Short English Date Formatting and Parsing Unit Tests
# ===========================================================================

def test_rsf_date_formatting():
    """Test short English date format without leading zeros (M/d/yy h:mm a)."""
    assert format_rsf_date(datetime(2009, 10, 17, 15, 37)) == "10/17/09 3:37 PM"
    assert format_rsf_date(datetime(2009, 9, 3, 17, 23)) == "9/3/09 5:23 PM"
    assert format_rsf_date(datetime(2026, 10, 6, 11, 16)) == "10/6/26 11:16 AM"
    assert format_rsf_date(datetime(2020, 1, 1, 0, 0)) == "1/1/20 12:00 AM"
    assert format_rsf_date(datetime(2020, 1, 1, 12, 0)) == "1/1/20 12:00 PM"


def test_rsf_date_parsing():
    """Test parsing short English dates (with and without comma) and ISO timestamps."""
    d1 = parse_rsf_date("9/3/09 5:23 PM")
    assert d1.year == 2009 and d1.month == 9 and d1.day == 3 and d1.hour == 17 and d1.minute == 23

    d2 = parse_rsf_date("10/6/26, 11:16 AM")
    assert d2.year == 2026 and d2.month == 10 and d2.day == 6 and d2.hour == 11 and d2.minute == 16

    d3 = parse_rsf_date("2026-10-06 11:16:00")
    assert d3.year == 2026 and d3.month == 10 and d3.day == 6

    d4 = parse_rsf_date("2026-10-06T11:16:00")
    assert d4.year == 2026 and d4.month == 10 and d4.day == 6

    with pytest.raises(ValueError):
        parse_rsf_date("invalid-date-string")


# ===========================================================================
# 3. RSF Table & XML Serialization / Parsing Unit Tests
# ===========================================================================

def test_xml_omitted_null_tags():
    """Verify that columns with None values omit <f> tags, and parse back as None."""
    fields = [
        RSFField(id=0, name="COL_A", type="INTEGER"),
        RSFField(id=1, name="COL_B", type="CLOB"),
        RSFField(id=2, name="COL_C", type="DOUBLE"),
    ]
    table = RSFTable(name="test_nulls", fields=fields)
    table.add_row({"COL_A": 42, "COL_B": None, "COL_C": 3.14})

    xml_str = TableToXML.dump_to_string(table)
    assert '<f id="0">42</f>' in xml_str
    assert '<f id="1">' not in xml_str  # Completely omitted!
    assert '<f id="2">3.14</f>' in xml_str

    parsed = XMLToTable.parse_from_string(xml_str)
    assert len(parsed) == 1
    assert parsed[0]["COL_A"] == 42
    assert parsed[0]["COL_B"] is None
    assert parsed[0]["COL_C"] == 3.14


def test_xml_empty_string_vs_omitted():
    """Verify that empty string/bytes produce <f id='N'/> and parse as empty, not None."""
    fields = [
        RSFField(id=0, name="STR_COL", type="CLOB"),
        RSFField(id=1, name="BIN_COL", type="VARBINARY"),
    ]
    table = RSFTable(name="test_empty", fields=fields)
    table.add_row({"STR_COL": "", "BIN_COL": b""})
    table.add_row({"STR_COL": None, "BIN_COL": None})

    xml_str = TableToXML.dump_to_string(table)
    assert '<f id="0"/>' in xml_str
    assert '<f id="1"/>' in xml_str

    parsed = XMLToTable.parse_from_string(xml_str)
    assert len(parsed) == 2
    # Row 0: present empty tag
    assert parsed[0]["STR_COL"] == ""
    assert parsed[0]["BIN_COL"] == b""
    # Row 1: omitted tag
    assert parsed[1]["STR_COL"] is None
    assert parsed[1]["BIN_COL"] is None


def test_xml_all_types_roundtrip():
    """Verify conversion of INTEGER, LONG, DOUBLE, BOOLEAN, VARCHAR, TIMESTAMP, BYTEA."""
    fields = [
        RSFField(id=0, name="F_INT", type="INTEGER"),
        RSFField(id=1, name="F_LONG", type="BIGINT"),
        RSFField(id=2, name="F_DBL", type="DOUBLE"),
        RSFField(id=3, name="F_BOOL", type="BOOLEAN"),
        RSFField(id=4, name="F_STR", type="VARCHAR"),
        RSFField(id=5, name="F_DATE", type="TIMESTAMP"),
        RSFField(id=6, name="F_BIN", type="BYTEA"),
    ]
    table = RSFTable(name="all_types", fields=fields)
    dt = datetime(2026, 11, 14, 14, 30)
    table.add_row({
        "F_INT": 123,
        "F_LONG": 9876543210,
        "F_DBL": 2.71828,
        "F_BOOL": True,
        "F_STR": "Testing Types",
        "F_DATE": dt,
        "F_BIN": b"\xCA\xFE\xBA\xBE",
    })

    xml_str = TableToXML.dump_to_string(table)
    parsed = XMLToTable.parse_from_string(xml_str)
    row = parsed[0]

    assert row["F_INT"] == 123
    assert row["F_LONG"] == 9876543210
    assert pytest.approx(row["F_DBL"], 1e-4) == 2.71828
    assert row["F_BOOL"] is True
    assert row["F_STR"] == "Testing Types"
    assert row["F_DATE"].year == 2026 and row["F_DATE"].month == 11 and row["F_DATE"].day == 14
    assert row["F_BIN"] == b"\xCA\xFE\xBA\xBE"


def test_xml_special_characters_escaping():
    """Verify XML special characters (& < > " ') are safely escaped and unescaped."""
    fields = [RSFField(id=0, name="TEXT_VAL", type="CLOB")]
    table = RSFTable(name="escaped", fields=fields)
    table.add_row({"TEXT_VAL": "AT&T <Special> 'Quotes' & \"Ampersand\""})

    xml_str = TableToXML.dump_to_string(table)
    assert "&amp;" in xml_str
    assert "&lt;" in xml_str
    assert "&gt;" in xml_str

    parsed = XMLToTable.parse_from_string(xml_str)
    assert parsed[0]["TEXT_VAL"] == "AT&T <Special> 'Quotes' & \"Ampersand\""


def test_xml_streaming_iter_rows():
    """Verify XMLToTable.iter_rows streams rows identically to parse()."""
    fields = [RSFField(id=0, name="NUM", type="INTEGER")]
    table = RSFTable(name="streaming", fields=fields)
    for i in range(10):
        table.add_row({"NUM": i})

    xml_str = TableToXML.dump_to_string(table)
    parser = XMLToTable(xml_str)
    streamed_nums = [r["NUM"] for r in parser.iter_rows()]
    assert streamed_nums == list(range(10))


# ===========================================================================
# 4. Color and Properties Codec Unit Tests
# ===========================================================================

def test_color_hex_and_int32_conversion():
    """Verify ARGB signed 32-bit integer <-> hex string conversions."""
    # Java background color #FFFFEB is -21
    assert color_hex_to_int32("#FFFFEB") == -21
    assert int32_to_color_hex(-21) == "#FFFFEB"

    # Foreground black #000000 is -16777216
    assert color_hex_to_int32("#000000") == -16777216
    assert int32_to_color_hex(-16777216) == "#000000"

    # White #FFFFFF is -1
    assert color_hex_to_int32("#FFFFFF") == -1
    assert int32_to_color_hex(-1) == "#FFFFFF"


def test_properties_codec_xml():
    """Verify Java XML Properties encoder and decoder."""
    props = {
        "ApplicationName": "Ramus",
        "ApplicationVersion": "2.0.2",
        "PluginCount": "2",
        "Plugin_0": "Core",
        "Plugin_1": "IDEF0",
    }
    encoded = PropertiesCodec.encode(props, "Test comment")
    assert b"<!DOCTYPE properties SYSTEM" in encoded
    assert b'<entry key="ApplicationName">Ramus</entry>' in encoded

    decoded = PropertiesCodec.decode(encoded)
    assert decoded["ApplicationName"] == "Ramus"
    assert decoded["ApplicationVersion"] == "2.0.2"
    assert decoded["Plugin_0"] == "Core"


# ===========================================================================
# 5. RSF Archive & Real Sample Loading Unit Tests
# ===========================================================================

def test_load_sample_modern_v2_rsf():
    """Load real-world modern Version 2+ archive test_diagram.rsf."""
    sample_path = Path("/home/username/Projects/ramus/build/tmp/test_diagram.rsf")
    if not sample_path.exists():
        pytest.skip("Sample test_diagram.rsf not found on disk")

    diag = load_rsf(sample_path)
    assert len(diag.activities) == 3
    assert len(diag.segments) == 4
    assert len(diag.streams) == 4

    # Verify activities
    names = [a.name for a in diag.activities]
    assert "Activity 1: Manage Orders" in names
    assert "Activity 2: Assemble Goods" in names
    assert "Activity 3: Ship Goods" in names

    # Verify Manhattan orthogonal arrows
    for seg in diag.segments:
        assert seg.is_manhattan()


def test_load_sample_legacy_v1_fallback_rsf():
    """Load real-world legacy Version 1 archive Enterprise activity.rsf with binary stream fallback."""
    sample_path = Path("/home/username/Projects/ramus/dest/doc/en/Enterprise activity.rsf")
    if not sample_path.exists():
        pytest.skip("Sample Enterprise activity.rsf not found on disk")

    diag = load_rsf(sample_path)
    assert len(diag.activities) > 0
    assert len(diag.segments) > 0


def test_rsf_roundtrip_synthetic_diagram():
    """Verify full fidelity roundtrip saving and loading a synthetic Diagram."""
    diag = Diagram(id="1", title="Synthetic Model", node_index="A0")
    b1 = ActivityBox(id="10", node_number="1", name="Step Alpha", bounds=FRectangle(100, 100, 150, 80))
    b2 = ActivityBox(id="20", node_number="2", name="Step Beta", bounds=FRectangle(350, 100, 150, 80))
    diag.add_activity(b1)
    diag.add_activity(b2)

    st = Stream(id="100", name="Material Stream")
    diag.add_stream(st)

    p_start = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="10")
    p_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="20")
    pts = [Point(250, 140), Point(300, 140), Point(300, 140), Point(350, 140)]

    seg = ArrowSegment(
        id="50",
        stream_id="100",
        stream_name="Material Stream",
        start_port=p_start,
        end_port=p_end,
        points=pts,
        show_tilda=True,
        tilda_pos=0.6,
        text="Material Stream",
        text_bounds=FRectangle(270, 120, 80, 20),
    )
    diag.add_segment(seg)

    with tempfile.NamedTemporaryFile(suffix=".rsf", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        save_rsf(diag, tmp_path)
        loaded = load_rsf(tmp_path)

        assert len(loaded.activities) == 2
        assert loaded.activities[0].name == "Step Alpha"
        assert loaded.activities[1].name == "Step Beta"
        assert len(loaded.segments) == 1
        assert loaded.segments[0].stream_name == "Material Stream"
        assert len(loaded.segments[0].points) == 4
        assert loaded.segments[0].show_tilda is True
        assert pytest.approx(loaded.segments[0].tilda_pos, 1e-4) == 0.6
        assert len(loaded.streams) == 1
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_rsf_typo_column_preservation():
    """Verify that legacy Ramus column name typos (TEXT_HIEGHT, etc.) are strictly emitted."""
    diag = Diagram(id="3", title="Typo Verification")
    diag.add_activity(ActivityBox("1", "1", "Box", FRectangle(10, 10, 50, 50)))
    diag.add_segment(
        ArrowSegment(
            id="2",
            stream_id="1",
            stream_name="S",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.RIGHT, ConnectionType.BORDER),
            points=[Point(0, 0), Point(10, 0)],
            text_bounds=FRectangle(0, 0, 50, 20),
        )
    )

    with tempfile.NamedTemporaryFile(suffix=".rsf", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        save_rsf(diag, tmp_path)
        archive = open_rsf(tmp_path)

        # Check attribute_sector_properties.xml has TEXT_HIEGHT
        prop_tbl = archive.get_table("data/IDEF0/attribute_sector_properties.xml")
        assert prop_tbl is not None
        field_names = [f.name for f in prop_tbl.fields]
        assert "TEXT_HIEGHT" in field_names, "Legacy typo TEXT_HIEGHT must be preserved!"

        # Check attribute_model_preferences.xml has PROJECT_AUTOR
        pref_tbl = archive.get_table("data/IDEF0/attribute_model_preferences.xml")
        assert pref_tbl is not None
        pref_fields = [f.name for f in pref_tbl.fields]
        assert "PROJECT_AUTOR" in pref_fields, "Legacy typo PROJECT_AUTOR must be preserved!"

        # Check attribute_sectors.xml has TEXT_ALIGMENT
        sec_tbl = archive.get_table("data/IDEF0/attribute_sectors.xml")
        assert sec_tbl is not None
        sec_fields = [f.name for f in sec_tbl.fields]
        assert "TEXT_ALIGMENT" in sec_fields, "Legacy typo TEXT_ALIGMENT must be preserved!"

        # Check sequences.xml has ordinates__sequence with double underscore
        seqs = archive._sequences
        assert "ordinates__sequence" in seqs, "Legacy sequence key ordinates__sequence must have double underscore!"
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
