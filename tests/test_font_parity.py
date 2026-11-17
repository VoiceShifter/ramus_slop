"""Per-activity font parity: the font survives every persistence format.

The original Ramus stores a Font per function (attribute_fonts.xml: Java
family name, point size, style bits PLAIN/BOLD/ITALIC). These tests pin the
round trips: metamodel dict, native .idef0.json (both the flat keys and the
legacy style.font nesting), legacy .rsf archives, and the real original file.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from slop_ramus.persistence import load_json, load_rsf, save_json, save_rsf
from slop_ramus.persistence.rsf_archive import (
    _VisualMemory,
    decode_visual_attributes,
    encode_visual_attributes,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _diagram() -> Diagram:
    d = Diagram(id="d1", title="Font Parity", node_index="A0")
    d.add_activity(
        ActivityBox(
            id="a1",
            node_number="1",
            name="Fonted Activity",
            bounds=FRectangle(10.0, 20.0, 160.0, 80.0),
            background_color="#FFF8DC",
            foreground_color="#8B0000",
            font_name="Times New Roman",
            font_size=14,
            font_style="bold_italic",
        )
    )
    return d


def test_metamodel_dict_round_trip() -> None:
    box = _diagram().activities[0]
    restored = ActivityBox.from_dict(box.to_dict())
    assert restored.font_name == "Times New Roman"
    assert restored.font_size == 14
    assert restored.font_style == "bold_italic"
    assert restored.background_color == "#FFF8DC"
    assert restored.foreground_color == "#8B0000"


def test_defaults_are_plain_arial_12() -> None:
    box = ActivityBox(
        id="a1", node_number="1", name="N", bounds=FRectangle(0.0, 0.0, 10.0, 10.0)
    )
    assert box.font_name == "Arial"
    assert box.font_size == 12
    assert box.font_style == "plain"


def test_json_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "font.idef0.json"
    save_json(_diagram(), path)
    box = load_json(path).activities[0]
    assert box.font_name == "Times New Roman"
    assert box.font_size == 14
    assert box.font_style == "bold_italic"


def test_json_reads_legacy_style_font(tmp_path: Path) -> None:
    """Legacy files carry the font under style.font (the schema's old home)."""
    doc = {
        "schema_version": "1.0.0",
        "metadata": {"title": "Legacy"},
        "streams": [],
        "model": {
            "context_diagram": {
                "id": "d1",
                "node_index": "A0",
                "activities": [
                    {
                        "id": "a1",
                        "node_number": "1",
                        "name": "Legacy",
                        "bounds": {
                            "x": 0.0,
                            "y": 0.0,
                            "width": 100.0,
                            "height": 50.0,
                        },
                        "style": {
                            "font": {"name": "Courier New", "size": 9, "style": "italic"}
                        },
                    }
                ],
                "segments": [],
            },
            "decompositions": [],
        },
    }
    path = tmp_path / "legacy.idef0.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    box = load_json(path).activities[0]
    assert box.font_name == "Courier New"
    assert box.font_size == 9
    assert box.font_style == "italic"


def test_rsf_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "font.rsf"
    save_rsf(_diagram(), path)
    box = load_rsf(path).activities[0]
    assert box.font_name == "Times New Roman"
    assert box.font_size == 14
    assert box.font_style == "bold_italic"


def test_rsf_loads_original_fonts() -> None:
    if not (PROJECT_ROOT / "as_is.rsf").exists():
        pytest.skip("as_is.rsf (original Ramus sample) not on disk")
    """The real original-Ramus archive stores Dialog/9 fonts on its boxes."""
    root = load_rsf(PROJECT_ROOT / "as_is.rsf")
    diag = root.find_diagram("5")
    assert diag is not None  # the A0 decomposition of the real model
    box = next(a for a in diag.activities if a.name.startswith("Принятие"))
    assert box.font_name == "Dialog"
    assert box.font_size == 10
    assert box.font_style == "plain"


# ---------------------------------------------------------------------------
# Arrow label font (per-sector VISUAL_ATTRIBUTES blob)
# ---------------------------------------------------------------------------


def _segment() -> ArrowSegment:
    return ArrowSegment(
        id="s1",
        stream_id="st1",
        stream_name="Flow",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="a1",
        ),
        points=[Point(10.0, 10.0), Point(100.0, 10.0)],
        text="Flow",
        font_name="Courier New",
        font_size=9,
        font_style="bold",
        stroke_style=3,
        color="#102030",
    )


def _diagram_with_segment() -> Diagram:
    d = _diagram()
    d.add_segment(_segment())
    return d


def test_segment_font_default_is_dialog_8() -> None:
    """The legacy Ramus DEFAULT_ARROW_FONT is 8pt (we used to hardcode 10)."""
    seg = ArrowSegment(
        id="s1",
        stream_id="st1",
        stream_name="X",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        points=[Point(0.0, 0.0), Point(10.0, 0.0)],
    )
    assert seg.font_size == 8
    assert seg.font_style == "plain"


def test_segment_dict_round_trip() -> None:
    seg = _segment()
    restored = ArrowSegment.from_dict(seg.to_dict())
    assert restored.font_name == "Courier New"
    assert restored.font_size == 9
    assert restored.font_style == "bold"
    assert restored.stroke_style == 3
    assert restored.color == "#102030"


def test_json_round_trip_segment_font(tmp_path: Path) -> None:
    path = tmp_path / "segfont.idef0.json"
    save_json(_diagram_with_segment(), path)
    seg = load_json(path).segments[0]
    assert seg.font_name == "Courier New"
    assert seg.font_size == 9
    assert seg.font_style == "bold"


def test_visual_attributes_codec_round_trip() -> None:
    """stroke + font + color survive the legacy VISUAL_ATTRIBUTES blob."""
    for style, size, fstyle in (
        (0, 8, "plain"),
        (3, 9, "bold"),
        (8, 10, "italic"),
        (15, 11, "bold_italic"),
        (18, 12, "plain"),
    ):
        blob = encode_visual_attributes(style, "Dialog", size, fstyle, "#A1B2C3")
        decoded = decode_visual_attributes(blob)
        assert decoded is not None
        assert decoded["stroke_style"] == style
        assert decoded["font_name"] == "Dialog"
        assert decoded["font_size"] == size
        assert decoded["font_style"] == fstyle
        assert decoded["color"] == "#A1B2C3"


def test_visual_attributes_empty_blob_is_none() -> None:
    assert decode_visual_attributes(b"") is None
    assert decode_visual_attributes(b"\x01\x02") is None  # truncated


def _visual_blob(font_index: int | None, color_index: int | None) -> bytes:
    """Build a style-0 blob whose font and color are new records or indexes."""
    out = bytearray()
    out.append(1)  # BasicStroke
    out += struct.pack("<d", 0.5)  # line width
    out += struct.pack("<i", 2)  # end cap
    out += struct.pack("<i", 0)  # line join
    out += struct.pack("<d", 0.0)  # dash phase
    out += struct.pack("<d", 1.0)  # miter limit
    out += struct.pack("<i", -1)  # no dash array
    out.append(0)  # font is not null
    if font_index is None:
        out.append(1)  # new font record
        name = b"Dialog"
        out += struct.pack("<i", len(name)) + name
        out += struct.pack("<i", 8)  # size
        out += struct.pack("<i", 0)  # style
    else:
        out.append(0)  # shared font
        out += struct.pack("<i", font_index)
    if color_index is None:
        out.append(1)  # new color record
        out += struct.pack("<iii", 0x00, 0xAA, 0x00)
    else:
        out.append(0)  # shared color
        out += struct.pack("<i", color_index)
    return bytes(out)


def test_visual_attributes_shared_color_index() -> None:
    """A repeated color is written as an index into the file's color table.

    DataSaver.saveColor emits the RGB triple only for the first use and an
    index afterwards, so the index must resolve against the colors seen in
    the rows before it - otherwise every repeated color loads as black.
    """
    memory = _VisualMemory()
    first = decode_visual_attributes(
        _visual_blob(font_index=None, color_index=None), memory
    )
    assert first is not None and first["color"] == "#00AA00"

    indexed = _visual_blob(font_index=0, color_index=0)
    decoded = decode_visual_attributes(indexed, memory)
    assert decoded is not None and decoded["color"] == "#00AA00"

    # Without the table the index cannot resolve, so the default stands.
    alone = decode_visual_attributes(indexed)
    assert alone is not None and alone["color"] == "#000000"


def test_visual_attributes_shared_font_index() -> None:
    """A repeated font is likewise written as an index."""
    memory = _VisualMemory()
    decode_visual_attributes(_visual_blob(font_index=None, color_index=None), memory)
    assert memory.fonts == [("Dialog", 8, "plain")]

    decoded = decode_visual_attributes(
        _visual_blob(font_index=0, color_index=0), memory
    )
    assert decoded is not None
    assert (decoded["font_name"], decoded["font_size"], decoded["font_style"]) == (
        "Dialog",
        8,
        "plain",
    )


def test_rsf_round_trip_segment_font(tmp_path: Path) -> None:
    """The arrow label font/color/stroke survive an .rsf save+load."""
    path = tmp_path / "segfont.rsf"
    save_rsf(_diagram_with_segment(), path)
    root = load_rsf(path)
    assert root.segments, "the saved archive has no sectors"
    seg = root.segments[0]
    assert seg.font_name == "Courier New"
    assert seg.font_size == 9
    assert seg.font_style == "bold"
    assert seg.stroke_style == 3
    assert seg.color == "#102030"
