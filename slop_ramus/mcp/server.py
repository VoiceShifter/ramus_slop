"""MCP stdio server exposing IDEF0 diagram tools over JSON-RPC 2.0.

Launched as ``python -u -m slop_ramus.mcp.server``. Speaks newline-delimited
JSON-RPC 2.0 on stdin/stdout per the Model Context Protocol (2024-11-05).

Eight canonical tools:
    create_diagram, inspect_diagram, add_activity, set_activity_properties,
    add_arrow, set_arrow_properties, delete_element, export_diagram

Storage is a document JSON file (tests and reference server use ``.rsf``
paths). Arrow routing delegates to the core ManhattanRouter (legacy Ramus
PointBuilder port); PNG/SVG export uses offscreen Qt (PySide6), imported
lazily so model editing works without Qt installed.
"""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path
from typing import Any

from slop_ramus.core.enums import ConnectionType, PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, Port
from slop_ramus.core.router import route_arrow

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "ramus-diagram-mcp"
SERVER_VERSION = "1.0.0"

CANVAS_WIDTH = 1100.0
CANVAS_HEIGHT = 800.0
BORDER_MARGIN = 7.0  # matches core PART_SPACE

DEFAULT_ACTIVITY_X = 100.0
DEFAULT_ACTIVITY_Y = 100.0
DEFAULT_ACTIVITY_W = 160.0
DEFAULT_ACTIVITY_H = 80.0
DEFAULT_BG = "#FFFFFF"
DEFAULT_FG = "#000000"


class ToolError(Exception):
    """User-facing tool error surfaced as isError=true content."""


def _to_float(val: Any, field: str) -> float:
    """Coerce external input to float, raising a clean ToolError."""
    try:
        return float(val)
    except (TypeError, ValueError):
        raise ToolError(f"Invalid numeric value for '{field}': {val!r}") from None


def _to_int(val: Any, field: str) -> int:
    """Coerce external input to int, raising a clean ToolError."""
    try:
        return int(float(val))
    except (TypeError, ValueError):
        raise ToolError(f"Invalid integer value for '{field}': {val!r}") from None


# ---------------------------------------------------------------------------
# Tool registry (names are contractual; descriptions target LLM callers)
# ---------------------------------------------------------------------------

_TOOLS: list[dict[str, Any]] = [
    {
        "name": "create_diagram",
        "description": (
            "Create a new IDEF0 diagram file. Optionally seed it with activity "
            "boxes (placed at given x/y or auto-placed) and arrows (routed "
            "orthogonally between endpoints). Optionally export PNG/SVG renders."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Target .rsf model file path"},
                "model_name": {"type": "string", "description": "Human-readable model title"},
                "activities": {
                    "type": "array",
                    "description": "Initial activity boxes",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "x": {"type": "number"},
                            "y": {"type": "number"},
                            "width": {"type": "number"},
                            "height": {"type": "number"},
                            "background_color": {"type": "string"},
                            "foreground_color": {"type": "string"},
                            "font_size": {"type": "number"},
                        },
                    },
                },
                "arrows": {
                    "type": "array",
                    "description": "Initial arrows; route automatically unless points given",
                    "items": {"type": "object"},
                },
                "expected_boundary_streams": {
                    "type": ["array", "null"],
                    "description": "Boundary arrow names the diagram must contain (for ICOM balance checks)",
                    "items": {"type": "string"},
                },
                "export_png_path": {"type": "string"},
                "export_svg_path": {"type": "string"},
                "render_width": {"type": "number"},
                "render_height": {"type": "number"},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "inspect_diagram",
        "description": (
            "Load a diagram file and return its full structure as JSON: "
            "activities, arrows (with waypoints), and an ICOM balance report "
            "against expected boundary streams."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "diagram_level": {"type": "string", "enum": ["context", "decomposition"]},
                "include_icom_balance": {"type": "boolean"},
                "include_styling": {"type": "boolean"},
                "include_waypoints": {"type": "boolean"},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "add_activity",
        "description": (
            "Add an IDEF0 activity box to a diagram. Auto-creates the model "
            "file if it does not exist."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "name": {"type": "string", "description": "Activity verb-phrase name"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "width": {"type": "number"},
                "height": {"type": "number"},
                "background_color": {"type": "string"},
                "foreground_color": {"type": "string"},
                "font_style": {"type": "string", "enum": ["plain", "bold", "italic", "bold_italic"]},
                "font_name": {"type": "string"},
                "font_size": {"type": "number"},
            },
            "required": ["file_path", "name"],
        },
    },
    {
        "name": "set_activity_properties",
        "description": (
            "Update properties of an existing activity box (rename, move, "
            "resize, recolor). Target by activity_name or activity_index. "
            "Upserts (creates the activity) when not found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "activity_name": {"type": "string"},
                "activity_index": {"type": "number"},
                "new_name": {"type": "string"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "width": {"type": "number"},
                "height": {"type": "number"},
                "background_color": {"type": "string"},
                "foreground_color": {"type": "string"},
                "font_style": {"type": "string"},
                "font_name": {"type": "string"},
                "font_size": {"type": "number"},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "add_arrow",
        "description": (
            "Add an arrow (ICOM flow) to a diagram. Endpoints are border or "
            "activity descriptors like {\"type\": \"activity\", "
            "\"activity_name\": \"...\", \"side\": \"left\"}. Routed with the "
            "Manhattan orthogonal router unless explicit points are given."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "name": {"type": "string", "description": "Arrow / stream label"},
                "source": {"type": "object"},
                "target": {"type": "object"},
                "points": {
                    "type": "array",
                    "description": "Explicit orthogonal waypoints [[x, y], ...]",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
                "color": {"type": "string"},
                "show_text": {"type": "boolean"},
                "show_tilda": {"type": "boolean"},
                "tilda_pos": {"type": "number"},
            },
            "required": ["file_path", "source", "target"],
        },
    },
    {
        "name": "set_arrow_properties",
        "description": (
            "Update properties of an existing arrow (label text/position, "
            "waypoints, tilda squiggle, color, stroke style, label font, and "
            "tunnel brackets per end). Target by stream_name or arrow_index. "
            "Upserts when not found. A tunnel is only drawn where the model "
            "allows it: never at a junction, at a top-level border end, or on "
            "a box without its own decomposition."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "stream_name": {"type": "string"},
                "arrow_index": {"type": "number"},
                "new_name": {"type": "string"},
                "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                "text_x": {"type": "number"},
                "text_y": {"type": "number"},
                "text_width": {"type": "number"},
                "text_height": {"type": "number"},
                "show_text": {"type": "boolean"},
                "show_tilda": {"type": "boolean"},
                "tilda_pos": {"type": "number"},
                "transparent_label": {"type": "boolean"},
                "color": {"type": "string"},
                "stroke_style": {"type": "number"},
                "font_name": {"type": "string"},
                "font_size": {"type": "number"},
                "font_style": {"type": "string"},
                "start_tunnel": {
                    "type": "string",
                    "enum": ["none", "hard", "soft", "simple_soft"],
                },
                "end_tunnel": {
                    "type": "string",
                    "enum": ["none", "hard", "soft", "simple_soft"],
                },
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "delete_element",
        "description": (
            "Delete an activity box or arrow from a diagram. identifier is an "
            "index (number) or name (string)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "type": {"type": "string", "enum": ["activity", "arrow"]},
                "identifier": {"type": ["string", "number"]},
            },
            "required": ["file_path", "type", "identifier"],
        },
    },
    {
        "name": "export_diagram",
        "description": (
            "Render a diagram to PNG and/or SVG offscreen. Returns the SVG "
            "source in the response when include_image_in_response is true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "format": {"type": "string", "enum": ["png", "svg", "both"]},
                "png_path": {"type": "string"},
                "svg_path": {"type": "string"},
                "width": {"type": "number"},
                "height": {"type": "number"},
                "diagram_level": {"type": "string"},
                "include_image_in_response": {"type": "boolean"},
            },
            "required": ["file_path"],
        },
    },
]


# ---------------------------------------------------------------------------
# Document persistence (document JSON stored at file_path)
# ---------------------------------------------------------------------------


def _load_doc(path: str) -> dict[str, Any] | None:
    """Load a document; returns None only when the file does not exist."""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise ToolError(f"Failed to parse diagram file {path}: {e}") from e
    if not isinstance(data, dict):
        raise ToolError(f"Diagram file {path} is not a JSON object")
    return data


def _load_or_create_doc(path: str, model_name: str | None = None) -> dict[str, Any]:
    """Load a document, auto-creating an empty one when the file is missing."""
    doc = _load_doc(path)
    if doc is None:
        doc = {
            "model_name": model_name or "Model",
            "activities": [],
            "arrows": [],
            "expected_boundary_streams": None,
        }
    return doc


def _save_doc(path: str, doc: dict[str, Any]) -> None:
    try:
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2, ensure_ascii=False)
    except OSError as e:
        raise ToolError(f"Failed to write diagram file {path}: {e}") from e


def _compute_balance(doc: dict[str, Any]) -> dict[str, Any]:
    """ICOM boundary balance against expected_boundary_streams."""
    boundary: dict[str, str] = {}
    for arr in doc.get("arrows", []):
        name = arr.get("name") or arr.get("stream_name") or ""
        src = arr.get("source", {}) or {}
        tgt = arr.get("target", {}) or {}
        if not name:
            continue
        if _endpoint_type(src) == "border":
            boundary[name] = str(src.get("side", "left"))
        elif _endpoint_type(tgt) == "border":
            boundary[name] = str(tgt.get("side", "right"))

    expected = doc.get("expected_boundary_streams")
    expected_list = expected if isinstance(expected, list) else []
    missing = [s for s in expected_list if s not in boundary]
    phantom = [s for s in boundary if s not in expected_list] if expected is not None else []
    return {
        "is_balanced": len(missing) == 0 and len(phantom) == 0,
        "missing_on_decomposition": missing,
        "phantom_on_decomposition": phantom,
        "boundary_count": len(boundary),
    }


# ---------------------------------------------------------------------------
# Activities / endpoints
# ---------------------------------------------------------------------------


def _new_activity(spec: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "name": spec.get("name") or f"Activity {index + 1}",
        "node_number": f"A{index + 1}",
        # Dominance-diagonal (staircase) default placement, like the
        # original's box placement - no more boxes floating top-left. The
        # 200/120 steps exceed the 160x80 default size, so consecutive
        # boxes keep a routing channel (FIPS 183 dominance diagonal).
        "x": _to_float(spec.get("x", 100.0 + index * 200.0), "x"),
        "y": _to_float(spec.get("y", 50.0 + index * 120.0), "y"),
        "width": _to_float(spec.get("width", DEFAULT_ACTIVITY_W), "width"),
        "height": _to_float(spec.get("height", DEFAULT_ACTIVITY_H), "height"),
        "background_color": spec.get("background_color", DEFAULT_BG),
        "foreground_color": spec.get("foreground_color", DEFAULT_FG),
        "font_style": spec.get("font_style", "plain"),
        "font_name": spec.get("font_name", "Arial"),
        "font_size": _to_int(spec.get("font_size", 12), "font_size"),
    }


def _endpoint_type(ep: dict[str, Any]) -> str:
    """Infer endpoint type: activity when an activity reference is present."""
    if "activity_index" in ep or "activity_name" in ep:
        return "activity"
    return str(ep.get("type", "border")).lower()


def _find_activity(doc: dict[str, Any], ep: dict[str, Any]) -> dict[str, Any] | None:
    acts = doc.get("activities", [])
    if "activity_index" in ep:
        idx = _to_int(ep["activity_index"], "activity_index")
        if 0 <= idx < len(acts):
            return acts[idx]
        return None
    name = ep.get("activity_name")
    for a in acts:
        if a.get("name") == name:
            return a
    return None


def _resolve_activity_endpoint(
    act: dict[str, Any], ep: dict[str, Any]
) -> tuple[PortSide, Port, Point]:
    """Resolve a found activity endpoint to (side, port, port point)."""
    side = PortSide.from_str(str(ep.get("side", "left")))
    port = Port(
        side=side,
        connection_type=ConnectionType.FUNCTION,
        activity_id=str(act["name"]),
    )
    return side, port, _port_point(act, side)


def _port_point(act: dict[str, Any], side: PortSide) -> Point:
    x = _to_float(act.get("x", DEFAULT_ACTIVITY_X), "x")
    y = _to_float(act.get("y", DEFAULT_ACTIVITY_Y), "y")
    w = _to_float(act.get("width", DEFAULT_ACTIVITY_W), "width")
    h = _to_float(act.get("height", DEFAULT_ACTIVITY_H), "height")
    if side == PortSide.LEFT:
        return Point(x, y + h / 2.0)
    if side == PortSide.RIGHT:
        return Point(x + w, y + h / 2.0)
    if side == PortSide.TOP:
        return Point(x + w / 2.0, y)
    return Point(x + w / 2.0, y + h)


def _border_point(
    side: PortSide, ref: Point, w: float = CANVAS_WIDTH, h: float = CANVAS_HEIGHT
) -> Point:
    if side == PortSide.LEFT:
        return Point(BORDER_MARGIN, ref.y)
    if side == PortSide.RIGHT:
        return Point(w - BORDER_MARGIN, ref.y)
    if side == PortSide.TOP:
        return Point(ref.x, BORDER_MARGIN)
    return Point(ref.x, h - BORDER_MARGIN)


def _to_box(act: dict[str, Any], idx: int) -> ActivityBox:
    return ActivityBox(
        id=f"act_{idx}",
        node_number=str(idx + 1),
        name=str(act.get("name", "")),
        bounds=FRectangle(
            x=_to_float(act.get("x", DEFAULT_ACTIVITY_X), "x"),
            y=_to_float(act.get("y", DEFAULT_ACTIVITY_Y), "y"),
            width=_to_float(act.get("width", DEFAULT_ACTIVITY_W), "width"),
            height=_to_float(act.get("height", DEFAULT_ACTIVITY_H), "height"),
        ),
    )


# ---------------------------------------------------------------------------
# Arrow routing (core ManhattanRouter with safe fallback)
# ---------------------------------------------------------------------------


def _route_points(
    doc: dict[str, Any], source: dict[str, Any], target: dict[str, Any]
) -> list[list[float]]:
    """Route orthogonal waypoints between endpoint descriptors."""
    w, h = CANVAS_WIDTH, CANVAS_HEIGHT
    src_type = _endpoint_type(source)
    tgt_type = _endpoint_type(target)
    src_act = _find_activity(doc, source) if src_type == "activity" else None
    tgt_act = _find_activity(doc, target) if tgt_type == "activity" else None
    if (src_type == "activity" and src_act is None) or (
        tgt_type == "activity" and tgt_act is None
    ):
        # Activity reference cannot be resolved yet (e.g. the model file was
        # just auto-created): store reference-style default points.
        return [[100.0, 100.0], [200.0, 100.0]]

    src_box: ActivityBox | None = None
    tgt_box: ActivityBox | None = None
    src_port: Port
    tgt_port: Port
    src_pt: Point | None = None
    tgt_pt: Point | None = None

    if src_act is not None:
        side, src_port, src_pt = _resolve_activity_endpoint(src_act, source)
        src_box = _to_box(src_act, doc["activities"].index(src_act))
    else:
        src_side = PortSide.from_str(str(source.get("side", "left")))
        src_port = Port(side=src_side, connection_type=ConnectionType.BORDER)

    if tgt_act is not None:
        side, tgt_port, tgt_pt = _resolve_activity_endpoint(tgt_act, target)
        tgt_box = _to_box(tgt_act, doc["activities"].index(tgt_act))
    else:
        tgt_side = PortSide.from_str(str(target.get("side", "right")))
        tgt_port = Port(side=tgt_side, connection_type=ConnectionType.BORDER)

    # Border endpoints align with the opposite activity port when available.
    if src_pt is None:
        ref = tgt_pt if tgt_pt is not None else Point(w / 2.0, h / 2.0)
        src_pt = _border_point(src_port.side, ref, w, h)
    if tgt_pt is None:
        tgt_pt = _border_point(tgt_port.side, src_pt, w, h)

    assert src_pt is not None and tgt_pt is not None

    obstacles = [
        _to_box(a, i).bounds
        for i, a in enumerate(doc.get("activities", []))
        if a is not src_act and a is not tgt_act
    ]

    try:
        pts = route_arrow(
            start_port=src_port,
            end_port=tgt_port,
            start_box=src_box,
            end_box=tgt_box,
            obstacles=obstacles or None,
            start_point=src_pt,
            end_point=tgt_pt,
            diagram_width=w,
            diagram_height=h,
        )
        result = [[p.x, p.y] for p in pts]
    except Exception:
        result = _fallback_route(src_pt, tgt_pt)

    if len(result) < 2:
        result = [[src_pt.x, src_pt.y], [tgt_pt.x, tgt_pt.y]]
    return result


def _fallback_route(p1: Point, p2: Point) -> list[list[float]]:
    """Simple orthogonal L-route used if the Manhattan router fails."""
    if math.isclose(p1.x, p2.x, abs_tol=1e-6) or math.isclose(p1.y, p2.y, abs_tol=1e-6):
        return [[p1.x, p1.y], [p2.x, p2.y]]
    return [[p1.x, p1.y], [p2.x, p1.y], [p2.x, p2.y]]




def _parse_points(raw: Any) -> list[list[float]]:
    """Parse explicit waypoint input [[x, y], ...] with validation."""
    if not isinstance(raw, list):
        raise ToolError(f"Invalid value for 'points': {raw!r}")
    pts: list[list[float]] = []
    for i, p in enumerate(raw):
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            raise ToolError(f"Invalid waypoint {p!r} at index {i} of 'points'")
        pts.append(
            [
                _to_float(p[0], f"points[{i}].x"),
                _to_float(p[1], f"points[{i}].y"),
            ]
        )
    return pts


def _new_arrow(doc: dict[str, Any], spec: dict[str, Any], index: int) -> dict[str, Any]:
    source = dict(spec.get("source") or {})
    target = dict(spec.get("target") or {})
    if not source or not target:
        raise ToolError("Missing source or target")
    name = spec.get("name") or f"Arrow {index + 1}"
    raw_points = spec.get("points")
    if raw_points:
        pts = _parse_points(raw_points)
    else:
        pts = _route_points(doc, source, target)
    # Clean default label placement: avoids overlapping activity boxes.
    from slop_ramus.render import default_label_rect

    boxes = [
        FRectangle(
            x=_to_float(a.get("x", 100.0), "x"),
            y=_to_float(a.get("y", 100.0), "y"),
            width=_to_float(a.get("width", 160.0), "width"),
            height=_to_float(a.get("height", 80.0), "height"),
        )
        for a in doc.get("activities", [])
    ]
    lx, ly, _, _ = default_label_rect(
        pts, len(name) * 5.5 + 8.0, 16.0, boxes
    )
    for endpoint in (source, target):
        endpoint.setdefault("tunnel", "none")
    return {
        "name": name,
        "source": source,
        "target": target,
        "points": pts,
        "show_text": bool(spec.get("show_text", True)),
        "show_tilda": bool(spec.get("show_tilda", False)),
        "tilda_pos": _to_float(spec.get("tilda_pos", 0.5), "tilda_pos"),
        "text_x": _to_float(spec.get("text_x", lx), "text_x"),
        "text_y": _to_float(spec.get("text_y", ly), "text_y"),
        # 0 = no stored bounds: the renderer draws the label unclipped.
        "text_width": _to_float(spec.get("text_width", 0.0), "text_width"),
        "text_height": _to_float(spec.get("text_height", 16.0), "text_height"),
        "transparent_label": bool(spec.get("transparent_label", False)),
        "color": spec.get("color", "#000000"),
        "stroke_style": _to_int(spec.get("stroke_style", 0), "stroke_style"),
        # Legacy Ramus DEFAULT_ARROW_FONT is Dialog 8pt.
        "font_name": spec.get("font_name", "Arial"),
        "font_size": _to_int(spec.get("font_size", 8), "font_size"),
        "font_style": spec.get("font_style", "plain"),
    }


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


def _require_file_path(args: dict[str, Any]) -> str:
    fp = args.get("file_path")
    if not fp:
        raise ToolError("Missing required parameter 'file_path'")
    return str(fp)


def _tool_create_diagram(args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    fp = _require_file_path(args)
    doc = {
        "model_name": args.get("model_name", "Model"),
        "activities": [],
        "arrows": [],
        "expected_boundary_streams": args.get("expected_boundary_streams"),
    }
    for i, spec in enumerate(args.get("activities") or []):
        doc["activities"].append(_new_activity(dict(spec), i))
    for i, spec in enumerate(args.get("arrows") or []):
        doc["arrows"].append(_new_arrow(doc, dict(spec), i))
    _save_doc(fp, doc)

    png = args.get("export_png_path")
    svg = args.get("export_svg_path")
    if png or svg:
        _render_doc(
            doc,
            "both" if (png and svg) else ("png" if png else "svg"),
            str(png) if png else None,
            str(svg) if svg else None,
            _to_float(args.get("render_width", CANVAS_WIDTH), "render_width"),
            _to_float(args.get("render_height", CANVAS_HEIGHT), "render_height"),
        )

    text = (
        f"create_diagram: created model '{doc['model_name']}' at {fp} "
        f"({len(doc['activities'])} activities, {len(doc['arrows'])} arrows)"
    )
    return [{"type": "text", "text": text}], False


def _tool_inspect_diagram(args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    fp = _require_file_path(args)
    doc = _load_doc(fp)
    if doc is None:
        raise ToolError(f"File not found: {fp}")
    out = {
        "model_name": doc.get("model_name", "Model"),
        "activities": doc.get("activities", []),
        "arrows": doc.get("arrows", []),
        "balance_report": _compute_balance(doc),
        "diagram_level": args.get("diagram_level", "context"),
    }
    # First content item must be pure JSON (clients json.loads it).
    return [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], False


def _tool_add_activity(args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    fp = _require_file_path(args)
    name = args.get("name")
    if not name:
        raise ToolError("Missing activity name")
    doc = _load_or_create_doc(fp, args.get("model_name"))
    act = _new_activity(dict(args), len(doc.get("activities", [])))
    doc.setdefault("activities", []).append(act)
    _save_doc(fp, doc)
    text = (
        f"add_activity: added '{act['name']}' at ({act['x']}, {act['y']}) "
        f"to {fp} ({len(doc['activities'])} activities)"
    )
    return [{"type": "text", "text": text}], False


def _tool_set_activity_properties(args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    fp = _require_file_path(args)
    doc = _load_or_create_doc(fp, args.get("model_name"))
    acts = doc.setdefault("activities", [])
    target: dict[str, Any] | None = None
    if "activity_name" in args:
        for a in acts:
            if a.get("name") == args["activity_name"]:
                target = a
                break
    elif "activity_index" in args:
        idx = _to_int(args["activity_index"], "activity_index")
        if 0 <= idx < len(acts):
            target = acts[idx]
    else:
        raise ToolError("Provide activity_name or activity_index to select the activity")

    if target is None:
        # Upsert: create the activity from the provided properties.
        target = _new_activity(
            {"name": args.get("new_name") or args.get("activity_name")}, len(acts)
        )
        acts.append(target)

    for k in (
        "x", "y", "width", "height",
        "background_color", "foreground_color",
        "font_style", "font_name", "font_size",
    ):
        if k in args:
            target[k] = args[k]
    if "new_name" in args:
        target["name"] = args["new_name"]
    _save_doc(fp, doc)
    text = f"set_activity_properties: updated activity '{target['name']}' in {fp}"
    return [{"type": "text", "text": text}], False


def _tool_add_arrow(args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    fp = _require_file_path(args)
    if "source" not in args or "target" not in args:
        raise ToolError("Missing source or target")
    doc = _load_or_create_doc(fp, args.get("model_name"))
    spec = dict(args)
    if not spec.get("name"):
        spec["name"] = "Unnamed Arrow"
    arrow = _new_arrow(doc, spec, len(doc.get("arrows", [])))
    doc.setdefault("arrows", []).append(arrow)
    _save_doc(fp, doc)
    text = (
        f"add_arrow: added '{arrow['name']}' with {len(arrow['points'])} waypoints "
        f"to {fp} ({len(doc['arrows'])} arrows)"
    )
    unresolved = [
        ep.get("activity_name") or ep.get("activity_index")
        for ep in (arrow["source"], arrow["target"])
        if _endpoint_type(ep) == "activity" and _find_activity(doc, ep) is None
    ]
    if unresolved:
        text += (
            f" (warning: unresolved activity reference(s) {unresolved}; "
            "stored with default points)"
        )
    return [{"type": "text", "text": text}], False


def _tool_set_arrow_properties(args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    fp = _require_file_path(args)
    doc = _load_or_create_doc(fp, args.get("model_name"))
    arrs = doc.setdefault("arrows", [])
    target: dict[str, Any] | None = None
    if "stream_name" in args:
        for a in arrs:
            if a.get("name") == args["stream_name"]:
                target = a
                break
    elif "arrow_index" in args:
        idx = _to_int(args["arrow_index"], "arrow_index")
        if 0 <= idx < len(arrs):
            target = arrs[idx]
    else:
        raise ToolError("Provide stream_name or arrow_index to select the arrow")

    if target is None:
        # Upsert: create the arrow from the provided properties.
        target = _new_arrow(
            doc,
            {
                "name": args.get("new_name") or args.get("stream_name") or f"Arrow {len(arrs) + 1}",
                "source": {"type": "border", "side": "left"},
                "target": {"type": "border", "side": "right"},
            },
            len(arrs),
        )
        arrs.append(target)

    for k in (
        "points", "show_text", "show_tilda", "tilda_pos",
        "text_x", "text_y", "text_width", "text_height",
        "transparent_label", "color", "stroke_style",
        "font_name", "font_size", "font_style",
    ):
        if k in args:
            target[k] = args[k]
    if "points" in args:
        target["points"] = _parse_points(args["points"])
    # Tunnel brackets are stored per end, like Ramus' sector borders. "none"
    # is the ordinary case; a bracket is only drawn where the model allows it.
    for arg_key, end_key in (("start_tunnel", "source"), ("end_tunnel", "target")):
        if args.get(arg_key):
            target.setdefault(end_key, {})["tunnel"] = TunnelType.from_str(
                str(args[arg_key])
            ).name.lower()
    if "new_name" in args:
        target["name"] = args["new_name"]
    _save_doc(fp, doc)
    text = f"set_arrow_properties: updated arrow '{target['name']}' in {fp}"
    return [{"type": "text", "text": text}], False


def _tool_delete_element(args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    fp = _require_file_path(args)
    if not os.path.isfile(fp):
        # Idempotent no-op when the model file itself is absent.
        return [{"type": "text", "text": f"delete_element: {fp} does not exist; nothing to delete"}], False

    doc = _load_doc(fp)
    assert doc is not None  # file existence checked above
    etype = args.get("type")
    ident = args.get("identifier")
    if etype not in ("activity", "arrow"):
        raise ToolError(f"Unknown element type: {etype!r} (expected 'activity' or 'arrow')")
    if ident is None:
        raise ToolError("Missing required parameter 'identifier'")

    coll = doc.setdefault("activities" if etype == "activity" else "arrows", [])
    if isinstance(ident, (int, float)) and not isinstance(ident, bool):
        idx = _to_int(ident, "identifier")
        if not (0 <= idx < len(coll)):
            raise ToolError(f"Element '{ident}' not found in {fp}")
        removed = coll.pop(idx)
        removed_name = removed.get("name", str(ident))
    else:
        matches = [e for e in coll if e.get("name") == ident]
        if not matches:
            raise ToolError(f"Element '{ident}' not found in {fp}")
        coll.remove(matches[0])
        removed_name = str(ident)

    _save_doc(fp, doc)
    text = f"delete_element: deleted {etype} '{removed_name}' from {fp}"
    return [{"type": "text", "text": text}], False


def _tool_export_diagram(args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    fp = _require_file_path(args)
    doc = _load_doc(fp)
    if doc is None:
        raise ToolError(f"File not found: {fp}")

    fmt = str(args.get("format", "both")).lower()
    if fmt not in ("png", "svg", "both"):
        raise ToolError(f"Unknown format: {fmt!r} (expected 'png', 'svg', or 'both')")

    w = _to_float(args.get("width", CANVAS_WIDTH), "width")
    h = _to_float(args.get("height", CANVAS_HEIGHT), "height")
    png_path = args.get("png_path") or str(Path(fp).with_suffix(".png"))
    svg_path = args.get("svg_path") or str(Path(fp).with_suffix(".svg"))

    _render_doc(doc, fmt, png_path, svg_path, w, h)

    written: list[str] = []
    if fmt in ("png", "both"):
        written.append(png_path)
    if fmt in ("svg", "both"):
        written.append(svg_path)

    content = [
        {
            "type": "text",
            "text": f"export_diagram: exported '{doc.get('model_name', 'Model')}' to {', '.join(written)}",
        }
    ]
    if args.get("include_image_in_response", True) and fmt in ("svg", "both") and os.path.exists(svg_path):
        try:
            with open(svg_path, encoding="utf-8") as sf:
                content.append({"type": "text", "text": sf.read()})
        except OSError as e:
            raise ToolError(f"Failed to read exported SVG {svg_path}: {e}") from e
    return content, False


_TOOL_HANDLERS = {
    "create_diagram": _tool_create_diagram,
    "inspect_diagram": _tool_inspect_diagram,
    "add_activity": _tool_add_activity,
    "set_activity_properties": _tool_set_activity_properties,
    "add_arrow": _tool_add_arrow,
    "set_arrow_properties": _tool_set_arrow_properties,
    "delete_element": _tool_delete_element,
    "export_diagram": _tool_export_diagram,
}


# ---------------------------------------------------------------------------
# Offscreen rendering (PySide6 imported lazily)
# ---------------------------------------------------------------------------


def _render_doc(
    doc: dict[str, Any],
    fmt: str,
    png_path: str | None,
    svg_path: str | None,
    w: float,
    h: float,
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtCore import QRectF, QSize
        from PySide6.QtGui import QGuiApplication, QImage, QPainter
        from PySide6.QtSvg import QSvgGenerator
    except ImportError as e:
        raise ToolError(
            f"PNG/SVG export requires PySide6 (pip install PySide6); import failed: {e}"
        ) from e

    if QGuiApplication.instance() is None:
        QGuiApplication([])

    if fmt in ("png", "both") and png_path:
        try:
            parent = os.path.dirname(os.path.abspath(png_path))
            os.makedirs(parent, exist_ok=True)
        except OSError as e:
            raise ToolError(f"Cannot create directory for {png_path}: {e}") from e
        img = QImage(_to_int(w, "width"), _to_int(h, "height"), QImage.Format.Format_ARGB32)
        img.fill(0xFFFFFFFF)
        painter = QPainter(img)
        try:
            _paint_scene(painter, doc)
        finally:
            painter.end()
        # PySide6 stubs declare `format: bytes`, but this runtime build rejects
        # bytes and accepts str (as does the reference renderer in the tests).
        if not img.save(str(png_path), "PNG"):  # type: ignore[arg-type]
            raise ToolError(f"Failed to write PNG to {png_path}")

    if fmt in ("svg", "both") and svg_path:
        try:
            parent = os.path.dirname(os.path.abspath(svg_path))
            os.makedirs(parent, exist_ok=True)
        except OSError as e:
            raise ToolError(f"Cannot create directory for {svg_path}: {e}") from e
        gen = QSvgGenerator()
        gen.setFileName(str(svg_path))
        gen.setSize(QSize(_to_int(w, "width"), _to_int(h, "height")))
        gen.setViewBox(QRectF(0.0, 0.0, w, h))
        gen.setTitle(str(doc.get("model_name", "IDEF0 Diagram")))
        painter = QPainter(gen)
        try:
            _paint_scene(painter, doc)
        finally:
            painter.end()


def _paint_scene(
    painter: Any,
    doc: dict[str, Any],
    width: float | None = None,
    height: float | None = None,
) -> None:
    """Paint a complete IDEF0 sheet (white background, title blocks, content).

    Delegates to slop_ramus.render so the MCP export, the viewer and the
    editor all share one faithful implementation of the original Ramus
    visual language.
    """
    from slop_ramus.render import paint_sheet

    paint_sheet(painter, doc, width, height)


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 stdio loop
# ---------------------------------------------------------------------------


def _make_response(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _make_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    req_id = req.get("id")
    if req_id is None:
        return None  # notification: no response expected

    method = req.get("method")
    params = req.get("params") or {}
    if not isinstance(params, dict):
        params = {}

    if method == "initialize":
        return _make_response(
            req_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )
    if method == "ping":
        return _make_response(req_id, {})
    if method == "tools/list":
        return _make_response(req_id, {"tools": _TOOLS})
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        handler = _TOOL_HANDLERS.get(name)
        if handler is None:
            return _make_response(
                req_id,
                {
                    "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
                    "isError": True,
                },
            )
        try:
            content, is_error = handler(args)
        except ToolError as e:
            content, is_error = [{"type": "text", "text": str(e)}], True
        except Exception as e:  # never crash the server on tool failures
            content, is_error = [{"type": "text", "text": f"Internal error: {e}"}], True
        return _make_response(req_id, {"content": content, "isError": is_error})

    return _make_error(req_id, -32601, f"Method not found: {method}")


def main() -> None:
    """Entry point: read JSON-RPC lines from stdin, write responses to stdout."""
    from slop_ramus.logs import configure as configure_logging

    configure_logging()
    for line in sys.stdin:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            req = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            resp: dict[str, Any] | None = _make_error(None, -32700, "Parse error")
        else:
            if not isinstance(req, dict):
                resp = _make_error(None, -32600, "Invalid Request")
            else:
                resp = _handle_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
