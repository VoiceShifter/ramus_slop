"""Dual Persistence Engine for Slop Ramus (IDEF0).

Provides:
- Native Git-friendly JSON persistence (.idef0.json) conforming to JSON Schema Draft 2020-12
- Legacy Ramus RSF ZIP archive import and export (.rsf) with Version 2+ tabular schema
  and Version 1 binary stream fallback
- Signed byte (+128/-128 offset) ByteA hex codec
- Relational XML table serializer (TableToXML) and streaming parser (XMLToTable)
"""
from __future__ import annotations

from slop_ramus.persistence.json_persistence import (
    IDEF0_JSON_SCHEMA,
    diagram_from_json,
    diagram_to_json,
    load_json,
    save_json,
    validate_idef0_json,
    validate_json,
)
from slop_ramus.persistence.rsf_archive import (
    PropertiesCodec,
    RSFArchive,
    RSFMetamodelMapper,
    load_rsf,
    load_rsf_with_archive,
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

# Grouped by section (codec / tables / models), not alphabetical.
__all__ = [  # noqa: RUF022
    # ByteA Codec
    "ByteACodec",
    "encode_bytea",
    "decode_bytea",
    "encode_bytea_hex",
    "decode_bytea_hex",
    # Relational XML Tables
    "RSFField",
    "RSFTable",
    "TableToXML",
    "XMLToTable",
    "format_rsf_date",
    "parse_rsf_date",
    "parse_rsf_table",
    "serialize_rsf_table",
    # JSON Persistence
    "IDEF0_JSON_SCHEMA",
    "diagram_to_json",
    "diagram_from_json",
    "validate_idef0_json",
    "validate_json",
    "save_json",
    "load_json",
    # RSF Archive Coordinator
    "RSFArchive",
    "RSFMetamodelMapper",
    "PropertiesCodec",
    "open_rsf",
    "load_rsf",
    "load_rsf_with_archive",
    "save_rsf",
]
