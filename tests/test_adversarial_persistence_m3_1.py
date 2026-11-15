"""Adversarial stress and verification suite for Milestone 3 (Dual Persistence Engine).

Authored by Challenger 1 (critic/specialist).
Empirically stress-tests:
1. ByteA Codec (rsf_bytea.py) with extreme sequences, multi-MB payloads, corruption.
2. Relational XML Engine (rsf_xml.py) with boundary data, XML injection, whitespace, nulls.
3. RSF ZIP Archive (rsf_archive.py) with modern V2 roundtrip, non-data entry byte preservation,
   and legacy V1 binary stream / attribute resolution.
"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import zipfile
import pytest

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port, Stream
from slop_ramus.persistence.rsf_archive import (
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
    parse_field_value,
)


# ===========================================================================
# 1. ByteA Adversarial Tests
# ===========================================================================

def test_bytea_multi_megabyte_stress():
    """Verify ByteA handles 5MB payload with exact lossless roundtrip."""
    payload = os.urandom(5 * 1024 * 1024)
    encoded = encode_bytea(payload)
    assert len(encoded) == 10 * 1024 * 1024
    decoded = decode_bytea(encoded)
    assert decoded == payload


def test_bytea_sliced_memoryview():
    """Verify ByteA works on non-contiguous or sliced memoryviews."""
    buf = bytearray(b"0123456789ABCDEF")
    mv = memoryview(buf)[2:10]  # sliced
    enc = encode_bytea(mv)
    dec = decode_bytea(enc)
    assert dec == b"23456789"


@pytest.mark.parametrize("corrupted_hex", [
    "A",
    "80F",
    "12345",
    "0G",
    "ZZ",
    "80 80",
    "80\n80",
    "80\t80",
    "０１",  # Unicode full-width digits
    "80\x0080",
])
def test_bytea_corrupted_hex_rejection(corrupted_hex: str):
    """Verify ByteA decoder strictly rejects odd lengths and illegal characters."""
    with pytest.raises(ValueError):
        decode_bytea(corrupted_hex)


# ===========================================================================
# 2. Relational XML Adversarial Tests
# ===========================================================================

def test_xml_relational_boundary_data():
    """Verify relational tables handle extreme integers, floats, nulls, and deep unicode."""
    tbl = RSFTable(name="stress_table")
    tbl.add_field("int_col", "INTEGER")
    tbl.add_field("long_col", "LONG")
    tbl.add_field("double_col", "DOUBLE")
    tbl.add_field("str_col", "VARCHAR")
    tbl.add_field("bool_col", "BOOLEAN")
    tbl.add_field("blob_col", "BYTEA")

    # Extreme boundaries
    tbl.add_row({
        "int_col": -2147483648,
        "long_col": -9223372036854775808,
        "double_col": -1.79e308,
        "str_col": "Min bounds",
        "bool_col": False,
        "blob_col": b"\x00\x01\x7f\x80\xff",
    })
    tbl.add_row({
        "int_col": 2147483647,
        "long_col": 9223372036854775807,
        "double_col": 1.79e308,
        "str_col": "Max bounds: Привет мир! 🚀 漢語 Ελληνικά & < > '",
        "bool_col": True,
        "blob_col": bytes(range(256)),
    })
    # All null row
    tbl.add_row({
        "int_col": None,
        "long_col": None,
        "double_col": None,
        "str_col": None,
        "bool_col": None,
        "blob_col": None,
    })
    # Empty string vs empty bytes
    tbl.add_row({
        "int_col": 0,
        "long_col": 0,
        "double_col": 0.0,
        "str_col": "",
        "bool_col": False,
        "blob_col": b"",
    })

    xml_text = TableToXML.dump_to_string(tbl)
    parsed = XMLToTable.parse_from_string(xml_text)

    assert len(parsed.rows) == 4
    # Row 0
    assert parsed.rows[0]["int_col"] == -2147483648
    assert parsed.rows[0]["long_col"] == -9223372036854775808
    assert parsed.rows[0]["blob_col"] == b"\x00\x01\x7f\x80\xff"

    # Row 1
    assert parsed.rows[1]["int_col"] == 2147483647
    assert parsed.rows[1]["long_col"] == 9223372036854775807
    assert "Привет мир! 🚀 漢語 Ελληνικά & < > '" in parsed.rows[1]["str_col"]
    assert parsed.rows[1]["blob_col"] == bytes(range(256))

    # Row 2 (all-null)
    assert all(v is None for v in parsed.rows[2].values())

    # Row 3 (empty str & bytes)
    assert parsed.rows[3]["str_col"] == ""
    assert parsed.rows[3]["blob_col"] == b""


def test_xml_reordered_and_missing_tags():
    """Verify XMLToTable correctly maps out-of-order and omitted <f id='N'> tags."""
    xml_data = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<table generate-from-table="test" generate-time="now" prefix="p_">\n'
        '<fields>\n'
        '  <field id="0" name="alpha" type="VARCHAR"/>\n'
        '  <field id="1" name="beta" type="INTEGER"/>\n'
        '  <field id="2" name="gamma" type="DOUBLE"/>\n'
        '</fields>\n'
        '<data>\n'
        '  <row>\n'
        '    <f id="2">99.5</f>\n'
        '    <f id="0">first</f>\n'
        '    <f id="1">10</f>\n'
        '  </row>\n'
        '  <row>\n'
        '    <f id="0">second</f>\n'
        '  </row>\n'
        '</data>\n'
        '</table>\n'
    )
    tbl = XMLToTable.parse_from_string(xml_data)
    assert len(tbl.rows) == 2
    assert tbl.rows[0]["alpha"] == "first"
    assert tbl.rows[0]["beta"] == 10
    assert tbl.rows[0]["gamma"] == 99.5

    assert tbl.rows[1]["alpha"] == "second"
    assert tbl.rows[1]["beta"] is None
    assert tbl.rows[1]["gamma"] is None


def test_xml_attribute_double_quote_escaping_bug():
    """Verify TableToXML escapes double quotes in attribute values properly."""
    tbl = RSFTable(name='table"with"quote', prefix='pre"fix')
    tbl.add_field('col"name', "VARCHAR")
    tbl.add_row({'col"name': "valid_value"})

    xml_text = TableToXML.dump_to_string(tbl)
    assert '&quot;' in xml_text
    parsed = XMLToTable.parse_from_string(xml_text)
    assert parsed.name == 'table"with"quote'
    assert parsed.prefix == 'pre"fix'
    assert parsed.rows[0]['col"name'] == 'valid_value'


def test_xml_whitespace_only_in_numeric_field_bug():
    """Verify whitespace-only string in integer/double field returns None without raising ValueError."""
    assert parse_field_value("   ", "INTEGER") is None
    assert parse_field_value("   ", "DOUBLE") is None
    assert parse_field_value("   ", "LONG") is None
    assert parse_field_value("   ", "BOOLEAN") is None
    assert parse_field_value("   ", "TIMESTAMP") is None
    assert parse_field_value("   ", "BYTEA") == b""
    assert parse_field_value("   ", "VARCHAR") == "   "


# ===========================================================================
# 3. RSF Archive Roundtrip & Sample File Tests
# ===========================================================================

def test_rsf_v2_modern_roundtrip_fidelity():
    """Verify modern V2 test_diagram.rsf roundtrips with full metamodel fidelity."""
    sample_path = Path("/home/username/Projects/ramus/build/tmp/test_diagram.rsf")
    if not sample_path.exists():
        pytest.skip("Sample test_diagram.rsf not found on disk")

    orig_diag = load_rsf(sample_path)
    assert len(orig_diag.activities) == 3
    assert len(orig_diag.segments) == 4
    assert len(orig_diag.streams) == 4

    with tempfile.NamedTemporaryFile(suffix=".rsf", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        save_rsf(orig_diag, tmp_path)
        reloaded = load_rsf(tmp_path)

        assert orig_diag.id == reloaded.id
        assert orig_diag.title == reloaded.title
        assert orig_diag.node_index == reloaded.node_index
        assert len(orig_diag.activities) == len(reloaded.activities)
        for a1, a2 in zip(orig_diag.activities, reloaded.activities):
            assert a1.id == a2.id
            assert a1.name == a2.name
            assert a1.bounds == a2.bounds
            assert a1.background_color == a2.background_color
            assert a1.foreground_color == a2.foreground_color

        assert len(orig_diag.segments) == len(reloaded.segments)
        for s1, s2 in zip(orig_diag.segments, reloaded.segments):
            assert s1.id == s2.id
            assert s1.stream_name == s2.stream_name
            assert s1.points == s2.points
            assert s1.show_text == s2.show_text
            assert s1.show_tilda == s2.show_tilda
            assert s1.tilda_pos == s2.tilda_pos
            assert s1.start_port.connection_type == s2.start_port.connection_type
            assert s1.start_port.side == s2.start_port.side
            assert s1.end_port.connection_type == s2.end_port.connection_type
            assert s1.end_port.side == s2.end_port.side

        assert len(orig_diag.crosspoints) == len(reloaded.crosspoints) == 8
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_rsf_non_data_zip_entries_byte_preservation():
    """Verify non-data entries (properties/, user/) are preserved byte-for-byte on archive export."""
    sample_path = Path("/home/username/Projects/ramus/dest/doc/en/Enterprise activity.rsf")
    if not sample_path.exists():
        pytest.skip("Sample Enterprise activity.rsf not found on disk")

    orig_archive = open_rsf(sample_path)
    diag = load_rsf(sample_path)

    with tempfile.NamedTemporaryFile(suffix=".rsf", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        save_rsf(diag, tmp_path, original_archive=orig_archive)
        with zipfile.ZipFile(sample_path, "r") as z_orig, zipfile.ZipFile(tmp_path, "r") as z_saved:
            orig_names = set(z_orig.namelist())
            saved_names = set(z_saved.namelist())
            non_data_orig = [
                n for n in orig_names
                if not (n.startswith("data/") and n.endswith(".xml"))
                and n != "data/application_metadata.xml"
                and n != "data/sequences.xml"
            ]
            assert len(non_data_orig) >= 20
            for n in non_data_orig:
                assert n in saved_names, f"Missing non-data entry in saved archive: {n}"
                assert z_orig.read(n) == z_saved.read(n), f"Byte mismatch in entry: {n}"
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_rsf_v1_legacy_attribute_id_hardcoding_bug():
    """CHALLENGE / BUG REPRODUCTION: Hardcoded attribute IDs corrupt legacy V1 archive loading.

    In rsf_archive.py:
    ATTR_SECTOR_BORDER_START is hardcoded as 41 (in Enterprise activity.rsf it is 32)
    ATTR_SECTOR_BORDER_END is hardcoded as 42 (in Enterprise activity.rsf it is 33)
    ATTR_FUNCTION_SECTOR is hardcoded as 35 (in Enterprise activity.rsf it is 28)

    Consequence:
    1. Borders fail to match -> all arrow segments lose activity connections (activity_id becomes None)
       and are converted to ConnectionType.BORDER.
    2. diag_sector_ids check for attr 35 fails -> falls back to dumping ALL 317 sectors from all
       diagrams in the archive into this single diagram.
    """
    sample_path = Path("/home/username/Projects/ramus/dest/doc/en/Enterprise activity.rsf")
    if not sample_path.exists():
        pytest.skip("Sample Enterprise activity.rsf not found on disk")

    diag = load_rsf(sample_path, diagram_id="79")

    # In reality, Diagram 79 in Enterprise activity.rsf has 29 sectors and 3 activities [80, 96, 102].
    # But because of the hardcoded ATTR_FUNCTION_SECTOR=35 bug, it dumped all 317 sectors!
    assert len(diag.segments) == 317, "Bug reproduced: all 317 sectors across entire project loaded"

    # Because ATTR_SECTOR_BORDER_START (41) and END (42) did not match legacy IDs (32 and 33),
    # ALL 317 segments had empty border rows, so every single segment was degraded to ConnectionType.BORDER
    # with activity_id=None!
    func_connected_segments = [
        s for s in diag.segments
        if s.start_port.connection_type == ConnectionType.FUNCTION
        or s.end_port.connection_type == ConnectionType.FUNCTION
    ]
    # Under the bug, 0 segments have FUNCTION connection type!
    assert len(func_connected_segments) == 0, (
        f"Bug confirmed: 0 out of {len(diag.segments)} segments have FUNCTION connection! "
        f"Legacy border attribute IDs 32 and 33 were ignored due to hardcoded 41/42."
    )
