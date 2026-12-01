"""Official MCP SDK transport for the live editor.

No Qt and no document access on the HTTP thread: every tool call forwards to
:class:`slop_ramus.mcp.live.LiveMcpServer`, which marshals it onto the Qt
thread. This module only builds the ASGI app, the tool surface and the
loopback/auth middleware.

Design notes (mirrors the gantt-desktop reference):
  * Streamable HTTP, stateless, JSON responses - works with any MCP host.
  * Read-only by default: write tools are registered only when enabled, so a
    read-only host cannot even discover them.
  * Loopback-only: the Host header must be the bound address, and requests
    carrying an ``Origin`` header (i.e. a browser page) are refused - this
    blocks DNS-rebinding and cross-site access.
  * Bearer token, compared with ``secrets.compare_digest``, regenerated on
    every enable.
  * Bounded request bodies.
"""

from __future__ import annotations

import secrets
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.responses import PlainTextResponse

from slop_ramus.mcp import guide

Result = dict[str, Any]
Revision = Annotated[int, Field(strict=True, ge=0)]
Text = Annotated[str, Field(max_length=65536)]
MAX_BODY = 262144

Endpoint = dict[str, Any]

SIDES = ("left", "right", "top", "bottom")


def build_app(
    request: Any,
    generation: int,
    token: str,
    port: int,
    allow_writes: bool,
) -> Any:
    """Build the Streamable-HTTP MCP app.

    Args:
        request: async callback ``(operation, arguments, generation) -> dict``
            that forwards work to the Qt thread.
        generation: token generation; requests from older generations are
            rejected after a stop/restart.
        token: bearer token for this enable.
        port: bound port (used for the Host allow-list).
        allow_writes: register mutation tools when True.
    """
    server = MCPServer(
        "Slop Ramus",
        log_level="WARNING",
        instructions=guide.INSTRUCTIONS,
    )
    read = ToolAnnotations(
        read_only_hint=True, destructive_hint=False, open_world_hint=False
    )
    write = ToolAnnotations(
        read_only_hint=False, destructive_hint=True, open_world_hint=False
    )

    async def call(operation: str, **arguments: Any) -> Result:
        try:
            return await request(operation, arguments, generation)
        except (ValueError, KeyError, TypeError) as error:
            raise ToolError(str(error)) from error

    # ---------------------------- read tools ----------------------------

    @server.tool(annotations=read)
    async def get_guide(section: str = "") -> Result:
        """Read the server's own guide: IDEF0 conventions, coordinates, the
        revision protocol, and recipes for every tool.

        Call this before your first edit - it explains ICOM sides, how the
        router orients arrows, and which edits are destructive. Empty section
        returns everything; the names in `sections` fetch one part.
        """
        if section:
            try:
                text = guide.section_text(section)
            except ValueError as error:
                raise ToolError(str(error)) from error
            return {"section": section, "guide": text}
        return {
            "guide": guide.GUIDE,
            "sections": guide.sections(),
            "summary": guide.SUMMARY,
        }

    @server.tool(annotations=read)
    async def get_model() -> Result:
        """Full model: revision, dirty state, undo/redo labels, view state and
        the whole diagram hierarchy (nodes, activity boxes, arrows).

        Activity coordinates are client-area relative to their sheet. Arrow
        points are orthogonal polylines in the same space. No file paths.
        """
        return await call("get_model")

    @server.tool(annotations=read)
    async def get_diagram(node: str) -> Result:
        """One diagram level by node index (e.g. "A-0", "A0", "A1"), with its
        activities, arrows, crosspoints and streams."""
        return await call("get_diagram", node=node)

    @server.tool(annotations=read)
    async def get_selection() -> Result:
        """The element currently selected in the desktop editor, if any."""
        return await call("get_selection")

    @server.tool(annotations=read)
    async def find(query: Text, limit: Annotated[int, Field(strict=True, ge=1, le=500)] = 50) -> Result:
        """Case-insensitive substring search over activity names and arrow
        labels; returns matching elements with their diagram node and id."""
        return await call("find", query=query, limit=limit)

    @server.tool(annotations=read)
    async def validate(node: str = "") -> Result:
        """FIPS 183 / ICOM diagnostics for one level (empty node = all levels).

        Reports missing Control/Output arrows, box-count range warnings and
        ICOM balance against the parent level.
        """
        return await call("validate", node=node)

    @server.tool(annotations=read)
    async def render_svg(node: str = "", width: Annotated[int, Field(strict=True, ge=100, le=8000)] = 1100, height: Annotated[int, Field(strict=True, ge=100, le=8000)] = 800) -> Result:
        """Render a level to SVG and return the markup inline (never a path)."""
        return await call("render_svg", node=node, width=width, height=height)

    @server.tool(annotations=read)
    async def export_diagram(
        node: str = "",
        format: Literal["svg", "png"] = "svg",
        width: Annotated[int, Field(strict=True, ge=100, le=8000)] = 1100,
        height: Annotated[int, Field(strict=True, ge=100, le=800)] = 800,
        path: str = "",
    ) -> Result:
        """Export one level as SVG text or base64 PNG.

        The bytes come back inline. An optional ``path`` also writes the file
        there; without it nothing is written, so a plain read never touches the
        file system.
        """
        return await call(
            "export_diagram", node=node, format=format,
            width=width, height=height, path=path,
        )

    @server.tool(annotations=read)
    async def export_model(format: Literal["rsf", "idef0", "doc"] = "rsf", path: str = "") -> Result:
        """Write the whole model (all levels) to ``path``.

        ``rsf`` = legacy Ramus archive, ``idef0`` = native .idef0.json,
        ``doc`` = the flat MCP document format. Requires an explicit path;
        returns the byte size and level count.
        """
        return await call("export_model", format=format, path=path)

    @server.tool(annotations=read)
    async def find_overlaps(node: str = "") -> Result:
        """Report every pair of objects whose areas overlap on a level.

        Objects are activity boxes and arrow labels (text blocks). Each pair
        carries both objects' kind/id/name/bounds and the overlapping
        rectangle, so a caller can say exactly what collides and by how much.
        Touching edges (shared borders) do not count. Empty node = every level.
        """
        return await call("find_overlaps", node=node)

    @server.tool(annotations=read)
    async def wait_for_change(since_revision: Revision, timeout_ms: Annotated[int, Field(strict=True, ge=0, le=25000)] = 20000) -> Result:
        """Long-poll until the model revision changes (or the timeout).

        This is the real-time feed: returns {"revision", "changed"}. Call it
        with the revision you last saw; it returns immediately when the
        desktop has been edited since.
        """
        return await call(
            "wait_for_change", since_revision=since_revision, timeout_ms=timeout_ms
        )

    # ---------------------------- write tools ----------------------------

    if allow_writes:

        @server.tool(annotations=write)
        async def add_activity(
            expected_revision: Revision,
            name: Text,
            node: str = "",
            x: float = -1.0,
            y: float = -1.0,
            width: float = 120.0,
            height: float = 60.0,
            node_number: str = "",
            background_color: str = "#FFFFFF",
            foreground_color: str = "#000000",
            font_name: str = "Arial",
            font_size: Annotated[int, Field(strict=True, ge=4, le=72)] = 9,
            font_style: Literal["plain", "bold", "italic", "bold_italic"] = "plain",
            decomposition_type: Literal["idef0", "dfd", "dfds"] = "idef0",
            function_type: Literal[
                "process_komplex",
                "process",
                "process_part",
                "operation",
                "action",
                "external_reference",
                "data_store",
            ] = "process",
        ) -> Result:
            """Add an activity box. Negative x/y place it at the next
            dominance-diagonal (staircase) slot, like the desktop's Add Box.

            function_type is Ramus' F_TYPE: the process classifications are
            drawn as ordinary boxes, "external_reference" and "data_store" get
            their own outline and can never be decomposed.

            Returns the new activity_id. One undoable step.
            """
            return await call(
                "add_activity",
                expected_revision=expected_revision, name=name, node=node,
                x=x, y=y, width=width, height=height, node_number=node_number,
                background_color=background_color,
                foreground_color=foreground_color,
                font_name=font_name, font_size=font_size, font_style=font_style,
                function_type=function_type, decomposition_type=decomposition_type,
            )

        @server.tool(annotations=write)
        async def set_activity(
            expected_revision: Revision,
            activity_id: str,
            node: str = "",
            name: str = "",
            node_number: str = "",
            x: float = -1.0,
            y: float = -1.0,
            width: float = -1.0,
            height: float = -1.0,
            background_color: str = "",
            foreground_color: str = "",
            font_name: str = "",
            font_size: Annotated[int, Field(strict=True, ge=0, le=72)] = 0,
            font_style: str = "",
            function_type: str = "",
            decomposition_type: str = "",
            status: str = "",
            owner_id: str = "",
        ) -> Result:
            """Edit an activity box. Empty strings / negative numbers keep the
            current value, so one call can change one field or many.

            function_type takes a Ramus F_TYPE name ("process", "operation",
            "external_reference", "data_store", ...) or its integer."""
            return await call(
                "set_activity",
                expected_revision=expected_revision, activity_id=activity_id,
                node=node, name=name, node_number=node_number, x=x, y=y,
                width=width, height=height,
                background_color=background_color,
                foreground_color=foreground_color,
                font_name=font_name, font_size=font_size, font_style=font_style,
                function_type=function_type, decomposition_type=decomposition_type,
                status=status, owner_id=owner_id,
            )

        @server.tool(annotations=write)
        async def delete_activity(expected_revision: Revision, activity_id: str, node: str = "") -> Result:
            """Delete an activity box and every arrow attached to it."""
            return await call(
                "delete_activity",
                expected_revision=expected_revision, activity_id=activity_id, node=node,
            )

        @server.tool(annotations=write)
        async def add_arrow(
            expected_revision: Revision,
            name: Text,
            source: Endpoint,
            target: Endpoint,
            node: str = "",
            points: list[list[float]] | None = None,
            color: str = "#000000",
            show_text: bool = True,
            show_tilda: bool = False,
            tilda_pos: Annotated[float, Field(strict=False, ge=0.0, le=1.0)] = 0.5,
            stroke_style: Annotated[int, Field(strict=True, ge=0, le=20)] = 0,
            start_tunnel: str = "none",
            end_tunnel: str = "none",
            alternative_text: str = "",
            text_alignment: str = "left",
            transparent_label: bool = False,
        ) -> Result:
            """Add an arrow. Endpoints are {"type":"activity"|"border"|"junction",
            "side":"left"|"right"|"top"|"bottom", "activity_id"/"junction_id":...}.

            start_tunnel/end_tunnel: "none" (default), "hard" ([]), "soft" (())
            or "simple_soft". A tunnel is only drawn where the model allows it:
            never at a junction, at a top-level border end, or on a box that has
            no decomposition of its own.

            Without explicit points the desktop Manhattan router routes it,
            honouring ICOM direction (an input-side source flows into the box).
            Returns arrow_id. One undoable step.
            """
            return await call(
                "add_arrow",
                expected_revision=expected_revision, name=name, source=source,
                target=target, node=node, points=points, color=color,
                show_text=show_text, show_tilda=show_tilda,
                tilda_pos=tilda_pos, stroke_style=stroke_style,
                start_tunnel=start_tunnel, end_tunnel=end_tunnel,
                alternative_text=alternative_text,
                text_alignment=text_alignment,
                transparent_label=transparent_label,
            )

        @server.tool(annotations=write)
        async def set_arrow(
            expected_revision: Revision,
            arrow_id: str,
            node: str = "",
            name: str = "",
            color: str = "",
            points: list[list[float]] | None = None,
            show_text: bool | None = None,
            show_tilda: bool | None = None,
            tilda_pos: Annotated[float, Field(strict=False, ge=0.0, le=1.0)] = -1.0,
            stroke_style: Annotated[int, Field(strict=True, ge=-1, le=20)] = -1,
            text_x: float = -1e9,
            text_y: float = -1e9,
            text_width: float = -1.0,
            text_height: float = -1.0,
            font_name: str = "",
            font_size: Annotated[int, Field(strict=True, ge=0, le=72)] = 0,
            font_style: str = "",
            start_tunnel: str = "",
            end_tunnel: str = "",
            alternative_text: str | None = None,
            text_alignment: str = "",
            transparent_label: bool | None = None,
        ) -> Result:
            """Edit an arrow. Omitted/empty values keep the current setting;
            explicit points replace the polyline (must stay orthogonal).

            start_tunnel/end_tunnel take "none", "hard", "soft" or
            "simple_soft"; pass them only when the brackets should change.
            Drawing them also needs the model to allow it (no junction, no
            top-level border end, no box without decomposition)."""
            return await call(
                "set_arrow",
                expected_revision=expected_revision, arrow_id=arrow_id, node=node,
                name=name, color=color, points=points, show_text=show_text,
                show_tilda=show_tilda, tilda_pos=tilda_pos,
                stroke_style=stroke_style, text_x=text_x, text_y=text_y,
                text_width=text_width, text_height=text_height,
                font_name=font_name, font_size=font_size, font_style=font_style,
                start_tunnel=start_tunnel, end_tunnel=end_tunnel,
                alternative_text=alternative_text,
                text_alignment=text_alignment,
                transparent_label=transparent_label,
            )

        @server.tool(annotations=write)
        async def move_arrow(
            expected_revision: Revision,
            arrow_id: str,
            dx: float = 0.0,
            dy: float = 0.0,
            node: str = "",
            segment: Annotated[int, Field(strict=True, ge=-1, le=1000)] = -1,
        ) -> Result:
            """Move an arrow by (dx, dy).

            segment = -1 translates the whole polyline. A segment index slides
            just that segment perpendicular to its own run (a horizontal
            segment moves vertically and vice versa), so the route stays
            orthogonal - the same rule as dragging it in the desktop.
            """
            return await call(
                "move_arrow", expected_revision=expected_revision,
                arrow_id=arrow_id, dx=dx, dy=dy, node=node, segment=segment,
            )

        @server.tool(annotations=write)
        async def move_arrow_label(
            expected_revision: Revision,
            arrow_id: str,
            dx: float = 0.0,
            dy: float = 0.0,
            node: str = "",
        ) -> Result:
            """Move an arrow's text label by (dx, dy), creating default bounds
            first when the label has none yet."""
            return await call(
                "move_arrow_label", expected_revision=expected_revision,
                arrow_id=arrow_id, dx=dx, dy=dy, node=node,
            )

        @server.tool(annotations=write)
        async def delete_arrow(expected_revision: Revision, arrow_id: str, node: str = "") -> Result:
            """Delete an arrow."""
            return await call(
                "delete_arrow",
                expected_revision=expected_revision, arrow_id=arrow_id, node=node,
            )

        @server.tool(annotations=write)
        async def detach_arrow_end(
            expected_revision: Revision,
            arrow_id: str,
            end: Literal["start", "end", "both"] = "end",
            node: str = "",
        ) -> Result:
            """Detach an arrow end from its block: it retracts a short stub and
            becomes a boundary (dangling) end on the nearest side."""
            return await call(
                "detach_arrow_end",
                expected_revision=expected_revision, arrow_id=arrow_id,
                end=end, node=node,
            )

        @server.tool(annotations=read)
        async def list_levels() -> Result:
            """Every level of the model: node index, notation, title, parent.

            Cheaper than `get_model` when all you need is the hierarchy - it
            carries no geometry, so it stays small on a big model.
            """
            return await call("list_levels")

        @server.tool(annotations=write)
        async def apply_label_style(
            expected_revision: Revision,
            node: str = "",
            transparent_label: bool | None = None,
            text_alignment: Literal["", "left", "center", "right"] = "",
            font_name: str = "",
            font_size: Annotated[int, Field(strict=True, ge=0, le=72)] = 0,
            font_style: str = "",
            color: str = "",
            stroke_style: Annotated[int, Field(strict=True, ge=-1, le=20)] = -1,
        ) -> Result:
            """Restyle every arrow on one level, as ONE undoable step.

            Only the fields you pass change; arrows already matching are
            skipped and the result reports how many were touched. Bulk
            equivalent of calling set_arrow per arrow.
            """
            return await call(
                "apply_label_style",
                expected_revision=expected_revision, node=node,
                transparent_label=transparent_label,
                text_alignment=text_alignment, font_name=font_name,
                font_size=font_size, font_style=font_style, color=color,
                stroke_style=stroke_style,
            )

        @server.tool(annotations=write)
        async def fit_boxes(expected_revision: Revision, node: str = "") -> Result:
            """Grow every box that cannot hold its name, as one undoable step."""
            return await call(
                "fit_boxes", expected_revision=expected_revision, node=node
            )

        @server.tool(annotations=write)
        async def duplicate_activity(
            expected_revision: Revision,
            activity_id: str,
            node: str = "",
            name: str = "",
            node_number: str = "",
            dx: float = 20.0,
            dy: float = 20.0,
        ) -> Result:
            """Copy a box (style, function type, notation) at an offset.

            Returns the new activity_id; one undoable step. Arrows are not
            copied - connect the clone with add_arrow.
            """
            return await call(
                "duplicate_activity",
                expected_revision=expected_revision, activity_id=activity_id,
                node=node, name=name, node_number=node_number, dx=dx, dy=dy,
            )

        @server.tool(annotations=read)
        async def get_activity(
            activity_id: str,
            node: str = "",
        ) -> Result:
            """One activity by id, without dragging in its whole diagram."""
            return await call("get_activity", activity_id=activity_id, node=node)

        @server.tool(annotations=write)
        async def break_arrow(
            expected_revision: Revision,
            arrow_id: str,
            x: float,
            y: float,
            node: str = "",
            tolerance: float = 20.0,
        ) -> Result:
            """Insert a bend in an arrow near (x, y) - the desktop's Ctrl+drag.

            The point is projected onto the nearest run, so the polyline stays
            orthogonal; one undoable step.
            """
            return await call(
                "break_arrow",
                expected_revision=expected_revision, arrow_id=arrow_id,
                x=x, y=y, node=node, tolerance=tolerance,
            )

        @server.tool(annotations=write)
        async def move_activities(
            expected_revision: Revision,
            activity_ids: list[str],
            dx: float = 0.0,
            dy: float = 0.0,
            node: str = "",
        ) -> Result:
            """Move several boxes by the same offset, as ONE undoable step."""
            return await call(
                "move_activities",
                expected_revision=expected_revision,
                activity_ids=activity_ids, dx=dx, dy=dy, node=node,
            )

        @server.tool(annotations=write)
        async def rename_stream(
            expected_revision: Revision,
            old: str,
            new: str,
            node: str = "",
        ) -> Result:
            """Rename every arrow that carries a stream name, in one step.

            Matches on the stream name or the label text, so renaming a stream
            once keeps all of its branches consistent - the bulk equivalent of
            set_arrow per arrow.
            """
            return await call(
                "rename_stream",
                expected_revision=expected_revision, old=old, new=new, node=node,
            )

        @server.tool(annotations=read)
        async def list_owners() -> Result:
            """The model's owner list (Ramus' "Manpower" qualifier).

            Values are element ids, which `set_activity {owner_id}` accepts.
            Empty for a model created from scratch - owners come from files.
            """
            return await call("list_owners")

        @server.tool(annotations=write)
        async def undecompose_activity(
            expected_revision: Revision,
            activity_id: str,
            node: str = "",
        ) -> Result:
            """Remove an activity's decomposition, keeping the box itself.

            The level and everything on it is discarded from the model; one
            undoable step restores both.
            """
            return await call(
                "undecompose_activity",
                expected_revision=expected_revision,
                activity_id=activity_id, node=node,
            )

        @server.tool(annotations=write)
        async def set_level_type(
            expected_revision: Revision,
            node: str,
            level_type: Literal["idef0", "dfd", "dfds"],
        ) -> Result:
            """Change the notation of a level: IDEF0, DFD or DFDS.

            The notation belongs to the decomposed function (Ramus stores it
            per function), so it is set there too; the root level carries its
            own. One undoable step. On a DFD level processes are drawn as
            ellipses, arrows meet the arc, and FIPS 183 / ICOM rules do not
            apply.
            """
            return await call(
                "set_level_type",
                expected_revision=expected_revision, node=node,
                level_type=level_type,
            )

        @server.tool(annotations=write)
        async def decompose_activity(
            expected_revision: Revision,
            activity_id: str,
            node: str = "",
            title: str = "",
            decomposition_type: str = "",
        ) -> Result:
            """Create a child diagram for an activity, transferring its
            boundary arrows as 30px stubs. Returns the child node index."""
            return await call(
                "decompose_activity",
                expected_revision=expected_revision, activity_id=activity_id,
                node=node, title=title, decomposition_type=decomposition_type,
            )

        @server.tool(annotations=write)
        async def set_view(
            expected_revision: Revision,
            node: str = "",
            select: str = "",
            zoom: float = -1.0,
            pan_x: float = -1e9,
            pan_y: float = -1e9,
            fit: bool = False,
        ) -> Result:
            """Drive the desktop view: open a level, select an element, zoom,
            pan or fit. View changes are not undoable and do not dirty the file."""
            return await call(
                "set_view",
                expected_revision=expected_revision, node=node, select=select,
                zoom=zoom, pan_x=pan_x, pan_y=pan_y, fit=fit,
            )

        @server.tool(annotations=write)
        async def undo(expected_revision: Revision) -> Result:
            """Undo the last document action, including human edits made in the
            desktop. Check undo_label in get_model first."""
            return await call("undo", expected_revision=expected_revision)

        @server.tool(annotations=write)
        async def redo(expected_revision: Revision) -> Result:
            """Redo the next document action. Check redo_label first."""
            return await call("redo", expected_revision=expected_revision)

    # ---------------------------- resources ----------------------------

    @server.resource(
        "ramus://guide",
        name="guide",
        description="IDEF0 conventions, coordinates and tool recipes.",
        mime_type="text/markdown",
    )
    async def guide_resource() -> str:
        return guide.GUIDE

    @server.resource(
        "ramus://model",
        name="model",
        description="Live IDEF0 model snapshot (same payload as get_model).",
        mime_type="application/json",
    )
    async def model_resource() -> str:
        import json

        return json.dumps(await call("get_model"))

    @server.resource(
        "ramus://model/svg",
        name="model-svg",
        description="Live SVG render of the active diagram level.",
        mime_type="image/svg+xml",
    )
    async def svg_resource() -> str:
        result = await call("render_svg", node="", width=1100, height=800)
        return str(result.get("svg", ""))

    # ---------------------------- prompt ----------------------------

    @server.prompt(name="model-review", description="Review the open IDEF0 model for FIPS 183 / ICOM problems.")
    async def model_review() -> str:
        return (
            "Call get_model, then validate. Summarise: activity counts per level, "
            "boxes missing a Control (top) or Output (right) arrow, ICOM balance "
            "mismatches between parent and child levels, and any dangling arrow "
            "ends. Propose concrete fixes as tool calls; do not invent element ids."
        )

    app = server.streamable_http_app(
        stateless_http=True, json_response=True, max_request_body_size=MAX_BODY
    )
    return LocalAccess(app, token, port)


class LocalAccess:
    """Loopback-only host, no browser origins, bearer auth, bounded bodies."""

    def __init__(self, app: Any, token: str, port: int) -> None:
        self.app = app
        self.authorization = f"Bearer {token}".encode("ascii")
        self.hosts = {
            f"127.0.0.1:{port}".encode(),
            f"localhost:{port}".encode(),
        }

    async def __call__(self, scope: Any, receive: Any, send: Any) -> Any:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = scope["headers"]
        hosts = [v for k, v in headers if k == b"host"]
        auth = [v for k, v in headers if k == b"authorization"]
        if len(hosts) != 1 or hosts[0] not in self.hosts:
            return await PlainTextResponse("Invalid Host", status_code=421)(
                scope, receive, send
            )
        if any(k == b"origin" for k, _v in headers):
            return await PlainTextResponse(
                "Browser origins are not supported", status_code=403
            )(scope, receive, send)
        if len(auth) != 1 or not secrets.compare_digest(auth[0], self.authorization):
            return await PlainTextResponse(
                "Unauthorized",
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )(scope, receive, send)

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > MAX_BODY:
                return await PlainTextResponse(
                    "Request too large", status_code=413
                )(scope, receive, send)
            if not message.get("more_body", False):
                break
        delivered = False

        async def bounded_receive() -> dict[str, Any]:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {
                    "type": "http.request",
                    "body": bytes(body),
                    "more_body": False,
                }
            return await receive()

        await self.app(scope, bounded_receive, send)


