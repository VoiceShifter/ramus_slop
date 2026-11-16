"""Relational XML table serializer (TableToXML) and streaming parser (XMLToTable).

Implements the relational database XML format used inside Ramus .rsf archives:
- <table> element with generate-from-table, generate-time, prefix attributes
- <fields> declaring <field id="N" name="..." type="..."/>
- <data> containing <row> records with <f id="N">val</f> column cells
- Null omission: columns with None values have their <f id="N"> tags completely omitted
- Short English dates: Java DateFormat.SHORT, Locale.ENGLISH (M/d/yy h:mm a)
- Typed value conversion for INTEGER, LONG/BIGINT, DOUBLE, BOOLEAN, VARCHAR/CLOB, DATE/TIMESTAMP, BYTEA
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import io
from pathlib import Path
import re
from typing import Any, Iterator, Mapping, Optional, Sequence
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

# ---------------------------------------------------------------------------
# XML Attribute Escaping
# ---------------------------------------------------------------------------

_ATTR_ENTITIES: dict[str, str] = {
    '"': "&quot;",
    "\n": "&#10;",
    "\r": "&#13;",
    "\t": "&#9;",
}


def escape_attr(val: Any) -> str:
    """Escape string for XML attribute values enclosed in double quotes.

    Escapes standard XML characters (&, <, >), double quotes ("), and control
    whitespace characters (\n, \r, \t) to preserve characters through
    XML attribute-value normalization.
    """
    if val is None:
        return ""
    return escape(str(val), entities=_ATTR_ENTITIES)

from slop_ramus.persistence.rsf_bytea import decode_bytea, encode_bytea

# ---------------------------------------------------------------------------
# Type Categories & Normalization
# ---------------------------------------------------------------------------

TYPE_INTEGER = "INTEGER"
TYPE_LONG = "LONG"
TYPE_DOUBLE = "DOUBLE"
TYPE_BOOLEAN = "BOOLEAN"
TYPE_STRING = "VARCHAR"
TYPE_DATE = "TIMESTAMP"
TYPE_BYTEA = "BYTEA"

_TYPE_NORMALIZATION: dict[str, str] = {
    # Integers
    "integer": TYPE_INTEGER,
    "int4": TYPE_INTEGER,
    "int": TYPE_INTEGER,
    # Long / Bigint
    "long": TYPE_LONG,
    "bigint": TYPE_LONG,
    "int8": TYPE_LONG,
    # Doubles / Floats
    "double": TYPE_DOUBLE,
    "float8": TYPE_DOUBLE,
    "float": TYPE_DOUBLE,
    # Booleans
    "bool": TYPE_BOOLEAN,
    "boolean": TYPE_BOOLEAN,
    # Strings / Text
    "clob": TYPE_STRING,
    "char": TYPE_STRING,
    "text": TYPE_STRING,
    "bpchar": TYPE_STRING,
    "varchar": TYPE_STRING,
    "string": TYPE_STRING,
    # Dates / Timestamps
    "timestamp": TYPE_DATE,
    "date": TYPE_DATE,
    "datetime": TYPE_DATE,
    # Binary / ByteA
    "blob": TYPE_BYTEA,
    "varbinary": TYPE_BYTEA,
    "bytea": TYPE_BYTEA,
    "binary": TYPE_BYTEA,
}

_DATE_PATTERNS = (
    "%m/%d/%y %I:%M %p",
    "%m/%d/%Y %I:%M %p",
    "%m/%d/%y %H:%M",
    "%m/%d/%Y %H:%M",
    "%m/%d/%y",
    "%m/%d/%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    # ISO-8601 with milliseconds and UTC marker, as written by newer
    # original-Ramus builds (e.g. 2026-09-23T10:00:00.000Z).
    "%Y-%m-%dT%H:%M:%S.%fZ",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%d",
)


def format_rsf_date(dt: datetime | date) -> str:
    """Format datetime as short English date (Java DateFormat.SHORT, Locale.ENGLISH).

    Produces 'M/d/yy h:mm a' without leading zeros on month, day, or hour.
    Example: '10/17/09 3:37 PM'.
    """
    if isinstance(dt, datetime):
        hour = dt.hour % 12
        if hour == 0:
            hour = 12
        am_pm = "AM" if dt.hour < 12 else "PM"
        yy = dt.year % 100
        return f"{dt.month}/{dt.day}/{yy:02d} {hour}:{dt.minute:02d} {am_pm}"
    elif isinstance(dt, date):
        yy = dt.year % 100
        return f"{dt.month}/{dt.day}/{yy:02d} 12:00 AM"
    raise TypeError(f"Expected datetime or date, got {type(dt).__name__}")


def parse_rsf_date(val: str | datetime) -> datetime:
    """Parse short English date or ISO date into datetime."""
    if isinstance(val, datetime):
        return val
    s = val.strip().replace(",", "")
    s = re.sub(r"\s+", " ", s)
    for fmt in _DATE_PATTERNS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise ValueError(f"Unable to parse date string: {val!r}")


def parse_field_value(raw_text: Optional[str], type_name: str) -> Any:
    """Convert raw XML element string text to target Python type.

    Called only when an <f> element is physically present in the XML.
    If the element is empty (<f id="N"/>), raw_text is None or "".
    For string types, this represents an empty string ("").
    For bytea types, this represents empty bytes (b"").
    For other types, this represents None.
    Whitespace-only numeric tags are safely handled as None without raising ValueError.
    """
    canon_type = _TYPE_NORMALIZATION.get(type_name.lower(), TYPE_STRING)

    if raw_text is None:
        if canon_type == TYPE_STRING:
            return ""
        if canon_type == TYPE_BYTEA:
            return b""
        return None

    if canon_type == TYPE_STRING:
        return raw_text

    s = raw_text.strip()
    if not s:
        if canon_type == TYPE_BYTEA:
            return b""
        return None

    if canon_type in (TYPE_INTEGER, TYPE_LONG):
        try:
            return int(s)
        except ValueError:
            try:
                f_val = float(s)
                if f_val.is_integer():
                    return int(f_val)
            except (ValueError, TypeError, OverflowError):
                pass
            raise
    elif canon_type == TYPE_DOUBLE:
        return float(s)
    elif canon_type == TYPE_BOOLEAN:
        return s.lower() in ("true", "1")
    elif canon_type == TYPE_DATE:
        return parse_rsf_date(s)
    elif canon_type == TYPE_BYTEA:
        return decode_bytea(s)
    return raw_text


def serialize_field_value(val: Any, type_name: str) -> Optional[str]:
    """Convert Python value to raw XML string. Returns None for omitted values."""
    if val is None:
        return None

    canon_type = _TYPE_NORMALIZATION.get(type_name.lower(), TYPE_STRING)

    if canon_type == TYPE_STRING:
        return str(val)
    elif canon_type in (TYPE_INTEGER, TYPE_LONG):
        return str(int(val))
    elif canon_type == TYPE_DOUBLE:
        return str(float(val))
    elif canon_type == TYPE_BOOLEAN:
        return "true" if val else "false"
    elif canon_type == TYPE_DATE:
        if isinstance(val, (datetime, date)):
            return format_rsf_date(val)
        return str(val)
    elif canon_type == TYPE_BYTEA:
        if isinstance(val, (bytes, bytearray, memoryview)):
            return encode_bytea(val)
        return str(val)
    return str(val)


# ---------------------------------------------------------------------------
# RSF Table & Field Models
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RSFField:
    id: int
    name: str
    type: str


class RSFTable:
    """In-memory representation of a Ramus relational XML table."""

    def __init__(
        self,
        name: str,
        fields: Optional[Sequence[RSFField]] = None,
        rows: Optional[Sequence[dict[str, Any] | Sequence[Any]]] = None,
        prefix: str = "ramus_",
        generate_time: Optional[str] = None,
    ) -> None:
        self.name = name
        self.prefix = prefix
        self.generate_time = generate_time or datetime.now().strftime("%a %b %d %H:%M:%S UTC %Y")
        self.fields: list[RSFField] = list(fields or [])
        self._fields_by_id: dict[int, RSFField] = {f.id: f for f in self.fields}
        self._fields_by_name: dict[str, RSFField] = {f.name.lower(): f for f in self.fields}
        self.rows: list[dict[str, Any]] = []

        if rows:
            for r in rows:
                self.add_row(r)

    def add_field(self, name: str, type_: str, id_: Optional[int] = None) -> RSFField:
        """Add column definition to table."""
        if id_ is None:
            id_ = len(self.fields)
        f_def = RSFField(id=id_, name=name, type=type_)
        self.fields.append(f_def)
        self._fields_by_id[f_def.id] = f_def
        self._fields_by_name[f_def.name.lower()] = f_def
        return f_def

    def add_row(self, row_data: Mapping[str, Any] | Sequence[Any]) -> None:
        """Append a row to table."""
        new_row: dict[str, Any] = {}
        if isinstance(row_data, Mapping):
            for f in self.fields:
                val = row_data.get(f.name)
                if val is None:
                    val = row_data.get(f.name.lower())
                new_row[f.name] = val
        elif isinstance(row_data, Sequence):
            for i, f in enumerate(self.fields):
                new_row[f.name] = row_data[i] if i < len(row_data) else None
        else:
            raise TypeError(f"Row data must be Mapping or Sequence, got {type(row_data).__name__}")
        self.rows.append(new_row)

    def get_column(self, name: str) -> list[Any]:
        """Return list of values for specified column name."""
        key = name
        f_def = self._fields_by_name.get(name.lower())
        if f_def:
            key = f_def.name
        return [r.get(key) for r in self.rows]

    def __len__(self) -> int:
        return len(self.rows)

    def __bool__(self) -> bool:
        return True

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self.rows)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        return self.rows[idx]


# ---------------------------------------------------------------------------
# Serializer: TableToXML
# ---------------------------------------------------------------------------

class TableToXML:
    """Serializes RSFTable to legacy Ramus XML table format."""

    def __init__(self, table: RSFTable) -> None:
        self.table = table

    def to_xml_string(self, encoding: str = "UTF-8") -> str:
        """Serializes table to complete XML string matching legacy TableToXML.java."""
        parts: list[str] = []
        parts.append(f'<?xml version="1.0" encoding="{encoding}"?>\n')
        parts.append(
            f'<table generate-from-table="{escape_attr(self.table.name)}" '
            f'generate-time="{escape_attr(self.table.generate_time)}" '
            f'prefix="{escape_attr(self.table.prefix)}">\n'
        )
        parts.append("<fields>\n")
        for f in self.table.fields:
            parts.append(
                f'  <field id="{f.id}" name="{escape_attr(f.name)}" '
                f'type="{escape_attr(f.type)}"/>\n'
            )
        parts.append("</fields>")
        # The original writes the ENTIRE <data> section on one line with
        # zero whitespace: its SAX parser accumulates inter-tag characters
        # into the field value buffer, so any newline or indent between
        # <row> or <f> tags ends up inside Long.parseLong("\n  1").
        data_parts: list[str] = ["<data>"]
        for row in self.table.rows:
            row_parts: list[str] = ["<row>"]
            for f in self.table.fields:
                val = row.get(f.name)
                if val is not None:
                    serialized = serialize_field_value(val, f.type)
                    if serialized is not None:
                        if serialized == "":
                            row_parts.append(f'<f id="{f.id}"/>')
                        else:
                            row_parts.append(
                                f'<f id="{f.id}">{escape(serialized)}</f>'
                            )
            row_parts.append("</row>")
            data_parts.append("".join(row_parts))
        data_parts.append("</data>")
        parts.append("".join(data_parts))

        parts.append("\n</table>\n")
        return "".join(parts)

    def write(
        self,
        stream: io.TextIOBase | io.BytesIO | io.BufferedIOBase,
        encoding: str = "UTF-8",
    ) -> None:
        """Writes XML to text or binary stream."""
        content = self.to_xml_string(encoding)
        if isinstance(stream, (io.BytesIO, io.BufferedIOBase, io.RawIOBase)):
            stream.write(content.encode(encoding))
        else:
            stream.write(content)

    @classmethod
    def dump_to_string(cls, table: RSFTable, encoding: str = "UTF-8") -> str:
        return cls(table).to_xml_string(encoding=encoding)


# ---------------------------------------------------------------------------
# Streaming Parser: XMLToTable
# ---------------------------------------------------------------------------

class XMLToTable:
    """Streams and parses legacy Ramus XML table format into RSFTable or row stream."""

    def __init__(self, source: io.IOBase | str | bytes | Path) -> None:
        self.source = source

    def _get_bytes_stream(self) -> tuple[io.BufferedIOBase | io.BytesIO, bool]:
        """Returns (stream, needs_close)."""
        if isinstance(self.source, Path):
            return self.source.open("rb"), True
        elif isinstance(self.source, str):
            # If string contains XML or is too long to be a path, treat as XML text
            if "\n" in self.source or "<" in self.source or len(self.source) > 260:
                return io.BytesIO(self.source.encode("utf-8")), False
            p = Path(self.source)
            try:
                if p.is_file():
                    return p.open("rb"), True
            except OSError:
                pass
            return io.BytesIO(self.source.encode("utf-8")), False
        elif isinstance(self.source, bytes):
            return io.BytesIO(self.source), False
        elif isinstance(self.source, io.StringIO):
            return io.BytesIO(self.source.getvalue().encode("utf-8")), False
        elif isinstance(self.source, io.BufferedIOBase):
            return self.source, False
        elif isinstance(self.source, io.RawIOBase):
            return io.BufferedReader(self.source), False
        else:
            raise TypeError(f"Unsupported source type: {type(self.source).__name__}")

    def parse(self) -> RSFTable:
        """Parse source XML into complete RSFTable."""
        stream, needs_close = self._get_bytes_stream()
        try:
            table_name = ""
            prefix = "ramus_"
            generate_time = ""
            fields: list[RSFField] = []
            fields_by_id: dict[int, RSFField] = {}
            rows: list[dict[str, Any]] = []

            context = ET.iterparse(stream, events=("start", "end"))
            for event, elem in context:
                if event == "start":
                    if elem.tag == "table":
                        table_name = elem.attrib.get("generate-from-table", "")
                        prefix = elem.attrib.get("prefix", "ramus_")
                        generate_time = elem.attrib.get("generate-time", "")
                    elif elem.tag == "field":
                        fid = int(elem.attrib["id"])
                        fname = elem.attrib["name"]
                        ftype = elem.attrib["type"]
                        f_def = RSFField(id=fid, name=fname, type=ftype)
                        fields.append(f_def)
                        fields_by_id[fid] = f_def
                elif event == "end":
                    if elem.tag == "row":
                        row_data: dict[str, Any] = {f.name: None for f in fields}
                        for f_elem in elem.findall("f"):
                            fid_str = f_elem.attrib.get("id")
                            if fid_str is not None:
                                fid = int(fid_str)
                                f_def = fields_by_id.get(fid)
                                if f_def:
                                    val = parse_field_value(f_elem.text, f_def.type)
                                    row_data[f_def.name] = val
                        rows.append(row_data)
                        elem.clear()

            return RSFTable(
                name=table_name,
                fields=fields,
                rows=rows,
                prefix=prefix,
                generate_time=generate_time,
            )
        finally:
            if needs_close:
                stream.close()

    def iter_rows(self) -> Iterator[dict[str, Any]]:
        """Streaming generator yielding parsed row dictionaries one-by-one with O(1) memory."""
        stream, needs_close = self._get_bytes_stream()
        try:
            fields: list[RSFField] = []
            fields_by_id: dict[int, RSFField] = {}

            context = ET.iterparse(stream, events=("start", "end"))
            for event, elem in context:
                if event == "start":
                    if elem.tag == "field":
                        fid = int(elem.attrib["id"])
                        fname = elem.attrib["name"]
                        ftype = elem.attrib["type"]
                        f_def = RSFField(id=fid, name=fname, type=ftype)
                        fields.append(f_def)
                        fields_by_id[fid] = f_def
                elif event == "end":
                    if elem.tag == "row":
                        row_data: dict[str, Any] = {f.name: None for f in fields}
                        for f_elem in elem.findall("f"):
                            fid_str = f_elem.attrib.get("id")
                            if fid_str is not None:
                                fid = int(fid_str)
                                f_def = fields_by_id.get(fid)
                                if f_def:
                                    val = parse_field_value(f_elem.text, f_def.type)
                                    row_data[f_def.name] = val
                        yield row_data
                        elem.clear()
        finally:
            if needs_close:
                stream.close()

    @classmethod
    def parse_from_string(cls, content: str) -> RSFTable:
        return cls(content).parse()

    @classmethod
    def parse_from_file(cls, path: str | Path) -> RSFTable:
        return cls(path).parse()


def parse_rsf_table(source: io.IOBase | str | bytes | Path) -> RSFTable:
    """Convenience function to parse an RSF XML table."""
    return XMLToTable(source).parse()


def serialize_rsf_table(table: RSFTable, encoding: str = "UTF-8") -> str:
    """Convenience function to serialize an RSFTable to XML string."""
    return TableToXML(table).to_xml_string(encoding=encoding)
