"""RSF Archive Coordinator and Metamodel Mapping Engine.

Pure-Python ZIP archive packaging, extraction, and bidirectional mapping between
IDEF0 Diagram metamodel entities and legacy Ramus relational XML database tables.
Supports both Version 2+ modern tabular schema and Version 1 legacy binary stream fallback.
Zero GUI and zero Java dependencies.
"""
from __future__ import annotations

import io
import logging
import struct
import time
import uuid
import zipfile
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO
from xml.sax.saxutils import escape

import defusedxml.ElementTree as ET

from slop_ramus.core.enums import (
    ConnectionType,
    CrosspointType,
    DiagramType,
    FunctionStatus,
    FunctionType,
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
from slop_ramus.persistence.rsf_xml import RSFField, RSFTable, TableToXML, XMLToTable

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants & Attribute Definitions
# ---------------------------------------------------------------------------

APPLICATION_NAME = "Ramus"
APPLICATION_VERSION = "2.0.2"
FILE_OPEN_MIN_VERSION = "2.0"

# An .rsf is a ZIP that arrives from other people. Real archives are well
# under a megabyte, so these caps reject a decompression bomb long before it
# can exhaust memory, while leaving generous headroom for a huge model.
MAX_ARCHIVE_UNCOMPRESSED = 256 * 1024 * 1024  # 256 MiB across all entries
MAX_ENTRY_UNCOMPRESSED = 64 * 1024 * 1024  # 64 MiB for a single entry

CANONICAL_PLUGINS = [
    "Attribute.Core.Hierarchical",
    "Core",
    "Attribute.Core.Icon",
    "Attribute.Eval.Function",
    "Attribute.Core.Text",
    "Attribute.Core.Double",
    "Attribute.Core.Long",
    "Attribute.Core.Date",
    "Attribute.Core.OtherElement",
    "Attribute.Core.ElementList",
    "Autochange",
    "Eval",
    "Attribute.IDEF0.FRectangle",
    "Attribute.IDEF0.Status",
    "Attribute.IDEF0.Font",
    "Attribute.IDEF0.OunerId",
    "Attribute.IDEF0.Type",
    "Attribute.IDEF0.VisualData",
    "Attribute.IDEF0.Color",
    "Attribute.IDEF0.AnyToAny",
    "Attribute.IDEF0.Sector",
    "Attribute.IDEF0.SectorBorder",
    "Attribute.IDEF0.ProjectPreferences",
    "Attribute.IDEF0.DecompositionType",
    "Attribute.IDEF0.SectorPoint",
    "Attribute.IDEF0.SectorProperties",
    "IDEF0",
    "Chart",
]

# Legacy Qualifier IDs
Q_HISTORY = 1
Q_QUALIFIERS = 2
Q_ATTRIBUTES = 3
Q_ICONS = 4
Q_EVAL_DEPENDENCES = 5
Q_BASE_FUNCTIONS = 8
Q_MODEL_TREE = 9
Q_REPORTS = 10
Q_CHARTS = 11
Q_CHART_SETS = 12
Q_CHART_LINKS = 13

# Legacy Attribute IDs
ATTR_HIERARCHICAL = 1
ATTR_ATTRIBUTE_NAME = 8
ATTR_ATTRIBUTE_TYPE = 9
ATTR_VISUAL_DATA = 20
# Attribute ids from data/attributes.xml in a real Ramus archive:
#   21 = F_BACKGROUND (Color), 22 = F_FOREGROUND (Color), 23 = F_BOUNDS.
ATTR_COLOR_BACKGROUND = 21
ATTR_COLOR_FOREGROUND = 22
ATTR_BOUNDS = 24
ATTR_FONT = 25
ATTR_STATUS = 26

# Ramus' TEXT_ALIGMENT: 0 = left, 1 = centre, 2 = right.
ALIGNMENT_TO_INT = {"left": 0, "center": 1, "right": 2}
INT_TO_ALIGNMENT = {value: key for key, value in ALIGNMENT_TO_INT.items()}
ATTR_FUNCTION_TYPE = 27
ATTR_OUNER_ID = 28
ATTR_FUNCTION_SECTOR = 35
ATTR_SECTOR_STREAM = 36
ATTR_SECTOR_POINTS = 37
ATTR_SECTOR_PROPERTIES = 38
ATTR_STREAM_NAME = 39
ATTR_SECTOR_ATTRIBUTE = 40
ATTR_SECTOR_BORDER_START = 41
ATTR_SECTOR_BORDER_END = 42
ATTR_PROJECT_PREFERENCES = 45
ATTR_ACTIVITY_NAME_DEFAULT = 55

# Java Font style bits (Font.PLAIN/BOLD/ITALIC) <-> metamodel font_style
FONT_STYLE_TO_INT = {"plain": 0, "bold": 1, "italic": 2, "bold_italic": 3}
FONT_STYLE_FROM_INT = {v: k for k, v in FONT_STYLE_TO_INT.items()}


# ---------------------------------------------------------------------------
# Sector visual attributes codec (VISUAL_ATTRIBUTES ByteA blob)
# ---------------------------------------------------------------------------

# The original PaintSector.saveVisual serialises stroke + font + color into
# the sector's VISUAL_ATTRIBUTES blob with DataSaver primitives:
#   boolean = 1 byte, integer = int32 LE, double = float64 LE,
#   string = int32 length + UTF-8 bytes.
#   stroke: BasicStroke -> bool(true) + width(double) + cap(int) +
#                       join(int) + phase(double) + miter(double) +
#                       dash_len(int) + dashes(double...)
#           WayStroke -> bool(false) + int(-10 - type)
#           ArrowedStroke -> bool(false) + int(-20 - type)
#   font:  bool(null) + [bool(new) + name(string) + size(int) + style(int)
#                        | int(index)]
#   color: bool(new) + [r(int) + g(int) + b(int) | int(index)]


class _VisualBlobReader:
    """DataLoader-compatible primitive reader for visual attribute blobs."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def read_bool(self) -> bool:
        b = self._data[self._pos]
        self._pos += 1
        return b != 0

    def read_int(self) -> int:
        val = struct.unpack_from("<i", self._data, self._pos)[0]
        self._pos += 4
        return val

    def read_double(self) -> float:
        val = struct.unpack_from("<d", self._data, self._pos)[0]
        self._pos += 8
        return val

    def read_string(self) -> str:
        length = self.read_int()
        s = self._data[self._pos : self._pos + length].decode(
            "utf-8", errors="replace"
        )
        self._pos += length
        return s

    @property
    def exhausted(self) -> bool:
        return self._pos >= len(self._data)


class _VisualMemory:
    """Per-file shared tables, mirroring the original's DataLoader.MemoryData.

    The original writes a repeated color or font as an index into a table
    built while the sector rows are read in file order, so a blob can only
    be decoded against the tables accumulated from the rows before it.
    """

    def __init__(self) -> None:
        self.colors: list[str] = []
        self.fonts: list[tuple[str, int, str]] = []


def decode_visual_attributes(
    blob: bytes, memory: _VisualMemory | None = None
) -> dict[str, Any] | None:
    """Decode a sector VISUAL_ATTRIBUTES blob into visual property values.

    ``memory`` carries the shared color/font tables across rows; pass one
    instance per file when decoding a whole sector table in order. Without
    it, indexed colors and fonts fall back to the defaults.

    Returns a dict with stroke_style / font_name / font_size / font_style /
    color, or None when the blob is empty or malformed (the original falls
    back to defaults in that case).
    """
    if not blob:
        return None
    if memory is None:
        memory = _VisualMemory()
    reader = _VisualBlobReader(blob)
    try:
        stroke_style = 0
        if reader.read_bool():
            # BasicStroke: match our 15 basic styles by width and dash count
            width = reader.read_double()
            reader.read_int()  # end cap
            reader.read_int()  # line join
            reader.read_double()  # dash phase
            reader.read_double()  # miter limit
            dash_len = reader.read_int()
            for _ in range(max(0, dash_len)):
                reader.read_double()
            a = min(4, max(0, round(width - 0.5)))
            if dash_len == 2:
                stroke_style = 3 * a + 1  # dashed
            elif dash_len == 4:
                stroke_style = 3 * a + 2  # dash-dot
            else:
                stroke_style = 3 * a  # solid
        else:
            code = reader.read_int()
            if -12 <= code <= -10:
                stroke_style = 18 - (code + 10)  # WayStroke type
            elif -22 <= code <= -20:
                stroke_style = 15 - (code + 20)  # ArrowedStroke type
            # non-negative: shared stroke index - keep default

        font_name, font_size, font_style = "Arial", 8, "plain"
        if not reader.exhausted and not reader.read_bool():
            if reader.read_bool():  # new font record
                font_name = reader.read_string()
                font_size = reader.read_int()
                font_style = FONT_STYLE_FROM_INT.get(reader.read_int(), "plain")
                memory.fonts.append((font_name, font_size, font_style))
            else:
                index = reader.read_int()  # shared font index
                if 0 <= index < len(memory.fonts):
                    font_name, font_size, font_style = memory.fonts[index]

        color = "#000000"
        if not reader.exhausted and reader.read_bool():
            r = reader.read_int() & 0xFF
            g = reader.read_int() & 0xFF
            b = reader.read_int() & 0xFF
            color = f"#{r:02X}{g:02X}{b:02X}"
            memory.colors.append(color)
        elif not reader.exhausted:
            index = reader.read_int()  # shared color index
            if 0 <= index < len(memory.colors):
                color = memory.colors[index]
    except (struct.error, IndexError):
        return None
    return {
        "stroke_style": stroke_style,
        "font_name": font_name,
        "font_size": font_size,
        "font_style": font_style,
        "color": color,
    }


def _decode_sector_visuals(
    sectors: list[dict[str, Any]],
) -> dict[Any, dict[str, Any]]:
    """Decode every sector row's visuals in file order.

    The shared color/font tables are built as rows are read, so an index is
    only resolvable against the rows before it - decoding per diagram would
    miss tables established by earlier diagrams.
    """
    memory = _VisualMemory()
    visuals: dict[Any, dict[str, Any]] = {}
    for row in sectors:
        blob = row.get("VISUAL_ATTRIBUTES")
        blob_visual = (
            decode_visual_attributes(bytes(blob), memory)
            if isinstance(blob, (bytes, bytearray)) and blob
            else None
        )
        visual = decode_visual_from_fields(row) or blob_visual
        if visual is not None:
            visuals[row.get("ELEMENT_ID")] = visual
    return visuals


def _typed_stroke_kind(stroke_style: int) -> str:
    """STROKE_KIND field value for a stroke style (PaintSector.saveVisual)."""
    if 18 <= stroke_style <= 20:
        return "way"
    if 15 <= stroke_style <= 17:
        return "arrowed"
    return "basic"


def _typed_stroke_type(stroke_style: int) -> int | None:
    """STROKE_TYPE field value (Way/ArrowedStroke type; None for basic)."""
    if 18 <= stroke_style <= 20:
        return stroke_style - 18
    if 15 <= stroke_style <= 17:
        return stroke_style - 15
    return None


def _typed_stroke_width(stroke_style: int) -> float:
    """STROKE_WIDTH field value for a basic stroke (mirrors the blob encoder)."""
    return min(4, max(0, stroke_style // 3)) + 0.5


def _typed_stroke_dash(stroke_style: int) -> str | None:
    """STROKE_DASH field value (comma-separated floats; None = solid)."""
    pattern = stroke_style % 3 if 0 <= stroke_style <= 14 else 0
    m = min(4, max(0, stroke_style // 3)) + 1
    if pattern == 1:
        return f"{5.0 * m},{5.0 * m}"
    if pattern == 2:
        return f"{5.0 * m},{5.0 * m},{float(m)},{5.0 * m}"
    return None


def decode_visual_from_fields(row: dict[str, Any]) -> dict[str, Any] | None:
    """Decode typed visual fields (the modern format the original writes).

    PaintSector.saveVisual stores stroke/font/color as typed SectorPersistent
    fields (STROKE_KIND, STROKE_WIDTH, ..., FONT_NAME, COLOR); the
    VISUAL_ATTRIBUTES blob is the deprecated fallback. Returns None when no
    typed visual state exists (caller falls back to the blob).
    """
    if row.get("STROKE_KIND") is None:
        return None

    kind = str(row["STROKE_KIND"]).strip().lower()
    stroke_style = 0
    if kind == "basic":
        width = row.get("STROKE_WIDTH")
        width = float(width) if width is not None else 1.0
        dash = str(row.get("STROKE_DASH") or "").strip()
        dash_count = len([d for d in dash.split(",") if d.strip()]) if dash else 0
        a = min(4, max(0, round(width - 0.5)))
        if dash_count == 2:
            stroke_style = 3 * a + 1  # dashed
        elif dash_count == 4:
            stroke_style = 3 * a + 2  # dash-dot
        else:
            stroke_style = 3 * a  # solid
    elif kind == "way":
        stroke_style = 18 + int(row.get("STROKE_TYPE") or 0)
    elif kind == "arrowed":
        stroke_style = 15 + int(row.get("STROKE_TYPE") or 0)

    font_name = str(row.get("FONT_NAME") or "Arial")
    font_size = int(row.get("FONT_SIZE") or 8)
    font_style = FONT_STYLE_FROM_INT.get(int(row.get("FONT_STYLE") or 0), "plain")

    color = "#000000"
    c = row.get("COLOR")
    if c is not None:
        u = int(c) & 0xFFFFFFFF  # ARGB int (Color.getRGB())
        color = f"#{(u >> 16) & 0xFF:02X}{(u >> 8) & 0xFF:02X}{u & 0xFF:02X}"

    return {
        "stroke_style": stroke_style,
        "font_name": font_name,
        "font_size": font_size,
        "font_style": font_style,
        "color": color,
    }


def encode_visual_attributes(
    stroke_style: int, font_name: str, font_size: int, font_style: str, color: str
) -> bytes:
    """Serialise sector visuals into the original VISUAL_ATTRIBUTES format."""
    out = bytearray()

    def w_bool(v: bool) -> None:
        out.append(1 if v else 0)

    def w_int(v: int) -> None:
        out.extend(struct.pack("<i", v))

    def w_double(v: float) -> None:
        out.extend(struct.pack("<d", v))

    if 15 <= stroke_style <= 17:
        w_bool(False)
        w_int(-20 - (stroke_style - 15))  # ArrowedStroke type
    elif 18 <= stroke_style <= 20:
        w_bool(False)
        w_int(-10 - (stroke_style - 18))  # WayStroke type
    else:
        a = min(4, max(0, stroke_style // 3))
        pattern = stroke_style % 3 if 0 <= stroke_style <= 14 else 0
        m = a + 1
        w_bool(True)
        w_double(a + 0.5)  # line width
        w_int(2)  # BasicStroke.CAP_SQUARE
        w_int(0)  # BasicStroke.JOIN_MITER
        w_double(0.0)  # dash phase
        w_double(1.0)  # miter limit
        if pattern == 0:
            w_int(-1)  # no dash array
        elif pattern == 1:
            w_int(2)
            w_double(5.0 * m)
            w_double(5.0 * m)
        else:
            w_int(4)
            w_double(5.0 * m)
            w_double(5.0 * m)
            w_double(float(m))
            w_double(5.0 * m)

    w_bool(False)  # font not null
    w_bool(True)  # new font record
    font_bytes = font_name.encode("utf-8")
    w_int(len(font_bytes))
    out.extend(font_bytes)
    w_int(font_size)
    w_int(FONT_STYLE_TO_INT.get(font_style, 0))

    hex_color = color.lstrip("#")
    if len(hex_color) == 6:
        r = int(hex_color[0:2], 16)
        g = int(hex_color[2:4], 16)
        b = int(hex_color[4:6], 16)
    else:
        r, g, b = 0, 0, 0
    w_bool(True)  # new color record
    w_int(r)
    w_int(g)
    w_int(b)

    return bytes(out)

ACTIVE_BRANCH_ID = 0
DELETED_BRANCH_MAX = 2147483647


# ---------------------------------------------------------------------------
# Java Properties Codec (<properties>)
# ---------------------------------------------------------------------------

class PropertiesCodec:
    """Encoder and decoder for Java XML Properties files."""

    @staticmethod
    def decode(xml_bytes: bytes) -> dict[str, str]:
        root = ET.fromstring(xml_bytes)
        res: dict[str, str] = {}
        for entry in root.findall("entry"):
            key = entry.attrib.get("key")
            if key:
                res[key] = entry.text or ""
        return res

    @staticmethod
    def encode(properties: dict[str, str], comment: str = "") -> bytes:
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">',
            "<properties>",
        ]
        if comment:
            lines.append(f"<comment>{escape(comment)}</comment>")
        for k, v in properties.items():
            lines.append(f'<entry key="{escape(k)}">{escape(v)}</entry>')
        lines.append("</properties>\n")
        return "\n".join(lines).encode("utf-8")


# ---------------------------------------------------------------------------
# Color Conversion Helpers (ARGB Signed 32-bit Integer <-> Hex String)
# ---------------------------------------------------------------------------

def color_hex_to_int32(hex_code: str) -> int:
    """Convert '#RRGGBB' or '#AARRGGBB' to signed 32-bit ARGB int."""
    s = hex_code.strip().lstrip("#")
    if len(s) == 6:
        val = int(f"FF{s}", 16)
    elif len(s) == 8:
        val = int(s, 16)
    else:
        val = 0xFF000000
    if val >= 0x80000000:
        val -= 0x100000000
    return val


def int32_to_color_hex(val: int) -> str:
    """Convert signed 32-bit ARGB int to '#RRGGBB' hex string."""
    u = val & 0xFFFFFFFF
    r = (u >> 16) & 0xFF
    g = (u >> 8) & 0xFF
    b = u & 0xFF
    return f"#{r:02X}{g:02X}{b:02X}"


# ---------------------------------------------------------------------------
# Version 1 Binary Stream Codec (for attribute_visual_datas.xml)
# ---------------------------------------------------------------------------

class V1BinaryStreamReader:
    """Binary stream reader for legacy Ramus Version 1 visual data blobs."""

    def __init__(self, data: bytes) -> None:
        self.stream = io.BytesIO(data)
        self.ordinates: list[tuple[int, float]] = []

    def read_bool(self) -> bool:
        b = self.stream.read(1)
        if not b:
            raise EOFError("Unexpected EOF reading boolean")
        return b[0] != 0

    def read_int(self) -> int:
        b = self.stream.read(4)
        if len(b) < 4:
            raise EOFError("Unexpected EOF reading int32")
        return struct.unpack("<i", b)[0]

    def read_long(self) -> int:
        b = self.stream.read(8)
        if len(b) < 8:
            raise EOFError("Unexpected EOF reading int64")
        return struct.unpack("<q", b)[0]

    def read_double(self) -> float:
        b = self.stream.read(8)
        if len(b) < 8:
            raise EOFError("Unexpected EOF reading float64")
        return struct.unpack("<d", b)[0]

    def read_string(self) -> str | None:
        length = self.read_int()
        if length == -1:
            return None
        b = self.stream.read(length)
        return b.decode("utf-8", errors="replace")

    def read_frectangle(self) -> FRectangle:
        x = self.read_double()
        y = self.read_double()
        w = self.read_double()
        h = self.read_double()
        return FRectangle(x, y, w, h)

    def read_ordinate(self) -> tuple[int, float]:
        is_new = self.read_bool()
        if is_new:
            otype = self.read_int()
            pos = self.read_double()
            ord_tuple = (otype, pos)
            self.ordinates.append(ord_tuple)
            return ord_tuple
        idx = self.read_int()
        if 0 <= idx < len(self.ordinates):
            return self.ordinates[idx]
        return (0, 0.0)

    def read_global_id(self) -> int:
        model_id = self.read_int()
        if model_id < 0:
            return -1
        if model_id == 0:
            return self.read_int()
        if model_id == 1:
            return self.read_long()
        return -1


class V1BinaryStreamParser:
    """Parses sectors, points, and properties from Version 1 visual data streams."""

    @classmethod
    def parse_function_visual_data(
        cls, raw_bytes: bytes
    ) -> tuple[int, dict[int, dict[str, Any]]]:
        """Returns (version, dict_of_sector_data_by_element_id)."""
        reader = V1BinaryStreamReader(raw_bytes)
        try:
            ver = reader.read_int()
        except EOFError:
            return 0, {}

        if ver >= 2 or ver <= 0:
            return ver, {}

        sectors_data: dict[int, dict[str, Any]] = {}
        try:
            num_sectors = reader.read_int()
        except EOFError:
            return ver, {}

        for _ in range(num_sectors):
            try:
                reader.read_string()
                reader.read_string()
                show_tilda = reader.read_bool()
                num_pts = reader.read_int()
                points: list[Point] = []
                for _ in range(num_pts):
                    x_ord = reader.read_ordinate()
                    y_ord = reader.read_ordinate()
                    reader.read_int()  # type
                    reader.read_int()  # old border
                    gid = reader.read_global_id()
                    if gid >= 0:
                        reader.read_int()  # old functionType
                    points.append(Point(x=x_ord[1], y=y_ord[1]))

                sector_id = reader.read_global_id()
                null_text = reader.read_bool()
                text_bounds: FRectangle | None = None
                tilda_pos = 0.5
                if not null_text:
                    text_bounds = reader.read_frectangle()
                    reader.read_bool()  # transparent
                    if show_tilda:
                        tilda_pos = reader.read_double()

                if sector_id > 0:
                    sectors_data[sector_id] = {
                        "points": points,
                        "text_bounds": text_bounds,
                        "show_tilda": show_tilda,
                        "tilda_pos": tilda_pos,
                    }
            except EOFError:
                break

        return ver, sectors_data


# ---------------------------------------------------------------------------
# RSFArchive In-Memory Container
# ---------------------------------------------------------------------------

class RSFArchive:
    """In-memory representation of an .rsf ZIP archive holding XML tables and metadata."""

    def __init__(self) -> None:
        self._raw_files: dict[str, bytes] = {}
        self._tables: dict[str, RSFTable] = {}
        self._dirty_tables: set[str] = set()
        self._sector_visuals: dict[Any, dict[str, Any]] | None = None
        self._metadata: dict[str, str] = {}
        self._sequences: dict[str, str] = {}
        self.application_version: str = APPLICATION_VERSION
        self.source_path: str | None = None

    @classmethod
    def from_bytes(cls, data: bytes) -> RSFArchive:
        archive = cls()
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            infos = zf.infolist()
            declared = sum(max(0, info.file_size) for info in infos)
            if declared > MAX_ARCHIVE_UNCOMPRESSED:
                raise ValueError(
                    f"RSF archive declares {declared} bytes uncompressed, "
                    f"over the {MAX_ARCHIVE_UNCOMPRESSED} limit"
                )
            for info in infos:
                # The header can understate file_size, so bound the read too.
                with zf.open(info) as entry:
                    payload = entry.read(MAX_ENTRY_UNCOMPRESSED + 1)
                if len(payload) > MAX_ENTRY_UNCOMPRESSED:
                    raise ValueError(
                        f"RSF entry {info.filename!r} exceeds the "
                        f"{MAX_ENTRY_UNCOMPRESSED} byte limit"
                    )
                archive._raw_files[info.filename] = payload
        archive._init_from_raw()
        return archive

    @classmethod
    def from_file(cls, path: str | Path) -> RSFArchive:
        p = Path(path)
        try:
            with open(p, "rb") as f:
                archive = cls.from_bytes(f.read())
        except OSError as e:
            raise ValueError(f"Cannot read RSF archive {p}: {e}") from e
        archive.source_path = str(p.resolve())
        return archive

    def _init_from_raw(self) -> None:
        if "data/application_metadata.xml" in self._raw_files:
            try:
                self._metadata = PropertiesCodec.decode(self._raw_files["data/application_metadata.xml"])
                self.application_version = self._metadata.get("ApplicationVersion", APPLICATION_VERSION)
            except Exception:
                # A corrupt property file is not fatal: fall back to the
                # built-in defaults, but leave a trace for diagnostics.
                log.warning(
                    "unreadable application_metadata.xml; using defaults",
                    exc_info=True,
                )

        if "data/sequences.xml" in self._raw_files:
            try:
                self._sequences = PropertiesCodec.decode(self._raw_files["data/sequences.xml"])
            except Exception:
                log.warning("unreadable sequences.xml; ignoring", exc_info=True)

        for name, content in self._raw_files.items():
            # NB: only the metadata/sequences property files are excluded
            # here - an earlier version skipped any *metadata.xml, which
            # silently dropped the attributes_data_metadata and
            # formulas*_data_metadata tables the original Ramus loads.
            if (
                name.startswith("data/")
                and name.endswith(".xml")
                and name not in ("data/application_metadata.xml", "data/sequences.xml")
            ):
                try:
                    table = XMLToTable.parse_from_string(content.decode("utf-8", errors="replace"))
                    self._tables[name] = table
                except Exception:
                    # Unparseable tables stay in _raw_files and are written
                    # back verbatim by to_bytes, so the file round-trips even
                    # if we cannot model the table.
                    log.warning("table %s is not parseable; keeping raw bytes", name, exc_info=True)

    def get_table(self, table_zip_path: str) -> RSFTable | None:
        """Retrieve table by its full zip path (e.g. 'data/elements.xml')."""
        return self._tables.get(table_zip_path)

    def set_table(self, table_zip_path: str, table: RSFTable) -> None:
        self._tables[table_zip_path] = table
        self._dirty_tables.add(table_zip_path)
        if table_zip_path == "data/IDEF0/attribute_sectors.xml":
            # The cached decode was built from the rows we just replaced.
            self._sector_visuals = None

    def mark_table_dirty(self, table_zip_path: str) -> None:
        """Mark a parsed table as modified so to_bytes re-serializes it.

        Untouched tables are written back as their ORIGINAL raw bytes, so
        values this code never round-trips (date formats, exotic fields)
        survive a load+save byte-identically.
        """
        if table_zip_path in self._tables:
            self._dirty_tables.add(table_zip_path)

    def to_bytes(self) -> bytes:
        """Serialize complete archive to ZIP byte stream with DEFLATE compression."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            meta_bytes = PropertiesCodec.encode(self._metadata, "Ramus file metadata")
            zf.writestr("data/application_metadata.xml", meta_bytes)

            seq_bytes = PropertiesCodec.encode(self._sequences, "Sequence list file")
            zf.writestr("data/sequences.xml", seq_bytes)

            written_paths = {"data/application_metadata.xml", "data/sequences.xml"}
            # Modified tables are re-serialized; every other file (untouched
            # tables, tables that failed to parse, user/ and properties/
            # files) is written back as its original raw bytes.
            for path in self._dirty_tables:
                table = self._tables.get(path)
                if table is None:
                    continue
                xml_content = TableToXML.dump_to_string(table)
                zf.writestr(path, xml_content.encode("utf-8"))
                written_paths.add(path)

            for raw_path, content in self._raw_files.items():
                if raw_path not in written_paths:
                    zf.writestr(raw_path, content)

        return buf.getvalue()

    def save(self, path: str | Path) -> None:
        """Write archive atomically to disk."""
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = dest.with_suffix(".rsf.tmp")
        data = self.to_bytes()
        try:
            with open(tmp_file, "wb") as f:
                f.write(data)
            tmp_file.replace(dest)
        except OSError as e:
            tmp_file.unlink(missing_ok=True)
            raise ValueError(f"Cannot write RSF archive {dest}: {e}") from e
        self.source_path = str(dest.resolve())


# ---------------------------------------------------------------------------
# Bidirectional Metamodel Mapper
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Attribute / qualifier ID resolution
# ---------------------------------------------------------------------------

# Attribute and qualifier IDs DIFFER BETWEEN FILES (e.g. F_SECTOR_STREAM is 37
# in one archive and 29 in another; the "Name" attribute is 56 in one and 55
# in another). The original engine looks attributes up BY NAME
# (IDEF0Plugin.getBackgroundColorAttribute etc.); the mapper does the same,
# using these legacy constants only as fallbacks for archives that do not
# declare data/attributes.xml / data/qualifiers.xml.
# Canonical attribute ID scheme (as declared by real Ramus archives and by
# the blank archives this module creates). Files that declare their own
# data/attributes.xml override these via _resolve_ids.
_CANON_ATTRS = {
    "HierarchicalAttribute": (1, "Core", "Hierarchical", True, True),
    "AttributeName": (8, "Core", "Text", True, True),
    "F_VISUAL_DATA": (20, "IDEF0", "VisualData", False, True),
    "F_BACKGROUND": (23, "IDEF0", "Color", False, True),
    "F_FOREGROUND": (24, "IDEF0", "Color", False, True),
    "F_BOUNDS": (25, "IDEF0", "FRectangle", False, True),
    "F_FONT": (26, "IDEF0", "Font", False, True),
    "F_STATUS": (27, "IDEF0", "Status", False, True),
    "F_DECOMPOSITION_TYPE": (30, "IDEF0", "DecompositionType", False, True),
    "F_TYPE": (28, "IDEF0", "Type", False, True),
    "F_FUNCTION_SECTOR": (36, "Core", "OtherElement", False, True),
    "F_SECTOR_STREAM": (37, "Core", "OtherElement", False, True),
    "F_SECTOR_POINTS": (38, "IDEF0", "SectorPoint", False, True),
    "F_SECTOR_PROPERTIES": (39, "IDEF0", "SectorProperties", False, True),
    "F_STREAM_NAME": (40, "Core", "Text", True, True),
    "F_SECTOR_ATTRIBUTE": (41, "IDEF0", "Sector", False, True),
    "F_SECTOR_BORDER_START": (42, "IDEF0", "SectorBorder", False, True),
    "F_SECTOR_BORDER_END": (43, "IDEF0", "SectorBorder", False, True),
    "F_PROJECT_PREFERENCES": (46, "IDEF0", "ProjectPreferences", False, True),
    "Name": (56, "Core", "Text", True, False),
}

_ATTR_FALLBACKS = {name: spec[0] for name, spec in _CANON_ATTRS.items()}

# Canonical qualifier ID scheme (QUALIFIER_ID, ATTRIBUTE_FOR_NAME).
_CANON_QUALS = {
    "F_SECTORS": (6, -1),
    "F_STREAMS": (7, 40),
    "F_BASE_FUNCTIONS": (8, -1),
    "F_MODEL_TREE": (9, -1),
}

_QUAL_FALLBACKS = {name: spec[0] for name, spec in _CANON_QUALS.items()}

# Qualifier -> attribute links for blank archives, mirroring the original
# Ramus files (positions preserved; only attributes from _CANON_ATTRS).
_CANON_QUAL_ATTR_LINKS = [
    # F_SECTORS (6)
    (6, 1, 7), (6, 36, 1), (6, 37, 0), (6, 38, 5), (6, 39, 6),
    (6, 41, 2), (6, 42, 4), (6, 43, 3),
    # F_STREAMS (7)
    (7, 1, 2), (7, 40, 1),
    # F_BASE_FUNCTIONS (8)
    (8, 1, 18), (8, 20, 17), (8, 23, 1), (8, 24, 7), (8, 25, 3),
    (8, 26, 6), (8, 27, 13), (8, 45, 2), (8, 28, 19),
    # F_MODEL_TREE (9)
    (9, 1, 0), (9, 8, 1),
]


def _stable_element_id(kind: str, model_id: str) -> int:
    """Deterministic 31-bit element id for non-numeric model ids.

    Original files key elements by numeric id; editor-created elements have
    string ids, and a fresh random id per save would orphan the previous
    save's rows when merging into an existing archive.
    """
    return uuid.uuid5(uuid.NAMESPACE_OID, f"{kind}:{model_id}").int & 0x7FFFFFFF


def _element_name(elements, eid):
    """Name of the element with this id, or '' when there is none."""
    if eid is None:
        return ""
    for row in elements:
        if str(row.get("ELEMENT_ID")) == str(eid):
            return str(row.get("ELEMENT_NAME") or "")
    return ""


def _status_of(statuses, eid):
    for row in statuses:
        if str(row.get("ELEMENT_ID")) == str(eid):
            return FunctionStatus.from_str(int(row.get("TYPE") or 0)).ramus_name
    return FunctionStatus.WORKING.ramus_name


def _owner_id_of(owners, eid):
    for row in owners:
        if str(row.get("ELEMENT_ID")) == str(eid):
            oid = row.get("OUNER_ID")
            return None if oid in (None, -1, 0) else str(oid)
    return None


def _decomposition_type_of(rows: list[dict[str, Any]], eid: Any) -> DiagramType:
    """Notation this function's child level uses (default IDEF0)."""
    for row in rows:
        if str(row.get("ELEMENT_ID")) == str(eid):
            return DiagramType.from_str(int(row.get("TYPE") or 0))
    return DiagramType.IDEF0


def _function_type_of(rows: list[dict[str, Any]], element_id: Any) -> FunctionType:
    """Ramus' F_TYPE for one function element (default TYPE_PROCESS).

    ``NFunction.getType`` returns ``TYPE_PROCESS`` when the function has no
    row at all, so an absent row and a stored ``1`` mean the same thing.
    """
    for row in rows:
        if row.get("ELEMENT_ID") != element_id:
            continue
        try:
            return FunctionType(int(row["TYPE"]))
        except (KeyError, TypeError, ValueError):
            continue
    return FunctionType.PROCESS


def _resolve_ids(archive: RSFArchive) -> dict:
    """Resolve attribute/qualifier IDs by name from the archive's own tables."""
    ids: dict = {**_ATTR_FALLBACKS, **_QUAL_FALLBACKS}
    at = archive.get_table("data/attributes.xml")
    if at is not None:
        for row in at.rows:
            name = str(row.get("ATTRIBUTE_NAME") or "")
            if name in _ATTR_FALLBACKS:
                try:
                    ids[name] = int(row["ATTRIBUTE_ID"])
                except (KeyError, TypeError, ValueError):
                    continue
    qt = archive.get_table("data/qualifiers.xml")
    if qt is not None:
        for row in qt.rows:
            name = str(row.get("QUALIFIER_NAME") or "")
            if name in _QUAL_FALLBACKS:
                try:
                    ids[name] = int(row["QUALIFIER_ID"])
                except (KeyError, TypeError, ValueError):
                    continue
    return ids


class RSFMetamodelMapper:
    """Translates between core Diagram metamodel instances and RSFArchive table databases."""

    @classmethod
    def load_diagram(
        cls,
        archive: RSFArchive,
        diagram_id: str | None = None,
        _visited: set | None = None,
    ) -> Diagram:
        """Reconstruct Diagram from RSFArchive tables."""
        elem_table = archive.get_table("data/elements.xml")
        text_table = archive.get_table("data/Core/attribute_texts.xml")
        rect_table = archive.get_table("data/IDEF0/attribute_rectangles.xml")
        color_table = archive.get_table("data/IDEF0/attribute_colors.xml")
        font_table = archive.get_table("data/IDEF0/attribute_fonts.xml")
        sector_table = archive.get_table("data/IDEF0/attribute_sectors.xml")
        border_table = archive.get_table("data/IDEF0/attribute_sector_borders.xml")
        point_table = archive.get_table("data/IDEF0/attribute_sector_points.xml")
        prop_table = archive.get_table("data/IDEF0/attribute_sector_properties.xml")
        other_table = archive.get_table("data/Core/attribute_other_elements.xml")
        hier_table = archive.get_table("data/Core/attribute_hierarchicals.xml")
        pref_table = archive.get_table("data/IDEF0/attribute_model_preferences.xml")
        vis_table = archive.get_table("data/IDEF0/attribute_visual_datas.xml")

        type_table = archive.get_table("data/IDEF0/attribute_function_types.xml")
        func_types = type_table.rows if type_table else []
        status_table = archive.get_table("data/IDEF0/attribute_statuses.xml")
        statuses = status_table.rows if status_table else []
        owner_table = archive.get_table("data/IDEF0/attribute_function_ouners.xml")
        owners = owner_table.rows if owner_table else []
        decomp_table = archive.get_table(
            "data/IDEF0/attribute_decomposition_types.xml"
        )
        decomps = decomp_table.rows if decomp_table else []
        elements = elem_table.rows if elem_table else []
        texts = text_table.rows if text_table else []
        rects = rect_table.rows if rect_table else []
        colors = color_table.rows if color_table else []
        fonts = font_table.rows if font_table else []
        sectors = sector_table.rows if sector_table else []
        if archive._sector_visuals is None:
            archive._sector_visuals = _decode_sector_visuals(sectors)
        sector_visuals = archive._sector_visuals
        borders = border_table.rows if border_table else []
        points = point_table.rows if point_table else []
        props = prop_table.rows if prop_table else []
        others = other_table.rows if other_table else []
        hiers = hier_table.rows if hier_table else []

        # Attribute/qualifier IDs differ between files: resolve by name.
        ids = _resolve_ids(archive)

        # Find target diagram element ID
        target_diag_id: int | None = int(diagram_id) if diagram_id is not None and str(diagram_id).isdigit() else None
        if target_diag_id is None:
            # First check if any function has child activities in hierarchicals
            parent_ids = {h.get("PARENT_ELEMENT_ID") for h in hiers if h.get("PARENT_ELEMENT_ID") not in (None, -1, 0)}
            rect_eids = {r.get("ELEMENT_ID") for r in rects}
            active_parents = [
                pid for pid in parent_ids
                if any(h.get("ELEMENT_ID") in rect_eids for h in hiers if h.get("PARENT_ELEMENT_ID") == pid)
            ]
            if active_parents:
                target_diag_id = active_parents[0]
            else:
                base_funcs = [e["ELEMENT_ID"] for e in elements if e.get("QUALIFIER_ID") in (ids["F_BASE_FUNCTIONS"], ids["F_MODEL_TREE"])]
                target_diag_id = base_funcs[0] if base_funcs else 1

        # Diagram title
        title = ""
        node_index = "A0"
        model_letter = "A"
        if pref_table and pref_table.rows:
            p_row = pref_table.rows[0]
            title = p_row.get("PROJECT_NAME") or p_row.get("DEFINITION") or ""
            model_letter = p_row.get("MODEL_LETTER") or "A"
            node_index = f"{model_letter}0"

        if not title:
            # Check element name of target_diag_id
            diag_elem = next((e for e in elements if e.get("ELEMENT_ID") == target_diag_id), None)
            if diag_elem and diag_elem.get("ELEMENT_NAME"):
                title = str(diag_elem["ELEMENT_NAME"])

        diagram = Diagram(
            id=str(target_diag_id),
            title=title,
            node_index=node_index,
            width=800.0,
            height=555.0,
        )

        # 1. Activities
        # Filter activities belonging to target_diag_id
        diag_act_ids = [
            h.get("ELEMENT_ID") for h in hiers if h.get("PARENT_ELEMENT_ID") == target_diag_id
        ]
        if not diag_act_ids:
            # If no hierarchical links, use all elements with rectangles
            diag_act_ids = [r.get("ELEMENT_ID") for r in rects]

        # Activity box ordering
        act_rects = [r for r in rects if r.get("ELEMENT_ID") in diag_act_ids]

        for idx, r in enumerate(act_rects, start=1):
            eid = r["ELEMENT_ID"]
            # Look up name in texts (ATTRIBUTE_ID=55 or 8)
            name = next(
                (t["VALUE"] for t in texts if t.get("ELEMENT_ID") == eid and t.get("ATTRIBUTE_ID") in (ids["Name"], ids["AttributeName"]) and t.get("VALUE")),
                "",
            )
            if not name:
                # Fallback to element_name
                elem_rec = next((e for e in elements if e.get("ELEMENT_ID") == eid), None)
                if elem_rec and elem_rec.get("ELEMENT_NAME"):
                    name = str(elem_rec["ELEMENT_NAME"])

            bounds = FRectangle(
                x=float(r.get("X", 0.0) or 0.0),
                y=float(r.get("Y", 0.0) or 0.0),
                width=float(r.get("WIDTH", 150.0) or 150.0),
                height=float(r.get("HEIGHT", 80.0) or 80.0),
            )
            bg_int = next((c.get("COLOR") for c in colors if c.get("ELEMENT_ID") == eid and c.get("ATTRIBUTE_ID") == ids["F_BACKGROUND"]), None)
            fg_int = next((c.get("COLOR") for c in colors if c.get("ELEMENT_ID") == eid and c.get("ATTRIBUTE_ID") == ids["F_FOREGROUND"]), None)
            # Ramus default for a function box is Color.white (no color row).
            bg_hex = int32_to_color_hex(bg_int) if bg_int is not None else "#FFFFFF"
            fg_hex = int32_to_color_hex(fg_int) if fg_int is not None else "#000000"

            f_row = next(
                (
                    f
                    for f in fonts
                    if f.get("ELEMENT_ID") == eid
                    and f.get("ATTRIBUTE_ID") == ids["F_FONT"]
                ),
                None,
            )
            font_name = str(f_row["NAME"]) if f_row and f_row.get("NAME") else "Arial"
            font_size = int(f_row["SIZE"]) if f_row and f_row.get("SIZE") else 12
            style_int = (
                int(f_row["STYLE"])
                if f_row and f_row.get("STYLE") is not None
                else 0
            )
            font_style = FONT_STYLE_FROM_INT.get(style_int, "plain")

            act = ActivityBox(
                id=str(eid),
                node_number=f"{model_letter}{idx}",
                name=name,
                bounds=bounds,
                background_color=bg_hex,
                foreground_color=fg_hex,
                font_name=font_name,
                font_size=font_size,
                font_style=font_style,
                function_type=_function_type_of(func_types, eid),
                decomposition_type=_decomposition_type_of(decomps, eid),
                status=_status_of(statuses, eid),
                owner_id=_owner_id_of(owners, eid),
                owner=_element_name(elements, _owner_id_of(owners, eid)),
            )
            diagram.add_activity(act)

        # A single-box base diagram is the <letter>-0 context view; its box
        # IS the base function (numbered <letter>0), and the decomposition
        # carries the <letter>0 number (original convention).
        if len(diagram.activities) == 1:
            diagram.node_index = f"{model_letter}-0"
            diagram.activities[0].node_number = f"{model_letter}0"

        # 2. Streams
        stream_elements = [e for e in elements if e.get("QUALIFIER_ID") == ids["F_STREAMS"]]
        for se in stream_elements:
            sid = se["ELEMENT_ID"]
            sname = next(
                (t["VALUE"] for t in texts if t.get("ELEMENT_ID") == sid and t.get("ATTRIBUTE_ID") in (ids["F_STREAM_NAME"], ids["AttributeName"]) and t.get("VALUE")),
                "",
            )
            if not sname and se.get("ELEMENT_NAME"):
                sname = str(se["ELEMENT_NAME"])
            diagram.add_stream(Stream(id=str(sid), name=sname, legacy_id=int(sid)))

        # 3. Arrow Geometry: V2+ vs V1 Detection
        v1_sectors_data: dict[int, dict[str, Any]] = {}
        is_v1 = len(points) == 0
        if is_v1 and vis_table and vis_table.rows:
            # Fallback to Version 1 binary stream parser
            for v_row in vis_table.rows:
                raw_blob = v_row.get("DATA")
                if raw_blob and isinstance(raw_blob, (bytes, bytearray)):
                    _, s_data = V1BinaryStreamParser.parse_function_visual_data(bytes(raw_blob))
                    v1_sectors_data.update(s_data)

        # 4. Arrow Segments on this diagram
        diag_sector_ids = [
            o["ELEMENT_ID"]
            for o in others
            if o.get("ATTRIBUTE_ID") == ids["F_FUNCTION_SECTOR"] and o.get("OTHER_ELEMENT") == target_diag_id
        ]
        if not diag_sector_ids and is_v1 and v1_sectors_data:
            diag_sector_ids = list(v1_sectors_data.keys())
        if not diag_sector_ids:
            diag_sector_ids = [s["ELEMENT_ID"] for s in sectors]

        crosspoints_map: dict[str, Crosspoint] = {}

        for sid in diag_sector_ids:
            s_borders_start = [b for b in borders if b.get("ELEMENT_ID") == sid and b.get("ATTRIBUTE_ID") == ids["F_SECTOR_BORDER_START"]]
            s_borders_end = [b for b in borders if b.get("ELEMENT_ID") == sid and b.get("ATTRIBUTE_ID") == ids["F_SECTOR_BORDER_END"]]

            # Reconstruct points first so borders can determine side if BORDER
            pt_objs: list[Point] = []
            tb: FRectangle | None = None
            show_tilda = False
            tilda_pos = 0.5
            show_text = True
            transparent_label = False

            if not is_v1:
                s_pts = sorted(
                    [p for p in points if p.get("ELEMENT_ID") == sid],
                    key=lambda x: int(x.get("POSITION", 0) or 0),
                )
                pt_objs = [Point(float(p["X_POSITION"]), float(p["Y_POSITION"])) for p in s_pts]
                s_prop = next((pr for pr in props if pr.get("ELEMENT_ID") == sid), {})
                tw = float(s_prop.get("TEXT_WIDTH", 0.0) or 0.0)
                th = float(s_prop.get("TEXT_HIEGHT", 0.0) or 0.0)
                if tw > 0.0:
                    tb = FRectangle(
                        x=float(s_prop.get("TEXT_X", 0.0) or 0.0),
                        y=float(s_prop.get("TEXT_Y", 0.0) or 0.0),
                        width=tw,
                        height=th if th > 0.0 else 14.0,
                    )
                show_tilda = bool(int(s_prop.get("SHOW_TILDA", 0) or 0))
                tilda_pos = float(s_prop.get("TILDA_POS", 0.5) or 0.5)
                # SHOW_TEXT=0 means the label is hidden (merged-arrow branches
                # carry the stream but must not repeat its label). The old
                # `or 1` fallback treated 0 as falsy and showed every label.
                _show_text = s_prop.get("SHOW_TEXT")
                show_text = bool(int(_show_text)) if _show_text is not None else True
                _transparent = s_prop.get("TRANSPARENT")
                transparent_label = bool(int(_transparent)) if _transparent else False
            else:
                v1_info = v1_sectors_data.get(sid, {})
                pt_objs = v1_info.get("points", [])
                tb = v1_info.get("text_bounds")
                show_tilda = v1_info.get("show_tilda", False)
                tilda_pos = v1_info.get("tilda_pos", 0.5)

            p_start = cls._make_port(
                s_borders_start,
                pt_coord=pt_objs[0] if pt_objs else None,
                is_start=True,
                sheet_width=diagram.width,
                sheet_height=diagram.height,
            )
            p_end = cls._make_port(
                s_borders_end,
                pt_coord=pt_objs[-1] if pt_objs else None,
                is_start=False,
                sheet_width=diagram.width,
                sheet_height=diagram.height,
            )

            # Stream linkage
            st_link = next(
                (o["OTHER_ELEMENT"] for o in others if o.get("ELEMENT_ID") == sid and o.get("ATTRIBUTE_ID") == ids["F_SECTOR_STREAM"]),
                None,
            )
            st_obj = diagram.find_stream(str(st_link)) if st_link is not None else None
            st_name = st_obj.name if st_obj else ""

            s_elem = next((s for s in sectors if s.get("ELEMENT_ID") == sid), None)
            alternative_text = str((s_elem or {}).get("ALTERNATIVE_TEXT") or "")
            _align = (s_elem or {}).get("TEXT_ALIGMENT")
            text_alignment = INT_TO_ALIGNMENT.get(
                int(_align), "left"
            ) if _align is not None else "left"
            if not st_name:
                # Check alternative text or element name
                if s_elem and s_elem.get("ALTERNATIVE_TEXT"):
                    st_name = str(s_elem["ALTERNATIVE_TEXT"])
                else:
                    el_rec = next((e for e in elements if e.get("ELEMENT_ID") == sid), None)
                    if el_rec and el_rec.get("ELEMENT_NAME"):
                        st_name = str(el_rec["ELEMENT_NAME"])

            # Visual attributes: typed fields first (the modern format the
            # original writes), then the deprecated VISUAL_ATTRIBUTES blob.
            # Decoded up front for the whole table so shared color/font
            # indexes resolve against the rows that precede them.
            visual = sector_visuals.get(sid)

            segment = ArrowSegment(
                id=str(sid),
                stream_id=str(st_link) if st_link is not None else "",
                stream_name=st_name,
                start_port=p_start,
                end_port=p_end,
                points=pt_objs,
                show_text=show_text,
                text=st_name,
                text_bounds=tb,
                show_tilda=show_tilda,
                tilda_pos=tilda_pos,
                stroke_style=visual["stroke_style"] if visual else 0,
                color=visual["color"] if visual else "#000000",
                font_name=visual["font_name"] if visual else "Arial",
                font_size=visual["font_size"] if visual else 8,
                font_style=visual["font_style"] if visual else "plain",
                alternative_text=alternative_text,
                text_alignment=text_alignment,
                transparent_label=transparent_label,
            )
            diagram.add_segment(segment)

            # Crosspoint tracking
            for port, is_in in ((p_start, False), (p_end, True)):
                if port.crosspoint_id:
                    cp = crosspoints_map.get(port.crosspoint_id)
                    if cp is None:
                        cp = Crosspoint(
                            id=port.crosspoint_id,
                            type=CrosspointType.ONE_IN if is_in else CrosspointType.ONE_OUT,
                        )
                        crosspoints_map[port.crosspoint_id] = cp
                    if is_in:
                        cp.in_segment_ids.append(segment.id)
                    else:
                        cp.out_segment_ids.append(segment.id)

        for cp in crosspoints_map.values():
            diagram.add_crosspoint(cp)

        # 5. Child decompositions: an activity element with hierarchical
        # children that have bounds is itself a diagram - load it recursively
        # so the full model hierarchy comes back from the archive.
        visited = _visited or set()
        visited.add(str(target_diag_id))
        from slop_ramus.core.decomposition import derive_child_node_index

        for act in list(diagram.activities):
            if act.decomposition_id is not None or str(act.id) in visited:
                continue
            child_ids = [
                h.get("ELEMENT_ID")
                for h in hiers
                if h.get("PARENT_ELEMENT_ID") == int(act.id)
            ]
            if not child_ids:
                continue
            rect_eids = {r.get("ELEMENT_ID") for r in rects}
            if not any(cid in rect_eids for cid in child_ids):
                continue
            child = cls.load_diagram(archive, diagram_id=str(act.id), _visited=visited)
            child.parent_activity_id = act.id
            # The parent function decides how its level is drawn.
            child.decomposition_type = act.decomposition_type
            child.node_index = derive_child_node_index(
                diagram.node_index, act.node_number
            )
            act.decomposition_id = child.id
            diagram.add_child_diagram(child)

        return diagram

    @staticmethod
    def _make_port(
        border_rows: Sequence[dict[str, Any]],
        pt_coord: Point | None = None,
        is_start: bool = True,
        sheet_width: float = 800.0,
        sheet_height: float = 555.0,
    ) -> Port:
        if not border_rows:
            return Port(side=PortSide.RIGHT if is_start else PortSide.LEFT, connection_type=ConnectionType.BORDER)
        b = border_rows[0]
        bt = int(b.get("BORDER_TYPE", -1) if b.get("BORDER_TYPE") is not None else -1)
        ft = int(b.get("FUNCTION_TYPE", -1) if b.get("FUNCTION_TYPE") is not None else -1)
        fid = b.get("FUNCTION", -1)
        cid = b.get("CROSSPOINT", -1)
        # Stored exactly as Ramus' Crosspoint constants: HARD=0, SOFT=1,
        # NONE=2, SIMPLE_SOFT=3. The value is the raw sector-border field, not
        # the drawn state - see core.tunnels for the display rules.
        raw_tunnel = b.get("TUNNEL_SOFT")
        tunnel = TunnelType.NONE
        if raw_tunnel is not None:
            tt = int(raw_tunnel)
            if tt in (0, 1, 2, 3):
                tunnel = TunnelType(tt)

        if fid != -1 and ft != -1:
            return Port(
                side=PortSide(ft),
                connection_type=ConnectionType.FUNCTION,
                activity_id=str(fid),
                crosspoint_id=str(cid) if cid != -1 else None,
                tunnel_type=tunnel,
            )
        elif (
            bt in (0, 1, 2, 3)
            or (ft == -1 and fid == -1 and cid == -1)
        ):
            # Border connection. The side comes from the stored border type
            # when the file sets it (right=0, bottom=1, left=2, top=3); older
            # files leave it at its default, so fall back to the geometry.
            # (The old condition excluded bt == 2, i.e. every left border,
            # and treated those pins as junctions instead.)
            side = PortSide.LEFT if is_start else PortSide.RIGHT
            by_type = {0: PortSide.RIGHT, 1: PortSide.BOTTOM, 2: PortSide.LEFT, 3: PortSide.TOP}
            snapped = False
            if pt_coord is not None:
                # Border pins sit PART_SPACE inside their edge, and the bottom
                # edge is the CLIENT bottom - the footer band is not part of
                # the drawing area. A fixed `y >= 500` test therefore missed
                # bottom-border arrows on a 555-high sheet (client_h = 444)
                # and reported them as left-border arrows.
                from slop_ramus.core.decomposition import PART_SPACE
                from slop_ramus.render import sheet_metrics

                client_h = sheet_metrics(sheet_width, sheet_height).client_h
                distances = (
                    (pt_coord.x, PortSide.LEFT),
                    (sheet_width - pt_coord.x, PortSide.RIGHT),
                    (pt_coord.y, PortSide.TOP),
                    (client_h - pt_coord.y, PortSide.BOTTOM),
                )
                distance, nearest = min(distances, key=lambda item: item[0])
                if distance <= PART_SPACE + 8.0:
                    # Geometry wins: real files carry BORDER_TYPE = 0 (right)
                    # on arrows that in fact leave the top or bottom edge, so
                    # the stored type is only a tie-breaker for pins that do
                    # not sit near any edge.
                    side = nearest
                    snapped = True
            if not snapped and bt in by_type:
                side = by_type[bt]
            return Port(
                side=side,
                connection_type=ConnectionType.BORDER,
                crosspoint_id=str(cid) if cid != -1 else None,
                tunnel_type=tunnel,
            )
        else:
            return Port(
                side=PortSide.RIGHT if is_start else PortSide.LEFT,
                connection_type=ConnectionType.SPOT,
                crosspoint_id=str(cid) if cid != -1 else None,
                tunnel_type=tunnel,
            )

    @classmethod
    def save_diagram(
        cls,
        diagram: Diagram,
        archive: RSFArchive | None = None,
    ) -> RSFArchive:
        """Serializes Diagram into an RSFArchive using modern Version 2+ schema."""
        if archive is None:
            archive = cls._create_blank_archive()

        # Update metadata timestamps
        now_ms = int(time.time() * 1000)
        archive._metadata["CurrentTimeMillis"] = str(now_ms)
        # Ramus writes a naive LOCAL timestamp in this exact layout; adding a
        # timezone would change the bytes, and the original's parser expects
        # this shape, so the naive call is deliberate.
        archive._metadata["CurrentDateTime"] = datetime.now().strftime(  # noqa: DTZ005
            "%a %b %d %H:%M:%S %Z %Y"
        )

        # Attribute/qualifier IDs: resolve by name from this archive
        # (falls back to legacy defaults for blank archives).
        ids = _resolve_ids(archive)

        # Sequences
        crosspoint_seq = int(archive._sequences.get("crosspoint_sequence", 1))
        ordinate_seq = int(archive._sequences.get("ordinates__sequence", 1))

        # Retrieve tables
        elem_table = archive.get_table("data/elements.xml")

        # Each element's stored row type, captured before the rebuild. An
        # element this app did not create must keep the qualifier the original
        # gave it, and one it did keep the type it was last saved with.
        existing_quals: dict[int, int] = {}
        if elem_table is not None:
            for row in elem_table.rows:
                eid = row.get("ELEMENT_ID")
                qid = row.get("QUALIFIER_ID")
                if eid is not None and qid is not None:
                    existing_quals[int(eid)] = int(qid)
        text_table = archive.get_table("data/Core/attribute_texts.xml")
        rect_table = archive.get_table("data/IDEF0/attribute_rectangles.xml")
        color_table = archive.get_table("data/IDEF0/attribute_colors.xml")
        font_table = archive.get_table("data/IDEF0/attribute_fonts.xml")
        sector_table = archive.get_table("data/IDEF0/attribute_sectors.xml")
        border_table = archive.get_table("data/IDEF0/attribute_sector_borders.xml")
        point_table = archive.get_table("data/IDEF0/attribute_sector_points.xml")
        prop_table = archive.get_table("data/IDEF0/attribute_sector_properties.xml")
        other_table = archive.get_table("data/Core/attribute_other_elements.xml")
        hier_table = archive.get_table("data/Core/attribute_hierarchicals.xml")
        pref_table = archive.get_table("data/IDEF0/attribute_model_preferences.xml")
        vis_table = archive.get_table("data/IDEF0/attribute_visual_datas.xml")
        status_table = archive.get_table("data/IDEF0/attribute_statuses.xml")
        owner_table = archive.get_table("data/IDEF0/attribute_function_ouners.xml")
        decomp_table = archive.get_table(
            "data/IDEF0/attribute_decomposition_types.xml"
        )
        decomp_attr_id = ids.get("F_DECOMPOSITION_TYPE")
        if decomp_attr_id is None and decomp_table is not None and decomp_table.rows:
            decomp_attr_id = decomp_table.rows[0].get("ATTRIBUTE_ID")
        # The owner attribute id differs between archives; prefer the value
        # the file itself uses, then the resolved name, then the constant.
        owner_attr_id = ids.get("Attribute.IDEF0.OunerId")
        if owner_attr_id is None and owner_table is not None and owner_table.rows:
            owner_attr_id = owner_table.rows[0].get("ATTRIBUTE_ID")
        if owner_attr_id is None:
            owner_attr_id = ATTR_OUNER_ID

        type_table = archive.get_table("data/IDEF0/attribute_function_types.xml")

        # Elements this model owns: their old rows are replaced below. Rows
        # for any OTHER element (model tree, reports, charts, elements of
        # unmodelled qualifiers) are preserved, so a file saved from a loaded
        # archive stays complete and openable in the original Ramus.
        def _model_eid(kind: str, model_id: str) -> int:
            if model_id.isdigit():
                return int(model_id)
            return _stable_element_id(kind, model_id)

        def _qualifier(eid: int, default: int) -> int:
            """An element keeps its stored row type; new rows take the default.

            Qualifier ids are archive-specific (F_SECTORS, F_STREAMS, ...), so
            they are resolved by name and never assumed.
            """
            return existing_quals.get(eid, default)

        diag_eid = int(diagram.id) if diagram.id.isdigit() else 3
        owned_ids: set[int] = {diag_eid}
        for d in diagram.all_diagrams():
            for act in d.activities:
                owned_ids.add(_model_eid("activity", act.id))
            for st in d.streams:
                if st.id.isdigit():
                    owned_ids.add(int(st.id))
                elif st.legacy_id:
                    owned_ids.add(int(st.legacy_id))
                else:
                    owned_ids.add(_stable_element_id("stream", st.id))
            for seg in d.segments:
                owned_ids.add(_model_eid("sector", seg.id))

        # F_TYPE (one row per non-default box). An absent row means
        # TYPE_PROCESS, so the table is only rewritten when this model's types
        # differ from what the archive already stores - otherwise the file
        # keeps the bytes it came with.
        desired_types = {
            _model_eid("activity", act.id): int(act.function_type)
            for d in diagram.all_diagrams()
            for act in d.activities
            if act.function_type != FunctionType.PROCESS
        }
        existing_types: dict[int, int] = {}
        for row in type_table.rows if type_table is not None else []:
            eid = row.get("ELEMENT_ID")
            if eid not in owned_ids:
                continue
            try:
                existing_types[int(eid)] = int(row["TYPE"])
            except (KeyError, TypeError, ValueError):
                continue
        types_change = desired_types != existing_types

        # These tables are rewritten below; every other file in the archive
        # is written back byte-identically (see RSFArchive.to_bytes).
        managed_paths = [
            "data/elements.xml",
            "data/Core/attribute_texts.xml",
            "data/IDEF0/attribute_rectangles.xml",
            "data/IDEF0/attribute_colors.xml",
            "data/IDEF0/attribute_fonts.xml",
            "data/IDEF0/attribute_sectors.xml",
            "data/IDEF0/attribute_sector_borders.xml",
            "data/IDEF0/attribute_sector_points.xml",
            "data/IDEF0/attribute_sector_properties.xml",
            "data/Core/attribute_other_elements.xml",
            "data/Core/attribute_hierarchicals.xml",
            "data/IDEF0/attribute_visual_datas.xml",
            "data/IDEF0/attribute_model_preferences.xml",
        ]
        # Per-activity extras: without this they are written in memory and
        # silently dropped, because to_bytes only serialises dirty tables.
        for extra in (
            "data/IDEF0/attribute_statuses.xml",
            "data/IDEF0/attribute_function_ouners.xml",
            "data/IDEF0/attribute_decomposition_types.xml",
        ):
            if archive.get_table(extra) is not None:
                managed_paths.append(extra)
        if types_change:
            managed_paths.append("data/IDEF0/attribute_function_types.xml")
        for managed_path in managed_paths:
            archive.mark_table_dirty(managed_path)

        if type_table is None and desired_types:
            # Archives written before this table existed get one, so a
            # non-process box has somewhere to live.
            type_table = RSFTable(
                name="attribute_function_types",
                fields=[
                    RSFField(id=0, name="ATTRIBUTE_ID", type="BIGINT"),
                    RSFField(id=1, name="ELEMENT_ID", type="BIGINT"),
                    RSFField(id=2, name="TYPE", type="INTEGER"),
                    RSFField(id=3, name="VALUE_BRANCH_ID", type="BIGINT"),
                ],
                rows=[],
            )
            archive.set_table("data/IDEF0/attribute_function_types.xml", type_table)
            archive.mark_table_dirty("data/IDEF0/attribute_function_types.xml")

        rewritten = [
            elem_table, text_table, rect_table, color_table, font_table,
            sector_table, border_table, point_table, prop_table,
            other_table, hier_table, vis_table, status_table, owner_table,
            decomp_table,
        ]
        if types_change:
            rewritten.append(type_table)
        for table in rewritten:
            if table is not None:
                table.rows[:] = [
                    r for r in table.rows if r.get("ELEMENT_ID") not in owned_ids
                ]
        if pref_table is not None:
            pref_table.rows[:] = [
                r for r in pref_table.rows if r.get("ELEMENT_ID") != diag_eid
            ]

        # Base Diagram Function Element
        if elem_table is not None:
            elem_table.rows.append({
                "ELEMENT_ID": diag_eid,
                "ELEMENT_NAME": diagram.title,
                "QUALIFIER_ID": _qualifier(diag_eid, ids["F_BASE_FUNCTIONS"]),
                "CREATED_BRANCH_ID": ACTIVE_BRANCH_ID,
                "REMOVED_BRANCH_ID": DELETED_BRANCH_MAX,
            })

        if hier_table is not None:
            hier_table.rows.append({
                "ATTRIBUTE_ID": ids["HierarchicalAttribute"],
                "ELEMENT_ID": diag_eid,
                "ICON_ID": -1,
                "PARENT_ELEMENT_ID": 0,
                "PREVIOUS_ELEMENT_ID": 0,
                "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
            })

        # Preferences
        if pref_table is not None:
            pref_table.rows.clear()
            pref_table.rows.append({
                "ATTRIBUTE_ID": ids["F_PROJECT_PREFERENCES"],
                "CHANGE_DATE": None,
                "CREATE_DATE": None,
                "DEFINITION": diagram.title,
                "DIAGRAM_SIZE": None,
                "ELEMENT_ID": diag_eid,
                "MODEL_LETTER": "A",
                "PROJECT_AUTOR": "SlopRamus",
                "PROJECT_NAME": diagram.title,
                "TERM_ATTRIBUTE": None,
                "USED_AT": None,
                "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
            })

        # 1. Activities across the whole hierarchy (root + child
        # decompositions). Child-diagram activities hang off the parent
        # activity's element: the activity element doubles as its
        # decomposition diagram, exactly like the original's data model.
        act_eid_map: dict[str, int] = {}
        all_diags = diagram.all_diagrams()
        owner_eids: list[int] = []
        for d in all_diags:
            if d is diagram:
                d_owner_eid = diag_eid
            else:
                # all_diagrams() yields parents before children, so the
                # parent activity's element id is already allocated here.
                d_owner_eid = act_eid_map.get(str(d.parent_activity_id), diag_eid)
            owner_eids.append(d_owner_eid)
            # Ramus stores a diagram's functions under one qualifier, and which
            # one differs per archive; new boxes follow their siblings.
            activity_qual = ids["F_BASE_FUNCTIONS"]
            for known in d.activities:
                known_eid = _model_eid("activity", known.id)
                if known_eid in existing_quals:
                    activity_qual = existing_quals[known_eid]
                    break
            prev_act_eid = -1
            for act in d.activities:
                eid = _model_eid("activity", act.id)
                act_eid_map[act.id] = eid
                if elem_table is not None:
                    elem_table.rows.append({
                        "ELEMENT_ID": eid,
                        "ELEMENT_NAME": act.name,
                        "QUALIFIER_ID": _qualifier(eid, activity_qual),
                        "CREATED_BRANCH_ID": ACTIVE_BRANCH_ID,
                        "REMOVED_BRANCH_ID": DELETED_BRANCH_MAX,
                    })
                if hier_table is not None:
                    hier_table.rows.append({
                        "ATTRIBUTE_ID": ids["HierarchicalAttribute"],
                        "ELEMENT_ID": eid,
                        "ICON_ID": -1,
                        "PARENT_ELEMENT_ID": d_owner_eid,
                        "PREVIOUS_ELEMENT_ID": prev_act_eid,
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                    prev_act_eid = eid
                if text_table is not None:
                    text_table.rows.append({
                        "ATTRIBUTE_ID": ids["Name"],
                        "ELEMENT_ID": eid,
                        "VALUE": act.name,
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                if rect_table is not None:
                    rect_table.rows.append({
                        "ATTRIBUTE_ID": ids["F_BOUNDS"],
                        "ELEMENT_ID": eid,
                        "HEIGHT": act.bounds.height,
                        "WIDTH": act.bounds.width,
                        "X": act.bounds.x,
                        "Y": act.bounds.y,
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                if status_table is not None:
                    status = FunctionStatus.from_str(act.status)
                    status_table.rows.append({
                        "ATTRIBUTE_ID": ids["F_STATUS"],
                        "ELEMENT_ID": eid,
                        "OTHER_NAME": act.status if status is FunctionStatus.OTHER else "",
                        "TYPE": int(status),
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                if decomp_table is not None and decomp_attr_id is not None:
                    decomp_table.rows.append({
                        "ATTRIBUTE_ID": decomp_attr_id,
                        "ELEMENT_ID": eid,
                        "TYPE": int(act.decomposition_type),
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                if owner_table is not None and act.owner_id not in (None, ""):
                    owner_table.rows.append({
                        "ATTRIBUTE_ID": owner_attr_id,
                        "ELEMENT_ID": eid,
                        "OUNER_ID": int(act.owner_id),
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                if color_table is not None:
                    color_table.rows.append({
                        "ATTRIBUTE_ID": ids["F_BACKGROUND"],
                        "COLOR": color_hex_to_int32(act.background_color),
                        "ELEMENT_ID": eid,
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                    color_table.rows.append({
                        "ATTRIBUTE_ID": ids["F_FOREGROUND"],
                        "COLOR": color_hex_to_int32(act.foreground_color),
                        "ELEMENT_ID": eid,
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                if font_table is not None:
                    font_table.rows.append({
                        "ATTRIBUTE_ID": ids["F_FONT"],
                        "ELEMENT_ID": eid,
                        "NAME": act.font_name,
                        "SIZE": act.font_size,
                        "STYLE": FONT_STYLE_TO_INT.get(act.font_style, 0),
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                # F_TYPE: one row per non-default box. TYPE_PROCESS is what an
                # absent row means, so writing it would edit files we did not
                # change.
                if (
                    types_change
                    and type_table is not None
                    and act.function_type != FunctionType.PROCESS
                ):
                    type_table.rows.append({
                        "ATTRIBUTE_ID": ids["F_TYPE"],
                        "ELEMENT_ID": eid,
                        "TYPE": int(act.function_type),
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })

        # 2. Streams (union across the hierarchy; children share the
        # global stream elements, so write each id once)
        stream_id_map: dict[str, int] = {}
        seen_stream_ids: set[str] = set()
        for d in all_diags:
            for st in d.streams:
                if st.id in seen_stream_ids:
                    continue
                seen_stream_ids.add(st.id)
                sid = int(st.id) if st.id.isdigit() else (
                    st.legacy_id or _stable_element_id("stream", st.id)
                )
                stream_id_map[st.id] = sid
                if elem_table is not None:
                    elem_table.rows.append({
                        "ELEMENT_ID": sid,
                        "ELEMENT_NAME": st.name,
                        "QUALIFIER_ID": _qualifier(sid, ids["F_STREAMS"]),
                        "CREATED_BRANCH_ID": ACTIVE_BRANCH_ID,
                        "REMOVED_BRANCH_ID": DELETED_BRANCH_MAX,
                    })
                if text_table is not None:
                    text_table.rows.append({
                        "ATTRIBUTE_ID": ids["F_STREAM_NAME"],
                        "ELEMENT_ID": sid,
                        "VALUE": st.name,
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })

        # 3. Segments per diagram; F_FUNCTION_SECTOR links each sector to its
        # owning diagram's element id (root: diag_eid, child: the parent
        # activity's element id).
        for d, d_owner_eid in zip(all_diags, owner_eids, strict=False):
            for seg in d.segments:
                sid = _model_eid("sector", seg.id)
                if elem_table is not None:
                    elem_table.rows.append({
                        "ELEMENT_ID": sid,
                        "ELEMENT_NAME": seg.stream_name,
                        "QUALIFIER_ID": _qualifier(sid, ids["F_SECTORS"]),
                        "CREATED_BRANCH_ID": ACTIVE_BRANCH_ID,
                        "REMOVED_BRANCH_ID": DELETED_BRANCH_MAX,
                    })
                if sector_table is not None:
                    sector_table.rows.append({
                        "ALTERNATIVE_TEXT": seg.alternative_text,
                        "ATTRIBUTE_ID": ids["F_SECTOR_ATTRIBUTE"],
                        "COLOR": color_hex_to_int32(seg.color),
                        "CREATE_POS": 0.0,
                        "CREATE_STATE": -1,
                        "ELEMENT_ID": sid,
                        "FONT_NAME": seg.font_name,
                        "FONT_SIZE": seg.font_size,
                        "FONT_STYLE": FONT_STYLE_TO_INT.get(seg.font_style, 0),
                        "SHOW_TEXT": 1 if seg.show_text else 0,
                        "STROKE_DASH": _typed_stroke_dash(seg.stroke_style),
                        "STROKE_DASH_PHASE": 0.0,
                        "STROKE_END_CAP": 2,
                        "STROKE_KIND": _typed_stroke_kind(seg.stroke_style),
                        "STROKE_LINE_JOIN": 0,
                        "STROKE_MITER_LIMIT": 1.0,
                        "STROKE_TYPE": _typed_stroke_type(seg.stroke_style),
                        "STROKE_WIDTH": _typed_stroke_width(seg.stroke_style),
                        "TEXT_ALIGMENT": ALIGNMENT_TO_INT.get(
                            seg.text_alignment, 0
                        ),
                        "VISUAL_ATTRIBUTES": encode_visual_attributes(
                            seg.stroke_style,
                            seg.font_name,
                            seg.font_size,
                            seg.font_style,
                            seg.color,
                        ),
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                if other_table is not None:
                    other_table.rows.append({
                        "ATTRIBUTE_ID": ids["F_FUNCTION_SECTOR"],
                        "ELEMENT_ID": sid,
                        "OTHER_ELEMENT": d_owner_eid,
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })
                    st_eid = stream_id_map.get(seg.stream_id)
                    if st_eid:
                        other_table.rows.append({
                            "ATTRIBUTE_ID": ids["F_SECTOR_STREAM"],
                            "ELEMENT_ID": sid,
                            "OTHER_ELEMENT": st_eid,
                            "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                        })

                # Borders
                for port, attr_id in ((seg.start_port, ids["F_SECTOR_BORDER_START"]), (seg.end_port, ids["F_SECTOR_BORDER_END"])):
                    bt = -1
                    ft = -1
                    fid = -1
                    if port.connection_type == ConnectionType.FUNCTION:
                        bt = -1
                        ft = port.side.value
                        fid = int(port.activity_id) if port.activity_id and port.activity_id.isdigit() else -1
                    elif port.connection_type == ConnectionType.BORDER:
                        bt = 0
                    elif port.connection_type == ConnectionType.SPOT:
                        bt = 2

                    cid = int(port.crosspoint_id) if port.crosspoint_id and port.crosspoint_id.isdigit() else crosspoint_seq
                    crosspoint_seq = max(crosspoint_seq + 1, cid + 1)

                    if border_table is not None:
                        border_table.rows.append({
                            "ATTRIBUTE_ID": attr_id,
                            "BORDER_TYPE": bt,
                            "CROSSPOINT": cid,
                            "ELEMENT_ID": sid,
                            "FUNCTION": fid,
                            "FUNCTION_TYPE": ft,
                            "TUNNEL_SOFT": port.tunnel_type.value,
                            "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                        })

                # Points (Version 2+)
                if point_table is not None:
                    for pos_idx, pt in enumerate(seg.points):
                        pt_type = -1
                        if pos_idx == 0:
                            pt_type = 0 if seg.start_port.connection_type == ConnectionType.BORDER else 1
                        elif pos_idx == len(seg.points) - 1:
                            pt_type = 0 if seg.end_port.connection_type == ConnectionType.BORDER else 1

                        point_table.rows.append({
                            "ATTRIBUTE_ID": ids["F_SECTOR_POINTS"],
                            "ELEMENT_ID": sid,
                            "POINT_TYPE": pt_type,
                            "POSITION": pos_idx,
                            "X_ORDINATE_ID": ordinate_seq,
                            "X_POSITION": pt.x,
                            "Y_ORDINATE_ID": ordinate_seq + 1,
                            "Y_POSITION": pt.y,
                            "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                        })
                        ordinate_seq += 2

                # Properties (Version 2+)
                if prop_table is not None:
                    tb = seg.text_bounds
                    prop_table.rows.append({
                        "ATTRIBUTE_ID": ids["F_SECTOR_PROPERTIES"],
                        "ELEMENT_ID": sid,
                        "SHOW_TEXT": 1 if seg.show_text else 0,
                        "SHOW_TILDA": 1 if seg.show_tilda else 0,
                        "TEXT_HIEGHT": tb.height if tb else 0.0,
                        "TEXT_WIDTH": tb.width if tb else 0.0,
                        "TEXT_X": tb.x if tb else 0.0,
                        "TEXT_Y": tb.y if tb else 0.0,
                        "TILDA_POS": seg.tilda_pos,
                        "TRANSPARENT": 1 if seg.transparent_label else 0,
                        "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
                    })

        # Visual data header for compatibility
        if vis_table is not None:
            vis_table.rows.append({
                "ATTRIBUTE_ID": ids["F_VISUAL_DATA"],
                "DATA": struct.pack("<ii", 2, 0),
                "ELEMENT_ID": diag_eid,
                "VALUE_BRANCH_ID": ACTIVE_BRANCH_ID,
            })

        # Save updated sequence counters
        archive._sequences["crosspoint_sequence"] = str(crosspoint_seq)
        archive._sequences["ordinates__sequence"] = str(ordinate_seq)

        return archive

    @classmethod
    def _create_blank_archive(cls) -> RSFArchive:
        """Constructs an empty RSF archive with canonical schema tables and metadata."""
        archive = RSFArchive()
        archive._metadata = {
            "ApplicationName": APPLICATION_NAME,
            "ApplicationVersion": APPLICATION_VERSION,
            "FileOpenMinimumVersion": FILE_OPEN_MIN_VERSION,
            "PluginCount": str(len(CANONICAL_PLUGINS)),
        }
        for i, p in enumerate(CANONICAL_PLUGINS):
            archive._metadata[f"Plugin_{i}"] = p

        archive._sequences = {
            "ordinates__sequence": "1",
            "crosspoint_sequence": "1",
        }

        def mk_tbl(name: str, fields: list[tuple[str, str]]) -> RSFTable:
            rf = [RSFField(id=i, name=f[0], type=f[1]) for i, f in enumerate(fields)]
            return RSFTable(name=name, fields=rf, rows=[])

        archive.set_table("data/elements.xml", mk_tbl("elements", [
            ("ELEMENT_ID", "BIGINT"), ("ELEMENT_NAME", "CLOB"), ("QUALIFIER_ID", "BIGINT"),
            ("CREATED_BRANCH_ID", "BIGINT"), ("REMOVED_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/Core/attribute_texts.xml", mk_tbl("attribute_texts", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"), ("VALUE", "CLOB"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_rectangles.xml", mk_tbl("attribute_rectangles", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"), ("HEIGHT", "DOUBLE"), ("WIDTH", "DOUBLE"),
            ("X", "DOUBLE"), ("Y", "DOUBLE"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_colors.xml", mk_tbl("attribute_colors", [
            ("ATTRIBUTE_ID", "BIGINT"), ("COLOR", "INTEGER"), ("ELEMENT_ID", "BIGINT"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_fonts.xml", mk_tbl("attribute_fonts", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"), ("NAME", "CLOB"), ("SIZE", "INTEGER"),
            ("STYLE", "INTEGER"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_sectors.xml", mk_tbl("attribute_sectors", [
            ("ALTERNATIVE_TEXT", "CLOB"), ("ATTRIBUTE_ID", "BIGINT"), ("COLOR", "INTEGER"),
            ("CREATE_POS", "DOUBLE"), ("CREATE_STATE", "INTEGER"), ("ELEMENT_ID", "BIGINT"),
            ("FONT_NAME", "CLOB"), ("FONT_SIZE", "INTEGER"), ("FONT_STYLE", "INTEGER"),
            ("SHOW_TEXT", "INTEGER"), ("STROKE_DASH", "CLOB"), ("STROKE_DASH_PHASE", "DOUBLE"),
            ("STROKE_END_CAP", "INTEGER"), ("STROKE_KIND", "CLOB"), ("STROKE_LINE_JOIN", "INTEGER"),
            ("STROKE_MITER_LIMIT", "DOUBLE"), ("STROKE_TYPE", "INTEGER"), ("STROKE_WIDTH", "DOUBLE"),
            ("TEXT_ALIGMENT", "INTEGER"), ("VISUAL_ATTRIBUTES", "VARBINARY"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_sector_borders.xml", mk_tbl("attribute_sector_borders", [
            ("ATTRIBUTE_ID", "BIGINT"), ("BORDER_TYPE", "INTEGER"), ("CROSSPOINT", "BIGINT"),
            ("ELEMENT_ID", "BIGINT"), ("FUNCTION", "BIGINT"), ("FUNCTION_TYPE", "INTEGER"),
            ("TUNNEL_SOFT", "INTEGER"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_sector_points.xml", mk_tbl("attribute_sector_points", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"), ("POINT_TYPE", "INTEGER"),
            ("POSITION", "INTEGER"), ("X_ORDINATE_ID", "BIGINT"), ("X_POSITION", "DOUBLE"),
            ("Y_ORDINATE_ID", "BIGINT"), ("Y_POSITION", "DOUBLE"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_sector_properties.xml", mk_tbl("attribute_sector_properties", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"), ("SHOW_TEXT", "INTEGER"),
            ("SHOW_TILDA", "INTEGER"), ("TEXT_HIEGHT", "DOUBLE"), ("TEXT_WIDTH", "DOUBLE"),
            ("TEXT_X", "DOUBLE"), ("TEXT_Y", "DOUBLE"), ("TILDA_POS", "DOUBLE"),
            ("TRANSPARENT", "INTEGER"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/Core/attribute_other_elements.xml", mk_tbl("attribute_other_elements", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"), ("OTHER_ELEMENT", "BIGINT"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/Core/attribute_hierarchicals.xml", mk_tbl("attribute_hierarchicals", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"), ("ICON_ID", "BIGINT"),
            ("PARENT_ELEMENT_ID", "BIGINT"), ("PREVIOUS_ELEMENT_ID", "BIGINT"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_function_types.xml", mk_tbl("attribute_function_types", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"), ("TYPE", "INTEGER"),
            ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_model_preferences.xml", mk_tbl("attribute_model_preferences", [
            ("ATTRIBUTE_ID", "BIGINT"), ("CHANGE_DATE", "TIMESTAMP"), ("CREATE_DATE", "TIMESTAMP"),
            ("DEFINITION", "CLOB"), ("DIAGRAM_SIZE", "CLOB"), ("ELEMENT_ID", "BIGINT"),
            ("MODEL_LETTER", "CLOB"), ("PROJECT_AUTOR", "CLOB"), ("PROJECT_NAME", "CLOB"),
            ("TERM_ATTRIBUTE", "BIGINT"), ("USED_AT", "CLOB"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_visual_datas.xml", mk_tbl("attribute_visual_datas", [
            ("ATTRIBUTE_ID", "BIGINT"), ("DATA", "VARBINARY"), ("ELEMENT_ID", "BIGINT"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))

        # Declare the attribute/qualifier ID scheme so other applications
        # (including the original Ramus) can resolve IDs by NAME in files we
        # save - the original engine always looks attributes up by name.
        attr_tbl = mk_tbl("attributes", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ATTRIBUTE_NAME", "CLOB"),
            ("ATTRIBUTE_TYPE_PLUGIN_NAME", "CLOB"), ("ATTRIBUTE_TYPE_NAME", "CLOB"),
            ("ATTRIBUTE_TYPE_COMPARABLE", "BOOLEAN"), ("ATTRIBUTE_SYSTEM", "BOOLEAN"),
        ])
        for name, (aid, plugin, type_name, comparable, system) in _CANON_ATTRS.items():
            attr_tbl.rows.append({
                "ATTRIBUTE_ID": aid,
                "ATTRIBUTE_NAME": name,
                "ATTRIBUTE_TYPE_PLUGIN_NAME": plugin,
                "ATTRIBUTE_TYPE_NAME": type_name,
                "ATTRIBUTE_TYPE_COMPARABLE": comparable,
                "ATTRIBUTE_SYSTEM": system,
            })
        archive.set_table("data/attributes.xml", attr_tbl)

        qual_tbl = mk_tbl("qualifiers", [
            ("QUALIFIER_ID", "BIGINT"), ("QUALIFIER_NAME", "CLOB"),
            ("QUALIFIER_SYSTEM", "BOOLEAN"), ("ATTRIBUTE_FOR_NAME", "BIGINT"),
            ("CREATED_BRANCH_ID", "BIGINT"), ("REMOVED_BRANCH_ID", "BIGINT"),
        ])
        for name, (qid, attr_for_name) in _CANON_QUALS.items():
            qual_tbl.rows.append({
                "QUALIFIER_ID": qid,
                "QUALIFIER_NAME": name,
                "QUALIFIER_SYSTEM": True,
                "ATTRIBUTE_FOR_NAME": attr_for_name,
                "CREATED_BRANCH_ID": ACTIVE_BRANCH_ID,
                "REMOVED_BRANCH_ID": DELETED_BRANCH_MAX,
            })
        archive.set_table("data/qualifiers.xml", qual_tbl)

        # Qualifier-to-attribute links: without this table the original
        # Ramus attaches NO attributes to any qualifier, so its IDEF0
        # plugin finds nothing and the file cannot function there.
        qual_attr_tbl = mk_tbl("qualifiers_attributes", [
            ("QUALIFIER_ID", "BIGINT"), ("ATTRIBUTE_ID", "BIGINT"),
            ("ATTRIBUTE_SYSTEM", "BOOLEAN"), ("ATTRIBUTE_POSITION", "BIGINT"),
            ("CREATED_BRANCH_ID", "BIGINT"),
        ])
        for qid, aid, pos in _CANON_QUAL_ATTR_LINKS:
            qual_attr_tbl.rows.append({
                "QUALIFIER_ID": qid,
                "ATTRIBUTE_ID": aid,
                "ATTRIBUTE_SYSTEM": True,
                "ATTRIBUTE_POSITION": pos,
                "CREATED_BRANCH_ID": ACTIVE_BRANCH_ID,
            })
        archive.set_table("data/qualifiers_attributes.xml", qual_attr_tbl)

        # Empty infrastructure tables the original's open path loads
        # (missing tables are skipped there, but present-and-empty is what
        # the original itself writes for a new model).
        archive.set_table("data/branches.xml", mk_tbl("branches", [
            ("BRANCH_ID", "BIGINT"), ("CREATION_USER", "CLOB"), ("REASON", "CLOB"),
            ("BRANCH_TYPE", "INTEGER"), ("MODULE_NAME", "CLOB"),
            ("CREATION_TIME", "TIMESTAMP"),
        ]))
        archive.set_table("data/streams.xml", mk_tbl("streams", [
            ("STREAM_ID", "CLOB"), ("CREATED_BRANCH_ID", "BIGINT"),
            ("REMOVED_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/application_preferencies.xml", mk_tbl("application_preferencies", [
            ("OPTION_KEY", "CHAR"), ("OPTION_VALUE", "CHAR"),
        ]))
        archive.set_table("data/formulas.xml", mk_tbl("formulas", [
            ("ELEMENT_ID", "BIGINT"), ("ATTRIBUTE_ID", "BIGINT"),
            ("AUTORECALCULATE", "BOOLEAN"), ("FORMULA", "CLOB"),
        ]))
        archive.set_table("data/formula_dependences.xml", mk_tbl("formula_dependences", [
            ("SOURCE_ELEMENT_ID", "BIGINT"), ("SOURCE_ATTRIBUTE_ID", "BIGINT"),
            ("ELEMENT_ID", "BIGINT"), ("ATTRIBUTE_ID", "BIGINT"),
        ]))
        archive.set_table("data/attributes_data_metadata.xml", mk_tbl("attributes_data_metadata", [
            ("ELEMENT_ID", "BIGINT"), ("ATTRIBUTE_ID", "BIGINT"),
            ("BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/attributes_history.xml", mk_tbl("attributes_history", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ATTRIBUTE_NAME", "CLOB"),
            ("CREATED_BRANCH_ID", "BIGINT"), ("REMOVED_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/qualifiers_history.xml", mk_tbl("qualifiers_history", [
            ("QUALIFIER_ID", "BIGINT"), ("QUALIFIER_NAME", "CLOB"),
            ("ATTRIBUTE_FOR_NAME", "BIGINT"), ("CREATED_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/formulas_data_metadata.xml", mk_tbl("formulas_data_metadata", [
            ("ELEMENT_ID", "BIGINT"), ("ATTRIBUTE_ID", "BIGINT"),
            ("BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/formula_dependences_data_metadata.xml", mk_tbl("formula_dependences_data_metadata", [
            ("ELEMENT_ID", "BIGINT"), ("ATTRIBUTE_ID", "BIGINT"),
            ("BRANCH_ID", "BIGINT"),
        ]))

        archive.set_table("data/IDEF0/attribute_statuses.xml", mk_tbl("attribute_statuses", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"),
            ("OTHER_NAME", "CLOB"), ("TYPE", "INTEGER"),
            ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_function_ouners.xml", mk_tbl("attribute_function_ouners", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"),
            ("OUNER_ID", "BIGINT"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        archive.set_table("data/IDEF0/attribute_decomposition_types.xml", mk_tbl("attribute_decomposition_types", [
            ("ATTRIBUTE_ID", "BIGINT"), ("ELEMENT_ID", "BIGINT"),
            ("TYPE", "INTEGER"), ("VALUE_BRANCH_ID", "BIGINT"),
        ]))
        return archive


# ---------------------------------------------------------------------------
# Public API Endpoints
# ---------------------------------------------------------------------------

def open_rsf(file_or_path: str | Path | BinaryIO | bytes) -> RSFArchive:
    """Open an .rsf archive for reading or modification."""
    if isinstance(file_or_path, (str, Path)):
        return RSFArchive.from_file(file_or_path)
    elif isinstance(file_or_path, (bytes, bytearray)):
        return RSFArchive.from_bytes(bytes(file_or_path))
    elif hasattr(file_or_path, "read"):
        return RSFArchive.from_bytes(file_or_path.read())
    raise TypeError(f"Unsupported file_or_path type: {type(file_or_path).__name__}")


def load_rsf(
    file_or_path: str | Path | BinaryIO | bytes,
    diagram_id: str | None = None,
) -> Diagram:
    """Load an IDEF0 Diagram from a Ramus .rsf archive."""
    archive = open_rsf(file_or_path)
    return RSFMetamodelMapper.load_diagram(archive, diagram_id)


def load_rsf_with_archive(
    file_or_path: str | Path | BinaryIO | bytes,
    diagram_id: str | None = None,
) -> tuple[Diagram, RSFArchive]:
    """Load a diagram together with its archive.

    Keeping the archive lets a later save update the original file's
    structure (qualifiers, attributes, user files...) instead of
    rebuilding a blank one the original Ramus cannot fully open.
    """
    archive = open_rsf(file_or_path)
    return RSFMetamodelMapper.load_diagram(archive, diagram_id), archive


def save_rsf(
    diagram: Diagram,
    file_or_path: str | Path | BinaryIO,
    original_archive: RSFArchive | None = None,
) -> None:
    """Save an IDEF0 Diagram to a Ramus .rsf ZIP archive."""
    archive = RSFMetamodelMapper.save_diagram(diagram, original_archive)
    if isinstance(file_or_path, (str, Path)):
        archive.save(file_or_path)
    elif hasattr(file_or_path, "write"):
        file_or_path.write(archive.to_bytes())
    else:
        raise TypeError(f"Unsupported destination type: {type(file_or_path).__name__}")
