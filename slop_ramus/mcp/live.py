"""Live MCP server bound to the running editor.

Every document read/write is queued onto the Qt thread (the HTTP thread never
touches a Diagram). This is what makes the MCP tools *real-time*: an edit from
the model appears in the open desktop window immediately, and a human edit in
the window bumps the revision the model must present on its next mutation.

Design (mirrors the gantt-desktop reference):
  * ``requested`` Signal with a QueuedConnection marshals calls onto the GUI
    thread; the async side awaits a ``concurrent.futures.Future``.
  * ``revision`` increments on every document change (editor.modelChanged).
    Every mutation must echo the revision it read - stale requests are
    rejected, so two clients cannot clobber each other.
  * ``generation`` revokes in-flight work when the server is stopped.
  * A busy guard refuses mutations while the desktop is being edited
    modally or the mouse is held down.
  * ``wait_for_change`` long-polls the revision on the async side (never
    blocking Qt), which is the real-time change feed.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import threading
import weakref
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from slop_ramus.core.decomposition import PART_SPACE, decompose_activity
from slop_ramus.core.enums import (
    ConnectionType,
    DiagramType,
    FunctionStatus,
    FunctionType,
    PortSide,
    TunnelType,
)
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port
from slop_ramus.core.router import route_arrow
from slop_ramus.core.tunnels import effective_tunnel_type
from slop_ramus.render import sheet_metrics

if TYPE_CHECKING:
    from slop_ramus.editor import EditorWindow

REQUEST_TIMEOUT = 15.0
ACTIVITY_FIELDS = (
    "name",
    "node_number",
    "background_color",
    "foreground_color",
    "font_name",
    "font_size",
    "font_style",
    "function_type",
    "decomposition_type",
    "status",
    "owner_id",
)
ARROW_FIELDS = (
    "text",
    "stream_name",
    "show_text",
    "show_tilda",
    "tilda_pos",
    "start_tunnel",
    "end_tunnel",
    "color",
    "stroke_style",
    "text_bounds",
    "font_name",
    "font_size",
    "font_style",
    "alternative_text",
    "text_alignment",
    "transparent_label",
)


def _slide_points(
    points: list[Point], index: int, dx: float, dy: float
) -> list[Point]:
    """Shift segment `index` perpendicular to its own run.

    Mirrors the desktop's shaft slide: a horizontal segment moves only
    vertically and a vertical one only horizontally, so the polyline stays
    orthogonal. An out-of-range index returns the points untouched.
    """
    from slop_ramus.core.router import prune_collinear_points

    if not 0 <= index <= len(points) - 2:
        return list(points)
    a, b = points[index], points[index + 1]
    moved = [Point(p.x, p.y) for p in points]
    if abs(a.y - b.y) <= 1e-6:  # horizontal run: move vertically
        moved[index] = Point(a.x, a.y + dy)
        moved[index + 1] = Point(b.x, b.y + dy)
    elif abs(a.x - b.x) <= 1e-6:  # vertical run: move horizontally
        moved[index] = Point(a.x + dx, a.y)
        moved[index + 1] = Point(b.x + dx, b.y)
    else:
        return list(points)
    return prune_collinear_points(moved)


def _pretty(command_name: str) -> str:
    """'AddBoxCommand' -> 'Add box'."""
    stem = command_name.removesuffix("Command")
    out: list[str] = []
    for i, ch in enumerate(stem):
        if ch.isupper() and i:
            out.append(" ")
        out.append(ch)
    text = "".join(out)
    return text[0].upper() + text[1:].lower() if text else "Edit"


def _composite(commands: list[Any]) -> Any:
    """Wrap several commands into one undo step (defined inside the editor
    module to reuse its GUICommand base without a circular import)."""
    from slop_ramus.editor import CompositeCommand

    return CompositeCommand(commands)


class LiveMcpServer(QObject):
    """Opt-in loopback MCP server for the open editor document."""

    changed = Signal()
    requested = Signal(str, dict, int, object)

    def __init__(self, editor: EditorWindow) -> None:
        super().__init__(editor)
        self._editor = weakref.ref(editor)
        self._generation = 0
        self._revision = 0
        self._enabled = False
        self._server: Any = None
        self._thread: threading.Thread | None = None
        self._failure = ""
        self.allow_writes = False
        self.token = ""
        self.url = ""
        self.status = "Disabled"
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._poll)
        self.requested.connect(self._dispatch, Qt.ConnectionType.QueuedConnection)
        editor.modelChanged.connect(self._bump_revision)

    # -- state ---------------------------------------------------------

    @property
    def active(self) -> bool:
        return self._enabled

    @property
    def running(self) -> bool:
        return self.active and self._server is not None

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def label(self) -> str:
        if not self._enabled:
            return ""
        return "MCP · " + ("read/write" if self.allow_writes else "read-only")

    @property
    def token_is_persistent(self) -> bool:
        """True when the token will be reused on the next launch."""
        from slop_ramus.mcp import settings as mcp_settings

        return mcp_settings.token_is_persistent()

    @property
    def settings_path(self) -> str:
        from slop_ramus.mcp import settings as mcp_settings

        return str(mcp_settings.settings_path())

    def rotate_token(self) -> str:
        """Issue a new persistent token (old client configs stop working)."""
        from slop_ramus.mcp import settings as mcp_settings

        token = mcp_settings.rotate_token()
        if self.running:
            # Restart so the running app enforces the new token.
            allow = self.allow_writes
            port = int(self.url.rsplit(":", 1)[-1].split("/")[0]) if self.url else 0
            self.stop()
            self.start(port, allow)
        return token

    def configuration(self) -> str:
        """Copy-pastable client entry for the current enable."""
        if not self.running:
            return ""
        return json.dumps(
            {
                "mcpServers": {
                    "ramus": {
                        "type": "http",
                        "url": self.url,
                        "headers": {"Authorization": f"Bearer {self.token}"},
                    }
                }
            },
            indent=2,
        )

    @Slot()
    def _bump_revision(self) -> None:
        self._revision += 1
        self.changed.emit()

    # -- lifecycle -----------------------------------------------------

    def start(self, port: int = 0, allow_writes: bool = False) -> None:
        if self._thread is not None:
            raise ValueError("Stop the running MCP server first.")
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Port must be an integer 0..65535.")
        import uvicorn

        from slop_ramus.mcp import settings as mcp_settings
        from slop_ramus.mcp.transport import build_app

        try:
            sock = socket.create_server(("127.0.0.1", port), backlog=16)
        except OSError as error:
            raise ValueError(
                f"Cannot listen on 127.0.0.1:{port} ({error}). "
                "Free the port or pick another one - the port is remembered, "
                "so changing it once keeps an agent's URL stable."
            ) from error
        try:
            sock.setblocking(False)
            bound = sock.getsockname()[1]
            # A CONSTANT token: persisted on first use so an agent's client
            # configuration keeps working across restarts. RAMUS_MCP_TOKEN
            # overrides it; rotate_token() issues a new one on demand.
            token = mcp_settings.resolve_token()
            mcp_settings.remember_port(bound, allow_writes)
            generation = self._generation + 1
            app = build_app(self.request, generation, token, bound, allow_writes)
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    log_config=None,
                    log_level="warning",
                    access_log=False,
                    ws="none",
                    limit_concurrency=16,
                    timeout_keep_alive=2,
                    timeout_graceful_shutdown=1,
                )
            )
        except Exception:
            sock.close()
            raise
        self._generation = generation
        self._enabled, self.allow_writes = True, allow_writes
        self.token, self.url = token, f"http://127.0.0.1:{bound}/mcp"
        self.status, self._failure = "Starting…", ""
        self._server = server

        def serve() -> None:
            try:
                server.run(sockets=[sock])
            except (OSError, RuntimeError, ValueError, SystemExit) as error:
                self._failure = str(error)
            finally:
                sock.close()

        self._thread = threading.Thread(target=serve, name="ramus-mcp", daemon=True)
        self._thread.start()
        self._timer.start()
        self.changed.emit()

    def start_from_settings(self) -> None:
        """Start using the persisted port and access mode (autostart path)."""
        from slop_ramus.mcp import settings as mcp_settings

        current = mcp_settings.load()
        self.start(mcp_settings.resolve_port(current), current.allow_writes)

    @Slot()
    def _poll(self) -> None:
        if self._thread is not None and not self._thread.is_alive():
            failure = self._failure
            self.stop()
            if failure:
                self.status = "MCP error: " + failure
                self.changed.emit()
        elif self.running and self.status == "Starting…":
            self.status = "On · " + (
                "read/write" if self.allow_writes else "read-only"
            )
            self.changed.emit()

    @Slot()
    def stop(self) -> None:
        # Revoke queued work before waiting for HTTP shutdown; never pump Qt.
        self._enabled = False
        self._generation += 1
        self.token = self.url = ""
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=2)
            if self._thread.is_alive():
                self.status = "Stopping…"
                self.changed.emit()
                return
        self._thread = self._server = None
        self._timer.stop()
        self.status = "Disabled"
        self.changed.emit()

    # -- async side (HTTP thread) --------------------------------------

    async def request(self, operation: str, arguments: dict, generation: int) -> dict:
        if operation == "wait_for_change":
            return await self._wait_for_change(arguments)
        future: Future = Future()
        self.requested.emit(operation, arguments, generation, future)
        try:
            return await asyncio.wait_for(
                asyncio.wrap_future(future), timeout=REQUEST_TIMEOUT
            )
        except TimeoutError as error:
            raise ValueError(
                "Desktop request timed out. Re-read the model; do not blindly retry a mutation."
            ) from error

    async def _wait_for_change(self, arguments: dict) -> dict:
        """Long-poll the revision: the real-time change feed."""
        since = int(arguments["since_revision"])
        timeout = int(arguments.get("timeout_ms", 20000)) / 1000.0
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            current = self._revision
            if current != since or not self._enabled:
                return {"revision": current, "changed": current != since}
            if asyncio.get_running_loop().time() >= deadline:
                return {"revision": current, "changed": False}
            await asyncio.sleep(0.1)

    # -- Qt side (GUI thread) ------------------------------------------

    def _busy(self) -> str:
        """Reason the desktop cannot accept a mutation right now, else ''."""
        if QApplication.activeModalWidget() is not None:
            return "A desktop dialog is open. Close it before making MCP changes."
        if QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return "The mouse is held down in the desktop. Finish the drag first."
        return ""

    @Slot(str, dict, int, object)
    def _dispatch(
        self, operation: str, arguments: dict, generation: int, future: Future
    ) -> None:
        if not future.set_running_or_notify_cancel():
            return
        try:
            if not self._enabled or generation != self._generation:
                raise ValueError(
                    "MCP access was revoked. Reconnect with the current configuration."
                )
            editor = self._editor()
            if editor is None:
                raise ValueError("The editor is closed.")
            if operation in {
                "get_model",
                "list_levels",
                "list_owners",
                "get_activity",
                "get_diagram",
                "get_selection",
                "find",
                "validate",
                "render_svg",
                "export_diagram",
                "export_model",
                "find_overlaps",
            }:
                future.set_result(self._read(editor, operation, arguments))
                return
            if not self.allow_writes:
                raise ValueError("Read-only MCP access.")
            expected = arguments.pop("expected_revision", None)
            if expected != self._revision:
                raise ValueError(
                    "Stale revision. Call get_model and pass its revision."
                )
            busy = self._busy()
            if busy:
                raise ValueError(busy)
            future.set_result(self._write(editor, operation, arguments))
        except Exception as error:  # noqa: BLE001 - forward across the Qt/async boundary
            future.set_exception(error)

    # -- serialisation -------------------------------------------------

    @staticmethod
    def _bounds(b: FRectangle) -> dict[str, float]:
        return {"x": b.x, "y": b.y, "width": b.width, "height": b.height}

    @staticmethod
    def _port(port: Port) -> dict[str, Any]:
        data: dict[str, Any] = {
            "type": {
                ConnectionType.BORDER: "border",
                ConnectionType.FUNCTION: "activity",
                ConnectionType.SPOT: "junction",
            }[port.connection_type],
            "side": port.side.name.lower(),
        }
        if port.activity_id:
            data["activity_id"] = port.activity_id
        if port.crosspoint_id:
            data["junction_id"] = port.crosspoint_id
        # The stored sector-border value. Real files store "hard" (0) for the
        # ordinary case, so this is not what is drawn - see tunnel_drawn.
        data["tunnel"] = port.tunnel_type.name.lower()
        return data

    def _activity(self, box: ActivityBox) -> dict[str, Any]:
        return {
            "id": box.id,
            "name": box.name,
            "node_number": box.node_number,
            "bounds": self._bounds(box.bounds),
            "background_color": box.background_color,
            "foreground_color": box.foreground_color,
            "font_name": box.font_name,
            "font_size": box.font_size,
            "font_style": box.font_style,
            "status": box.status,
            "owner_id": box.owner_id,
            # Ramus F_TYPE: "process" for an ordinary box, "external_reference"
            # or "data_store" for the rows that are never decomposed.
            "function_type": box.function_type.name.lower(),
            "decomposition_id": box.decomposition_id,
            "decomposition_type": box.decomposition_type.name.lower(),
        }

    def _arrow(self, diag: Any, seg: ArrowSegment) -> dict[str, Any]:
        start = self._port(seg.start_port)
        end = self._port(seg.end_port)
        # What the renderer actually draws for each end, given the topology.
        start["tunnel_drawn"] = effective_tunnel_type(diag, seg, True).name.lower()
        end["tunnel_drawn"] = effective_tunnel_type(diag, seg, False).name.lower()
        return {
            "id": seg.id,
            "name": seg.text or seg.stream_name,
            "stream_id": seg.stream_id,
            "color": seg.color,
            "stroke_style": seg.stroke_style,
            "points": [[p.x, p.y] for p in seg.points],
            "start": start,
            "end": end,
            "show_text": seg.show_text,
            "show_tilda": seg.show_tilda,
            "tilda_pos": seg.tilda_pos,
            "text_bounds": (
                self._bounds(seg.text_bounds) if seg.text_bounds else None
            ),
            "font_name": seg.font_name,
            "font_size": seg.font_size,
            "font_style": seg.font_style,
            "alternative_text": seg.alternative_text,
            "text_alignment": seg.text_alignment,
            "transparent_label": seg.transparent_label,
        }

    def _diagram(self, diag: Any) -> dict[str, Any]:
        return {
            "id": diag.id,
            "title": diag.title,
            "decomposition_type": diag.decomposition_type.name.lower(),
            "node_index": diag.node_index,
            "parent_activity_id": diag.parent_activity_id,
            "width": diag.width,
            "height": diag.height,
            "activities": [self._activity(a) for a in diag.activities],
            "arrows": [self._arrow(diag, s) for s in diag.segments],
            "crosspoints": [
                {"id": c.id, "type": c.type.name.lower(), "is_dlevel": c.is_dlevel}
                for c in diag.crosspoints
            ],
        }

    def _hierarchy(self, diag: Any) -> list[dict[str, Any]]:
        out = [self._diagram(diag)]
        for child in diag.child_diagrams:
            out.extend(self._hierarchy(child))
        return out

    def _resolve(self, editor: EditorWindow, node: str) -> Any:
        """Diagram by node index (A0/A-0/A1) or id; '' = active level."""
        if not node:
            return editor.active_diagram()
        root = editor._root
        found = root.find_diagram_by_node(node)
        if found is not None:
            return found
        found = root.find_diagram(node)
        if found is None:
            raise ValueError(f"Unknown diagram {node!r}.")
        return found

    @staticmethod
    def _undo_label(editor: EditorWindow, which: str) -> str:
        stack = editor.undo_stack
        cmds = stack._undo_stack if which == "undo" else stack._redo_stack
        if not cmds:
            return ""
        return _pretty(type(cmds[-1]).__name__)

    def _read(self, editor: EditorWindow, operation: str, args: dict) -> dict:
        from slop_ramus.core.balance import validate_icom_balance

        if operation == "get_model":
            from slop_ramus.mcp.guide import GUIDE

            return {
                # A pointer, not the text: keeps the snapshot small while
                # telling an agent that just called the obvious tool that
                # conventions exist.
                "guide": "call get_guide for IDEF0 conventions and tool recipes",
                "guide_chars": len(GUIDE),
                "revision": self._revision,
                "dirty": editor._dirty,
                "allow_writes": self.allow_writes,
                "undo_available": editor.undo_stack.can_undo,
                "redo_available": editor.undo_stack.can_redo,
                "undo_label": self._undo_label(editor, "undo"),
                "redo_label": self._undo_label(editor, "redo"),
                "view": {
                    "active_node": editor.active_diagram().node_index,
                    "zoom": editor._zoom,
                    "pan": {"x": editor._pan_x, "y": editor._pan_y},
                    "selection": editor.selected_id(),
                },
                "diagrams": self._hierarchy(editor._root),
            }

        if operation == "get_activity":
            activity_id = str(args.get("activity_id", ""))
            node = str(args.get("node", ""))
            for d in ([self._resolve(editor, node)] if node else editor._root.all_diagrams()):
                box = d.find_activity(activity_id)
                if box is not None:
                    return {"node": d.node_index, "activity": self._activity(box)}
            raise ValueError(f"Unknown activity {activity_id!r}.")

        if operation == "list_owners":
            # The owner list is a model qualifier (Ramus calls it Manpower).
            # Discover it from the ids the owner table references, so no
            # qualifier number is hardcoded.
            archive = getattr(editor, "_rsf_archive", None)
            owners: list[dict[str, Any]] = []
            if archive is not None:
                elements = archive.get_table("data/elements.xml")
                owner_rows = archive.get_table(
                    "data/IDEF0/attribute_function_ouners.xml"
                )
                quals = archive.get_table("data/qualifiers.xml")
                if elements is not None:
                    referenced = {
                        str(r.get("OUNER_ID"))
                        for r in (owner_rows.rows if owner_rows else [])
                    }
                    qual_ids = {
                        str(r.get("QUALIFIER_ID"))
                        for r in elements.rows
                        if str(r.get("ELEMENT_ID")) in referenced
                    }
                    if not qual_ids and quals is not None:
                        qual_ids = {
                            str(r.get("QUALIFIER_ID"))
                            for r in quals.rows
                            if str(r.get("QUALIFIER_NAME"))
                            in ("Manpower", "F_OUNERS", "Owners")
                        }
                    owners = [
                        {
                            "id": str(r["ELEMENT_ID"]),
                            "name": str(r.get("ELEMENT_NAME") or ""),
                        }
                        for r in elements.rows
                        if str(r.get("QUALIFIER_ID")) in qual_ids
                    ]
            return {"owners": owners, "count": len(owners)}

        if operation == "list_levels":
            levels = []
            for d in editor._root.all_diagrams():
                levels.append({
                    "node": d.node_index,
                    "type": d.decomposition_type.name.lower(),
                    "title": d.title,
                    "parent_activity_id": d.parent_activity_id,
                    "activities": len(d.activities),
                    "arrows": len(d.segments),
                })
            return {"levels": levels, "count": len(levels)}

        if operation == "get_diagram":
            return self._diagram(self._resolve(editor, str(args.get("node", ""))))

        if operation == "get_selection":
            sel = editor.selected_id()
            if sel is None:
                return {"selection": None}
            diag = editor.active_diagram()
            box = diag.find_activity(sel)
            if box is not None:
                return {"selection": self._activity(box), "node": diag.node_index}
            seg = diag.find_segment(sel)
            if seg is not None:
                return {"selection": self._arrow(diag, seg), "node": diag.node_index}
            return {"selection": None}

        if operation == "find":
            query = str(args["query"]).lower()
            limit = int(args.get("limit", 50))
            hits: list[dict[str, Any]] = []
            for diag in editor._root.all_diagrams():
                for box in diag.activities:
                    if query in box.name.lower():
                        hits.append(
                            {"kind": "activity", "node": diag.node_index,
                             "id": box.id, "name": box.name}
                        )
                for seg in diag.segments:
                    label = seg.text or seg.stream_name
                    if query in label.lower():
                        hits.append(
                            {"kind": "arrow", "node": diag.node_index,
                             "id": seg.id, "name": label}
                        )
                if len(hits) >= limit:
                    break
            return {"query": args["query"], "matches": hits[:limit]}

        if operation == "validate":
            from slop_ramus.editor import DiagnosticEngine

            node = str(args.get("node", ""))
            targets = (
                [self._resolve(editor, node)] if node else editor._root.all_diagrams()
            )
            reports = []
            for diag in targets:
                parent = None
                for candidate in editor._root.all_diagrams():
                    if diag.parent_activity_id and candidate.find_activity(
                        str(diag.parent_activity_id)
                    ):
                        parent = candidate
                report = DiagnosticEngine.validate(diag, parent)
                entry: dict[str, Any] = {
                    "node": diag.node_index,
                    "valid": report.is_valid,
                    "issues": report.issues,
                }
                if parent is not None and diag.decomposition_type is DiagramType.IDEF0:
                    entry["icom_balance"] = validate_icom_balance(
                        parent, diag, parent_activity_id=diag.parent_activity_id
                    ).to_dict()
                reports.append(entry)
            return {"reports": reports}

        if operation == "render_svg":
            from slop_ramus.editor import diagram_to_doc

            diag = self._resolve(editor, str(args.get("node", "")))
            width = float(args.get("width", 1100))
            height = float(args.get("height", 800))
            svg = self._render_svg(
                diagram_to_doc(diag), diag.width, diag.height, width, height
            )
            return {"node": diag.node_index, "svg": svg}

        if operation == "export_diagram":
            from slop_ramus.editor import diagram_to_doc

            fmt = str(args.get("format", "svg")).lower()
            if fmt not in ("svg", "png"):
                raise ValueError("export_diagram format must be 'svg' or 'png'.")
            diag = self._resolve(editor, str(args.get("node", "")))
            width = float(args.get("width", 1100))
            height = float(args.get("height", 800))
            doc = diagram_to_doc(diag)
            result: dict[str, Any] = {
                "node": diag.node_index,
                "format": fmt,
                "width": int(width),
                "height": int(height),
            }
            if fmt == "svg":
                result["svg"] = self._render_svg(
                    doc, diag.width, diag.height, width, height
                )
            else:
                import base64

                data = self._render_png(
                    doc, diag.width, diag.height, width, height
                )
                result["png_base64"] = base64.b64encode(data).decode("ascii")
                result["bytes"] = len(data)
            path = str(args.get("path", "") or "")
            if path:
                # A caller-supplied destination is written only inside the
                # caller's directory; the tool never invents a path.
                target = Path(path).expanduser()
                target.parent.mkdir(parents=True, exist_ok=True)
                if fmt == "svg":
                    target.write_text(result["svg"], encoding="utf-8")
                else:
                    target.write_bytes(
                        __import__("base64").b64decode(result["png_base64"])
                    )
                result["path"] = str(target)
            return result

        if operation == "export_model":
            from slop_ramus.editor import diagram_to_doc
            from slop_ramus.persistence import save_json, save_rsf

            fmt = str(args.get("format", "rsf")).lower()
            path = str(args.get("path", "") or "")
            if not path:
                raise ValueError(
                    "export_model needs an explicit 'path' to write to."
                )
            target = Path(path).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            if fmt in ("rsf", "ramus"):
                save_rsf(
                    editor._root, target, original_archive=editor._rsf_archive
                )
            elif fmt in ("idef0", "idef0_json", "json"):
                save_json(editor._root, target)
            elif fmt in ("doc", "doc_json"):
                doc = diagram_to_doc(editor.active_diagram())
                target.write_text(
                    json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8"
                )
            else:
                raise ValueError(
                    "export_model format must be rsf, idef0 or doc."
                )
            return {
                "format": fmt,
                "path": str(target),
                "bytes": target.stat().st_size,
                "diagrams": len(editor._root.all_diagrams()),
            }

        if operation == "find_overlaps":
            from slop_ramus.core.overlaps import find_overlaps

            node = str(args.get("node", ""))
            targets = (
                [self._resolve(editor, node)] if node else editor._root.all_diagrams()
            )
            reports = [
                find_overlaps(diag).to_dict() for diag in targets
            ]
            dirty = [r for r in reports if not r["clean"]]
            return {
                "clean": not dirty,
                "checked_levels": [r["node"] for r in reports],
                "problem_levels": len(dirty),
                "reports": dirty,
            }

        raise ValueError(f"Unknown MCP read operation {operation!r}.")

    @staticmethod
    def _render_svg(doc: dict, w: float, h: float, out_w: float, out_h: float) -> str:
        """Render a sheet to SVG text via offscreen Qt."""
        import os
        import tempfile

        from PySide6.QtCore import QRectF, QSize
        from PySide6.QtGui import QGuiApplication, QPainter
        from PySide6.QtSvg import QSvgGenerator

        from slop_ramus.render import paint_sheet

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        if QGuiApplication.instance() is None:
            QGuiApplication([])
        handle, path = tempfile.mkstemp(suffix=".svg")
        os.close(handle)
        try:
            gen = QSvgGenerator()
            gen.setFileName(path)
            gen.setSize(QSize(int(out_w), int(out_h)))
            gen.setViewBox(QRectF(0.0, 0.0, out_w, out_h))
            gen.setTitle(str(doc.get("model_name", "IDEF0 Diagram")))
            painter = QPainter(gen)
            try:
                painter.scale(out_w / w, out_h / h)
                paint_sheet(painter, doc, w, h)
            finally:
                painter.end()
            with open(path, encoding="utf-8") as handle_in:
                return handle_in.read()
        finally:
            with contextlib.suppress(OSError):
                os.unlink(path)

    @staticmethod
    def _render_png(doc: dict, w: float, h: float, out_w: float, out_h: float) -> bytes:
        """Render a sheet to PNG bytes via offscreen Qt."""
        import os

        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QGuiApplication, QImage, QPainter

        from slop_ramus.render import paint_sheet

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        if QGuiApplication.instance() is None:
            QGuiApplication([])
        image = QImage(int(out_w), int(out_h), QImage.Format.Format_ARGB32)
        image.fill(0xFFFFFFFF)
        painter = QPainter(image)
        try:
            painter.scale(out_w / w, out_h / h)
            paint_sheet(painter, doc, w, h)
        finally:
            painter.end()
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        # PySide6 stubs declare `format: bytes`, but this runtime build
        # rejects bytes and accepts str (same quirk as the sheet exporter).
        image.save(buffer, "PNG")  # type: ignore[arg-type]
        return bytes(buffer.data().data())

    # -- mutations ------------------------------------------------------

    def _side(self, value: Any, default: PortSide = PortSide.LEFT) -> PortSide:
        try:
            return PortSide.from_str(str(value))
        except ValueError:
            return default

    def _port_and_point(
        self, diag: Any, ep: dict
    ) -> tuple[Port, Point | None, ActivityBox | None]:
        kind = str(ep.get("type", "")).lower()
        side = self._side(ep.get("side"))
        if kind == "activity" or ("activity_id" in ep and kind != "border"):
            box = diag.find_activity(str(ep.get("activity_id", "")))
            if box is None:
                raise ValueError(f"Unknown activity {ep.get('activity_id')!r}.")
            from slop_ramus.editor import compute_port_hotspots

            return (
                Port(side=side, connection_type=ConnectionType.FUNCTION,
                     activity_id=box.id),
                compute_port_hotspots(box.bounds)[side],
                box,
            )
        if kind == "junction":
            cp_id = str(ep.get("junction_id", ""))
            if diag.find_crosspoint(cp_id) is None:
                raise ValueError(f"Unknown junction {cp_id!r}.")
            return (
                Port(side=side, connection_type=ConnectionType.SPOT,
                     crosspoint_id=cp_id),
                None,
                None,
            )
        return Port(side=side, connection_type=ConnectionType.BORDER), None, None

    @staticmethod
    def _unique_id(editor: EditorWindow, diag: Any, prefix: str) -> str:
        """Next id that does not collide with an existing element.

        The editor's counter only tracks ids it allocated itself, so a client
        may add to a document whose ids came from elsewhere (a loaded RSF, or
        a diagram built programmatically). Bumping until unique keeps every
        add safe.
        """
        while True:
            candidate = f"{prefix}{editor.next_id()}"
            if prefix.startswith("s") and not prefix.startswith("st"):
                exists = diag.find_segment(candidate) is not None
            elif not prefix.startswith("st"):
                exists = diag.find_activity(candidate) is not None
            else:
                exists = any(s.stream_id == candidate for s in diag.segments)
            if not exists:
                return candidate

    def _border_pt(self, diag: Any, side: PortSide, ref: Point) -> Point:
        client_h = sheet_metrics(diag.width, diag.height).client_h
        if side == PortSide.LEFT:
            return Point(PART_SPACE, ref.y)
        if side == PortSide.RIGHT:
            return Point(diag.width - PART_SPACE, ref.y)
        if side == PortSide.TOP:
            return Point(ref.x, PART_SPACE)
        return Point(ref.x, client_h - PART_SPACE)

    def _write(self, editor: EditorWindow, operation: str, args: dict) -> dict:
        from slop_ramus.editor import (
            ActivityPropertiesCommand,
            AddArrowCommand,
            AddBoxCommand,
            ArrowPointsCommand,
            ArrowPropertiesCommand,
            DecomposeCommand,
            DeleteActivityCommand,
            DeleteArrowCommand,
            DetachEndpointCommand,
            LabelBoundsCommand,
            MoveBoxCommand,
            ResizeBoxCommand,
        )

        diag = self._resolve(editor, str(args.get("node", "")))
        result: dict[str, Any] = {"revision": None}

        if operation == "add_activity":
            if float(args.get("x", -1.0)) < 0 or float(args.get("y", -1.0)) < 0:
                from slop_ramus.editor import (
                    STAIR_BOX_H,
                    STAIR_BOX_W,
                    STAIR_DX,
                    STAIR_DY,
                    STAIR_X0,
                    STAIR_Y0,
                )

                n = len(diag.activities)
                bounds = FRectangle(
                    STAIR_X0 + n * STAIR_DX,
                    STAIR_Y0 + n * STAIR_DY,
                    STAIR_BOX_W,
                    STAIR_BOX_H,
                )
            else:
                bounds = FRectangle(
                    float(args["x"]), float(args["y"]),
                    float(args.get("width", 120.0)),
                    float(args.get("height", 60.0)),
                )
            new_id = self._unique_id(editor, diag, "a")
            box = ActivityBox(
                id=new_id,
                node_number=str(args.get("node_number") or f"A{len(diag.activities) + 1}"),
                name=str(args["name"]),
                bounds=bounds,
                background_color=str(args.get("background_color", "#FFFFFF")),
                foreground_color=str(args.get("foreground_color", "#000000")),
                font_name=str(args.get("font_name", "Arial")),
                font_size=int(args.get("font_size", 9)),
                font_style=str(args.get("font_style", "plain")),
                function_type=FunctionType.from_str(
                    args.get("function_type", FunctionType.PROCESS)
                ),
                decomposition_type=DiagramType.from_str(
                    str(args.get("decomposition_type", "idef0"))
                ),
            )
            editor.push_command(AddBoxCommand(diag, box))
            result["activity_id"] = new_id
            result["bounds"] = self._bounds(box.bounds)

        elif operation == "set_activity":
            box = diag.find_activity(str(args["activity_id"]))
            if box is None:
                raise ValueError(f"Unknown activity {args['activity_id']!r}.")
            old = {f: getattr(box, f) for f in ACTIVITY_FIELDS}
            new = dict(old)
            for field in ACTIVITY_FIELDS:
                if field in ("function_type", "decomposition_type", "status"):
                    continue
                value = args.get(field)
                if value in (None, "", -1, 0) and field != "name":
                    continue
                if value in (None, ""):
                    continue
                new[field] = value
            if args.get("function_type") not in (None, ""):
                new["function_type"] = FunctionType.from_str(
                    args["function_type"]
                )
            if args.get("decomposition_type") not in (None, ""):
                new["decomposition_type"] = DiagramType.from_str(
                    args["decomposition_type"]
                )
            if args.get("status") not in (None, ""):
                new["status"] = FunctionStatus.from_str(args["status"]).ramus_name
            if args.get("owner_id") not in (None, ""):
                new["owner_id"] = str(args["owner_id"])
            commands: list[Any] = []
            if any(old[f] != new[f] for f in ACTIVITY_FIELDS):
                commands.append(ActivityPropertiesCommand(box, old, new))
            b = box.bounds
            nx = float(args.get("x", -1.0))
            ny = float(args.get("y", -1.0))
            if nx >= 0 or ny >= 0:
                commands.append(
                    MoveBoxCommand(
                        diag,
                        box,
                        nx if nx >= 0 else b.x,
                        ny if ny >= 0 else b.y,
                    )
                )
            nw = float(args.get("width", -1.0))
            nh = float(args.get("height", -1.0))
            if nw >= 0 or nh >= 0:
                commands.append(
                    ResizeBoxCommand(
                        diag,
                        box,
                        FRectangle(b.x, b.y, nw if nw >= 0 else b.width,
                                   nh if nh >= 0 else b.height),
                    )
                )
            if not commands:
                return {"revision": self._revision, "changed": False}
            editor.push_command(
                commands[0] if len(commands) == 1 else _composite(commands)
            )
            result["activity_id"] = box.id

        elif operation == "delete_activity":
            box = diag.find_activity(str(args["activity_id"]))
            if box is None:
                raise ValueError(f"Unknown activity {args['activity_id']!r}.")
            editor.push_command(DeleteActivityCommand(diag, box))
            result["deleted"] = box.id

        elif operation == "add_arrow":
            source = dict(args["source"])
            target = dict(args["target"])
            start_port, start_pt, start_box = self._port_and_point(diag, source)
            end_port, end_pt, end_box = self._port_and_point(diag, target)
            raw = args.get("points")
            if raw:
                points = [Point(float(p[0]), float(p[1])) for p in raw]
            else:
                if start_pt is None:
                    ref = end_pt or Point(diag.width / 2, diag.height / 2)
                    start_pt = self._border_pt(diag, start_port.side, ref)
                if end_pt is None:
                    end_pt = self._border_pt(diag, end_port.side, start_pt)
                obstacles = [
                    b.bounds
                    for b in diag.activities
                    if b not in (start_box, end_box)
                ]
                client_h = sheet_metrics(diag.width, diag.height).client_h
                points = route_arrow(
                    start_port=start_port,
                    end_port=end_port,
                    start_box=start_box,
                    end_box=end_box,
                    obstacles=obstacles or None,
                    start_point=start_pt,
                    end_point=end_pt,
                    diagram_width=diag.width,
                    diagram_height=client_h,
                )
            for port, key in ((start_port, "start_tunnel"), (end_port, "end_tunnel")):
                if args.get(key):
                    port.tunnel_type = TunnelType.from_str(str(args[key]))
            name = str(args["name"])
            arrow_id = self._unique_id(editor, diag, "s")
            stream_id = self._unique_id(editor, diag, "st")
            seg = ArrowSegment(
                id=arrow_id,
                stream_id=stream_id,
                stream_name=name,
                start_port=start_port,
                end_port=end_port,
                points=list(points),
                text=name,
                color=str(args.get("color", "#000000")),
                show_text=bool(args.get("show_text", True)),
                show_tilda=bool(args.get("show_tilda", False)),
                tilda_pos=float(args.get("tilda_pos", 0.5)),
                stroke_style=int(args.get("stroke_style", 0)),
                alternative_text=str(args.get("alternative_text", "")),
                text_alignment=str(args.get("text_alignment", "left")),
                transparent_label=bool(args.get("transparent_label", False)),
            )
            editor.push_command(AddArrowCommand(diag, seg))
            result["arrow_id"] = arrow_id
            result["points"] = [[p.x, p.y] for p in seg.points]

        elif operation == "set_arrow":
            seg = diag.find_segment(str(args["arrow_id"]))
            if seg is None:
                raise ValueError(f"Unknown arrow {args['arrow_id']!r}.")
            old = {f: getattr(seg, f) for f in ARROW_FIELDS}
            new = dict(old)
            if args.get("name"):
                new["text"] = new["stream_name"] = str(args["name"])
            if args.get("color"):
                new["color"] = str(args["color"])
            for flag in ("show_text", "show_tilda"):
                if args.get(flag) is not None:
                    new[flag] = bool(args[flag])
            if float(args.get("tilda_pos", -1.0)) >= 0:
                new["tilda_pos"] = float(args["tilda_pos"])
            if int(args.get("stroke_style", -1)) >= 0:
                new["stroke_style"] = int(args["stroke_style"])
            # Tunnel brackets: accept a name ("hard", "soft", "none", ...)
            # or the enum's int value.
            for key in ("start_tunnel", "end_tunnel"):
                # Empty means "keep": from_str("") would clear the tunnel.
                if args.get(key):
                    new[key] = TunnelType.from_str(str(args[key]))
            if args.get("font_name"):
                new["font_name"] = str(args["font_name"])
            if int(args.get("font_size", 0)) > 0:
                new["font_size"] = int(args["font_size"])
            if args.get("font_style"):
                new["font_style"] = str(args["font_style"])
            if args.get("decomposition_type"):
                new["decomposition_type"] = DiagramType.from_str(
                    str(args["decomposition_type"])
                )
            if args.get("alternative_text") is not None:
                new["alternative_text"] = str(args["alternative_text"])
            if args.get("text_alignment"):
                new["text_alignment"] = str(args["text_alignment"])
            if args.get("transparent_label") is not None:
                new["transparent_label"] = bool(args["transparent_label"])
            tx, ty = float(args.get("text_x", -1e9)), float(args.get("text_y", -1e9))
            tw = float(args.get("text_width", -1.0))
            th = float(args.get("text_height", -1.0))
            if tx > -1e8 or ty > -1e8 or tw >= 0 or th >= 0:
                base = seg.text_bounds or FRectangle(0.0, 0.0, 80.0, 16.0)
                new["text_bounds"] = FRectangle(
                    tx if tx > -1e8 else base.x,
                    ty if ty > -1e8 else base.y,
                    tw if tw >= 0 else base.width,
                    th if th >= 0 else base.height,
                )
            commands = []
            if any(old[f] != new[f] for f in ARROW_FIELDS):
                commands.append(ArrowPropertiesCommand(seg, old, new))
            raw = args.get("points")
            if raw:
                pts = [Point(float(p[0]), float(p[1])) for p in raw]
                commands.append(ArrowPointsCommand(seg, pts))
            if not commands:
                return {"revision": self._revision, "changed": False}
            editor.push_command(
                commands[0] if len(commands) == 1 else _composite(commands)
            )
            result["arrow_id"] = seg.id

        elif operation == "move_arrow":
            seg = diag.find_segment(str(args["arrow_id"]))
            if seg is None:
                raise ValueError(f"Unknown arrow {args['arrow_id']!r}.")
            dx = float(args.get("dx", 0.0))
            dy = float(args.get("dy", 0.0))
            seg_index = int(args.get("segment", -1))
            from slop_ramus.core.borders import (
                constrained_translation,
                pinned_border_points,
            )

            client_h = sheet_metrics(diag.width, diag.height).client_h
            if seg_index >= 0:
                # Move one segment perpendicular to its run (the desktop's
                # shaft slide): both of its vertices shift on the same axis.
                moved = _slide_points(seg.points, seg_index, dx, dy)
            else:
                # A border end cannot be pulled off its edge: the perpendicular
                # component of the move is refused rather than shortening the
                # arrow.
                dx, dy = constrained_translation(seg, dx, dy)
                moved = [Point(p.x + dx, p.y + dy) for p in seg.points]
            moved = pinned_border_points(
                seg, moved, diag.width, client_h, originals=seg.points
            )
            if moved == list(seg.points):
                return {"revision": self._revision, "changed": False}
            from slop_ramus.editor import straight_arrow_label_delta

            editor.push_command(
                ArrowPointsCommand(
                    seg,
                    moved,
                    # A straight arrow drags its label along (same rule as the
                    # desktop's shaft slide).
                    straight_arrow_label_delta(list(seg.points), moved),
                )
            )
            result["arrow_id"] = seg.id
            result["points"] = [[p.x, p.y] for p in seg.points]

        elif operation == "move_arrow_label":
            seg = diag.find_segment(str(args["arrow_id"]))
            if seg is None:
                raise ValueError(f"Unknown arrow {args['arrow_id']!r}.")
            dx = float(args.get("dx", 0.0))
            dy = float(args.get("dy", 0.0))
            base = seg.text_bounds or FRectangle(0.0, 0.0, 80.0, 16.0)
            moved_bounds = FRectangle(
                base.x + dx, base.y + dy, base.width, base.height
            )
            editor.push_command(LabelBoundsCommand(seg, moved_bounds))
            result["arrow_id"] = seg.id
            result["text_bounds"] = self._bounds(seg.text_bounds)

        elif operation == "delete_arrow":
            seg = diag.find_segment(str(args["arrow_id"]))
            if seg is None:
                raise ValueError(f"Unknown arrow {args['arrow_id']!r}.")
            editor.push_command(DeleteArrowCommand(diag, seg))
            result["deleted"] = seg.id

        elif operation == "detach_arrow_end":
            seg = diag.find_segment(str(args["arrow_id"]))
            if seg is None:
                raise ValueError(f"Unknown arrow {args['arrow_id']!r}.")
            editor.push_command(
                DetachEndpointCommand(diag, seg, str(args.get("end", "end")))
            )
            result["arrow_id"] = seg.id

        elif operation == "break_arrow":
            from slop_ramus.editor import ArrowPointsCommand

            target = self._resolve(editor, str(args.get("node", "")))
            seg = target.find_segment(str(args.get("arrow_id", "")))
            if seg is None:
                raise ValueError(f"Unknown arrow {args.get('arrow_id')!r}.")
            px = float(args.get("x", 0.0))
            py = float(args.get("y", 0.0))
            # Insert a vertex at the closest point of the run: the desktop's
            # Ctrl+drag break, so a shaft can be bent at an arbitrary place.
            best_index, best_point, best_distance = -1, None, float("inf")
            for i in range(len(seg.points) - 1):
                a, b = seg.points[i], seg.points[i + 1]
                dx, dy = b.x - a.x, b.y - a.y
                length_sq = dx * dx + dy * dy
                if length_sq <= 1e-12:
                    continue
                t = max(
                    0.0,
                    min(1.0, ((px - a.x) * dx + (py - a.y) * dy) / length_sq),
                )
                candidate = Point(a.x + t * dx, a.y + t * dy)
                distance = ((candidate.x - px) ** 2 + (candidate.y - py) ** 2) ** 0.5
                if distance < best_distance:
                    best_index, best_point, best_distance = i, candidate, distance
            if best_point is None or best_distance > float(args.get("tolerance", 20.0)):
                raise ValueError("No arrow run close enough to break at that point.")
            points = list(seg.points)
            points.insert(best_index + 1, best_point)
            editor.push_command(ArrowPointsCommand(seg, points))
            result["arrow_id"] = seg.id
            result["points"] = [[p.x, p.y] for p in seg.points]

        elif operation == "duplicate_activity":
            from slop_ramus.editor import AddBoxCommand

            target = self._resolve(editor, str(args.get("node", "")))
            source = target.find_activity(str(args.get("activity_id", "")))
            if source is None:
                raise ValueError(f"Unknown activity {args.get('activity_id')!r}.")
            dx = float(args.get("dx", 20.0))
            dy = float(args.get("dy", 20.0))
            new_id = self._unique_id(editor, target, "a")
            clone = ActivityBox(
                id=new_id,
                node_number=str(
                    args.get("node_number") or f"A{len(target.activities) + 1}"
                ),
                name=str(args.get("name") or f"{source.name} copy"),
                bounds=FRectangle(
                    source.bounds.x + dx, source.bounds.y + dy,
                    source.bounds.width, source.bounds.height,
                ),
                background_color=source.background_color,
                foreground_color=source.foreground_color,
                font_name=source.font_name,
                font_size=source.font_size,
                font_style=source.font_style,
                function_type=source.function_type,
                decomposition_type=source.decomposition_type,
            )
            editor.push_command(AddBoxCommand(target, clone))
            result["node"] = target.node_index
            result["activity_id"] = new_id

        elif operation == "move_activities":
            from slop_ramus.editor import CompositeCommand, MoveBoxCommand

            target = self._resolve(editor, str(args.get("node", "")))
            dx = float(args.get("dx", 0.0))
            dy = float(args.get("dy", 0.0))
            ids = [str(a) for a in (args.get("activity_ids") or [])]
            if not ids:
                raise ValueError("activity_ids must list at least one id.")
            if dx == 0.0 and dy == 0.0:
                raise ValueError("dx and dy are both zero.")
            commands = []
            for activity_id in ids:
                box = target.find_activity(activity_id)
                if box is None:
                    raise ValueError(f"Unknown activity {activity_id!r}.")
                commands.append(
                    MoveBoxCommand(
                        target, box, box.bounds.x + dx, box.bounds.y + dy
                    )
                )
            editor.push_command(
                CompositeCommand(commands) if len(commands) > 1 else commands[0]
            )
            result["node"] = target.node_index
            result["moved"] = len(commands)

        elif operation == "rename_stream":
            from slop_ramus.editor import ArrowPropertiesCommand, CompositeCommand

            target = self._resolve(editor, str(args.get("node", "")))
            old_name = str(args.get("old", ""))
            new_name = str(args.get("new", ""))
            if not old_name or not new_name:
                raise ValueError("Both 'old' and 'new' are required.")
            commands = []
            for seg in target.segments:
                if seg.stream_name != old_name and seg.text != old_name:
                    continue
                values = editor._arrow_property_values(seg)
                updated = dict(values)
                updated["stream_name"] = new_name
                updated["text"] = new_name
                commands.append(ArrowPropertiesCommand(seg, values, updated))
            if commands:
                editor.push_command(
                    CompositeCommand(commands) if len(commands) > 1 else commands[0]
                )
            result["node"] = target.node_index
            result["renamed"] = len(commands)

        elif operation == "apply_label_style":
            from slop_ramus.editor import ArrowPropertiesCommand, CompositeCommand

            target = self._resolve(editor, str(args.get("node", "")))
            style: dict[str, Any] = {}
            for key in ("transparent_label", "color", "font_name", "font_size",
                        "font_style", "stroke_style"):
                if args.get(key) is not None and args.get(key) != "":
                    style[key] = args[key]
            if args.get("text_alignment"):
                style["text_alignment"] = str(args["text_alignment"])
            if not style:
                raise ValueError("Nothing to apply: pass at least one style field.")
            commands = []
            for seg in target.segments:
                old = editor._arrow_property_values(seg)
                new = dict(old)
                new.update(style)
                if any(new[k] != old[k] for k in old):
                    commands.append(ArrowPropertiesCommand(seg, old, new))
            if commands:
                editor.push_command(
                    CompositeCommand(commands) if len(commands) > 1 else commands[0]
                )
            result["node"] = target.node_index
            result["changed"] = len(commands)

        elif operation == "fit_boxes":
            from slop_ramus.editor import AutoscaleBlocksCommand, fit_box_to_text

            target = self._resolve(editor, str(args.get("node", "")))
            boxes = [
                b for b in target.activities if fit_box_to_text(b) != b.bounds
            ]
            if boxes:
                editor.push_command(AutoscaleBlocksCommand(target, boxes))
            result["node"] = target.node_index
            result["changed"] = len(boxes)

        elif operation == "undecompose_activity":
            from slop_ramus.editor import UndecomposeCommand

            box = diag.find_activity(str(args["activity_id"]))
            if box is None:
                raise ValueError(f"Unknown activity {args['activity_id']!r}.")
            child = diag.find_diagram(str(box.decomposition_id)) if box.decomposition_id else None
            if child is None:
                raise ValueError(f"{box.name!r} has no decomposition to remove.")
            editor.push_command(UndecomposeCommand(diag, child, box))
            result["removed_level"] = child.node_index

        elif operation == "set_level_type":
            from slop_ramus.editor import SetLevelTypeCommand

            target = self._resolve(editor, str(args.get("node", "")))
            value = DiagramType.from_str(str(args.get("level_type", "")))
            box = None
            if target.parent_activity_id:
                for candidate in editor._root.all_diagrams():
                    found = candidate.find_activity(str(target.parent_activity_id))
                    if found is not None:
                        box = found
                        break
            editor.push_command(SetLevelTypeCommand(target, box, value))
            result["node"] = target.node_index
            result["decomposition_type"] = value.name.lower()

        elif operation == "decompose_activity":
            box = diag.find_activity(str(args["activity_id"]))
            if box is None:
                raise ValueError(f"Unknown activity {args['activity_id']!r}.")
            if not box.can_decompose:
                raise ValueError(
                    f"{box.function_type.label} rows are never decomposed "
                    "(Ramus skips them in addLevel)."
                )
            title = str(args.get("title", "")) or None
            # The notation belongs to the decomposed function, so it travels
            # with the command: setting it here was outside the undo step.
            requested = (
                DiagramType.from_str(str(args["decomposition_type"]))
                if args.get("decomposition_type")
                else None
            )
            child = decompose_activity(diag, box.id, child_title=title)
            editor.push_command(DecomposeCommand(diag, child, box, requested))
            result["node"] = child.node_index
            result["child_id"] = child.id

        elif operation == "set_view":
            node = str(args.get("node", ""))
            if node:
                target = self._resolve(editor, node)
                editor._crumbs = [editor._root]
                chain: list[Any] = []

                def walk(current: Any) -> bool:
                    if current is target:
                        chain.append(current)
                        return True
                    for child in current.child_diagrams:
                        if walk(child):
                            chain.insert(0, current)
                            return True
                    return False

                if walk(editor._root):
                    editor._crumbs = chain
                editor.canvas.update()
            if args.get("fit"):
                editor.zoom_fit()
            zoom = float(args.get("zoom", -1.0))
            if zoom > 0:
                editor._zoom = zoom
            px, py = float(args.get("pan_x", -1e9)), float(args.get("pan_y", -1e9))
            if px > -1e8:
                editor._pan_x = px
            if py > -1e8:
                editor._pan_y = py
            sel = str(args.get("select", ""))
            if sel:
                editor.select(sel)
            editor.canvas.update()
            result["node"] = editor.active_diagram().node_index

        elif operation in ("undo", "redo"):
            if operation == "undo":
                editor.undo()
            else:
                editor.redo()

        else:
            raise ValueError(f"Unknown MCP operation {operation!r}.")

        result["revision"] = self._revision
        result["changed"] = True
        return result
