"""Shared E2E Test Fixtures and Infrastructure for Slop Ramus (IDEF0).

Provides:
  - Reference signed ByteA hex encoder/decoder and fixtures
  - In-memory synthetic & reference RSF v1 and v2 archive fixtures
  - Valid A-0 Context, A0 Decomposition, and Root Model dictionaries
  - Reference pure-Python ICOM balance validator
  - Headless Qt environment fixture (QT_QPA_PLATFORM=offscreen)
  - Isolated temporary workspace helper (E2ETempDir, tmp_e2e_dir)
  - Native MCP stdio JSON-RPC 2.0 runner and fixture (MCPStdioRunner)

Conforms to:
  - FIPS PUB 183 & ГОСТ Р 50.1.028-2001
  - JSON Schema Draft 2020-12 (.idef0.json)
  - Legacy Ramus XML relational persistence format
"""

from __future__ import annotations

import copy
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


# ===========================================================================
# 1. ByteA Hex Codec (Reference Pure-Python Implementation)
# ===========================================================================

_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


class ByteACodec:
    """Pure-Python reference implementation of the Ramus signed ByteA hex codec.

    Conforms strictly to TableToXML.java (lines 96-106) and XMLToTable.java (lines 125-142).
    A signed byte in [-128, 127] is converted to hex with a +128 offset,
    which is mathematically equivalent to (b ^ 0x80).
    """

    @staticmethod
    def encode(data: bytes | bytearray) -> str:
        """Encodes raw bytes to the Ramus (+128 offset) 2-character uppercase hex format."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"Expected bytes or bytearray, got {type(data).__name__}")
        return "".join(f"{(b ^ 0x80):02X}" for b in data)

    @staticmethod
    def decode(hex_str: str) -> bytes:
        """Decodes a Ramus (+128 offset) hex string back to raw bytes."""
        if not isinstance(hex_str, str):
            raise TypeError(f"Expected str, got {type(hex_str).__name__}")
        if len(hex_str) % 2 != 0:
            raise ValueError(f"Hex string length must be even, got {len(hex_str)}")
        if not hex_str:
            return b""
        if not _HEX_DIGITS.issuperset(hex_str):
            raise ValueError(f"Invalid hexadecimal digits in string: {hex_str!r}")
        try:
            return bytes(b ^ 0x80 for b in bytes.fromhex(hex_str))
        except ValueError as e:
            raise ValueError(f"Invalid hexadecimal digits in string: {hex_str!r}") from e


def encode_bytea_hex(data: bytes | bytearray) -> str:
    """Convenience module function for ByteA encoding."""
    return ByteACodec.encode(data)


def decode_bytea_hex(hex_str: str) -> bytes:
    """Convenience module function for ByteA decoding."""
    return ByteACodec.decode(hex_str)


@pytest.fixture
def reference_bytea_codec() -> type[ByteACodec]:
    """Pytest fixture providing the pure-Python ByteACodec class."""
    return ByteACodec


# ===========================================================================
# 2. RSF v1 Reference Builder & Fixture
# ===========================================================================

def build_synthetic_rsf_v1() -> bytes:
    """Synthesizes a minimal, valid in-memory ZIP archive representing a legacy v1 RSF file.

    Uses data/IDEF0/attribute_visual_datas.xml for visual stream data.
    """
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        # 1. application_metadata.xml
        metadata_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
            '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
            '<properties>\n'
            '<comment>Ramus file metadata</comment>\n'
            '<entry key="ApplicationName">Ramus</entry>\n'
            '<entry key="ApplicationVersion">1.2</entry>\n'
            '<entry key="FileOpenMinimumVersion">1.0</entry>\n'
            '<entry key="PluginCount">6</entry>\n'
            '<entry key="Plugin_0">Core</entry>\n'
            '<entry key="Plugin_1">IDEF0</entry>\n'
            '<entry key="Plugin_2">Attribute.Core.Text</entry>\n'
            '<entry key="Plugin_3">Attribute.IDEF0.FRectangle</entry>\n'
            '<entry key="Plugin_4">Attribute.IDEF0.Sector</entry>\n'
            '<entry key="Plugin_5">Attribute.IDEF0.VisualData</entry>\n'
            '</properties>'
        )
        z.writestr("data/application_metadata.xml", metadata_xml)

        # 2. sequences.xml
        sequences_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
            '<properties><comment>Sequence list file</comment></properties>'
        )
        z.writestr("data/sequences.xml", sequences_xml)

        # 3. elements.xml (Master element records: Element 1 is root activity box, Element 10 is sector)
        elements_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="elements" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="1" name="QUALIFIER_ID" type="BIGINT"/>\n'
            '    <field id="2" name="CREATED_BRANCH_ID" type="BIGINT"/>\n'
            '    <field id="3" name="REMOVED_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">1</f><f id="1">14</f><f id="2">0</f><f id="3">2147483647</f></row>\n'
            '    <row><f id="0">10</f><f id="1">6</f><f id="2">0</f><f id="3">2147483647</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/elements.xml", elements_xml)

        # 4. Core/attribute_texts.xml (Activity & Arrow names)
        texts_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_texts" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="2" name="TEXT" type="VARCHAR"/>\n'
            '    <field id="3" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">55</f><f id="1">1</f><f id="2">Enterprise Context Activity</f><f id="3">0</f></row>\n'
            '    <row><f id="0">39</f><f id="1">10</f><f id="2">Raw Materials Flow</f><f id="3">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/Core/attribute_texts.xml", texts_xml)

        # 5. IDEF0/attribute_rectangles.xml (Box bounds)
        rectangles_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_rectangles" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="2" name="HEIGHT" type="DOUBLE"/>\n'
            '    <field id="3" name="WIDTH" type="DOUBLE"/>\n'
            '    <field id="4" name="X" type="DOUBLE"/>\n'
            '    <field id="5" name="Y" type="DOUBLE"/>\n'
            '    <field id="6" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">13</f><f id="1">1</f><f id="2">80.0</f><f id="3">150.0</f><f id="4">200.0</f><f id="5">150.0</f><f id="6">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_rectangles.xml", rectangles_xml)

        # 6. IDEF0/attribute_sectors.xml
        sectors_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_sectors" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="CREATE_POS" type="DOUBLE"/>\n'
            '    <field id="2" name="CREATE_STATE" type="INTEGER"/>\n'
            '    <field id="3" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="4" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">21</f><f id="1">0.0</f><f id="2">-1</f><f id="3">10</f><f id="4">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_sectors.xml", sectors_xml)

        # 7. IDEF0/attribute_sector_borders.xml
        borders_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_sector_borders" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="BORDER_TYPE" type="INTEGER"/>\n'
            '    <field id="2" name="CROSSPOINT" type="BIGINT"/>\n'
            '    <field id="3" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="4" name="FUNCTION" type="BIGINT"/>\n'
            '    <field id="5" name="FUNCTION_TYPE" type="INTEGER"/>\n'
            '    <field id="6" name="TUNNEL_SOFT" type="INTEGER"/>\n'
            '    <field id="7" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">22</f><f id="1">0</f><f id="3">10</f><f id="5">2</f><f id="6">0</f><f id="7">0</f></row>\n'
            '    <row><f id="0">23</f><f id="1">1</f><f id="3">10</f><f id="4">1</f><f id="5">2</f><f id="6">0</f><f id="7">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_sector_borders.xml", borders_xml)

        # 8. IDEF0/attribute_visual_datas.xml (V1 Binary sector stream in ByteA format)
        # Binary: [1, 0, 0, 0] (ver=1), [0, 0, 0, 0] (n_sectors=0), [0, 0, 0, 0] (n_texts=0)
        # Encoded via ByteA: 1^0x80=0x81, 0^0x80=0x80 -> "818080808080808080808080"
        visual_datas_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_visual_datas" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="DATA" type="VARBINARY"/>\n'
            '    <field id="2" name="ELEMENT_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">20</f><f id="1">818080808080808080808080</f><f id="2">1</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_visual_datas.xml", visual_datas_xml)

        # 9. properties/idef0.xml
        idef0_props = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
            '<properties><entry key="OUNERS_IDS"/></properties>'
        )
        z.writestr("properties/idef0.xml", idef0_props)

    return bio.getvalue()


@pytest.fixture
def sample_rsf_bytes_v1() -> bytes:
    """Returns valid in-memory bytes of a legacy v1 RSF archive.

    Prioritizes self-contained synthetic in-memory generation conforming to SCOPE.md.
    """
    return build_synthetic_rsf_v1()


# ===========================================================================
# 3. RSF v2 Reference Builder & Fixture
# ===========================================================================

def build_synthetic_rsf_v2() -> bytes:
    """Synthesizes a minimal, valid in-memory ZIP archive representing a modern v2 RSF file.

    Uses data/IDEF0/attribute_sector_points.xml and attribute_sector_properties.xml.
    """
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        # 1. application_metadata.xml
        metadata_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
            '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
            '<properties>\n'
            '<comment>Ramus file metadata</comment>\n'
            '<entry key="ApplicationName">Ramus</entry>\n'
            '<entry key="ApplicationVersion">2.0.2</entry>\n'
            '<entry key="FileOpenMinimumVersion">2.0</entry>\n'
            '<entry key="PluginCount">8</entry>\n'
            '<entry key="Plugin_0">Core</entry>\n'
            '<entry key="Plugin_1">IDEF0</entry>\n'
            '<entry key="Plugin_2">Attribute.Core.Text</entry>\n'
            '<entry key="Plugin_3">Attribute.IDEF0.FRectangle</entry>\n'
            '<entry key="Plugin_4">Attribute.IDEF0.Sector</entry>\n'
            '<entry key="Plugin_5">Attribute.IDEF0.SectorBorder</entry>\n'
            '<entry key="Plugin_6">Attribute.IDEF0.SectorPoint</entry>\n'
            '<entry key="Plugin_7">Attribute.IDEF0.SectorProperties</entry>\n'
            '</properties>'
        )
        z.writestr("data/application_metadata.xml", metadata_xml)

        # 2. sequences.xml
        sequences_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
            '<properties><comment>Sequence list file</comment></properties>'
        )
        z.writestr("data/sequences.xml", sequences_xml)

        # 3. elements.xml (Element 1: Root Box, Element 10: Arrow Sector)
        elements_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="elements" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="1" name="QUALIFIER_ID" type="BIGINT"/>\n'
            '    <field id="2" name="CREATED_BRANCH_ID" type="BIGINT"/>\n'
            '    <field id="3" name="REMOVED_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">1</f><f id="1">14</f><f id="2">0</f><f id="3">2147483647</f></row>\n'
            '    <row><f id="0">10</f><f id="1">6</f><f id="2">0</f><f id="3">2147483647</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/elements.xml", elements_xml)

        # 4. Core/attribute_texts.xml
        texts_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_texts" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="2" name="TEXT" type="VARCHAR"/>\n'
            '    <field id="3" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">55</f><f id="1">1</f><f id="2">Modern Process Box</f><f id="3">0</f></row>\n'
            '    <row><f id="0">39</f><f id="1">10</f><f id="2">Customer Order</f><f id="3">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/Core/attribute_texts.xml", texts_xml)

        # 5. IDEF0/attribute_rectangles.xml
        rectangles_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_rectangles" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="2" name="HEIGHT" type="DOUBLE"/>\n'
            '    <field id="3" name="WIDTH" type="DOUBLE"/>\n'
            '    <field id="4" name="X" type="DOUBLE"/>\n'
            '    <field id="5" name="Y" type="DOUBLE"/>\n'
            '    <field id="6" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">13</f><f id="1">1</f><f id="2">80.0</f><f id="3">160.0</f><f id="4">120.0</f><f id="5">100.0</f><f id="6">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_rectangles.xml", rectangles_xml)

        # 6. IDEF0/attribute_sectors.xml
        sectors_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_sectors" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="CREATE_POS" type="DOUBLE"/>\n'
            '    <field id="2" name="CREATE_STATE" type="INTEGER"/>\n'
            '    <field id="3" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="4" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">21</f><f id="1">0.0</f><f id="2">-1</f><f id="3">10</f><f id="4">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_sectors.xml", sectors_xml)

        # 7. IDEF0/attribute_sector_borders.xml
        borders_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_sector_borders" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="BORDER_TYPE" type="INTEGER"/>\n'
            '    <field id="2" name="CROSSPOINT" type="BIGINT"/>\n'
            '    <field id="3" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="4" name="FUNCTION" type="BIGINT"/>\n'
            '    <field id="5" name="FUNCTION_TYPE" type="INTEGER"/>\n'
            '    <field id="6" name="TUNNEL_SOFT" type="INTEGER"/>\n'
            '    <field id="7" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">22</f><f id="1">0</f><f id="3">10</f><f id="5">2</f><f id="6">0</f><f id="7">0</f></row>\n'
            '    <row><f id="0">23</f><f id="1">1</f><f id="3">10</f><f id="4">1</f><f id="5">2</f><f id="6">0</f><f id="7">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_sector_borders.xml", borders_xml)

        # 8. IDEF0/attribute_sector_points.xml (V2 Relational Manhattan Waypoints)
        points_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_sector_points" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="2" name="POINT_TYPE" type="INTEGER"/>\n'
            '    <field id="3" name="POSITION" type="INTEGER"/>\n'
            '    <field id="4" name="X_ORDINATE_ID" type="BIGINT"/>\n'
            '    <field id="5" name="X_POSITION" type="DOUBLE"/>\n'
            '    <field id="6" name="Y_ORDINATE_ID" type="BIGINT"/>\n'
            '    <field id="7" name="Y_POSITION" type="DOUBLE"/>\n'
            '    <field id="8" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">37</f><f id="1">10</f><f id="2">0</f><f id="3">0</f><f id="4">1</f><f id="5">20.0</f><f id="6">2</f><f id="7">140.0</f><f id="8">0</f></row>\n'
            '    <row><f id="0">37</f><f id="1">10</f><f id="2">1</f><f id="3">1</f><f id="4">3</f><f id="5">120.0</f><f id="6">2</f><f id="7">140.0</f><f id="8">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_sector_points.xml", points_xml)

        # 9. IDEF0/attribute_sector_properties.xml (V2 Arrow Label Properties & Tilda; note TEXT_HIEGHT spelling)
        properties_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_sector_properties" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="2" name="SHOW_TEXT" type="INTEGER"/>\n'
            '    <field id="3" name="SHOW_TILDA" type="INTEGER"/>\n'
            '    <field id="4" name="TEXT_HIEGHT" type="DOUBLE"/>\n'
            '    <field id="5" name="TEXT_WIDTH" type="DOUBLE"/>\n'
            '    <field id="6" name="TEXT_X" type="DOUBLE"/>\n'
            '    <field id="7" name="TEXT_Y" type="DOUBLE"/>\n'
            '    <field id="8" name="TILDA_POS" type="DOUBLE"/>\n'
            '    <field id="9" name="TRANSPARENT" type="INTEGER"/>\n'
            '    <field id="10" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">38</f><f id="1">10</f><f id="2">1</f><f id="3">0</f><f id="4">12.0</f><f id="5">80.0</f><f id="6">30.0</f><f id="7">125.0</f><f id="8">0.0</f><f id="9">0</f><f id="10">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_sector_properties.xml", properties_xml)

        # 10. IDEF0/attribute_visual_datas.xml (V2 Light header: ver=2, texts.size=0)
        vd_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<table generate-from-table="attribute_visual_datas" prefix="ramus_">\n'
            '  <fields>\n'
            '    <field id="0" name="ATTRIBUTE_ID" type="BIGINT"/>\n'
            '    <field id="1" name="DATA" type="VARBINARY"/>\n'
            '    <field id="2" name="ELEMENT_ID" type="BIGINT"/>\n'
            '    <field id="3" name="VALUE_BRANCH_ID" type="BIGINT"/>\n'
            '  </fields>\n'
            '  <data>\n'
            '    <row><f id="0">20</f><f id="1">8280808080808080</f><f id="2">1</f><f id="3">0</f></row>\n'
            '  </data>\n'
            '</table>'
        )
        z.writestr("data/IDEF0/attribute_visual_datas.xml", vd_xml)

        # 11. properties/idef0.xml
        idef0_props = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
            '<properties><entry key="OUNERS_IDS"/></properties>'
        )
        z.writestr("properties/idef0.xml", idef0_props)

    return bio.getvalue()


@pytest.fixture
def sample_rsf_bytes_v2() -> bytes:
    """Returns valid in-memory bytes of a modern v2 RSF archive.

    Prioritizes self-contained synthetic in-memory generation conforming to SCOPE.md.
    """
    return build_synthetic_rsf_v2()


# ===========================================================================
# 4. Context, Decomposition, and Model Dictionaries
# ===========================================================================

SAMPLE_CONTEXT_DIAGRAM_DICT: dict[str, Any] = {
    "id": "diag_context_a_0",
    "node_number": "A-0",
    "name": "Develop Software Product",
    "box": {
        "id": "act_0",
        "legacy_id": 1,
        "node_number": "A0",
        "name": "Develop Software Product",
        "bounds": {"x": 280.0, "y": 180.0, "width": 240.0, "height": 140.0},
        "style": {
            "background_color": "#FFFFEB",
            "foreground_color": "#000000",
            "font": {"name": "Arial", "size": 12, "style": "bold"}
        },
        "status": {"type": 0, "other_name": "WORKING"}
    },
    "arrows": [
        {
            "id": "arr_ctx_i1",
            "legacy_id": 101,
            "stream_ref": "stream_reqs",
            "name": "User Requirements",
            "source": {"type": "boundary", "side": "left", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_0", "side": "left", "tunnel": "none"},
            "points": [[40.0, 250.0], [280.0, 250.0]],
            "label": {
                "text": "User Requirements",
                "x": 100.0,
                "y": 230.0,
                "width": 140.0,
                "height": 20.0,
                "show_tilda": False,
                "tilda_pos": 0.5,
                "transparent": True
            }
        },
        {
            "id": "arr_ctx_c1",
            "legacy_id": 102,
            "stream_ref": "stream_standards",
            "name": "Quality Standards",
            "source": {"type": "boundary", "side": "top", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_0", "side": "top", "tunnel": "none"},
            "points": [[350.0, 40.0], [350.0, 180.0]],
            "label": {
                "text": "Quality Standards",
                "x": 360.0,
                "y": 90.0,
                "width": 130.0,
                "height": 20.0,
                "show_tilda": False,
                "tilda_pos": 0.5,
                "transparent": True
            }
        },
        {
            "id": "arr_ctx_c2",
            "legacy_id": 103,
            "stream_ref": "stream_budget",
            "name": "Project Budget & Schedule",
            "source": {"type": "boundary", "side": "top", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_0", "side": "top", "tunnel": "none"},
            "points": [[450.0, 40.0], [450.0, 180.0]],
            "label": {
                "text": "Project Budget & Schedule",
                "x": 460.0,
                "y": 90.0,
                "width": 160.0,
                "height": 20.0,
                "show_tilda": False,
                "tilda_pos": 0.5,
                "transparent": True
            }
        },
        {
            "id": "arr_ctx_o1",
            "legacy_id": 104,
            "stream_ref": "stream_software",
            "name": "Software Product",
            "source": {"type": "activity", "activity_id": "act_0", "side": "right", "tunnel": "none"},
            "target": {"type": "boundary", "side": "right", "tunnel": "none"},
            "points": [[520.0, 230.0], [760.0, 230.0]],
            "label": {
                "text": "Software Product",
                "x": 580.0,
                "y": 210.0,
                "width": 130.0,
                "height": 20.0,
                "show_tilda": False,
                "tilda_pos": 0.5,
                "transparent": True
            }
        },
        {
            "id": "arr_ctx_o2",
            "legacy_id": 105,
            "stream_ref": "stream_docs",
            "name": "Project Documentation",
            "source": {"type": "activity", "activity_id": "act_0", "side": "right", "tunnel": "none"},
            "target": {"type": "boundary", "side": "right", "tunnel": "none"},
            "points": [[520.0, 270.0], [760.0, 270.0]],
            "label": {
                "text": "Project Documentation",
                "x": 580.0,
                "y": 250.0,
                "width": 150.0,
                "height": 20.0,
                "show_tilda": False,
                "tilda_pos": 0.5,
                "transparent": True
            }
        },
        {
            "id": "arr_ctx_m1",
            "legacy_id": 106,
            "stream_ref": "stream_engineers",
            "name": "Software Engineers",
            "source": {"type": "boundary", "side": "bottom", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_0", "side": "bottom", "tunnel": "none"},
            "points": [[350.0, 480.0], [350.0, 320.0]],
            "label": {
                "text": "Software Engineers",
                "x": 220.0,
                "y": 410.0,
                "width": 120.0,
                "height": 20.0,
                "show_tilda": False,
                "tilda_pos": 0.5,
                "transparent": True
            }
        },
        {
            "id": "arr_ctx_m2",
            "legacy_id": 107,
            "stream_ref": "stream_tools",
            "name": "Development Tools",
            "source": {"type": "boundary", "side": "bottom", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_0", "side": "bottom", "tunnel": "none"},
            "points": [[450.0, 480.0], [450.0, 320.0]],
            "label": {
                "text": "Development Tools",
                "x": 460.0,
                "y": 410.0,
                "width": 130.0,
                "height": 20.0,
                "show_tilda": False,
                "tilda_pos": 0.5,
                "transparent": True
            }
        }
    ]
}


SAMPLE_DECOMP_DIAGRAM_DICT: dict[str, Any] = {
    "id": "diag_decomp_a0",
    "legacy_id": 2,
    "node_number": "A0",
    "name": "Develop Software Product",
    "parent_activity_id": "act_0",
    "activities": [
        {
            "id": "act_1",
            "legacy_id": 11,
            "node_number": "A1",
            "name": "Analyze Requirements",
            "bounds": {"x": 80.0, "y": 80.0, "width": 120.0, "height": 70.0},
            "style": {"background_color": "#FFFFEB", "foreground_color": "#000000", "font": {"name": "Arial", "size": 10, "style": "plain"}},
            "status": {"type": 0, "other_name": "WORKING"}
        },
        {
            "id": "act_2",
            "legacy_id": 12,
            "node_number": "A2",
            "name": "Design Architecture",
            "bounds": {"x": 240.0, "y": 170.0, "width": 120.0, "height": 70.0},
            "style": {"background_color": "#FFFFEB", "foreground_color": "#000000", "font": {"name": "Arial", "size": 10, "style": "plain"}},
            "status": {"type": 0, "other_name": "WORKING"}
        },
        {
            "id": "act_3",
            "legacy_id": 13,
            "node_number": "A3",
            "name": "Implement Code",
            "bounds": {"x": 400.0, "y": 260.0, "width": 120.0, "height": 70.0},
            "style": {"background_color": "#FFFFEB", "foreground_color": "#000000", "font": {"name": "Arial", "size": 10, "style": "plain"}},
            "status": {"type": 0, "other_name": "WORKING"}
        },
        {
            "id": "act_4",
            "legacy_id": 14,
            "node_number": "A4",
            "name": "Test & Deliver System",
            "bounds": {"x": 560.0, "y": 350.0, "width": 120.0, "height": 70.0},
            "style": {"background_color": "#FFFFEB", "foreground_color": "#000000", "font": {"name": "Arial", "size": 10, "style": "plain"}},
            "status": {"type": 0, "other_name": "WORKING"}
        }
    ],
    "arrows": [
        # Boundary Input: User Requirements (30px stub from x=40 to x=70, enters act_1 at x=80)
        {
            "id": "arr_decomp_b_i1",
            "legacy_id": 201,
            "stream_ref": "stream_reqs",
            "name": "User Requirements",
            "source": {"type": "boundary", "side": "left", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_1", "side": "left", "tunnel": "none"},
            "points": [[40.0, 105.0], [70.0, 105.0], [80.0, 105.0]],
            "label": {"text": "User Requirements", "x": 45.0, "y": 85.0, "width": 130.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Boundary Control 1: Quality Standards (30px stub from y=40 to y=70, enters act_1 top at y=80)
        {
            "id": "arr_decomp_b_c1",
            "legacy_id": 202,
            "stream_ref": "stream_standards",
            "name": "Quality Standards",
            "source": {"type": "boundary", "side": "top", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_1", "side": "top", "tunnel": "none"},
            "points": [[140.0, 40.0], [140.0, 70.0], [140.0, 80.0]],
            "label": {"text": "Quality Standards", "x": 145.0, "y": 45.0, "width": 120.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Boundary Control 2: Project Budget & Schedule (30px stub from y=40 to y=70, enters act_2 top at y=170)
        {
            "id": "arr_decomp_b_c2",
            "legacy_id": 203,
            "stream_ref": "stream_budget",
            "name": "Project Budget & Schedule",
            "source": {"type": "boundary", "side": "top", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_2", "side": "top", "tunnel": "none"},
            "points": [[300.0, 40.0], [300.0, 70.0], [300.0, 170.0]],
            "label": {"text": "Project Budget & Schedule", "x": 305.0, "y": 45.0, "width": 150.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Boundary Output 1: Software Product (exits act_4 right at x=680, 30px stub from x=730 to boundary x=760)
        {
            "id": "arr_decomp_b_o1",
            "legacy_id": 204,
            "stream_ref": "stream_software",
            "name": "Software Product",
            "source": {"type": "activity", "activity_id": "act_4", "side": "right", "tunnel": "none"},
            "target": {"type": "boundary", "side": "right", "tunnel": "none"},
            "points": [[680.0, 370.0], [730.0, 370.0], [760.0, 370.0]],
            "label": {"text": "Software Product", "x": 690.0, "y": 350.0, "width": 120.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Boundary Output 2: Project Documentation (exits act_2 right at x=360, 30px stub from x=730 to boundary x=760)
        {
            "id": "arr_decomp_b_o2",
            "legacy_id": 205,
            "stream_ref": "stream_docs",
            "name": "Project Documentation",
            "source": {"type": "activity", "activity_id": "act_2", "side": "right", "tunnel": "none"},
            "target": {"type": "boundary", "side": "right", "tunnel": "none"},
            "points": [[360.0, 190.0], [730.0, 190.0], [760.0, 190.0]],
            "label": {"text": "Project Documentation", "x": 600.0, "y": 170.0, "width": 140.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Boundary Mechanism 1: Software Engineers (30px stub from y=480 to y=450, enters act_3 bottom at y=330)
        {
            "id": "arr_decomp_b_m1",
            "legacy_id": 206,
            "stream_ref": "stream_engineers",
            "name": "Software Engineers",
            "source": {"type": "boundary", "side": "bottom", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_3", "side": "bottom", "tunnel": "none"},
            "points": [[460.0, 480.0], [460.0, 450.0], [460.0, 330.0]],
            "label": {"text": "Software Engineers", "x": 465.0, "y": 430.0, "width": 130.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Boundary Mechanism 2: Development Tools (30px stub from y=480 to y=450, enters act_4 bottom at y=420)
        {
            "id": "arr_decomp_b_m2",
            "legacy_id": 207,
            "stream_ref": "stream_tools",
            "name": "Development Tools",
            "source": {"type": "boundary", "side": "bottom", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_4", "side": "bottom", "tunnel": "none"},
            "points": [[620.0, 480.0], [620.0, 450.0], [620.0, 420.0]],
            "label": {"text": "Development Tools", "x": 625.0, "y": 430.0, "width": 120.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Internal Arrow 1: System Specifications (act_1 -> act_2)
        {
            "id": "arr_decomp_int_1",
            "legacy_id": 208,
            "stream_ref": "stream_specs",
            "name": "System Specifications",
            "source": {"type": "activity", "activity_id": "act_1", "side": "right", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_2", "side": "left", "tunnel": "none"},
            "points": [[200.0, 115.0], [220.0, 115.0], [220.0, 205.0], [240.0, 205.0]],
            "label": {"text": "System Specifications", "x": 215.0, "y": 145.0, "width": 130.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Internal Arrow 2: Software Architecture (act_2 -> act_3)
        {
            "id": "arr_decomp_int_2",
            "legacy_id": 209,
            "stream_ref": "stream_arch",
            "name": "Software Architecture",
            "source": {"type": "activity", "activity_id": "act_2", "side": "right", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_3", "side": "left", "tunnel": "none"},
            "points": [[360.0, 225.0], [380.0, 225.0], [380.0, 295.0], [400.0, 295.0]],
            "label": {"text": "Software Architecture", "x": 375.0, "y": 245.0, "width": 130.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Internal Arrow 3: Executable Code (act_3 -> act_4)
        {
            "id": "arr_decomp_int_3",
            "legacy_id": 210,
            "stream_ref": "stream_code",
            "name": "Executable Code",
            "source": {"type": "activity", "activity_id": "act_3", "side": "right", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_4", "side": "left", "tunnel": "none"},
            "points": [[520.0, 315.0], [540.0, 315.0], [540.0, 385.0], [560.0, 385.0]],
            "label": {"text": "Executable Code", "x": 535.0, "y": 335.0, "width": 110.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        },
        # Feedback Loop: Defect Reports (6-point loop from act_4 right back to act_1 left around bottom)
        {
            "id": "arr_decomp_feedback_1",
            "legacy_id": 211,
            "stream_ref": "stream_defects",
            "name": "Defect Reports",
            "source": {"type": "activity", "activity_id": "act_4", "side": "right", "tunnel": "none"},
            "target": {"type": "activity", "activity_id": "act_1", "side": "left", "tunnel": "none"},
            "points": [
                [680.0, 395.0],
                [710.0, 395.0],
                [710.0, 460.0],
                [50.0, 460.0],
                [50.0, 125.0],
                [80.0, 125.0]
            ],
            "label": {"text": "Defect Reports", "x": 340.0, "y": 465.0, "width": 110.0, "height": 18.0, "show_tilda": False, "tilda_pos": 0.5, "transparent": True}
        }
    ]
}


SAMPLE_MODEL_DICT: dict[str, Any] = {
    "schema_version": "1.0.0",
    "metadata": {
        "title": "Develop Software Product",
        "project_name": "Ramus Python Migration",
        "author": "Ramus Team",
        "created_date": "2026-11-13T23:00:00Z",
        "revision_date": "2026-11-13T23:00:00Z",
        "model_letter": "A",
        "description": "Canonical IDEF0 Software Development Process Model",
        "legacy_rsf_compat": {
            "application_version": "2.0.0",
            "qualifier_id": 14,
            "base_function_id": 1
        }
    },
    "streams": [
        {"id": "stream_reqs", "name": "User Requirements", "description": "Customer requirements and use cases"},
        {"id": "stream_standards", "name": "Quality Standards", "description": "Coding, security, and architectural standards"},
        {"id": "stream_budget", "name": "Project Budget & Schedule", "description": "Delivery milestones and resource budget"},
        {"id": "stream_software", "name": "Software Product", "description": "Tested and packaged software application"},
        {"id": "stream_docs", "name": "Project Documentation", "description": "User manual and architecture documentation"},
        {"id": "stream_engineers", "name": "Software Engineers", "description": "Engineering workforce"},
        {"id": "stream_tools", "name": "Development Tools", "description": "Compilers, IDEs, CI/CD runners"},
        {"id": "stream_specs", "name": "System Specifications", "description": "Detailed functional specifications"},
        {"id": "stream_arch", "name": "Software Architecture", "description": "System architecture models"},
        {"id": "stream_code", "name": "Executable Code", "description": "Source code and binaries"},
        {"id": "stream_defects", "name": "Defect Reports", "description": "Bugs and verification failures"}
    ],
    "model": {
        "context_diagram": SAMPLE_CONTEXT_DIAGRAM_DICT,
        "decompositions": [SAMPLE_DECOMP_DIAGRAM_DICT]
    }
}


@pytest.fixture
def sample_context_diagram_dict() -> dict[str, Any]:
    """Returns a deep copy of a valid A-0 context diagram dict matching the JSON Schema."""
    return copy.deepcopy(SAMPLE_CONTEXT_DIAGRAM_DICT)


@pytest.fixture
def sample_decomp_diagram_dict() -> dict[str, Any]:
    """Returns a deep copy of a valid A0 decomposition diagram dict conforming to FIPS 183."""
    return copy.deepcopy(SAMPLE_DECOMP_DIAGRAM_DICT)


@pytest.fixture
def sample_model_dict() -> dict[str, Any]:
    """Returns a deep copy of a complete valid root .idef0.json model dictionary."""
    return copy.deepcopy(SAMPLE_MODEL_DICT)


@pytest.fixture
def sample_idef0_model_dict() -> dict[str, Any]:
    """Alias fixture returning a deep copy of a complete valid root .idef0.json model dictionary."""
    return copy.deepcopy(SAMPLE_MODEL_DICT)


# ===========================================================================
# 5. Reference ICOM Balance Validator
# ===========================================================================

def _attr_value(obj: Any, name: str) -> Any:
    """Attribute value when present, else None (duck-typed accessor)."""
    return getattr(obj, name) if hasattr(obj, name) else None


def _call_method(obj: Any, name: str) -> Any:
    """Call obj.<name>() when it exists and is callable, else None."""
    method = getattr(obj, name, None)
    return method() if callable(method) else None


def reference_icom_validator(ctx_input: Any, decomp_input: Any | None = None) -> dict[str, Any]:
    """Reference ICOM balance validator matching RamusBridge.java computeIcomBalance.

    Enforces arrow conservation across decomposition levels in compliance with
    FIPS PUB 183 (§3.3.2.1, §3.3.6.1), ГОСТ Р 50.1.028-2001 (п. 4.3.2.1, п. 4.3.6.1),
    and RamusBridge.java (lines 1299-1368).

    Supports:
        - reference_icom_validator(context_diag_dict, decomp_diag_dict)
        - reference_icom_validator(context_arrows_list, decomp_arrows_list)
        - reference_icom_validator(full_model_dict)
        - reference_icom_validator(context_diagram_obj, decomp_diagram_obj)

    Returns:
        Dict matching RamusBridge.java:
        {
            "is_balanced": bool,
            "context_boundary_arrows_count": int,
            "decomposition_boundary_arrows_count": int,
            "missing_on_decomposition": list[str],
            "missing_on_decomp": list[str],
            "phantom_on_decomposition": list[str],
            "phantom_on_decomp": list[str],
            "side_mismatches": list[str],
            "dangling_sectors_count": int,
        }
    """
    report: dict[str, Any] = {
        "is_balanced": False,
        "context_boundary_arrows_count": 0,
        "decomposition_boundary_arrows_count": 0,
        "missing_on_decomposition": [],
        "missing_on_decomp": [],
        "phantom_on_decomposition": [],
        "phantom_on_decomp": [],
        "side_mismatches": [],
        "dangling_sectors_count": 0,
    }

    # Resolve context and decomposition diagrams
    if decomp_input is None and isinstance(ctx_input, dict) and "model" in ctx_input:
        ctx_diag = ctx_input["model"].get("context_diagram")
        decomps = ctx_input["model"].get("decompositions", [])
        decomp_diag = decomps[0] if decomps else None
    elif isinstance(ctx_input, dict) and "model" in ctx_input:
        ctx_diag = ctx_input["model"].get("context_diagram")
        decomp_diag = (
            decomp_input["model"].get("decompositions", [None])[0]
            if (isinstance(decomp_input, dict) and "model" in decomp_input)
            else decomp_input
        )
    else:
        ctx_diag = ctx_input
        decomp_diag = decomp_input

    if ctx_diag is None or decomp_diag is None:
        return report

    def normalize_side(side: Any) -> str:
        """Converts integer MovingPanel constants or strings to canonical lowercase side."""
        if side is None:
            return "unknown"
        if isinstance(side, int):
            # MovingPanel: 0=RIGHT, 1=BOTTOM, 2=LEFT, 3=TOP
            mapping = {0: "right", 1: "bottom", 2: "left", 3: "top"}
            return mapping.get(side, "unknown")
        s = str(side).strip().lower()
        if s in ("right", "output", "0"):
            return "right"
        if s in ("bottom", "mechanism", "1"):
            return "bottom"
        if s in ("left", "input", "2"):
            return "left"
        if s in ("top", "control", "3"):
            return "top"
        return s

    def _extract_connection_type(port: Any) -> int | None:
        if port is None:
            return None
        val = getattr(port, "connection_type", None)
        if val is None:
            val = getattr(port, "type", None)
        if val is None and hasattr(port, "getType") and callable(port.getType):
            val = port.getType()
        if val is None:
            return None
        if isinstance(val, int):
            return int(val)
        if isinstance(val, str):
            v = val.strip().lower()
            if v in ("border", "boundary", "0"):
                return 0
            if v in ("function", "activity", "box", "1"):
                return 1
            if v in ("spot", "junction", "crosspoint", "2"):
                return 2
        return None

    def _extract_side(port: Any) -> str:
        if port is None:
            return "unknown"
        val = getattr(port, "side", None)
        if val is None:
            val = getattr(port, "border_type", None)
        if val is None and hasattr(port, "getBorderType") and callable(port.getBorderType):
            val = port.getBorderType()
        return normalize_side(val)

    def _is_port_tunneled(port: Any) -> bool:
        if port is None:
            return False
        if isinstance(port, dict):
            tun = port.get("tunnel")
            if tun is None:
                return False
            if isinstance(tun, int):
                return tun in (0, 1, 3)
            s = str(tun).strip().lower()
            return s in ("parentheses", "square", "soft", "hard", "simple_soft", "()", "[]", "0", "1", "3")

        tun = getattr(port, "tunnel_type", None)
        if tun is None:
            tun = getattr(port, "tunnel", None)
        if tun is None and hasattr(port, "getTunnelType") and callable(port.getTunnelType):
            tun = port.getTunnelType()
        if tun is None and hasattr(port, "getTunnel") and callable(port.getTunnel):
            tun = port.getTunnel()

        if tun is None:
            return False
        tunneled = _attr_value(tun, "is_tunneled")
        if tunneled is not None:
            return bool(tunneled)
        if isinstance(tun, int):
            # In TunnelType: 0=HARD, 1=SOFT, 3=SIMPLE_SOFT are tunneled; 2=NONE is NOT tunneled!
            return tun in (0, 1, 3)
        s = str(tun).strip().lower()
        return s in ("parentheses", "square", "soft", "hard", "simple_soft", "()", "[]", "0", "1", "3")

    def get_arrows(diag: Any) -> list[Any]:
        if isinstance(diag, list):
            return diag
        if isinstance(diag, dict):
            return diag.get("arrows") or diag.get("segments") or []
        for attr in ("arrows", "segments", "sectors"):
            if hasattr(diag, attr):
                return getattr(diag, attr) or []
        if hasattr(diag, "getSectors"):
            return diag.getSectors() or []
        return []

    def get_activities(diag: Any) -> list[Any]:
        if isinstance(diag, list):
            return []
        if isinstance(diag, dict):
            acts = diag.get("activities") or diag.get("boxes") or []
            if not acts and "box" in diag:
                acts = [diag["box"]]
            return acts
        for attr in ("activities", "boxes", "functions"):
            if hasattr(diag, attr):
                return getattr(diag, attr) or []
        return []

    def get_stream_name(arr: Any) -> str:
        if isinstance(arr, dict):
            return (arr.get("name") or arr.get("stream_name") or arr.get("stream_ref") or "").strip()
        if hasattr(arr, "stream_name"):
            return (arr.stream_name or "").strip()
        if hasattr(arr, "name"):
            return (arr.name or "").strip()
        if hasattr(arr, "getStream"):
            st = arr.getStream()
            if st and hasattr(st, "getName"):
                return (st.getName() or "").strip()
        return ""

    # 1. Collect Context Boundary Arrows
    ctx_boundary: dict[str, str] = {}
    for arr in get_arrows(ctx_diag):
        st_name = get_stream_name(arr)
        if not st_name:
            continue

        if isinstance(arr, dict):
            src = arr.get("source", {})
            tgt = arr.get("target", {})
            if src.get("tunnel") in ("parentheses", "square") or tgt.get("tunnel") in ("parentheses", "square"):
                continue
            if src.get("type") == "boundary":
                ctx_boundary[st_name] = normalize_side(src.get("side"))
            elif tgt.get("type") == "boundary":
                ctx_boundary[st_name] = normalize_side(tgt.get("side"))
        else:
            start = getattr(arr, "start_port", None)
            if start is None:
                start = getattr(arr, "start", None)
            if start is None and hasattr(arr, "getStart") and callable(arr.getStart):
                start = arr.getStart()

            end = getattr(arr, "end_port", None)
            if end is None:
                end = getattr(arr, "end", None)
            if end is None and hasattr(arr, "getEnd") and callable(arr.getEnd):
                end = arr.getEnd()

            if start is None and end is None:
                continue

            # Tunneling suppression per FIPS 183 §3.3.6.1
            if _is_port_tunneled(start) or _is_port_tunneled(end):
                continue

            sType = _extract_connection_type(start)
            eType = _extract_connection_type(end)

            if sType == 0:
                ctx_boundary[st_name] = _extract_side(start)
            elif eType == 0:
                ctx_boundary[st_name] = _extract_side(end)

    # 2. Collect Decomposition Boundary Arrows & Count Dangling Sectors
    decomp_boundary: dict[str, str] = {}
    dangling_count = 0

    decomp_acts = get_activities(decomp_diag)
    act_ids: set[str] = set()
    for act in decomp_acts:
        if isinstance(act, dict):
            if "id" in act:
                act_ids.add(str(act["id"]))
        elif hasattr(act, "id"):
            act_ids.add(str(act.id))
        elif hasattr(act, "getId"):
            act_ids.add(str(act.getId()))

    for arr in get_arrows(decomp_diag):
        if isinstance(arr, dict):
            src = arr.get("source")
            tgt = arr.get("target")
            pts = arr.get("points")
            if not src or not tgt or not pts or len(pts) < 2:
                dangling_count += 1
                continue

            src_type = src.get("type")
            tgt_type = tgt.get("type")

            if act_ids:
                if src_type == "activity" and str(src.get("activity_id")) not in act_ids:
                    dangling_count += 1
                    continue
                if tgt_type == "activity" and str(tgt.get("activity_id")) not in act_ids:
                    dangling_count += 1
                    continue
            else:
                if src_type == "activity" and not src.get("activity_id"):
                    dangling_count += 1
                    continue
                if tgt_type == "activity" and not tgt.get("activity_id"):
                    dangling_count += 1
                    continue

            if src_type == "junction" and not src.get("junction_id"):
                dangling_count += 1
                continue
            if tgt_type == "junction" and not tgt.get("junction_id"):
                dangling_count += 1
                continue

            st_name = get_stream_name(arr)
            if not st_name:
                continue

            if src.get("tunnel") in ("parentheses", "square") or tgt.get("tunnel") in ("parentheses", "square"):
                continue

            if src_type == "boundary":
                decomp_boundary[st_name] = normalize_side(src.get("side"))
            elif tgt_type == "boundary":
                decomp_boundary[st_name] = normalize_side(tgt.get("side"))
        else:
            start = getattr(arr, "start_port", None)
            if start is None:
                start = getattr(arr, "start", None)
            if start is None and hasattr(arr, "getStart") and callable(arr.getStart):
                start = arr.getStart()

            end = getattr(arr, "end_port", None)
            if end is None:
                end = getattr(arr, "end", None)
            if end is None and hasattr(arr, "getEnd") and callable(arr.getEnd):
                end = arr.getEnd()

            if start is None or end is None:
                dangling_count += 1
                continue

            sType = _extract_connection_type(start)
            eType = _extract_connection_type(end)

            sCp = getattr(start, "crosspoint", None)
            if sCp is None:
                sCp = _call_method(start, "getCrosspoint")
            if sCp is None:
                sCp = getattr(start, "crosspoint_id", None)
            eCp = getattr(end, "crosspoint", None)
            if eCp is None:
                eCp = _call_method(end, "getCrosspoint")
            if eCp is None:
                eCp = getattr(end, "crosspoint_id", None)

            sFunc = getattr(start, "activity_id", None)
            if sFunc is None:
                sFunc = getattr(start, "activity", None)
            if sFunc is None:
                sFunc = _call_method(start, "getFunction")

            eFunc = getattr(end, "activity_id", None)
            if eFunc is None:
                eFunc = getattr(end, "activity", None)
            if eFunc is None:
                eFunc = _call_method(end, "getFunction")

            is_dangling = False
            # Check for dangling activities when connection_type is FUNCTION (1)
            if sType == 1:
                if not sFunc or (act_ids and str(sFunc) not in act_ids):
                    is_dangling = True
            if eType == 1:
                if not eFunc or (act_ids and str(eFunc) not in act_ids):
                    is_dangling = True

            # Check for dangling crosspoints when connection_type is SPOT (2)
            if eType == 2 and sFunc is None and (eCp is None or (hasattr(eCp, "outs") and (not eCp.outs or len(eCp.outs) == 0))) or sType == 2 and eFunc is None and (sCp is None or (hasattr(sCp, "ins") and (not sCp.ins or len(sCp.ins) == 0))):
                is_dangling = True

            if is_dangling:
                dangling_count += 1
                continue

            st_name = get_stream_name(arr)
            if not st_name:
                continue

            # Tunneling suppression per FIPS 183 §3.3.6.1
            if _is_port_tunneled(start) or _is_port_tunneled(end):
                continue

            if sType == 0:
                decomp_boundary[st_name] = _extract_side(start)
            elif eType == 0:
                decomp_boundary[st_name] = _extract_side(end)

    # 3. Discrepancy computation matching RamusBridge lines 1340-1358
    missing_on_decomp: list[str] = []
    side_mismatches: list[str] = []
    for name, p_side in ctx_boundary.items():
        if name not in decomp_boundary:
            missing_on_decomp.append(name)
        elif decomp_boundary[name] != p_side:
            side_mismatches.append(f"{name} (Context: {p_side}, Decomp: {decomp_boundary[name]})")

    phantom_on_decomp: list[str] = []
    for name in decomp_boundary:
        if name not in ctx_boundary:
            phantom_on_decomp.append(name)

    is_balanced = (
        len(missing_on_decomp) == 0
        and len(phantom_on_decomp) == 0
        and len(side_mismatches) == 0
        and dangling_count == 0
    )

    report["is_balanced"] = is_balanced
    report["context_boundary_arrows_count"] = len(ctx_boundary)
    report["decomposition_boundary_arrows_count"] = len(decomp_boundary)
    report["missing_on_decomposition"] = missing_on_decomp
    report["missing_on_decomp"] = missing_on_decomp
    report["phantom_on_decomposition"] = phantom_on_decomp
    report["phantom_on_decomp"] = phantom_on_decomp
    report["side_mismatches"] = side_mismatches
    report["dangling_sectors_count"] = dangling_count
    return report


@pytest.fixture(name="reference_icom_validator")
def _fixture_reference_icom_validator() -> Callable[..., dict[str, Any]]:
    """Pytest fixture providing the reference_icom_validator function."""
    return reference_icom_validator


@pytest.fixture(name="reference_icom_validator_fixture")
def _fixture_reference_icom_validator_alias() -> Callable[..., dict[str, Any]]:
    """Alias fixture providing the reference_icom_validator function."""
    return reference_icom_validator


# ===========================================================================
# 6. Headless Environment Fixture
# ===========================================================================

@pytest.fixture(autouse=True)
def isolated_mcp_settings(tmp_path, monkeypatch) -> Generator[Path, None, None]:
    """Point MCP settings at a per-test directory.

    Without this a developer's real ~/.config/slop_ramus/mcp.json (a saved
    token, or autostart=true) would leak into every test that builds an
    EditorWindow - autostart would bind a port and explicit starts would then
    fail with "Stop the running MCP server first".
    """
    target = Path(tmp_path) / "mcp-settings"
    monkeypatch.setenv("RAMUS_MCP_CONFIG_DIR", str(target))
    for name in ("RAMUS_MCP_TOKEN", "RAMUS_MCP_PORT"):
        monkeypatch.delenv(name, raising=False)
    yield target


@pytest.fixture
def headless_env() -> Generator[str, None, None]:
    """Ensures QT_QPA_PLATFORM is set to offscreen for headless Qt/PySide6 rendering.

    Restores previous environment state on teardown.
    """
    old_platform = os.environ.get("QT_QPA_PLATFORM")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    try:
        yield "offscreen"
    finally:
        if old_platform is not None:
            os.environ["QT_QPA_PLATFORM"] = old_platform
        else:
            os.environ.pop("QT_QPA_PLATFORM", None)


# ===========================================================================
# 7. E2ETempDir Helper Class and tmp_e2e_dir Fixture
# ===========================================================================

class E2ETempDir:
    """Wrapper around an isolated temporary directory with convenience helpers."""

    def __init__(self, root: Path | str) -> None:
        self.path = Path(root).resolve()
        self.path.mkdir(parents=True, exist_ok=True)

    def _resolve_path(self, relative_path: str | Path) -> Path:
        """Resolve and validate relative_path within self.path, raising ValueError on path traversal."""
        raw = Path(relative_path)
        if raw.is_absolute():
            try:
                target = raw.resolve()
                if target.is_relative_to(self.path):
                    return target
            except (ValueError, RuntimeError):
                pass
            raise ValueError(f"Path traversal detected: absolute path {relative_path!r} outside {self.path}")

        target = (self.path / raw).resolve()
        if not target.is_relative_to(self.path):
            raise ValueError(f"Path traversal detected: {relative_path!r} resolves outside {self.path}")
        return target

    def file_path(self, relative_path: str | Path) -> Path:
        """Resolve a relative path against the root, creating parent dirs if needed.

        Guards against path traversal and unauthorized escapes outside the root directory.
        """
        target = self._resolve_path(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def write_text(self, relative_path: str | Path, content: str, encoding: str = "utf-8") -> Path:
        """Write text to a file inside the temporary directory."""
        target = self.file_path(relative_path)
        target.write_text(content, encoding=encoding)
        return target

    def read_text(self, relative_path: str | Path, encoding: str = "utf-8") -> str:
        """Read text from a file inside the temporary directory."""
        return self._resolve_path(relative_path).read_text(encoding=encoding)

    def write_bytes(self, relative_path: str | Path, content: bytes) -> Path:
        """Write raw binary bytes to a file inside the temporary directory."""
        target = self.file_path(relative_path)
        target.write_bytes(content)
        return target

    def read_bytes(self, relative_path: str | Path) -> bytes:
        """Read raw binary bytes from a file inside the temporary directory."""
        return self._resolve_path(relative_path).read_bytes()

    def write_json(self, relative_path: str | Path, data: Any, indent: int = 2) -> Path:
        """Serialize data to a JSON file inside the temporary directory."""
        target = self.file_path(relative_path)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent, ensure_ascii=False)
        return target

    def read_json(self, relative_path: str | Path) -> Any:
        """Read and parse a JSON file inside the temporary directory."""
        with open(self._resolve_path(relative_path), "r", encoding="utf-8") as f:
            return json.load(f)

    def exists(self, relative_path: str | Path) -> bool:
        """Check if relative path exists inside the temporary directory."""
        return self._resolve_path(relative_path).exists()

    def mkdir(self, relative_path: str | Path) -> Path:
        """Create a subdirectory inside the temporary directory."""
        sub = self._resolve_path(relative_path)
        sub.mkdir(parents=True, exist_ok=True)
        return sub

    def list_files(self, pattern: str = "*", recursive: bool = False) -> list[Path]:
        """List files matching pattern inside the temporary directory."""
        if recursive:
            return sorted(self.path.rglob(pattern))
        return sorted(self.path.glob(pattern))

    def __fspath__(self) -> str:
        return str(self.path)

    def __str__(self) -> str:
        return str(self.path)

    def __truediv__(self, other: str | Path) -> Path:
        return self._resolve_path(other)


@pytest.fixture
def tmp_e2e_dir(tmp_path: Path) -> Generator[E2ETempDir, None, None]:
    """Provides a fresh isolated E2ETempDir workspace for file persistence and export tests."""
    run_dir = tmp_path / "e2e_workspace"
    run_dir.mkdir(parents=True, exist_ok=True)
    yield E2ETempDir(run_dir)


# ===========================================================================
# 8. MCP Stdio Runner Helper Class and Fixture
# ===========================================================================

MOCK_MCP_SERVER_CODE = """
import sys, json, time

TOOLS = [
    {"name": "create_diagram", "description": "Create new IDEF0 diagram"},
    {"name": "inspect_diagram", "description": "Inspect IDEF0 diagram elements and balance"},
    {"name": "add_activity", "description": "Add activity box to diagram"},
    {"name": "set_activity_properties", "description": "Update activity box properties"},
    {"name": "add_arrow", "description": "Add arrow between ports or boundary"},
    {"name": "set_arrow_properties", "description": "Update arrow properties and waypoints"},
    {"name": "delete_element", "description": "Delete activity or arrow"},
    {"name": "export_diagram", "description": "Export diagram to PNG or SVG"}
]

while True:
    line = sys.stdin.readline()
    if not line:
        break
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
    except Exception:
        continue

    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params", {})

    if req_id is None:
        continue

    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                "serverInfo": {"name": "ramus-diagram-mcp", "version": "1.0.0"}
            }
        }
    elif method == "ping":
        resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}
    elif method == "tools/list":
        resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    elif method == "tools/call":
        tname = params.get("name", "unknown")
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": f"Executed {tname} successfully"}],
                "isError": False
            }
        }
    elif method == "sleep":
        sec = params.get("seconds", 2)
        time.sleep(sec)
        resp = {"jsonrpc": "2.0", "id": req_id, "result": {"slept": sec}}
    else:
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"}
        }

    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""


class MCPStdioRunner:
    """Spawns stdio MCP server subprocess and exchanges JSON-RPC 2.0 messages."""

    def __init__(
        self,
        command: list[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: Path | str | None = None,
        default_timeout: float = 10.0,
        use_mock: bool = False,
    ) -> None:
        if use_mock:
            self.command = [sys.executable, "-u", "-c", MOCK_MCP_SERVER_CODE]
        elif command is not None:
            self.command = list(command)
        else:
            self.command = [sys.executable, "-u", "-m", "slop_ramus.mcp.server"]

        self.cwd = Path(cwd).resolve() if cwd else Path.cwd()
        self.default_timeout = default_timeout
        self.env = os.environ.copy()
        self.env["PYTHONUNBUFFERED"] = "1"
        self.env["QT_QPA_PLATFORM"] = "offscreen"
        if env:
            self.env.update(env)

        self.proc: subprocess.Popen | None = None
        self._stdout_queue: queue.Queue[str] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._req_id = 0
        self._pending_requests: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None

    @classmethod
    def create_mock(cls, **kwargs: Any) -> MCPStdioRunner:
        """Factory method returning runner preconfigured with reference mock server."""
        return cls(use_mock=True, **kwargs)

    def is_server_available(self) -> bool:
        """Inspect if the configured server module or script can be resolved without launching."""
        if "-m" in self.command:
            try:
                idx = self.command.index("-m")
                if idx + 1 < len(self.command):
                    mod_name = self.command[idx + 1]
                    import importlib.util
                    return importlib.util.find_spec(mod_name) is not None
            except Exception:
                return False
        for arg in self.command[1:]:
            if arg.endswith(".py"):
                target_path = Path(arg)
                if not target_path.is_absolute():
                    target_path = self.cwd / target_path
                return target_path.is_file()
        return True

    def start(self) -> MCPStdioRunner:
        """Launch the subprocess and background reader threads."""
        if self.proc is not None:
            return self

        proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=str(self.cwd),
            env=self.env,
        )
        self.proc = proc

        stdout_pipe = proc.stdout
        stderr_pipe = proc.stderr
        assert stdout_pipe and stderr_pipe

        def _read_stdout() -> None:
            try:
                for line in iter(stdout_pipe.readline, ""):
                    self._stdout_queue.put(line)
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        resp = json.loads(stripped)
                    except Exception:
                        continue
                    if isinstance(resp, dict):
                        cid = resp.get("id")
                        if cid is not None:
                            with self._lock:
                                waiter = self._pending_requests.get(cid)
                            if waiter is not None:
                                waiter.put(resp)
            except Exception:
                pass
            finally:
                try:
                    stdout_pipe.close()
                except Exception:
                    pass

        def _read_stderr() -> None:
            try:
                for line in iter(stderr_pipe.readline, ""):
                    with self._lock:
                        self._stderr_lines.append(line)
            except Exception:
                pass
            finally:
                try:
                    stderr_pipe.close()
                except Exception:
                    pass

        self._stdout_thread = threading.Thread(target=_read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()
        return self

    def is_alive(self) -> bool:
        """Check if subprocess is running."""
        return self.proc is not None and self.proc.poll() is None

    def get_stderr(self) -> str:
        """Retrieve all accumulated stderr output from the server process."""
        with self._lock:
            return "".join(self._stderr_lines)

    def send_request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send JSON-RPC 2.0 request and wait synchronously for response with matching id."""
        if not self.is_alive():
            raise RuntimeError(f"Server process is not running. Stderr: {self.get_stderr()}")

        timeout = timeout or self.default_timeout
        resp_q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)

        with self._lock:
            self._req_id += 1
            cid = self._req_id
            self._pending_requests[cid] = resp_q

        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": cid, "method": method}
        if params is not None:
            msg["params"] = params

        try:
            with self._write_lock:
                assert self.proc and self.proc.stdin
                self.proc.stdin.write(json.dumps(msg) + "\n")
                self.proc.stdin.flush()
        except OSError as e:
            with self._lock:
                self._pending_requests.pop(cid, None)
            raise RuntimeError(f"Failed writing to server stdin: {e}. Stderr: {self.get_stderr()}")

        deadline = time.monotonic() + timeout
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Request '{method}' (id={cid}) timed out after {timeout}s. Stderr: {self.get_stderr()}")
                if not self.is_alive():
                    try:
                        return resp_q.get_nowait()
                    except queue.Empty:
                        raise RuntimeError(f"Server process terminated while waiting for response to '{method}' (id={cid}). Stderr: {self.get_stderr()}")
                try:
                    resp = resp_q.get(timeout=min(remaining, 0.05))
                    return resp
                except queue.Empty:
                    continue
        finally:
            with self._lock:
                self._pending_requests.pop(cid, None)

    def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send JSON-RPC 2.0 notification (no 'id' field, no response expected)."""
        if not self.is_alive():
            raise RuntimeError(f"Server process is not running. Stderr: {self.get_stderr()}")
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        with self._write_lock:
            assert self.proc and self.proc.stdin
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()

    def initialize(
        self,
        protocol_version: str = "2024-11-05",
        capabilities: dict[str, Any] | None = None,
        client_info: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Perform MCP initialize request and notifications/initialized handshake."""
        params = {
            "protocolVersion": protocol_version,
            "capabilities": capabilities or {},
            "clientInfo": client_info or {"name": "e2e-test-runner", "version": "1.0"},
        }
        resp = self.send_request("initialize", params, timeout=timeout)
        self.send_notification("notifications/initialized")
        return resp

    def ping(self, timeout: float | None = None) -> dict[str, Any]:
        """Send JSON-RPC ping request."""
        return self.send_request("ping", timeout=timeout)

    def list_tools(self, timeout: float | None = None) -> list[dict[str, Any]]:
        """Request registered MCP tools via tools/list."""
        resp = self.send_request("tools/list", timeout=timeout)
        if "error" in resp:
            raise RuntimeError(f"tools/list error: {resp['error']}")
        return resp.get("result", {}).get("tools", [])

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Execute MCP tool via tools/call."""
        params = {"name": name, "arguments": arguments or {}}
        return self.send_request("tools/call", params, timeout=timeout)

    def stop(self, timeout: float = 2.0) -> None:
        """Gracefully terminate subprocess, join reader threads, and close streams."""
        proc = self.proc
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            pass

        try:
            proc.terminate()
            proc.wait(timeout=timeout)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=timeout)
            except Exception:
                pass

        if self._stdout_thread and self._stdout_thread.is_alive():
            self._stdout_thread.join(timeout=1.0)
        if self._stderr_thread and self._stderr_thread.is_alive():
            self._stderr_thread.join(timeout=1.0)

        for s in (proc.stdin, proc.stdout, proc.stderr):
            if s:
                try:
                    s.close()
                except Exception:
                    pass

        self.proc = None

    def __enter__(self) -> MCPStdioRunner:
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()


@pytest.fixture
def mcp_stdio_runner() -> Generator[Callable[..., MCPStdioRunner], None, None]:
    """Pytest fixture providing MCPStdioRunner factory with automatic teardown."""
    runners: list[MCPStdioRunner] = []

    def _factory(**kwargs: Any) -> MCPStdioRunner:
        runner = MCPStdioRunner(**kwargs)
        runners.append(runner)
        return runner

    yield _factory

    for runner in runners:
        if runner.is_alive():
            runner.stop()
