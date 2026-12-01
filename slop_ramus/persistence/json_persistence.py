"""Native Git-Friendly JSON Persistence Engine (.idef0.json).

Conforms strictly to JSON Schema Draft 2020-12, FIPS PUB 183, and ГОСТ Р 50.1.028-2001.
Zero GUI dependencies. Pure Python 3.12+ standard library + jsonschema validator.
"""
from __future__ import annotations

import json
from collections import OrderedDict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from slop_ramus.core.enums import (
    CrosspointType,
    FunctionType,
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

# ---------------------------------------------------------------------------
# Complete JSON Schema Draft 2020-12
# ---------------------------------------------------------------------------

IDEF0_JSON_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://ramussoft.org/schemas/idef0-model-v1.json",
    "title": "RamusIDEF0Model",
    "description": "Native Git-friendly JSON schema for IDEF0 models with full fidelity round-tripping to legacy Ramus .rsf archives.",
    "type": "object",
    "required": ["schema_version", "metadata", "model"],
    "properties": {
        "schema_version": {
            "type": "string",
            "enum": ["1.0.0"],
        },
        "metadata": {
            "type": "object",
            "required": ["title"],
            "properties": {
                "title": {"type": "string"},
                "project_name": {"type": "string"},
                "author": {"type": "string"},
                "created_date": {"type": "string"},
                "revision_date": {"type": "string"},
                "model_letter": {"type": "string", "default": "A"},
                "description": {"type": "string"},
                "legacy_rsf_compat": {
                    "type": "object",
                    "properties": {
                        "application_version": {"type": "string"},
                        "qualifier_id": {"type": "integer"},
                        "base_function_id": {"type": "integer"},
                        "sequences": {
                            "type": "object",
                            "additionalProperties": {"type": "integer"},
                        },
                    },
                },
            },
        },
        "streams": {
            "type": "array",
            "description": "Global dictionary of information and material streams.",
            "items": {
                "type": "object",
                "required": ["id", "name"],
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "legacy_id": {"type": "integer"},
                },
            },
        },
        "model": {
            "type": "object",
            "required": ["context_diagram"],
            "properties": {
                "context_diagram": {"$ref": "#/$defs/Diagram"},
                "decompositions": {
                    "type": "array",
                    "description": "List of hierarchical decomposition diagrams (A0, A1, etc.).",
                    "items": {"$ref": "#/$defs/Diagram"},
                },
            },
        },
    },
    "$defs": {
        "Diagram": {
            "type": "object",
            "required": ["id", "node_index"],
            "properties": {
                "id": {"type": "string"},
                "title": {"type": "string"},
                "node_index": {"type": "string"},
                "parent_activity_id": {"type": ["string", "null"]},
                "width": {"type": "number", "default": 800.0},
                "height": {"type": "number", "default": 555.0},
                "activities": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/ActivityBox"},
                },
                "segments": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/ArrowSegment"},
                },
                "arrows": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/ArrowSegment"},
                },
                "crosspoints": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Crosspoint"},
                },
            },
        },
        "ActivityBox": {
            "type": "object",
            "required": ["id", "node_number", "name", "bounds"],
            "properties": {
                "id": {"type": "string"},
                "legacy_id": {"type": "integer"},
                "node_number": {"type": "string"},
                "name": {"type": "string"},
                "bounds": {"$ref": "#/$defs/FRectangle"},
                "decomposition_id": {"type": ["string", "null"]},
                "status": {"type": "string", "default": "WORK"},
                "function_type": {
                    "default": 1,
                    "description": "Ramus F_TYPE: what the box represents. "
                    "Process classifications are drawn as ordinary boxes; "
                    "external_reference and data_store are never decomposed.",
                    "oneOf": [
                        {
                            "type": "integer",
                            "enum": [0, 1, 2, 3, 4, 1001, 1002, 1003],
                        },
                        {
                            "type": "string",
                            "enum": [
                                "process_komplex",
                                "process",
                                "process_part",
                                "operation",
                                "action",
                                "external_reference",
                                "data_store",
                                "dfds_role",
                            ],
                        },
                    ],
                },
                "background_color": {
                    "type": "string",
                    "pattern": "^#[0-9A-Fa-f]{6}$",
                },
                "foreground_color": {
                    "type": "string",
                    "pattern": "^#[0-9A-Fa-f]{6}$",
                },
                "font_name": {"type": "string", "default": "Arial"},
                "font_size": {"type": "integer", "minimum": 6, "maximum": 72},
                "font_style": {
                    "type": "string",
                    "enum": ["plain", "bold", "italic", "bold_italic"],
                },
                "style": {
                    "type": "object",
                    "properties": {
                        "background_color": {"type": "string"},
                        "foreground_color": {"type": "string"},
                        "font": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "size": {"type": "integer"},
                                "style": {
                                    "type": "string",
                                    "enum": ["plain", "bold", "italic", "bold_italic"],
                                },
                            },
                        },
                    },
                },
            },
        },
        "FRectangle": {
            "type": "object",
            "required": ["x", "y", "width", "height"],
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                # Negative extents are corrupt geometry, not a valid rectangle.
                "width": {"type": "number", "minimum": 0},
                "height": {"type": "number", "minimum": 0},
            },
        },
        "Port": {
            "type": "object",
            "required": ["side", "connection_type"],
            "properties": {
                "side": {
                    "oneOf": [
                        {
                            "type": "string",
                            "enum": [
                                "right", "bottom", "left", "top",
                                "output", "mechanism", "input", "control",
                                "0", "1", "2", "3",
                            ],
                        },
                        {"type": "integer", "minimum": 0, "maximum": 3},
                    ],
                },
                "connection_type": {
                    "oneOf": [
                        {
                            "type": "string",
                            "enum": [
                                "border", "boundary", "function", "activity", "box",
                                "spot", "junction", "crosspoint", "0", "1", "2",
                            ],
                        },
                        {"type": "integer", "minimum": 0, "maximum": 2},
                    ],
                },
                "activity_id": {"type": ["string", "null"]},
                "crosspoint_id": {"type": ["string", "null"]},
                "tunnel_type": {
                    "oneOf": [
                        {
                            "type": "string",
                            "enum": ["none", "soft", "hard", "simple_soft", "()", "[]", "", "0", "1", "2", "3"],
                        },
                        {"type": "integer", "minimum": 0, "maximum": 3},
                    ],
                },
            },
        },
        "ArrowSegment": {
            "type": "object",
            "required": ["id", "stream_id", "start_port", "end_port", "points"],
            "properties": {
                "id": {"type": "string"},
                "legacy_id": {"type": "integer"},
                "stream_id": {"type": "string"},
                "stream_name": {"type": "string"},
                "start_port": {"$ref": "#/$defs/Port"},
                "end_port": {"$ref": "#/$defs/Port"},
                "points": {
                    "type": "array",
                    "minItems": 2,
                    "items": {
                        "oneOf": [
                            {
                                "type": "array",
                                "items": {"type": "number"},
                                "minItems": 2,
                                "maxItems": 2,
                            },
                            {
                                "type": "object",
                                "required": ["x", "y"],
                                "properties": {
                                    "x": {"type": "number"},
                                    "y": {"type": "number"},
                                    "x_ordinate_id": {"type": "integer"},
                                    "y_ordinate_id": {"type": "integer"},
                                },
                            },
                        ],
                    },
                },
                "show_text": {"type": "boolean", "default": True},
                "text": {"type": "string"},
                "text_bounds": {
                    "anyOf": [
                        {"$ref": "#/$defs/FRectangle"},
                        {"type": "null"},
                    ],
                },
                "show_tilda": {"type": "boolean", "default": False},
                "tilda_pos": {
                    "type": "number",
                    "minimum": 0.0,
                    "maximum": 1.0,
                    "default": 0.5,
                },
                "stroke_style": {"type": "integer", "default": 0},
                "color": {"type": "string", "default": "#000000"},
                "font_name": {"type": "string", "default": "Arial"},
                "font_size": {"type": "integer", "minimum": 6, "maximum": 72},
                "font_style": {
                    "type": "string",
                    "enum": ["plain", "bold", "italic", "bold_italic"],
                },
                "label": {
                    "type": "object",
                    "properties": {
                        "show": {"type": "boolean"},
                        "text": {"type": "string"},
                        "bounds": {
                            "anyOf": [
                                {"$ref": "#/$defs/FRectangle"},
                                {"type": "null"},
                            ],
                        },
                        "show_tilda": {"type": "boolean"},
                        "tilda_pos": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    },
                },
            },
        },
        "Crosspoint": {
            "type": "object",
            "required": ["id", "type"],
            "properties": {
                "id": {"type": "string"},
                "type": {
                    "oneOf": [
                        {
                            "type": "string",
                            "enum": ["fork", "one_in", "branch", "split", "join", "one_out", "merge", "0", "1"],
                        },
                        {"type": "integer", "minimum": 0, "maximum": 1},
                    ],
                },
                "is_dlevel": {"type": "boolean", "default": False},
                "in_segment_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "out_segment_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
        },
    },
}

# ---------------------------------------------------------------------------
# Key Ordering Constants for Deterministic Git Diffs
# ---------------------------------------------------------------------------

DOC_KEY_ORDER = ["$schema", "$id", "schema_version", "metadata", "streams", "model"]
METADATA_KEY_ORDER = [
    "title", "project_name", "author", "created_date", "revision_date",
    "model_letter", "description", "legacy_rsf_compat",
]
MODEL_KEY_ORDER = ["context_diagram", "decompositions"]
DIAGRAM_KEY_ORDER = [
    "id", "node_index", "title", "parent_activity_id", "width", "height",
    "activities", "segments", "crosspoints",
]
BOX_KEY_ORDER = [
    "id", "node_number", "name", "bounds", "status", "function_type",
    "decomposition_id", "background_color", "foreground_color", "font_name",
    "font_size", "font_style", "style",
]
SEGMENT_KEY_ORDER = [
    "id", "stream_id", "stream_name", "start_port", "end_port", "points",
    "show_text", "text", "text_bounds", "show_tilda", "tilda_pos",
    "stroke_style", "color", "font_name", "font_size", "font_style",
]
PORT_KEY_ORDER = ["side", "connection_type", "activity_id", "crosspoint_id", "tunnel_type"]
CROSSPOINT_KEY_ORDER = ["id", "type", "is_dlevel", "in_segment_ids", "out_segment_ids"]
RECT_KEY_ORDER = ["x", "y", "width", "height"]


def _format_float(val: float) -> float | int:
    """Format float to clean 4-decimal precision avoiding IEEE 754 flutter."""
    rounded = round(float(val), 4)
    return int(rounded) if rounded.is_integer() else rounded


def _sort_dict_keys(d: dict[str, Any], key_order: list[str]) -> OrderedDict:
    """Sort dictionary keys according to a predefined semantic order."""
    res = OrderedDict()
    for k in key_order:
        if k in d:
            res[k] = d[k]
    for k, v in d.items():
        if k not in res:
            res[k] = v
    return res


# ---------------------------------------------------------------------------
# Serialization Functions
# ---------------------------------------------------------------------------

def rect_to_json(rect: FRectangle) -> OrderedDict:
    d = {
        "x": _format_float(rect.x),
        "y": _format_float(rect.y),
        "width": _format_float(rect.width),
        "height": _format_float(rect.height),
    }
    return _sort_dict_keys(d, RECT_KEY_ORDER)


def port_to_json(port: Port) -> OrderedDict:
    side_str = port.side.role_name
    conn_str = port.connection_type.name.lower()
    tunnel_str = port.tunnel_type.name.lower()

    d: dict[str, Any] = {
        "side": side_str,
        "connection_type": conn_str,
        "activity_id": port.activity_id,
        "crosspoint_id": port.crosspoint_id,
        "tunnel_type": tunnel_str,
    }
    return _sort_dict_keys(d, PORT_KEY_ORDER)


def crosspoint_to_json(cp: Crosspoint) -> OrderedDict:
    type_str = "fork" if cp.type == CrosspointType.ONE_IN else "join"
    d = {
        "id": cp.id,
        "type": type_str,
        "is_dlevel": cp.is_dlevel,
        "in_segment_ids": sorted(cp.in_segment_ids),
        "out_segment_ids": sorted(cp.out_segment_ids),
    }
    return _sort_dict_keys(d, CROSSPOINT_KEY_ORDER)


def activity_to_json(box: ActivityBox) -> OrderedDict:
    d = {
        "id": box.id,
        "node_number": box.node_number,
        "name": box.name,
        "bounds": rect_to_json(box.bounds),
        "status": box.status,
        "function_type": int(box.function_type),
        "decomposition_id": box.decomposition_id,
        "background_color": box.background_color,
        "foreground_color": box.foreground_color,
        "font_name": box.font_name,
        "font_size": box.font_size,
        "font_style": box.font_style,
    }
    return _sort_dict_keys(d, BOX_KEY_ORDER)


def segment_to_json(seg: ArrowSegment) -> OrderedDict:
    pts = [[_format_float(p.x), _format_float(p.y)] for p in seg.points]
    d: dict[str, Any] = {
        "id": seg.id,
        "stream_id": seg.stream_id,
        "stream_name": seg.stream_name,
        "start_port": port_to_json(seg.start_port),
        "end_port": port_to_json(seg.end_port),
        "points": pts,
        "show_text": seg.show_text,
        "text": seg.text,
        "text_bounds": rect_to_json(seg.text_bounds) if seg.text_bounds else None,
        "show_tilda": seg.show_tilda,
        "tilda_pos": _format_float(seg.tilda_pos),
        "stroke_style": seg.stroke_style,
        "color": seg.color,
        "font_name": seg.font_name,
        "font_size": seg.font_size,
        "font_style": seg.font_style,
        "alternative_text": seg.alternative_text,
        "text_alignment": seg.text_alignment,
        "transparent_label": seg.transparent_label,
    }
    return _sort_dict_keys(d, SEGMENT_KEY_ORDER)


def diagram_to_json_node(diag: Diagram) -> OrderedDict:
    acts = sorted(diag.activities, key=lambda a: (a.node_number, a.id))
    segs = sorted(diag.segments, key=lambda s: s.id)
    cps = sorted(diag.crosspoints, key=lambda c: c.id)

    d = {
        "id": diag.id,
        "node_index": diag.node_index,
        "title": diag.title,
        "parent_activity_id": diag.parent_activity_id,
        "width": _format_float(diag.width),
        "height": _format_float(diag.height),
        "activities": [activity_to_json(a) for a in acts],
        "segments": [segment_to_json(s) for s in segs],
        "crosspoints": [crosspoint_to_json(c) for c in cps],
    }
    return _sort_dict_keys(d, DIAGRAM_KEY_ORDER)


def diagram_to_json(
    diagram: Diagram,
    metadata: dict[str, Any] | None = None,
    decompositions: list[Diagram] | None = None,
) -> OrderedDict:
    """Serializes a Diagram (and any child decompositions) into a complete .idef0.json dict."""
    if decompositions is not None:
        child_diags = decompositions
    elif hasattr(diagram, "all_diagrams"):
        child_diags = diagram.all_diagrams()[1:]
    else:
        child_diags = getattr(diagram, "child_diagrams", [])

    meta = dict(metadata or getattr(diagram, "metadata", {}))
    now_iso = datetime.now(UTC).isoformat()
    if hasattr(diagram, "metadata") and isinstance(diagram.metadata, dict):
        if "created_date" not in diagram.metadata:
            diagram.metadata["created_date"] = now_iso
        if "revision_date" not in diagram.metadata:
            diagram.metadata["revision_date"] = now_iso
        meta.setdefault("created_date", diagram.metadata["created_date"])
        meta.setdefault("revision_date", diagram.metadata["revision_date"])
    else:
        meta.setdefault("created_date", now_iso)
        meta.setdefault("revision_date", now_iso)

    meta.setdefault("title", diagram.title or "IDEF0 Model")
    meta.setdefault("project_name", "IDEF0 Model")
    meta.setdefault("author", "Ramus")
    meta.setdefault("model_letter", "A")
    meta_sorted = _sort_dict_keys(meta, METADATA_KEY_ORDER)

    all_diags = [diagram] + list(child_diags)
    stream_map: dict[str, Stream] = {}
    for d in all_diags:
        for s in d.streams:
            if s.id not in stream_map:
                stream_map[s.id] = s
        for seg in d.segments:
            if seg.stream_id and seg.stream_id not in stream_map:
                stream_map[seg.stream_id] = Stream(
                    id=seg.stream_id,
                    name=seg.stream_name or seg.stream_id,
                )
    streams_sorted = [
        stream_map[k].to_dict() for k in sorted(stream_map.keys())
    ]

    decomps_sorted = sorted(child_diags, key=lambda d: str(getattr(d, "node_index", "") or ""))

    model_dict = OrderedDict([
        ("context_diagram", diagram_to_json_node(diagram)),
        ("decompositions", [diagram_to_json_node(d) for d in decomps_sorted]),
    ])

    doc = OrderedDict([
        ("$schema", "https://json-schema.org/draft/2020-12/schema"),
        ("$id", "https://ramussoft.org/schemas/idef0-model-v1.json"),
        ("schema_version", "1.0.0"),
        ("metadata", meta_sorted),
        ("streams", streams_sorted),
        ("model", model_dict),
    ])
    return doc


# ---------------------------------------------------------------------------
# Deserialization Functions
# ---------------------------------------------------------------------------

def rect_from_json(data: dict[str, Any]) -> FRectangle:
    return FRectangle(
        x=float(data["x"]),
        y=float(data["y"]),
        width=float(data["width"]),
        height=float(data["height"]),
    )


def port_from_json(data: dict[str, Any]) -> Port:
    """Build a Port from its JSON form (see :meth:`Port.from_dict`).

    Kept as the persistence layer's entry point; the parsing rules live
    on the model so there is only one implementation of them.
    """
    return Port.from_dict(data)


def crosspoint_from_json(data: dict[str, Any]) -> Crosspoint:
    type_raw = data["type"]
    cp_type = CrosspointType.from_str(str(type_raw)) if isinstance(type_raw, str) else CrosspointType(type_raw)

    return Crosspoint(
        id=str(data["id"]),
        type=cp_type,
        is_dlevel=bool(data.get("is_dlevel", False)),
        in_segment_ids=[str(s) for s in data.get("in_segment_ids", [])],
        out_segment_ids=[str(s) for s in data.get("out_segment_ids", [])],
    )


def activity_from_json(data: dict[str, Any]) -> ActivityBox:
    bounds = rect_from_json(data["bounds"])
    style = data.get("style") or {}
    bg = data.get("background_color") or style.get("background_color", "#FFFFFF")
    fg = data.get("foreground_color") or style.get("foreground_color", "#000000")
    font = style.get("font") or {}
    font_name = data.get("font_name") or font.get("name", "Arial")
    font_size = data.get("font_size") or font.get("size", 12)
    font_style = data.get("font_style") or font.get("style", "plain")

    return ActivityBox(
        id=str(data["id"]),
        node_number=str(data["node_number"]),
        name=str(data["name"]),
        bounds=bounds,
        decomposition_id=data.get("decomposition_id"),
        status=str(data.get("status", "WORK")),
        function_type=FunctionType.from_str(data.get("function_type", 1)),
        background_color=bg,
        foreground_color=fg,
        font_name=str(font_name),
        font_size=int(font_size),
        font_style=str(font_style),
    )


def segment_from_json(data: dict[str, Any]) -> ArrowSegment:
    raw_points = data.get("points", [])
    points: list[Point] = []
    for p in raw_points:
        if isinstance(p, (list, tuple)):
            points.append(Point(x=float(p[0]), y=float(p[1])))
        elif isinstance(p, dict):
            points.append(Point.from_dict(p))

    label_obj = data.get("label", {})
    text = data.get("text", label_obj.get("text", ""))
    show_text = data.get("show_text", label_obj.get("show", True))
    show_tilda = data.get("show_tilda", label_obj.get("show_tilda", False))
    tilda_pos = float(data.get("tilda_pos", label_obj.get("tilda_pos", 0.5)))

    text_bounds = None
    if data.get("text_bounds") is not None:
        text_bounds = rect_from_json(data["text_bounds"])
    elif label_obj.get("bounds") is not None:
        text_bounds = rect_from_json(label_obj["bounds"])

    return ArrowSegment(
        id=str(data["id"]),
        stream_id=str(data.get("stream_id", data.get("stream_ref", ""))),
        stream_name=str(data.get("stream_name", data.get("name", ""))),
        start_port=port_from_json(data.get("start_port", data.get("source", {}))),
        end_port=port_from_json(data.get("end_port", data.get("target", {}))),
        points=points,
        show_text=show_text,
        text=text,
        text_bounds=text_bounds,
        show_tilda=show_tilda,
        tilda_pos=tilda_pos,
        stroke_style=int(data.get("stroke_style", 0)),
        color=str(data.get("color", "#000000")),
        font_name=str(data.get("font_name", "Arial")),
        font_size=int(data.get("font_size", 8)),
        font_style=str(data.get("font_style", "plain")),
        alternative_text=str(data.get("alternative_text", "")),
        text_alignment=str(data.get("text_alignment", "left")),
        transparent_label=bool(data.get("transparent_label", False)),
    )


def diagram_from_json_node(data: dict[str, Any], global_streams: list[Stream]) -> Diagram:
    activities = [activity_from_json(a) for a in data.get("activities", [])]
    raw_segs = data.get("segments", data.get("arrows", []))
    segments = [segment_from_json(s) for s in raw_segs]
    crosspoints = [crosspoint_from_json(c) for c in data.get("crosspoints", [])]

    return Diagram(
        id=str(data["id"]),
        title=str(data.get("title", "")),
        node_index=str(data.get("node_index", data.get("node_number", ""))),
        parent_activity_id=data.get("parent_activity_id"),
        width=float(data.get("width", 800.0)),
        height=float(data.get("height", 555.0)),
        activities=activities,
        segments=segments,
        crosspoints=crosspoints,
        streams=list(global_streams),
    )


def diagram_from_json(data: dict[str, Any]) -> Diagram:
    """Deserializes a .idef0.json dictionary into a root Diagram with attached decompositions."""
    if "model" in data:
        meta = dict(data.get("metadata", {}))
        global_streams = [Stream.from_dict(s) for s in data.get("streams", [])]

        model_obj = data["model"]
        root_diag = diagram_from_json_node(model_obj["context_diagram"], global_streams)
        root_diag.metadata = meta

        decomps = [
            diagram_from_json_node(d, global_streams)
            for d in model_obj.get("decompositions", [])
        ]
        root_diag.child_diagrams = decomps

        return root_diag
    else:
        streams = [Stream.from_dict(s) for s in data.get("streams", [])]
        return diagram_from_json_node(data, streams)


# ---------------------------------------------------------------------------
# Validation and File I/O
# ---------------------------------------------------------------------------

_VALIDATOR: Draft202012Validator | None = None


def get_validator() -> Draft202012Validator:
    global _VALIDATOR
    if _VALIDATOR is None:
        _VALIDATOR = Draft202012Validator(IDEF0_JSON_SCHEMA)
    return _VALIDATOR


def validate_idef0_json(data: dict[str, Any], raise_on_error: bool = True) -> tuple[bool, list[str]]:
    validator = get_validator()
    errors = [e.message for e in validator.iter_errors(data)]
    is_valid = len(errors) == 0
    if not is_valid and raise_on_error:
        raise ValidationError("IDEF0 JSON Schema validation failed:\n" + "\n".join(f" - {msg}" for msg in errors))
    return is_valid, errors


# Public alias
validate_json = validate_idef0_json


def save_json(
    diagram: Diagram,
    path_or_fp: str | Path | TextIO,
    indent: int = 2,
    validate: bool = True,
) -> None:
    """Saves a Diagram hierarchy in .idef0.json format with clean indentation and trailing newline."""
    doc = diagram_to_json(diagram)
    if validate:
        validate_idef0_json(doc, raise_on_error=True)

    if isinstance(path_or_fp, (str, Path)):
        target_path = Path(path_or_fp)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with target_path.open("w", encoding="utf-8") as f:
            json.dump(doc, f, indent=indent, ensure_ascii=False)
            f.write("\n")
    elif hasattr(path_or_fp, "write"):
        json.dump(doc, path_or_fp, indent=indent, ensure_ascii=False)
        path_or_fp.write("\n")
    else:
        raise TypeError(f"Unsupported destination type: {type(path_or_fp).__name__}")


def load_json(
    path_or_fp: str | Path | TextIO,
    validate: bool = True,
) -> Diagram:
    """Loads a Diagram hierarchy from disk or stream in .idef0.json format."""
    if isinstance(path_or_fp, (str, Path)):
        target_path = Path(path_or_fp)
        try:
            with target_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except OSError as e:
            raise ValueError(f"Cannot read {target_path}: {e}") from e
    elif hasattr(path_or_fp, "read"):
        try:
            data = json.load(path_or_fp)
        except (OSError, ValueError) as e:
            raise ValueError(f"Cannot read JSON stream: {e}") from e
    else:
        raise TypeError(f"Unsupported source type: {type(path_or_fp).__name__}")

    if validate and "model" in data:
        validate_idef0_json(data, raise_on_error=True)
    return diagram_from_json(data)
