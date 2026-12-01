"""Core IDEF0 Domain Metamodel Entities.

Zero GUI dependencies. Pure Python 3.12+ standard library.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from slop_ramus.core.enums import (
    ConnectionType,
    CrosspointType,
    DiagramType,
    FunctionStatus,
    FunctionType,
    PortSide,
    TunnelType,
)
from slop_ramus.core.geometry import (
    FRectangle,
    Point,
)


@dataclass(slots=True)
class Port:
    """Port descriptor at the start or end of an arrow segment."""

    side: PortSide
    connection_type: ConnectionType
    activity_id: str | None = None
    crosspoint_id: str | None = None
    tunnel_type: TunnelType = TunnelType.NONE

    def __post_init__(self) -> None:
        if isinstance(self.side, str):
            object.__setattr__(self, "side", PortSide.from_str(self.side))
        elif isinstance(self.side, int) and not isinstance(self.side, PortSide):
            object.__setattr__(self, "side", PortSide(self.side))

        if isinstance(self.connection_type, str):
            object.__setattr__(
                self, "connection_type", ConnectionType.from_str(self.connection_type)
            )
        elif isinstance(self.connection_type, int) and not isinstance(
            self.connection_type, ConnectionType
        ):
            object.__setattr__(
                self, "connection_type", ConnectionType(self.connection_type)
            )

        if isinstance(self.tunnel_type, str):
            object.__setattr__(
                self, "tunnel_type", TunnelType.from_str(self.tunnel_type)
            )
        elif isinstance(self.tunnel_type, int) and not isinstance(
            self.tunnel_type, TunnelType
        ):
            object.__setattr__(self, "tunnel_type", TunnelType(self.tunnel_type))

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "side": int(self.side),
            "connection_type": int(self.connection_type),
        }
        if self.activity_id is not None:
            d["activity_id"] = self.activity_id
        if self.crosspoint_id is not None:
            d["crosspoint_id"] = self.crosspoint_id
        if self.tunnel_type != TunnelType.NONE:
            d["tunnel_type"] = int(self.tunnel_type)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Port:
        side_raw = data.get("side", PortSide.LEFT)
        if isinstance(side_raw, str):
            side = PortSide.from_str(side_raw)
        elif isinstance(side_raw, (int, PortSide)):
            side = PortSide(int(side_raw))
        else:
            side = PortSide.LEFT

        conn_raw = data.get("connection_type")
        if conn_raw is None:
            conn_raw = data.get("type")

        if conn_raw is None:
            if data.get("activity_id"):
                conn = ConnectionType.FUNCTION
            elif data.get("crosspoint_id"):
                conn = ConnectionType.SPOT
            else:
                conn = ConnectionType.BORDER
        elif isinstance(conn_raw, str):
            conn = ConnectionType.from_str(conn_raw)
        elif isinstance(conn_raw, (int, ConnectionType)):
            conn = ConnectionType(int(conn_raw))
        else:
            conn = ConnectionType.BORDER

        tunnel_raw = data.get("tunnel_type")
        if tunnel_raw is None:
            tunnel_raw = data.get("tunnel")
        if tunnel_raw is None:
            tunnel = TunnelType.NONE
        elif isinstance(tunnel_raw, str):
            tunnel = TunnelType.from_str(tunnel_raw)
        elif isinstance(tunnel_raw, (int, TunnelType)):
            tunnel = TunnelType(int(tunnel_raw))
        else:
            tunnel = TunnelType.NONE

        return cls(
            side=side,
            connection_type=conn,
            activity_id=data.get("activity_id"),
            crosspoint_id=data.get("crosspoint_id"),
            tunnel_type=tunnel,
        )


@dataclass(slots=True)
class Stream:
    """Global information/material stream classifier entity (Feature 19)."""

    id: str
    name: str
    description: str = ""
    legacy_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "description": self.description,
        }
        if self.legacy_id is not None:
            d["legacy_id"] = self.legacy_id
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Stream:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            description=str(data.get("description", "")),
            legacy_id=data.get("legacy_id"),
        )


@dataclass(slots=True)
class ArrowSegment:
    """Physical arrow segment (sector) on a diagram."""

    id: str
    stream_id: str
    stream_name: str
    start_port: Port
    end_port: Port
    points: list[Point] = field(default_factory=list)
    show_text: bool = True
    text: str = ""
    text_bounds: FRectangle | None = None
    show_tilda: bool = False
    tilda_pos: float = 0.5
    stroke_style: int = 0
    color: str = "#000000"
    font_name: str = "Arial"
    font_size: int = 8  # legacy Ramus DEFAULT_ARROW_FONT is Dialog 8pt
    font_style: str = "plain"  # plain | bold | italic | bold_italic
    # Ramus' ALTERNATIVE_TEXT: when set it replaces the sector name on the
    # label (MovingLabel.getText).
    alternative_text: str = ""
    # Ramus' TEXT_ALIGMENT: 0 = left, 1 = centre, 2 = right.
    text_alignment: str = "left"  # left | center | right
    # Ramus' TRANSPARENT: a non-transparent label paints the sheet background
    # behind its text, so it hides whatever it covers.
    transparent_label: bool = False

    @property
    def start_point(self) -> Point | None:
        return self.points[0] if self.points else None

    @property
    def end_point(self) -> Point | None:
        return self.points[-1] if self.points else None

    # Tunnel brackets live on a Port, but the arrow-level editor and the
    # document format address them per END, so expose them under those names
    # too. Keeping the port as the single source of truth avoids two copies
    # drifting apart.

    @property
    def start_tunnel(self) -> TunnelType:
        """Tunnel bracket type at the start end (``start_port.tunnel_type``)."""
        return self.start_port.tunnel_type

    @start_tunnel.setter
    def start_tunnel(self, value: TunnelType | int) -> None:
        self.start_port.tunnel_type = (
            value if isinstance(value, TunnelType) else TunnelType(value)
        )

    @property
    def end_tunnel(self) -> TunnelType:
        """Tunnel bracket type at the end end (``end_port.tunnel_type``)."""
        return self.end_port.tunnel_type

    @end_tunnel.setter
    def end_tunnel(self, value: TunnelType | int) -> None:
        self.end_port.tunnel_type = (
            value if isinstance(value, TunnelType) else TunnelType(value)
        )

    def is_manhattan(self, tol: float = 1e-5) -> bool:
        """Verify that every consecutive pair of points is strictly Manhattan orthogonal."""
        if len(self.points) < 2:
            return True
        for i in range(len(self.points) - 1):
            p1 = self.points[i]
            p2 = self.points[i + 1]
            if not p1.is_collinear_with(p2, tol=tol):
                return False
        return True

    def length(self) -> float:
        """Total polyline length."""
        if len(self.points) < 2:
            return 0.0
        total = 0.0
        for i in range(len(self.points) - 1):
            total += self.points[i].distance_to(self.points[i + 1])
        return total

    def tilda_point(self) -> Point | None:
        """Calculate the anchor point on the arrow shaft at parametric position tilda_pos (0.0..1.0)."""
        if len(self.points) < 2:
            return self.points[0] if self.points else None

        total_len = self.length()
        if math.isclose(total_len, 0.0, abs_tol=1e-6):
            return self.points[0]

        target_dist = min(max(self.tilda_pos, 0.0), 1.0) * total_len
        accum = 0.0
        for i in range(len(self.points) - 1):
            p1 = self.points[i]
            p2 = self.points[i + 1]
            seg_len = p1.distance_to(p2)
            if accum + seg_len >= target_dist or math.isclose(
                accum + seg_len, target_dist, abs_tol=1e-6
            ):
                frac = (target_dist - accum) / seg_len if seg_len > 0.0 else 0.0
                nx = p1.x + frac * (p2.x - p1.x)
                ny = p1.y + frac * (p2.y - p1.y)
                return Point(nx, ny)
            accum += seg_len
        return self.points[-1]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "stream_id": self.stream_id,
            "stream_name": self.stream_name,
            "start_port": self.start_port.to_dict(),
            "end_port": self.end_port.to_dict(),
            "points": [p.to_dict() for p in self.points],
            "show_text": self.show_text,
            "text": self.text,
            "text_bounds": self.text_bounds.to_dict() if self.text_bounds else None,
            "show_tilda": self.show_tilda,
            "tilda_pos": self.tilda_pos,
            "stroke_style": self.stroke_style,
            "color": self.color,
            "font_name": self.font_name,
            "font_size": self.font_size,
            "font_style": self.font_style,
            "alternative_text": self.alternative_text,
            "text_alignment": self.text_alignment,
            "transparent_label": self.transparent_label,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArrowSegment:
        text_bounds = (
            FRectangle.from_dict(data["text_bounds"])
            if data.get("text_bounds") is not None
            else None
        )
        return cls(
            id=str(data["id"]),
            stream_id=str(data["stream_id"]),
            stream_name=str(data.get("stream_name", "")),
            start_port=Port.from_dict(data["start_port"]),
            end_port=Port.from_dict(data["end_port"]),
            points=[Point.from_dict(p) for p in data.get("points", [])],
            show_text=bool(data.get("show_text", True)),
            text=str(data.get("text", "")),
            text_bounds=text_bounds,
            show_tilda=bool(data.get("show_tilda", False)),
            tilda_pos=float(data.get("tilda_pos", 0.5)),
            stroke_style=int(data.get("stroke_style", 0)),
            color=str(data.get("color", "#000000")),
            font_name=str(data.get("font_name", "Arial")),
            font_size=int(data.get("font_size", 8)),
            font_style=str(data.get("font_style", "plain")),
            alternative_text=str(data.get("alternative_text", "")),
            text_alignment=str(data.get("text_alignment", "left")),
            transparent_label=bool(data.get("transparent_label", False)),
        )


@dataclass(slots=True)
class Crosspoint:
    """Branching or merging junction node."""

    id: str
    type: CrosspointType
    is_dlevel: bool = False
    in_segment_ids: list[str] = field(default_factory=list)
    out_segment_ids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if isinstance(self.type, int) and not isinstance(self.type, CrosspointType):
            object.__setattr__(self, "type", CrosspointType(self.type))

    @property
    def is_fork(self) -> bool:
        return self.type == CrosspointType.ONE_IN

    @property
    def is_join(self) -> bool:
        return self.type == CrosspointType.ONE_OUT

    @property
    def is_dangling(self) -> bool:
        """True if missing connections on either incoming or outgoing side."""
        return len(self.in_segment_ids) == 0 or len(self.out_segment_ids) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": int(self.type),
            "is_dlevel": self.is_dlevel,
            "in_segment_ids": list(self.in_segment_ids),
            "out_segment_ids": list(self.out_segment_ids),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Crosspoint:
        return cls(
            id=str(data["id"]),
            type=CrosspointType(int(data["type"])),
            is_dlevel=bool(data.get("is_dlevel", False)),
            in_segment_ids=[str(s) for s in data.get("in_segment_ids", [])],
            out_segment_ids=[str(s) for s in data.get("out_segment_ids", [])],
        )


@dataclass(slots=True)
class ActivityBox:
    """IDEF0 functional activity box."""

    id: str
    node_number: str
    name: str
    bounds: FRectangle
    decomposition_id: str | None = None
    # Ramus' Status.STATUS_NAMES, stored by name.
    status: str = "working"
    owner_id: str | None = None
    owner: str = ""
    background_color: str = "#FFFFFF"
    foreground_color: str = "#000000"
    font_name: str = "Arial"
    font_size: int = 12
    font_style: str = "plain"  # plain | bold | italic | bold_italic
    # Ramus' F_TYPE (Function.TYPE_*): what the box represents. Values from
    # EXTERNAL_REFERENCE up are not processes - they are never decomposed and
    # carry their own outline.
    function_type: FunctionType = FunctionType.PROCESS
    # Notation this function's child level uses (Ramus' decomposition type).
    decomposition_type: DiagramType = DiagramType.IDEF0

    def __post_init__(self) -> None:
        # Canonicalise the status spelling when it is one of Ramus' own
        # ("WORK" -> "working", "recommended" -> "recomended"). Anything else
        # is kept verbatim: a file may carry a custom status (Ramus' "other"
        # status has free text), and silently rewriting it would lose data.
        raw = str(self.status)
        known = {"working", "work", "draft", "recomended", "recommended",
                 "publication", "published", "other"}
        if raw.strip().lower() in known:
            object.__setattr__(
                self, "status", FunctionStatus.from_str(raw).ramus_name
            )
        if not isinstance(self.function_type, FunctionType):
            object.__setattr__(
                self, "function_type", FunctionType.from_str(self.function_type)
            )

    @property
    def is_decomposed(self) -> bool:
        return self.decomposition_id is not None

    @property
    def can_decompose(self) -> bool:
        """Only process rows get a decomposition (Ramus' addLevel guard)."""
        return self.function_type.is_process

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": self.id,
            "node_number": self.node_number,
            "name": self.name,
            "bounds": self.bounds.to_dict(),
            "decomposition_id": self.decomposition_id,
            "status": self.status,
            "decomposition_type": self.decomposition_type.name.lower(),
            "owner_id": self.owner_id,
            "owner": self.owner,
            "background_color": self.background_color,
            "foreground_color": self.foreground_color,
            "font_name": self.font_name,
            "font_size": self.font_size,
            "font_style": self.font_style,
        }
        if self.function_type != FunctionType.PROCESS:
            d["function_type"] = int(self.function_type)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ActivityBox:
        return cls(
            id=str(data["id"]),
            node_number=str(data["node_number"]),
            name=str(data["name"]),
            bounds=FRectangle.from_dict(data["bounds"]),
            decomposition_id=data.get("decomposition_id"),
            status=str(data.get("status", "working")),
            decomposition_type=DiagramType.from_str(
                data.get("decomposition_type", "idef0")
            ),
            owner_id=data.get("owner_id"),
            owner=str(data.get("owner", "")),
            background_color=str(data.get("background_color", "#FFFFFF")),
            foreground_color=str(data.get("foreground_color", "#000000")),
            font_name=str(data.get("font_name", "Arial")),
            font_size=int(data.get("font_size", 12)),
            font_style=str(data.get("font_style", "plain")),
            function_type=FunctionType.from_str(data.get("function_type", 1)),
        )


@dataclass(slots=True)
class Diagram:
    """IDEF0 Diagram aggregating activities, arrow segments, crosspoints, and streams."""

    id: str
    title: str = ""
    node_index: str = ""
    parent_activity_id: str | None = None
    width: float = 800.0
    height: float = 555.0
    activities: list[ActivityBox] = field(default_factory=list)
    segments: list[ArrowSegment] = field(default_factory=list)
    crosspoints: list[Crosspoint] = field(default_factory=list)
    streams: list[Stream] = field(default_factory=list)
    child_diagrams: list[Diagram] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    # Notation this level is drawn in: the parent function's decomposition
    # type for a child, IDEF0 for the root.
    decomposition_type: DiagramType = DiagramType.IDEF0

    def find_diagram(self, diagram_id: str) -> Diagram | None:
        """Recursively search for a diagram by ID across this diagram and its decompositions."""
        if self.id == diagram_id:
            return self
        for child in self.child_diagrams:
            found = child.find_diagram(diagram_id)
            if found is not None:
                return found
        return None

    def find_diagram_by_node(self, node_index: str) -> Diagram | None:
        """Recursively search for a diagram by node index (e.g. 'A0', 'A1')."""
        if self.node_index.strip().upper() == node_index.strip().upper():
            return self
        for child in self.child_diagrams:
            found = child.find_diagram_by_node(node_index)
            if found is not None:
                return found
        return None

    def all_diagrams(self) -> list[Diagram]:
        """Return a flat list of this diagram and all nested decompositions."""
        res: list[Diagram] = [self]
        for child in self.child_diagrams:
            res.extend(child.all_diagrams())
        return res

    def add_child_diagram(self, child: Diagram) -> None:
        """Add a child decomposition diagram, ensuring no duplicate IDs."""
        if self.find_diagram(child.id) is not None:
            raise ValueError(f"Diagram with id {child.id!r} already exists in hierarchy")
        self.child_diagrams.append(child)



    def find_activity(self, activity_id: str) -> ActivityBox | None:
        for act in self.activities:
            if act.id == activity_id:
                return act
        return None

    def find_segment(self, segment_id: str) -> ArrowSegment | None:
        for seg in self.segments:
            if seg.id == segment_id:
                return seg
        return None

    def find_crosspoint(self, crosspoint_id: str) -> Crosspoint | None:
        for cp in self.crosspoints:
            if cp.id == crosspoint_id:
                return cp
        return None

    def find_stream(self, stream_id: str) -> Stream | None:
        for st in self.streams:
            if st.id == stream_id:
                return st
        return None

    def add_activity(self, box: ActivityBox) -> None:
        if self.find_activity(box.id) is not None:
            raise ValueError(f"Activity with id {box.id!r} already exists in diagram")
        self.activities.append(box)

    def remove_activity(self, activity_id: str) -> bool:
        initial_len = len(self.activities)
        self.activities = [act for act in self.activities if act.id != activity_id]
        return len(self.activities) < initial_len

    def add_segment(self, segment: ArrowSegment) -> None:
        if self.find_segment(segment.id) is not None:
            raise ValueError(f"Segment with id {segment.id!r} already exists in diagram")
        self.segments.append(segment)

    def remove_segment(self, segment_id: str) -> bool:
        initial_len = len(self.segments)
        self.segments = [seg for seg in self.segments if seg.id != segment_id]
        for cp in self.crosspoints:
            if segment_id in cp.in_segment_ids:
                cp.in_segment_ids.remove(segment_id)
            if segment_id in cp.out_segment_ids:
                cp.out_segment_ids.remove(segment_id)
        return len(self.segments) < initial_len

    def add_crosspoint(self, crosspoint: Crosspoint) -> None:
        if self.find_crosspoint(crosspoint.id) is not None:
            raise ValueError(
                f"Crosspoint with id {crosspoint.id!r} already exists in diagram"
            )
        self.crosspoints.append(crosspoint)

    def remove_crosspoint(self, crosspoint_id: str) -> bool:
        initial_len = len(self.crosspoints)
        self.crosspoints = [cp for cp in self.crosspoints if cp.id != crosspoint_id]
        return len(self.crosspoints) < initial_len

    def add_stream(self, stream: Stream) -> None:
        if self.find_stream(stream.id) is not None:
            raise ValueError(f"Stream with id {stream.id!r} already exists in diagram")
        self.streams.append(stream)

    def boundary_segments(self, side: PortSide | None = None) -> list[ArrowSegment]:
        """Return segments connected to the diagram boundary."""
        res: list[ArrowSegment] = []
        for seg in self.segments:
            is_b_start = seg.start_port.connection_type == ConnectionType.BORDER
            is_b_end = seg.end_port.connection_type == ConnectionType.BORDER
            if is_b_start and (side is None or seg.start_port.side == side):
                res.append(seg)
                continue
            if is_b_end and (side is None or seg.end_port.side == side):
                res.append(seg)
        return res

    def activity_segments(
        self, activity_id: str, side: PortSide | None = None
    ) -> list[ArrowSegment]:
        """Return all segments connected to an activity box."""
        res: list[ArrowSegment] = []
        for seg in self.segments:
            s_match = (
                seg.start_port.connection_type == ConnectionType.FUNCTION
                and seg.start_port.activity_id == activity_id
                and (side is None or seg.start_port.side == side)
            )
            e_match = (
                seg.end_port.connection_type == ConnectionType.FUNCTION
                and seg.end_port.activity_id == activity_id
                and (side is None or seg.end_port.side == side)
            )
            if s_match or e_match:
                res.append(seg)
        return res

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "node_index": self.node_index,
            "parent_activity_id": self.parent_activity_id,
            "width": self.width,
            "height": self.height,
            "activities": [act.to_dict() for act in self.activities],
            "segments": [seg.to_dict() for seg in self.segments],
            "crosspoints": [cp.to_dict() for cp in self.crosspoints],
            "streams": [st.to_dict() for st in self.streams],
        }
        if self.child_diagrams:
            d["child_diagrams"] = [c.to_dict() for c in self.child_diagrams]
        if self.metadata:
            d["metadata"] = dict(self.metadata)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Diagram:
        child_diagrams = [
            cls.from_dict(c) for c in data.get("child_diagrams", [])
        ]
        metadata = dict(data.get("metadata", {}))
        return cls(
            id=str(data["id"]),
            title=str(data.get("title", "")),
            node_index=str(data.get("node_index", "")),
            parent_activity_id=data.get("parent_activity_id"),
            width=float(data.get("width", 800.0)),
            height=float(data.get("height", 555.0)),
            activities=[ActivityBox.from_dict(a) for a in data.get("activities", [])],
            segments=[ArrowSegment.from_dict(s) for s in data.get("segments", [])],
            crosspoints=[Crosspoint.from_dict(c) for c in data.get("crosspoints", [])],
            streams=[Stream.from_dict(st) for st in data.get("streams", [])],
            child_diagrams=child_diagrams,
            metadata=metadata,
        )
