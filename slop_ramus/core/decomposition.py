"""Hierarchical decomposition and 30px boundary arrow stub generator for IDEF0 diagrams.

Conforms strictly to FIPS PUB 183, ГОСТ Р 50.1.028-2001, and legacy Ramus
SectorRefactor.java / MovingArea.java specifications.
Zero GUI dependencies. Pure Python 3.12+ standard library.
"""

from __future__ import annotations

import uuid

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
    Crosspoint,
    Diagram,
    Port,
)

# Core layout constants matching legacy Ramus
PART_SECTOR_LENGTH: float = 30.0  # Length of boundary arrow stub in pixels
PART_SPACE: float = 7.0  # Margin from diagram boundary to stub endpoint
DEFAULT_DIAGRAM_WIDTH: float = 800.0
DEFAULT_DIAGRAM_HEIGHT: float = 555.0


def calculate_proportional_position(
    port_coord: float,
    box_coord: float,
    box_dimension: float,
    diagram_dimension: float,
    min_ratio: float = 0.1,
    max_ratio: float = 0.9,
) -> float:
    """Computes proportional edge coordinate on child diagram from parent box port.

    Args:
        port_coord: Absolute coordinate of port on parent diagram (px or py).
        box_coord: Origin coordinate of parent box (bx or by).
        box_dimension: Span of parent box face (bw or bh).
        diagram_dimension: Total width or height of child diagram (W or H).
        min_ratio: Minimum ratio clamp (default 0.1).
        max_ratio: Maximum ratio clamp (default 0.9).

    Returns:
        Projected coordinate on child diagram edge.
    """
    if box_dimension <= 0.0:
        ratio = 0.5
    else:
        ratio = (port_coord - box_coord) / box_dimension
        ratio = max(min_ratio, min(max_ratio, ratio))
    return ratio * diagram_dimension


def generate_boundary_stub(
    stream_id: str,
    stream_name: str,
    side: PortSide,
    is_incoming: bool,
    pos: float,
    diagram_width: float = DEFAULT_DIAGRAM_WIDTH,
    diagram_height: float = DEFAULT_DIAGRAM_HEIGHT,
    stub_id: str | None = None,
    crosspoint_id: str | None = None,
    color: str = "#000000",
    stroke_style: int = 0,
    tunnel_type: TunnelType = TunnelType.NONE,
) -> tuple[ArrowSegment, Crosspoint]:
    """Generates a 2-point 30px boundary arrow stub and its inner crosspoint.

    ``tunnel_type`` is carried onto the border port so a tunneled parent
    arrow stays tunneled on the decomposition: the ICOM balance validator
    ignores tunneled arrows on both sides, so propagation keeps the two
    levels consistent.

    Coordinate mappings:
    - Input (LEFT, incoming):  (7, pos) -> (37, pos), points right (+X) into diagram
    - Control (TOP, incoming): (pos, 7) -> (pos, 37), points down (+Y) into diagram
    - Mechanism (BOTTOM, incoming): (pos, H - 7) -> (pos, H - 37), points UP (-Y) into diagram
    - Output (RIGHT, outgoing): (W - 37, pos) -> (W - 7, pos), points right (+X) towards border
    """
    if stub_id is None:
        stub_id = f"stub_{uuid.uuid4().hex[:8]}"
    if crosspoint_id is None:
        crosspoint_id = f"cp_{stub_id}"

    w = diagram_width
    h = diagram_height

    if is_incoming:
        # Arrow enters child diagram from boundary
        start_port = Port(
            side=side,
            connection_type=ConnectionType.BORDER,
            tunnel_type=tunnel_type,
        )
        end_port = Port(
            side=side,
            connection_type=ConnectionType.SPOT,
            crosspoint_id=crosspoint_id,
        )
        crosspoint = Crosspoint(
            id=crosspoint_id,
            type=CrosspointType.ONE_IN,
            is_dlevel=True,
            in_segment_ids=[stub_id],
            out_segment_ids=[],
        )

        match side:
            case PortSide.LEFT:
                # Enters left border, points right into diagram
                p_start = Point(x=PART_SPACE, y=pos)
                p_end = Point(x=PART_SPACE + PART_SECTOR_LENGTH, y=pos)
                text_rect = FRectangle(
                    x=PART_SPACE + 2.0, y=pos - 16.0, width=60.0, height=14.0
                )
            case PortSide.TOP:
                # Enters top border, points down into diagram
                p_start = Point(x=pos, y=PART_SPACE)
                p_end = Point(x=pos, y=PART_SPACE + PART_SECTOR_LENGTH)
                text_rect = FRectangle(
                    x=pos + 5.0, y=PART_SPACE + 2.0, width=60.0, height=14.0
                )
            case PortSide.BOTTOM:
                # Enters bottom border, points UP into diagram
                p_start = Point(x=pos, y=h - PART_SPACE)
                p_end = Point(x=pos, y=h - PART_SPACE - PART_SECTOR_LENGTH)
                text_rect = FRectangle(
                    x=pos + 5.0,
                    y=h - PART_SPACE - 20.0,
                    width=60.0,
                    height=14.0,
                )
            case PortSide.RIGHT:
                # Reverse input entering right border, points left into diagram
                p_start = Point(x=w - PART_SPACE, y=pos)
                p_end = Point(x=w - PART_SPACE - PART_SECTOR_LENGTH, y=pos)
                text_rect = FRectangle(
                    x=w - PART_SPACE - 65.0,
                    y=pos - 16.0,
                    width=60.0,
                    height=14.0,
                )

    else:
        # Arrow exits child diagram towards boundary
        start_port = Port(
            side=side,
            connection_type=ConnectionType.SPOT,
            crosspoint_id=crosspoint_id,
        )
        end_port = Port(
            side=side,
            connection_type=ConnectionType.BORDER,
            tunnel_type=tunnel_type,
        )
        crosspoint = Crosspoint(
            id=crosspoint_id,
            type=CrosspointType.ONE_OUT,
            is_dlevel=True,
            in_segment_ids=[],
            out_segment_ids=[stub_id],
        )

        match side:
            case PortSide.RIGHT:
                # Starts inside, points right towards right border
                p_start = Point(x=w - PART_SPACE - PART_SECTOR_LENGTH, y=pos)
                p_end = Point(x=w - PART_SPACE, y=pos)
                text_rect = FRectangle(
                    x=w - PART_SPACE - 70.0,
                    y=pos - 16.0,
                    width=60.0,
                    height=14.0,
                )
            case PortSide.LEFT:
                # Feedback exit towards left border
                p_start = Point(x=PART_SPACE + PART_SECTOR_LENGTH, y=pos)
                p_end = Point(x=PART_SPACE, y=pos)
                text_rect = FRectangle(
                    x=PART_SPACE + 2.0, y=pos - 16.0, width=60.0, height=14.0
                )
            case PortSide.TOP:
                # Feedback exit towards top border
                p_start = Point(x=pos, y=PART_SPACE + PART_SECTOR_LENGTH)
                p_end = Point(x=pos, y=PART_SPACE)
                text_rect = FRectangle(
                    x=pos + 5.0, y=PART_SPACE + 2.0, width=60.0, height=14.0
                )
            case PortSide.BOTTOM:
                # Call arrow exit towards bottom border
                p_start = Point(x=pos, y=h - PART_SPACE - PART_SECTOR_LENGTH)
                p_end = Point(x=pos, y=h - PART_SPACE)
                text_rect = FRectangle(
                    x=pos + 5.0,
                    y=h - PART_SPACE - 20.0,
                    width=60.0,
                    height=14.0,
                )

    stub = ArrowSegment(
        id=stub_id,
        stream_id=stream_id,
        stream_name=stream_name,
        start_port=start_port,
        end_port=end_port,
        points=[p_start, p_end],
        show_text=True,
        text=stream_name,
        text_bounds=text_rect,
        show_tilda=False,
        tilda_pos=0.5,
        stroke_style=stroke_style,
        color=color,
    )
    return stub, crosspoint


def derive_child_node_index(parent_node_index: str, activity_node_number: str) -> str:
    """Derives standard IDEF0 child diagram node index.

    Conforms strictly to FIPS PUB 183 (§3.2.1, §3.2.2) and ГОСТ Р 50.1.028-2001 (п. 4.2.1).

    Rules:
    - Context diagram A-0 decomposing box 0 (or A0) -> "A0"
    - Diagram A0 decomposing box 1 (or A1) -> "A1" (never "A01")
    - Diagram A1 decomposing box 2 (or A12) -> "A12"
    - Diagram A12 decomposing box 1 (or A121) -> "A121"
    """
    p_norm = parent_node_index.strip().upper()
    act_norm = activity_node_number.strip().upper()

    # Rule 1: Root context diagram (A-0 or A0) decomposing root box (0 or A0 or empty)
    if p_norm in ("A-0", "A0") and act_norm in ("0", "A0", ""):
        return "A0"

    # Rule 2: Diagram A0 decomposing boxes (1, 2, 3... or A1, A2...)
    # In standard IDEF0, diagram A0 boxes decompose into A1, A2, A3... (NOT A01, A02)
    if p_norm == "A0":
        clean = act_norm.removeprefix("A0").removeprefix("A").lstrip("0")
        if not clean:
            clean = act_norm.removeprefix("A") or "1"
        return f"A{clean}"

    # Rule 3: Activity number already has full hierarchical prefix matching parent
    if act_norm.startswith(p_norm):
        return act_norm

    # Rule 4: Context diagram A-0 decomposing non-zero box (fallback)
    if p_norm == "A-0":
        clean = act_norm.removeprefix("A") or "0"
        return f"A{clean}"

    # Rule 5: Activity number already has 'A' prefix (e.g. "A12" on diagram A1)
    if act_norm.startswith("A"):
        return act_norm

    # Rule 6: Standard hierarchical concatenation (e.g. parent "A1" + box "2" -> "A12")
    if p_norm.startswith("A"):
        return f"{p_norm}{act_norm}"

    return f"A{act_norm}"


def decompose_activity(
    parent_diagram: Diagram,
    activity_id: str,
    child_diagram_id: str | None = None,
    child_title: str | None = None,
    child_width: float = DEFAULT_DIAGRAM_WIDTH,
    child_height: float = DEFAULT_DIAGRAM_HEIGHT,
) -> Diagram:
    """Decomposes an activity box into a child diagram with 30px boundary arrow stubs.

    Args:
        parent_diagram: Diagram containing the activity box to decompose.
        activity_id: ID of the activity box to decompose.
        child_diagram_id: Optional ID for the new child diagram.
        child_title: Optional title for the child diagram (defaults to box name).
        child_width: Canvas width of child diagram (default 800.0).
        child_height: Canvas height of child diagram (default 555.0).

    Returns:
        New child Diagram populated with 30px boundary arrow stubs and crosspoints.

    Raises:
        KeyError: If activity_id does not exist in parent_diagram.
    """
    parent_box: ActivityBox | None = None
    for box in parent_diagram.activities:
        if box.id == activity_id:
            parent_box = box
            break

    if parent_box is None:
        raise KeyError(
            f"Activity box with ID '{activity_id}' not found in diagram '{parent_diagram.id}'."
        )

    diag_id = child_diagram_id or f"diag_{activity_id}"
    title = child_title or parent_box.name
    node_idx = derive_child_node_index(
        parent_diagram.node_index, parent_box.node_number
    )

    # Establish bidirectional link
    parent_box.decomposition_id = diag_id

    child_diagram = Diagram(
        id=diag_id,
        title=title,
        node_index=node_idx,
        parent_activity_id=activity_id,
        # The decomposed function decides how its level is drawn.
        decomposition_type=parent_box.decomposition_type,
        width=child_width,
        height=child_height,
        activities=[],
        segments=[],
        crosspoints=[],
        streams=list(parent_diagram.streams),
    )

    box_b = parent_box.bounds

    # Every arrow attached to the decomposed box becomes a boundary stub on
    # the child, grouped by the face it attaches to and ordered along that
    # face. The original's MovingArea.addLevel() transfers ALL of the
    # function's sectors - tunneled or not - and spreads them evenly along
    # the face so the stubs never overlap. (Skipping tunneled arrows lost
    # most of the boundary arrows: a tunnel marks where an arrow comes from,
    # not that it should be hidden on the decomposition.)
    incoming: dict[PortSide, list[tuple[float, ArrowSegment]]] = {}
    outgoing: dict[PortSide, list[tuple[float, ArrowSegment]]] = {}
    for seg in parent_diagram.segments:
        if seg.end_port.activity_id == activity_id:
            side = seg.end_port.side
            anchor = seg.points[-1] if seg.points else box_b.center
            along = anchor.y if side.is_horizontal else anchor.x
            incoming.setdefault(side, []).append((along, seg))
        if seg.start_port.activity_id == activity_id:
            side = seg.start_port.side
            anchor = seg.points[0] if seg.points else box_b.center
            along = anchor.y if side.is_horizontal else anchor.x
            outgoing.setdefault(side, []).append((along, seg))

    def _emit_stubs(
        groups: dict[PortSide, list[tuple[float, ArrowSegment]]],
        is_incoming: bool,
    ) -> None:
        for side, group in groups.items():
            extent = child_height if side.is_horizontal else child_width
            for along, seg in sorted(group, key=lambda item: item[0]):
                # Project the arrow's own attachment point onto the child edge,
                # so the boundary arrows keep the layout the author arranged.
                if side.is_horizontal:
                    pos = calculate_proportional_position(
                        along, box_b.y, box_b.height, extent
                    )
                else:
                    pos = calculate_proportional_position(
                        along, box_b.x, box_b.width, extent
                    )
                suffix = "stub_in" if is_incoming else "stub_out"
                stub_id = f"{seg.id}_{suffix}"
                cp_id = f"cp_{stub_id}"
                port = seg.end_port if is_incoming else seg.start_port
                stub, cp = generate_boundary_stub(
                    stream_id=seg.stream_id,
                    stream_name=seg.stream_name,
                    side=side,
                    is_incoming=is_incoming,
                    pos=pos,
                    diagram_width=child_width,
                    diagram_height=child_height,
                    stub_id=stub_id,
                    crosspoint_id=cp_id,
                    color=seg.color,
                    stroke_style=seg.stroke_style,
                    tunnel_type=port.tunnel_type,
                )
                stub.text = seg.text if seg.text else seg.stream_name
                # The original copies the sector's visual attributes, which
                # include the font.
                stub.font_name = seg.font_name
                stub.font_size = seg.font_size
                stub.font_style = seg.font_style
                child_diagram.segments.append(stub)
                child_diagram.crosspoints.append(cp)

    _emit_stubs(incoming, True)
    _emit_stubs(outgoing, False)

    return child_diagram


def sync_boundary_visuals(
    parent_diagram: Diagram,
    child_diagram: Diagram,
    activity_id: str,
) -> int:
    """Copy the parent arrows' visual attributes onto an existing child's stubs.

    The original copies a sector's visual attributes only in ``addLevel()``,
    so a decomposition created before the arrows were recoloured keeps the
    old colour forever. Re-decomposing an already decomposed function syncs
    them instead of creating a second child diagram.

    Stubs are matched by stream name, which also works for decompositions
    the original created: it represents a LEFT input as a crosspoint-to-
    function sector (no BORDER port), so side-based matching misses them.

    Returns:
        Number of stubs updated.
    """
    box = parent_diagram.find_activity(activity_id)
    if box is None:
        return 0

    def _is_border(seg: ArrowSegment) -> bool:
        return (
            seg.start_port.connection_type == ConnectionType.BORDER
            or seg.end_port.connection_type == ConnectionType.BORDER
        )

    stubs: dict[str, ArrowSegment] = {}
    for seg in child_diagram.segments:
        touches_boundary = (
            seg.start_port.connection_type
            in (ConnectionType.BORDER, ConnectionType.SPOT)
            or seg.end_port.connection_type
            in (ConnectionType.BORDER, ConnectionType.SPOT)
        )
        if not touches_boundary:
            continue
        existing = stubs.get(seg.stream_name)
        # Prefer an explicit border segment over a crosspoint-only one.
        if existing is None or (_is_border(seg) and not _is_border(existing)):
            stubs[seg.stream_name] = seg

    updated = 0
    for seg in parent_diagram.segments:
        if seg.end_port.activity_id == activity_id:
            port = seg.end_port
        elif seg.start_port.activity_id == activity_id:
            port = seg.start_port
        else:
            continue
        stub = stubs.get(seg.stream_name)
        if stub is None:
            continue
        stub.color = seg.color
        stub.stroke_style = seg.stroke_style
        stub.font_name = seg.font_name
        stub.font_size = seg.font_size
        stub.font_style = seg.font_style
        stub.text = seg.text if seg.text else seg.stream_name
        if stub.start_port.connection_type == ConnectionType.BORDER:
            stub.start_port.tunnel_type = port.tunnel_type
        else:
            stub.end_port.tunnel_type = port.tunnel_type
        updated += 1
    return updated


def sync_all_boundary_visuals(root: Diagram) -> int:
    """Sync every decomposition's boundary stubs from its parent diagram.

    Walks the whole model so a file saved before its arrows were recoloured
    shows the colours its parent diagrams carry - the original only copies
    visuals in ``addLevel()``, so an existing decomposition keeps whatever it
    had at creation time forever.

    Returns:
        Total number of stubs updated.
    """
    updated = 0
    pending = [root]
    while pending:
        diag = pending.pop()
        pending.extend(diag.child_diagrams)
        for box in diag.activities:
            if box.decomposition_id is None:
                continue
            child = diag.find_diagram(box.decomposition_id)
            if child is not None:
                updated += sync_boundary_visuals(diag, child, box.id)
    return updated
