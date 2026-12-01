"""Tests for the live MCP server bound to the running editor.

Split in two layers:
  * dispatch-level tests drive ``LiveMcpServer._dispatch`` directly (fast, no
    network) and cover every tool, the revision protocol and read-only mode;
  * transport tests exercise the real loopback HTTP endpoint with the official
    MCP SDK client and with raw requests (auth, Host/Origin hardening).
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import Future
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from slop_ramus.core.enums import (
    ConnectionType,
    FunctionType,
    PortSide,
    TunnelType,
)
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port
from slop_ramus.editor import EditorWindow
from slop_ramus.mcp.live import LiveMcpServer

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def qapp(headless_env: str):
    inst = QApplication.instance()
    if inst is not None and not isinstance(inst, QApplication):
        pytest.skip("a plain QGuiApplication blocks widget creation")
    yield inst if inst is not None else QApplication([])


@pytest.fixture
def model_window(qapp, monkeypatch):
    """Editor with two boxes and one routed arrow, MCP enabled read/write."""
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok),
    )
    win = EditorWindow()
    win.resize(1180, 760)
    win.show()
    qapp.processEvents()
    diag = win.active_diagram()
    diag.add_activity(ActivityBox("b1", "A1", "Receive Order", FRectangle(100, 100, 160, 80)))
    diag.add_activity(ActivityBox("b2", "A2", "Ship Order", FRectangle(500, 300, 160, 80)))
    diag.add_segment(
        ArrowSegment(
            "s1", "st1", "Flow",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2"),
            points=[Point(260, 140), Point(420, 140), Point(420, 340), Point(500, 340)],
        )
    )
    win.modelChanged.emit()
    win.mcp._enabled = True
    win.mcp.allow_writes = True
    win.mcp._generation = 1
    yield win
    win.mcp.stop()


def call(server: LiveMcpServer, operation: str, **arguments: Any) -> Any:
    """Dispatch one MCP operation on the Qt thread and return its result."""
    future: Future = Future()
    if operation not in {"get_model", "get_diagram", "get_selection", "find",
                         "validate", "render_svg", "wait_for_change"}:
        arguments.setdefault("expected_revision", server.revision)
    server._dispatch(operation, dict(arguments), server._generation, future)
    return future.result(timeout=5)


def call_error(server: LiveMcpServer, operation: str, **arguments: Any) -> str:
    with pytest.raises(Exception) as info:
        call(server, operation, **arguments)
    return str(info.value)


# ---------------------------------------------------------------------------
# Dispatch-level: reads
# ---------------------------------------------------------------------------


def test_get_model_snapshot(model_window) -> None:
    snap = call(model_window.mcp, "get_model")

    assert snap["revision"] >= 1
    assert snap["allow_writes"] is True
    assert len(snap["diagrams"]) == 1
    diag = snap["diagrams"][0]
    assert diag["node_index"] == "A0"
    assert {a["name"] for a in diag["activities"]} == {"Receive Order", "Ship Order"}
    assert diag["arrows"][0]["name"] == "Flow"
    # Both the stored sector-border value and what the renderer draws are
    # reported: real files store "hard" for the ordinary case.
    assert diag["arrows"][0]["start"] == {
        "type": "activity",
        "side": "right",
        "activity_id": "b1",
        "tunnel": "none",
        "tunnel_drawn": "none",
    }
    assert snap["view"]["active_node"] == "A0"
    # No file-system paths leak into the snapshot
    assert "/home/" not in json.dumps(snap)


def test_get_diagram_and_selection(model_window) -> None:
    diag = call(model_window.mcp, "get_diagram", node="A0")
    assert len(diag["activities"]) == 2

    assert call(model_window.mcp, "get_selection")["selection"] is None
    model_window.select("b1")
    sel = call(model_window.mcp, "get_selection")
    assert sel["selection"]["name"] == "Receive Order"
    assert sel["node"] == "A0"


def test_find_matches_activities_and_arrows(model_window) -> None:
    hits = call(model_window.mcp, "find", query="order")["matches"]
    names = {h["name"] for h in hits}
    assert names == {"Receive Order", "Ship Order"}
    assert all(h["kind"] == "activity" for h in hits)

    flow = call(model_window.mcp, "find", query="flow")["matches"]
    assert flow[0]["kind"] == "arrow"


def test_validate_reports_fips_issues(model_window) -> None:
    reports = call(model_window.mcp, "validate")["reports"]
    assert reports[0]["node"] == "A0"
    codes = {i["code"] for i in reports[0]["issues"]}
    assert "ICOM_CONTROL_MISSING" in codes


def test_render_svg_returns_markup(model_window) -> None:
    svg = call(model_window.mcp, "render_svg", width=600, height=400)["svg"]
    assert svg.startswith("<?xml")
    assert "<svg" in svg and "</svg>" in svg


# ---------------------------------------------------------------------------
# Dispatch-level: writes + revision protocol
# ---------------------------------------------------------------------------


def test_add_activity_bumps_revision_and_is_undoable(model_window) -> None:
    before = model_window.mcp.revision
    result = call(model_window.mcp, "add_activity", name="Verify Payment")

    assert result["revision"] == before + 1
    assert result["changed"] is True
    diag = model_window.active_diagram()
    assert any(a.name == "Verify Payment" for a in diag.activities)

    model_window.undo()
    assert not any(a.name == "Verify Payment" for a in diag.activities)


def test_stale_revision_is_rejected(model_window) -> None:
    server = model_window.mcp
    stale = server.revision - 1
    message = call_error(
        server, "add_activity", name="Nope", expected_revision=stale
    )
    assert "Stale revision" in message
    assert not any(
        a.name == "Nope" for a in model_window.active_diagram().activities
    )


def test_set_activity_changes_properties_and_bounds(model_window) -> None:
    call(
        model_window.mcp,
        "set_activity",
        activity_id="b1",
        name="Renamed",
        background_color="#FFEEDD",
        width=200.0,
    )
    box = model_window.active_diagram().find_activity("b1")
    assert box.name == "Renamed"
    assert box.background_color == "#FFEEDD"
    assert box.bounds.width == 200.0


def test_add_arrow_routes_and_set_arrow_updates(model_window) -> None:
    result = call(
        model_window.mcp,
        "add_arrow",
        name="Confirmation",
        source={"type": "activity", "activity_id": "b1", "side": "bottom"},
        target={"type": "border", "side": "bottom"},
    )
    seg = model_window.active_diagram().find_segment(result["arrow_id"])
    assert seg is not None
    assert seg.is_manhattan()

    call(model_window.mcp, "set_arrow", arrow_id=result["arrow_id"], color="#CC0000")
    assert seg.color == "#CC0000"


def test_delete_activity_cascades_its_arrows(model_window) -> None:
    diag = model_window.active_diagram()
    assert diag.find_segment("s1") is not None

    call(model_window.mcp, "delete_activity", activity_id="b1")

    assert diag.find_activity("b1") is None
    assert diag.find_segment("s1") is None

    model_window.undo()
    assert diag.find_activity("b1") is not None
    assert diag.find_segment("s1") is not None


def test_detach_arrow_end_retracts_to_stub(model_window) -> None:
    call(model_window.mcp, "detach_arrow_end", arrow_id="s1", end="start")
    seg = model_window.active_diagram().find_segment("s1")
    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.points[0].x == pytest.approx(260.0 + 30.0)


def test_decompose_activity_creates_child(model_window) -> None:
    result = call(model_window.mcp, "decompose_activity", activity_id="b1")
    root = model_window._root
    child = root.find_diagram_by_node(result["node"])
    assert child is not None
    assert child.parent_activity_id == "b1"
    assert root.find_activity("b1").decomposition_id == child.id


def test_undo_redo_through_mcp(model_window) -> None:
    before = len(model_window.active_diagram().activities)
    call(model_window.mcp, "add_activity", name="Temp")
    assert len(model_window.active_diagram().activities) == before + 1

    call(model_window.mcp, "undo")
    assert len(model_window.active_diagram().activities) == before

    call(model_window.mcp, "redo")
    assert len(model_window.active_diagram().activities) == before + 1


def test_set_view_drives_the_desktop(model_window) -> None:
    call(model_window.mcp, "set_view", zoom=1.75, select="b1")
    assert model_window._zoom == pytest.approx(1.75)
    assert model_window.selected_id() == "b1"


def test_read_only_mode_rejects_writes(model_window) -> None:
    model_window.mcp.allow_writes = False
    message = call_error(model_window.mcp, "add_activity", name="Nope")
    assert "Read-only" in message


def test_stop_revokes_access(model_window) -> None:
    server = model_window.mcp
    generation = server._generation
    server.stop()
    future: Future = Future()
    server._dispatch("get_model", {}, generation, future)
    with pytest.raises(Exception, match="revoked"):
        future.result(timeout=5)


# ---------------------------------------------------------------------------
# Transport: real loopback HTTP
# ---------------------------------------------------------------------------


def _pump_until(app, predicate, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not reached")


def _serve(model_window, qapp, allow_writes: bool = True) -> LiveMcpServer:
    server = model_window.mcp
    server.start(0, allow_writes)
    _pump_until(qapp, lambda: server.running)
    return server


def _http(app, server: LiveMcpServer, payload: dict, headers: dict | None = None) -> Any:
    """POST one JSON-RPC message, pumping Qt while the worker thread waits."""
    import httpx

    head = {
        "Authorization": f"Bearer {server.token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    head.update(headers or {})
    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            box["response"] = httpx.post(
                server.url, headers=head, json=payload, timeout=20, trust_env=False
            )
        except Exception as error:  # noqa: BLE001 - reported to the test
            box["error"] = error

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    while thread.is_alive():
        app.processEvents()
        time.sleep(0.005)
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["response"]


def test_transport_serves_tools_and_executes(model_window, qapp) -> None:
    server = _serve(model_window, qapp)
    try:
        init = _http(
            qapp, server,
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                        "clientInfo": {"name": "t", "version": "0"}}},
        )
        assert init.status_code == 200
        assert init.json()["result"]["serverInfo"]["name"] == "Slop Ramus"

        listing = _http(
            qapp, server,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        names = {t["name"] for t in listing.json()["result"]["tools"]}
        assert {"get_model", "add_activity", "set_arrow", "render_svg",
                "wait_for_change", "validate"} <= names

        added = _http(
            qapp, server,
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "add_activity",
                        "arguments": {"expected_revision": server.revision,
                                      "name": "Over HTTP"}}},
        )
        assert added.status_code == 200
        assert added.json()["result"]["isError"] is False
        assert any(
            a.name == "Over HTTP" for a in model_window.active_diagram().activities
        ), "the edit must be visible in the live editor"
    finally:
        server.stop()


def test_transport_rejects_bad_token_host_and_browser_origin(model_window, qapp) -> None:
    server = _serve(model_window, qapp)
    try:
        body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        assert _http(qapp, server, body, {"Authorization": "Bearer wrong"}).status_code == 401
        assert _http(qapp, server, body, {"Origin": "http://evil.test"}).status_code == 403
        assert _http(qapp, server, body, {"Host": "evil.test"}).status_code == 421
    finally:
        server.stop()


def test_read_only_transport_advertises_only_read_tools(model_window, qapp) -> None:
    server = _serve(model_window, qapp, allow_writes=False)
    try:
        listing = _http(
            qapp, server,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        names = {t["name"] for t in listing.json()["result"]["tools"]}
        assert names == {
            "get_model", "get_diagram", "get_selection", "find",
            "validate", "render_svg", "export_diagram", "export_model",
            "find_overlaps", "get_guide", "wait_for_change",
        }
    finally:
        server.stop()


def test_configuration_json_carries_url_and_token(model_window, qapp) -> None:
    server = _serve(model_window, qapp)
    try:
        config = json.loads(server.configuration())
        entry = config["mcpServers"]["ramus"]
        assert entry["type"] == "http"
        assert entry["url"] == server.url
        assert entry["headers"]["Authorization"] == f"Bearer {server.token}"
    finally:
        server.stop()


def test_sdk_client_round_trip_and_realtime(model_window, qapp) -> None:
    """Official MCP SDK client: read, mutate, and observe the live change."""
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    server = _serve(model_window, qapp)
    seen: dict[str, Any] = {}

    async def scenario(client) -> None:
        before = json.loads((await client.call_tool("get_model", {})).content[0].text)
        seen["before"] = before
        added = await client.call_tool(
            "add_activity",
            {"expected_revision": before["revision"], "name": "From SDK"},
        )
        seen["added"] = added
        after = json.loads((await client.call_tool("get_model", {})).content[0].text)
        seen["after"] = after
        seen["wait"] = json.loads(
            (await client.call_tool(
                "wait_for_change",
                {"since_revision": before["revision"], "timeout_ms": 2000},
            )).content[0].text
        )

    def runner() -> None:
        async def main() -> None:
            async with (
                httpx2.AsyncClient(
                    headers={"Authorization": f"Bearer {server.token}"},
                    trust_env=False,
                ) as http,
                Client(
                    streamable_http_client(server.url, http_client=http),
                    raise_exceptions=False,
                ) as client,
            ):
                await scenario(client)

        asyncio.run(main())

    try:
        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        _pump_until(qapp, lambda: not thread.is_alive(), timeout=40)
        thread.join(timeout=5)
    finally:
        server.stop()

    before, after = seen["before"], seen["after"]
    assert seen["added"].is_error is False
    assert after["revision"] == before["revision"] + 1
    assert len(after["diagrams"][0]["activities"]) == (
        len(before["diagrams"][0]["activities"]) + 1
    )
    assert seen["wait"]["changed"] is True
    # The MCP edit landed in the live desktop document
    assert any(
        a.name == "From SDK" for a in model_window.active_diagram().activities
    )

# ---------------------------------------------------------------------------
# Export through MCP
# ---------------------------------------------------------------------------


def test_export_diagram_svg_inline(model_window) -> None:
    result = call(model_window.mcp, "export_diagram", format="svg", width=600, height=400)
    assert result["node"] == "A0"
    assert result["format"] == "svg"
    assert result["svg"].startswith("<?xml")
    assert "<svg" in result["svg"] and "</svg>" in result["svg"]
    assert "path" not in result, "no path may be written without an explicit one"


def test_export_diagram_png_inline_and_to_path(model_window, tmp_path) -> None:
    import base64

    inline = call(model_window.mcp, "export_diagram", format="png", width=400, height=300)
    data = base64.b64decode(inline["png_base64"])
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert inline["bytes"] == len(data)

    target = tmp_path / "sheet.png"
    written = call(
        model_window.mcp,
        "export_diagram",
        format="png",
        width=400,
        height=300,
        path=str(target),
    )
    assert target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert written["path"] == str(target)


def test_export_model_all_formats(model_window, tmp_path) -> None:
    for fmt, name in (("rsf", "m.rsf"), ("idef0", "m.idef0.json"), ("doc", "m.doc.json")):
        target = tmp_path / name
        result = call(model_window.mcp, "export_model", format=fmt, path=str(target))
        assert result["path"] == str(target)
        assert target.is_file() and target.stat().st_size > 100
        assert result["bytes"] == target.stat().st_size

    # The RSF archive must reload as a real model
    from slop_ramus.persistence import load_rsf

    reloaded = load_rsf(str(tmp_path / "m.rsf"))
    assert len(reloaded.activities) == 2


def test_export_model_requires_path(model_window) -> None:
    message = call_error(model_window.mcp, "export_model", format="rsf")
    assert "path" in message.lower()


# ---------------------------------------------------------------------------
# Moving arrows and their labels
# ---------------------------------------------------------------------------


def test_move_arrow_translates_whole_polyline(model_window) -> None:
    seg = model_window.active_diagram().find_segment("s1")
    before = [(p.x, p.y) for p in seg.points]

    call(model_window.mcp, "move_arrow", arrow_id="s1", dx=30.0, dy=20.0)

    after = [(p.x, p.y) for p in seg.points]
    assert after == [(x + 30.0, y + 20.0) for x, y in before]
    assert seg.is_manhattan()

    model_window.undo()
    assert [(p.x, p.y) for p in seg.points] == before


def test_move_arrow_one_segment_slides_perpendicular(model_window) -> None:
    """Moving one segment keeps the route orthogonal: a horizontal run moves
    only vertically, whatever dx the caller passes."""
    seg = model_window.active_diagram().find_segment("s1")
    before = [(p.x, p.y) for p in seg.points]
    assert before[0][1] == before[1][1], "premise: segment 0 is horizontal"

    call(
        model_window.mcp,
        "move_arrow",
        arrow_id="s1",
        dx=99.0,
        dy=25.0,
        segment=0,
    )

    after = [(p.x, p.y) for p in seg.points]
    assert after[0] == (before[0][0], before[0][1] + 25.0)
    assert after[1] == (before[1][0], before[1][1] + 25.0)
    # Later vertices are untouched and the polyline stays orthogonal
    assert after[2:] == before[2:]
    assert seg.is_manhattan()


def test_move_arrow_label_creates_and_moves_bounds(model_window) -> None:
    seg = model_window.active_diagram().find_segment("s1")
    assert seg.text_bounds is None, "premise: no stored label bounds"

    call(model_window.mcp, "move_arrow_label", arrow_id="s1", dx=15.0, dy=-8.0)
    assert seg.text_bounds is not None
    first = (seg.text_bounds.x, seg.text_bounds.y)

    call(model_window.mcp, "move_arrow_label", arrow_id="s1", dx=10.0, dy=5.0)
    assert (seg.text_bounds.x, seg.text_bounds.y) == (first[0] + 10.0, first[1] + 5.0)
    assert seg.text_bounds.width > 0 and seg.text_bounds.height > 0

    model_window.undo()
    model_window.undo()
    assert seg.text_bounds is None

# ---------------------------------------------------------------------------
# Overlap report over MCP
# ---------------------------------------------------------------------------


def test_find_overlaps_reports_colliding_objects_textually(model_window) -> None:
    """The MCP equivalent of the red outlines: names, kinds, coordinates and
    the overlapping rectangle, as data a model can reason about."""
    from slop_ramus.core.geometry import FRectangle

    diag = model_window.active_diagram()
    # Push the second box on top of the first
    box = diag.find_activity("b2")
    assert box is not None
    box.bounds = FRectangle(180, 140, 160, 80)
    model_window.modelChanged.emit()

    report = call(model_window.mcp, "find_overlaps")

    assert report["clean"] is False
    assert report["problem_levels"] == 1
    assert report["checked_levels"] == ["A0"]
    level = report["reports"][0]
    assert level["node"] == "A0"
    assert level["flagged_count"] == 2
    assert set(level["flagged"]) == {"b1", "b2"}

    pair = level["pairs"][0]
    names = {pair["first"]["name"], pair["second"]["name"]}
    assert names == {"Receive Order", "Ship Order"}
    for side in ("first", "second"):
        assert set(pair[side]["bounds"]) == {"x", "y", "width", "height"}
        assert pair[side]["kind"] == "box"
    assert pair["overlap"]["width"] == 80.0
    assert pair["overlap"]["height"] == 40.0


def test_find_overlaps_reports_clean_model(model_window) -> None:
    report = call(model_window.mcp, "find_overlaps")
    assert report["clean"] is True
    assert report["problem_levels"] == 0
    assert report["reports"] == []


def test_find_overlaps_detects_label_collisions(model_window) -> None:
    from slop_ramus.core.geometry import FRectangle

    seg = model_window.active_diagram().find_segment("s1")
    assert seg is not None
    seg.text_bounds = FRectangle(120, 120, 120, 16)  # inside b1's box
    model_window.modelChanged.emit()

    report = call(model_window.mcp, "find_overlaps")
    kinds = {
        (p["first"]["kind"], p["second"]["kind"])
        for level in report["reports"]
        for p in level["pairs"]
    }
    assert ("box", "label") in kinds or ("label", "box") in kinds

# ---------------------------------------------------------------------------
# Constant token across runs
# ---------------------------------------------------------------------------


def test_token_and_port_are_constant_across_instances(tmp_path, monkeypatch, qapp) -> None:
    """The agent's client configuration must keep working: enabling the server
    in a later session reuses the same token and port, not fresh ones."""
    monkeypatch.setenv("RAMUS_MCP_CONFIG_DIR", str(tmp_path / "cfg"))
    for name in ("RAMUS_MCP_TOKEN", "RAMUS_MCP_PORT"):
        monkeypatch.delenv(name, raising=False)
    from slop_ramus.mcp import settings as mcp_settings

    def serve(window) -> tuple[str, str]:
        window.mcp.start(0, True)
        deadline = time.time() + 20
        while time.time() < deadline:
            qapp.processEvents()
            if window.mcp.running:
                break
            time.sleep(0.01)
        assert window.mcp.running, "server did not start"
        result = (window.mcp.token, window.mcp.url)
        window.mcp.stop()
        return result

    first = EditorWindow()
    first.show()
    qapp.processEvents()
    token_one, url_one = serve(first)

    # A brand-new window, as after restarting the app
    second = EditorWindow()
    second.show()
    qapp.processEvents()
    second.mcp.start_from_settings()
    deadline = time.time() + 20
    while time.time() < deadline and not second.mcp.running:
        qapp.processEvents()
        time.sleep(0.01)
    try:
        assert second.mcp.running
        assert second.mcp.token == token_one, "token must be constant across runs"
        assert second.mcp.url == url_one, "port must be constant across runs"
        assert second.mcp.token_is_persistent is True
    finally:
        second.mcp.stop()

    saved = mcp_settings.load()
    assert saved.token == token_one
    assert saved.port == int(url_one.rsplit(":", 1)[-1].split("/")[0])


def test_rotating_the_token_invalidates_the_old_one(tmp_path, monkeypatch, qapp) -> None:
    monkeypatch.setenv("RAMUS_MCP_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("RAMUS_MCP_TOKEN", raising=False)
    from slop_ramus.mcp import settings as mcp_settings

    first = mcp_settings.resolve_token()
    rotated = mcp_settings.rotate_token()

    assert rotated != first
    assert mcp_settings.resolve_token() == rotated, "the new token is the constant one"


def test_env_token_keeps_the_configuration_stable(tmp_path, monkeypatch, qapp) -> None:
    """RAMUS_MCP_TOKEN is the escape hatch for a read-only config directory."""
    monkeypatch.setenv("RAMUS_MCP_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("RAMUS_MCP_TOKEN", "fixed-by-environment")
    from slop_ramus.mcp import settings as mcp_settings

    assert mcp_settings.resolve_token() == "fixed-by-environment"
    assert mcp_settings.resolve_token() == "fixed-by-environment"
    assert mcp_settings.token_is_persistent() is True
    assert not mcp_settings.settings_path().exists()

# ---------------------------------------------------------------------------
# In-server documentation
# ---------------------------------------------------------------------------


def test_guide_module_is_compact_and_sectioned() -> None:
    """The guide must stay short enough to read in one go, and split up so an
    agent can pull one part."""
    from slop_ramus.mcp import guide

    assert len(guide.GUIDE) < 6000, "the guide should stay compact"
    names = guide.sections()
    assert names == [
        "rules", "coordinates", "icom", "read", "edit", "work", "export", "limits"
    ]
    for name in names:
        text = guide.section_text(name)
        assert text.startswith("## "), name
        assert len(text) > 80, f"section {name} is too thin to be useful"
    # The essentials an agent cannot infer
    for needle in ("expected_revision", "left = Input", "FIPS 183", "A-0"):
        assert needle in guide.GUIDE, f"guide lost {needle!r}"


def test_guide_rejects_unknown_section() -> None:
    from slop_ramus.mcp import guide

    with pytest.raises(ValueError, match="Unknown guide section"):
        guide.section_text("nonsense")


def test_get_model_points_at_the_guide(model_window) -> None:
    snapshot = call(model_window.mcp, "get_model")
    assert "get_guide" in snapshot["guide"]


def test_transport_advertises_guide_and_carries_instructions(model_window, qapp) -> None:
    """An agent must get the doc without editing its global config: the
    initialize handshake carries a brief, and get_guide carries the rest."""
    from slop_ramus.mcp import guide

    server = _serve(model_window, qapp, allow_writes=False)
    try:
        init = _http(
            qapp, server,
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                        "clientInfo": {"name": "t", "version": "0"}}},
        ).json()["result"]
        instructions = init.get("instructions") or ""
        assert instructions.startswith(guide.BRIEF.splitlines()[0])
        assert "get_guide" in instructions, "the brief must point at the guide"

        tools = _http(
            qapp, server, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        ).json()["result"]["tools"]
        entry = next(t for t in tools if t["name"] == "get_guide")
        assert "conventions" in entry["description"].lower()

        full = _http(
            qapp, server,
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "get_guide", "arguments": {}}},
        ).json()["result"]
        payload = json.loads(full["content"][0]["text"])
        assert payload["guide"] == guide.GUIDE
        assert payload["sections"] == guide.sections()

        part = _http(
            qapp, server,
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "get_guide", "arguments": {"section": "icom"}}},
        ).json()["result"]
        assert json.loads(part["content"][0]["text"])["guide"].startswith("## ICOM")

        listed = _http(
            qapp, server, {"jsonrpc": "2.0", "id": 5, "method": "resources/list", "params": {}}
        ).json()["result"]["resources"]
        assert any(r["uri"] == "ramus://guide" for r in listed)
    finally:
        server.stop()

def test_add_arrow_accepts_tunnel_brackets(model_window) -> None:
    """Tunnel options must be reachable through the advertised tool."""
    result = call(
        model_window.mcp,
        "add_arrow",
        name="Policy",
        source={"type": "border", "side": "top"},
        target={"type": "activity", "activity_id": "b1", "side": "top"},
        start_tunnel="soft",
        end_tunnel="hard",
    )
    seg = model_window.active_diagram().find_segment(result["arrow_id"])
    assert seg is not None
    assert seg.start_port.tunnel_type is TunnelType.SOFT
    assert seg.end_port.tunnel_type is TunnelType.HARD


def test_set_arrow_tunnels_set_and_keep(model_window) -> None:
    call(model_window.mcp, "set_arrow", arrow_id="s1", start_tunnel="hard")
    seg = model_window.active_diagram().find_segment("s1")
    assert seg.start_port.tunnel_type is TunnelType.HARD

    # An unrelated edit must not clear it: empty means "keep".
    call(model_window.mcp, "set_arrow", arrow_id="s1", color="#123456")
    assert seg.start_port.tunnel_type is TunnelType.HARD
    assert seg.color == "#123456"

    call(model_window.mcp, "set_arrow", arrow_id="s1", start_tunnel="none")
    assert seg.start_port.tunnel_type is TunnelType.NONE


def test_set_arrow_exposes_label_font(model_window) -> None:
    call(
        model_window.mcp,
        "set_arrow",
        arrow_id="s1",
        font_name="Times New Roman",
        font_size=11,
        font_style="bold",
        stroke_style=2,
    )
    seg = model_window.active_diagram().find_segment("s1")
    assert (seg.font_name, seg.font_size, seg.font_style) == (
        "Times New Roman",
        11,
        "bold",
    )
    assert seg.stroke_style == 2


def test_arrows_report_stored_and_drawn_tunnel(model_window) -> None:
    """Stored HARD is the ordinary default; drawn says whether it is shown."""
    call(model_window.mcp, "set_arrow", arrow_id="s1", start_tunnel="hard")
    snap = call(model_window.mcp, "get_model")
    diag = snap["diagrams"][0]
    arrow = next(a for a in diag["arrows"] if a["id"] == "s1")

    assert arrow["start"]["tunnel"] == "hard"
    # This diagram is the top level, so Ramus draws no bracket there.
    assert arrow["start"]["tunnel_drawn"] == "none"

def _straight_arrow(window) -> ArrowSegment:
    seg = ArrowSegment(
        "straight",
        "st_straight",
        "Straight",
        Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"),
        Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2"),
        points=[Point(260.0, 140.0), Point(500.0, 140.0)],
        text="Straight",
        text_bounds=FRectangle(300.0, 112.0, 80.0, 16.0),
    )
    window.active_diagram().add_segment(seg)
    window.modelChanged.emit()
    return seg


def test_move_arrow_carries_a_straight_arrows_label(model_window) -> None:
    seg = _straight_arrow(model_window)
    before = seg.text_bounds
    assert before is not None

    call(
        model_window.mcp,
        "move_arrow",
        arrow_id="straight",
        dy=20.0,
    )

    moved = seg.text_bounds
    assert moved is not None
    assert moved.y - before.y == pytest.approx(20.0)
    assert moved.x == pytest.approx(before.x)


def test_move_arrow_leaves_a_bent_arrows_label_alone(model_window) -> None:
    """The Flow arrow in this fixture is bent (four points)."""
    diag = model_window.active_diagram()
    seg = diag.find_segment("s1")
    assert seg is not None and len(seg.points) == 4
    seg.text_bounds = FRectangle(280.0, 120.0, 80.0, 16.0)
    before = seg.text_bounds

    call(model_window.mcp, "move_arrow", arrow_id="s1", segment=0, dy=10.0)

    still = seg.text_bounds
    assert still is not None
    assert (still.x, still.y) == (before.x, before.y)

def test_move_arrow_cannot_detach_a_border_end(model_window) -> None:
    """A border-attached end slides along its edge, never off it."""
    from slop_ramus.core.decomposition import PART_SPACE
    from slop_ramus.core.enums import ConnectionType, PortSide
    from slop_ramus.core.metamodel import ArrowSegment, Port

    diag = model_window.active_diagram()
    seg = ArrowSegment(
        "top_border",
        "st_top",
        "Control",
        Port(PortSide.TOP, ConnectionType.BORDER),
        Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="b1"),
        points=[Point(310.0, PART_SPACE), Point(310.0, 100.0)],
        text="Control",
    )
    diag.add_segment(seg)
    model_window.modelChanged.emit()

    call(model_window.mcp, "move_arrow", arrow_id="top_border", dy=40.0)

    assert seg.points[0].y == pytest.approx(PART_SPACE), "border end left the edge"


def test_add_activity_takes_a_function_type(model_window) -> None:
    result = call(
        model_window.mcp,
        "add_activity",
        name="Legacy ledger",
        function_type="data_store",
    )

    box = model_window.active_diagram().find_activity(result["activity_id"])
    assert box is not None
    assert box.function_type is FunctionType.DATA_STORE


def test_set_activity_changes_the_function_type(model_window) -> None:
    box = model_window.active_diagram().find_activity("b1")
    assert box is not None
    assert box.function_type is FunctionType.PROCESS

    call(model_window.mcp, "set_activity", activity_id="b1", function_type="operation")
    assert box.function_type is FunctionType.OPERATION

    # process_komplex is 0: it must not be mistaken for "keep the current one".
    call(
        model_window.mcp,
        "set_activity",
        activity_id="b1",
        function_type="process_komplex",
    )
    assert box.function_type is FunctionType.PROCESS_KOMPLEX


def test_get_model_reports_the_function_type(model_window) -> None:
    call(model_window.mcp, "set_activity", activity_id="b1", function_type="action")

    snap = call(model_window.mcp, "get_model")
    activities = snap["diagrams"][0]["activities"]
    reported = {a["id"]: a["function_type"] for a in activities}

    assert reported["b1"] == "action"
    assert reported["b2"] == "process"


def test_decompose_activity_refuses_a_non_process_row(model_window) -> None:
    call(model_window.mcp, "set_activity", activity_id="b1", function_type="external_reference")

    message = call_error(
        model_window.mcp, "decompose_activity", activity_id="b1"
    )

    assert "never decomposed" in message
    box = model_window.active_diagram().find_activity("b1")
    assert box is not None and box.decomposition_id is None


# ---------------------------------------------------------------------------
# DFD / level notation
# ---------------------------------------------------------------------------


def test_set_level_type_switches_the_level_to_dfd(model_window) -> None:
    diag = model_window.active_diagram()
    assert diag.decomposition_type.name.lower() == "idef0"

    call(model_window.mcp, "set_level_type", node=diag.node_index or "A0", level_type="dfd")

    assert diag.decomposition_type.name.lower() == "dfd"
    snap = call(model_window.mcp, "get_diagram", node=diag.node_index or "A0")
    assert snap["decomposition_type"] == "dfd"

    model_window.undo()
    assert diag.decomposition_type.name.lower() == "idef0"


def test_add_activity_can_create_a_dfd_level_box(model_window) -> None:
    diag = model_window.active_diagram()
    before = len(diag.activities)

    result = call(
        model_window.mcp,
        "add_activity",
        name="Validate order",
        decomposition_type="dfd",
    )

    assert len(diag.activities) == before + 1
    box = diag.find_activity(result["activity_id"])
    assert box is not None
    assert box.decomposition_type.name.lower() == "dfd"


def test_set_activity_changes_the_notation_as_an_enum(model_window) -> None:
    call(
        model_window.mcp,
        "set_activity",
        activity_id="b1",
        decomposition_type="dfds",
    )
    box = model_window.active_diagram().find_activity("b1")
    assert box is not None
    assert box.decomposition_type.name.lower() == "dfds"


def test_decompose_activity_creates_a_dfd_child(model_window) -> None:
    result = call(
        model_window.mcp,
        "decompose_activity",
        activity_id="b1",
        decomposition_type="dfd",
    )
    child = model_window.active_diagram().find_diagram(result["child_id"])
    assert child is not None
    assert child.decomposition_type.name.lower() == "dfd"


def test_validate_skips_idef0_rules_on_a_dfd_level(model_window) -> None:
    diag = model_window.active_diagram()
    call(model_window.mcp, "set_level_type", node=diag.node_index or "A0", level_type="dfd")

    report = call(model_window.mcp, "validate", node=diag.node_index or "A0")

    entry = report["reports"][0]
    assert entry["valid"] is True
    assert [i["code"] for i in entry["issues"]] == ["NOT_IDEF0_LEVEL"]
    assert "icom_balance" not in entry


# ---------------------------------------------------------------------------
# Bulk/structure tools
# ---------------------------------------------------------------------------


def test_list_levels_is_a_cheap_hierarchy(model_window) -> None:
    result = call(model_window.mcp, "list_levels")
    assert result["count"] >= 1
    first = result["levels"][0]
    assert set(first) == {
        "node", "type", "title", "parent_activity_id", "activities", "arrows",
    }
    assert first["type"] == "idef0"


def test_apply_label_style_restyles_all_arrows_in_one_step(model_window) -> None:
    diag = model_window.active_diagram()
    before = [(s.text_alignment, s.transparent_label) for s in diag.segments]

    result = call(
        model_window.mcp,
        "apply_label_style",
        text_alignment="center",
        transparent_label=True,
    )

    assert result["changed"] == len(diag.segments)
    assert all(
        s.text_alignment == "center" and s.transparent_label
        for s in diag.segments
    )

    model_window.undo()
    assert [(s.text_alignment, s.transparent_label) for s in diag.segments] == before


def test_apply_label_style_needs_a_field(model_window) -> None:
    with pytest.raises(ValueError, match="Nothing to apply"):
        call(model_window.mcp, "apply_label_style")


def test_fit_boxes_grows_what_does_not_fit(model_window) -> None:
    from slop_ramus.core.geometry import FRectangle
    from slop_ramus.core.metamodel import ActivityBox

    cramped = ActivityBox(
        "tight", "A9", "A very long activity name", FRectangle(600, 400, 80, 30)
    )
    model_window.active_diagram().add_activity(cramped)
    model_window.modelChanged.emit()

    result = call(model_window.mcp, "fit_boxes")

    assert result["changed"] == 1
    assert cramped.bounds.height > 30.0
    model_window.undo()
    assert cramped.bounds.height == 30.0


def test_set_activity_accepts_status(model_window) -> None:
    call(model_window.mcp, "set_activity", activity_id="b1", status="draft")
    box = model_window.active_diagram().find_activity("b1")
    assert box is not None
    assert box.status == "draft"
    snap = call(model_window.mcp, "get_diagram", node="A0")
    activity = next(a for a in snap["activities"] if a["id"] == "b1")
    assert activity["status"] == "draft"
    assert "owner_id" in activity


def test_list_owners_reports_the_owner_qualifier(model_window) -> None:
    result = call(model_window.mcp, "list_owners")
    assert "owners" in result and "count" in result
    # A model created from scratch has no owner qualifier.
    assert result["count"] == 0


def test_set_activity_accepts_owner_id(model_window) -> None:
    call(model_window.mcp, "set_activity", activity_id="b1", owner_id="26")
    box = model_window.active_diagram().find_activity("b1")
    assert box is not None
    assert box.owner_id == "26"
    snap = call(model_window.mcp, "get_diagram", node="A0")
    activity = next(a for a in snap["activities"] if a["id"] == "b1")
    assert activity["owner_id"] == "26"


def test_undecompose_activity_removes_the_level_and_undoes(model_window) -> None:
    created = call(model_window.mcp, "decompose_activity", activity_id="b1")
    child = model_window.active_diagram().find_diagram(created["child_id"])
    assert child is not None

    call(model_window.mcp, "undecompose_activity", activity_id="b1")

    box = model_window.active_diagram().find_activity("b1")
    assert box is not None and box.decomposition_id is None
    assert model_window.active_diagram().find_diagram(created["child_id"]) is None

    model_window.undo()
    assert model_window.active_diagram().find_activity("b1").decomposition_id is not None


def test_move_activities_moves_several_boxes_in_one_step(model_window) -> None:
    diag = model_window.active_diagram()
    first = diag.find_activity("b1")
    second = diag.find_activity("b2")
    assert first is not None and second is not None
    before = ((first.bounds.x, first.bounds.y), (second.bounds.x, second.bounds.y))

    result = call(
        model_window.mcp,
        "move_activities",
        activity_ids=["b1", "b2"],
        dx=25,
        dy=-10,
    )

    assert result["moved"] == 2
    assert (first.bounds.x, first.bounds.y) == (before[0][0] + 25, before[0][1] - 10)
    assert (second.bounds.x, second.bounds.y) == (before[1][0] + 25, before[1][1] - 10)

    model_window.undo()
    assert (first.bounds.x, first.bounds.y) == before[0]
    assert (second.bounds.x, second.bounds.y) == before[1]


def test_move_activities_rejects_an_unknown_id(model_window) -> None:
    with pytest.raises(ValueError, match="Unknown activity"):
        call(model_window.mcp, "move_activities", activity_ids=["nope"], dx=10)


def test_rename_stream_renames_every_branch(model_window) -> None:
    from slop_ramus.core.enums import ConnectionType, PortSide
    from slop_ramus.core.geometry import Point
    from slop_ramus.core.metamodel import ArrowSegment, Port

    diag = model_window.active_diagram()
    for i in range(2):
        diag.add_segment(
            ArrowSegment(
                f"dup{i}", f"dupst{i}", "Flow",
                Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"),
                Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2"),
                points=[Point(260.0, 150.0 + i * 20), Point(500.0, 150.0 + i * 20)],
                text="Flow",
            )
        )
    model_window.modelChanged.emit()

    result = call(model_window.mcp, "rename_stream", old="Flow", new="Order")

    assert result["renamed"] == 3  # the fixture arrow plus the two added
    assert all(s.stream_name == "Order" for s in diag.segments)

    model_window.undo()
    assert all(s.stream_name == "Flow" for s in diag.segments)


def test_get_activity_returns_one_box(model_window) -> None:
    result = call(model_window.mcp, "get_activity", activity_id="b1")
    assert result["node"] == "A0"
    assert result["activity"]["id"] == "b1"
    assert result["activity"]["name"] == "Receive Order"


def test_get_activity_rejects_an_unknown_id(model_window) -> None:
    with pytest.raises(ValueError, match="Unknown activity"):
        call(model_window.mcp, "get_activity", activity_id="nope")


def test_break_arrow_bends_the_nearest_run(model_window) -> None:
    seg = model_window.active_diagram().find_segment("s1")
    assert seg is not None
    before = [(p.x, p.y) for p in seg.points]
    # s1 runs (260,140) -> (420,140) -> (420,340) -> (500,340).
    result = call(
        model_window.mcp, "break_arrow", arrow_id="s1", x=340.0, y=140.0
    )

    assert len(result["points"]) == len(before) + 1
    assert [tuple(p) for p in result["points"]][:2] == [(260.0, 140.0), (340.0, 140.0)]
    assert seg.is_manhattan()

    model_window.undo()
    assert [(p.x, p.y) for p in seg.points] == before


def test_duplicate_activity_copies_style_and_offsets(model_window) -> None:
    call(model_window.mcp, "set_activity", activity_id="b1", status="draft")
    source = model_window.active_diagram().find_activity("b1")
    assert source is not None

    result = call(model_window.mcp, "duplicate_activity", activity_id="b1", dx=30, dy=40)

    clone = model_window.active_diagram().find_activity(result["activity_id"])
    assert clone is not None
    assert clone.name == "Receive Order copy"
    assert (clone.bounds.x, clone.bounds.y) == (
        source.bounds.x + 30, source.bounds.y + 40,
    )
    assert clone.font_name == source.font_name
    assert clone.decomposition_type is source.decomposition_type

    model_window.undo()
    assert model_window.active_diagram().find_activity(result["activity_id"]) is None


def test_transport_serves_the_whole_tool_surface(model_window, qapp) -> None:
    """35 tools over real HTTP, including the DFD/bulk additions."""
    server = _serve(model_window, qapp)
    try:
        init = _http(
            qapp, server,
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                        "clientInfo": {"name": "t", "version": "0"}}},
        )
        assert init.status_code == 200

        listed = _http(
            qapp, server, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        )
        names = {t["name"] for t in listed.json()["result"]["tools"]}
        expected = {
            "set_level_type", "list_levels", "list_owners", "get_activity",
            "apply_label_style", "fit_boxes", "break_arrow", "move_activities",
            "rename_stream", "duplicate_activity", "undecompose_activity",
            "decompose_activity", "validate", "get_model",
        }
        assert expected <= names, expected - names
        assert len(names) == 35, sorted(names)

        called = _http(
            qapp, server,
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "list_levels", "arguments": {}}},
        )
        assert called.status_code == 200
        payload = called.json()["result"]
        assert "levels" in json.dumps(payload)
    finally:
        server.stop()
