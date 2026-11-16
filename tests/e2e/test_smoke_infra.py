"""Smoke test suite for E2E testing infrastructure and conftest fixtures.

Asserts that all fixtures initialize cleanly, return valid data structures,
enforce FIPS 183 / ГОСТ Р 50.1.028-2001 invariants, and pass 100% under pytest.
"""

from __future__ import annotations

import copy
import io
import math
import os
import sys
import threading
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List

import pytest
from PySide6.QtGui import QGuiApplication, QImage, QPainter

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from slop_ramus.core.enums import ConnectionType, PortSide, TunnelType
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, FRectangle, Point, Port

try:
    from conftest import (
        E2ETempDir,
        MCPStdioRunner,
        build_synthetic_rsf_v1,
        build_synthetic_rsf_v2,
        decode_bytea_hex,
        encode_bytea_hex,
    )
except ImportError:
    from tests.e2e.conftest import (  # type: ignore[no-redef]
        E2ETempDir,
        MCPStdioRunner,
        build_synthetic_rsf_v1,
        build_synthetic_rsf_v2,
        decode_bytea_hex,
        encode_bytea_hex,
    )


def test_smoke_headless_env(headless_env: str) -> None:
    """Smoke test: headless_env sets QT_QPA_PLATFORM=offscreen and supports offscreen drawing."""
    assert headless_env == "offscreen"
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"

    app = QGuiApplication.instance()
    if not isinstance(app, QGuiApplication):
        app = QGuiApplication([])
    assert app.platformName() == "offscreen"

    img = QImage(64, 64, QImage.Format.Format_ARGB32)
    painter = QPainter(img)
    painter.fillRect(0, 0, 64, 64, 0x00FF00)
    painter.end()

    assert img.width() == 64 and img.height() == 64
    assert img.sizeInBytes() > 0


def test_smoke_tmp_e2e_dir(tmp_e2e_dir: E2ETempDir) -> None:
    """Smoke test: tmp_e2e_dir provides isolated directory and rich file helper methods."""
    assert isinstance(tmp_e2e_dir, E2ETempDir)
    assert tmp_e2e_dir.path.exists() and tmp_e2e_dir.path.is_dir()

    # Text writing and reading
    tpath = tmp_e2e_dir.write_text("sub/hello.txt", "hello world")
    assert tpath.exists()
    assert tmp_e2e_dir.read_text("sub/hello.txt") == "hello world"

    # JSON writing and reading
    jpath = tmp_e2e_dir.write_json("models/model.json", {"name": "Test", "count": 3})
    assert jpath.exists()
    assert tmp_e2e_dir.read_json("models/model.json")["name"] == "Test"

    # Binary writing and reading (constructed safely without null bytes in source code)
    bpath = tmp_e2e_dir.write_bytes("archive.bin", bytes([0x50, 0x4B, 0x03, 0x04]))
    assert tmp_e2e_dir.read_bytes("archive.bin") == bytes([0x50, 0x4B, 0x03, 0x04])

    # Existence checks
    assert tmp_e2e_dir.exists("sub/hello.txt")
    assert not tmp_e2e_dir.exists("nonexistent.txt")

    # Subdirectory creation and file listing
    tmp_e2e_dir.mkdir("nested/dir")
    tmp_e2e_dir.write_text("nested/dir/inner.txt", "inner")
    all_files = tmp_e2e_dir.list_files(recursive=True)
    assert len(all_files) >= 4

    # Division operator and path-like protocol
    div_path = tmp_e2e_dir / "custom.txt"
    div_path.write_text("div content", encoding="utf-8")
    assert tmp_e2e_dir.read_text("custom.txt") == "div content"
    assert os.fspath(tmp_e2e_dir) == str(tmp_e2e_dir.path)

    # Path traversal protection checks
    with pytest.raises(ValueError, match="Path traversal detected"):
        tmp_e2e_dir.file_path("../../outside.txt")
    with pytest.raises(ValueError, match="Path traversal detected"):
        tmp_e2e_dir.file_path("/etc/passwd")
    with pytest.raises(ValueError, match="Path traversal detected"):
        tmp_e2e_dir.write_text("../forbidden.txt", "content")
    with pytest.raises(ValueError, match="Path traversal detected"):
        tmp_e2e_dir.read_text("../../etc/passwd")
    with pytest.raises(ValueError, match="Path traversal detected"):
        tmp_e2e_dir.exists("../escape")
    with pytest.raises(ValueError, match="Path traversal detected"):
        _ = tmp_e2e_dir / "../../outside"


def test_smoke_mcp_stdio_runner(mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
    """Smoke test: mcp_stdio_runner launches, completes handshake, lists tools, calls tool, and cleans up."""
    with mcp_stdio_runner(use_mock=True) as runner:
        assert runner.is_alive()

        # Handshake
        init_resp = runner.initialize()
        assert "result" in init_resp
        assert init_resp["result"]["serverInfo"]["name"] == "ramus-diagram-mcp"
        assert init_resp["result"]["protocolVersion"] == "2024-11-05"

        # Ping
        ping_resp = runner.ping()
        assert "result" in ping_resp

        # Tools list (8 canonical tools)
        tools = runner.list_tools()
        assert len(tools) == 8
        tool_names = {t["name"] for t in tools}
        expected = {
            "create_diagram", "inspect_diagram", "add_activity", "set_activity_properties",
            "add_arrow", "set_arrow_properties", "delete_element", "export_diagram"
        }
        assert expected == tool_names

        # Tool execution
        call_resp = runner.call_tool("create_diagram", {"model_name": "Test Diagram"})
        assert "result" in call_resp
        assert not call_resp["result"]["isError"]

    # Post-context manager cleanup check
    assert not runner.is_alive()


def test_smoke_mcp_stdio_runner_timeout(mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
    """Smoke test: mcp_stdio_runner properly enforces timeouts without blocking test runner."""
    with mcp_stdio_runner(use_mock=True) as runner:
        with pytest.raises(TimeoutError):
            runner.send_request("sleep", {"seconds": 5}, timeout=0.2)


def test_smoke_mcp_stdio_runner_default_command(mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
    """Smoke test: default runner targets slop_ramus.mcp.server and inspects availability."""
    runner = mcp_stdio_runner()
    assert "-m" in runner.command and "slop_ramus.mcp.server" in runner.command
    status = runner.is_server_available()
    assert isinstance(status, bool)
    assert status is True, "Expected slop_ramus.mcp.server module to be importable"


def test_smoke_mcp_stdio_runner_concurrent_requests(mcp_stdio_runner: Callable[..., MCPStdioRunner]) -> None:
    """Smoke test: multiple concurrent threads can safely call send_request without desynchronization."""
    with mcp_stdio_runner(use_mock=True) as runner:
        runner.initialize()
        results: List[Dict[str, Any]] = []
        errors: List[Exception] = []

        def worker(thread_id: int) -> None:
            try:
                for _ in range(5):
                    resp = runner.ping(timeout=2.0)
                    results.append(resp)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0, f"Concurrent requests produced errors: {errors}"
        assert len(results) == 25


def test_smoke_sample_context_diagram(sample_context_diagram_dict: Dict[str, Any]) -> None:
    """Smoke test: sample_context_diagram_dict defines valid A-0 context with 1 box and ICOM arrows."""
    diag = sample_context_diagram_dict
    assert diag["node_number"] == "A-0"
    assert "box" in diag and diag["box"]["node_number"] == "A0"
    bounds = diag["box"]["bounds"]
    assert bounds["width"] > 0 and bounds["height"] > 0
    assert len(diag["arrows"]) >= 4

    # Verify 4 ICOM roles present: Left (Input), Top (Control), Right (Output), Bottom (Mechanism)
    sides = set()
    for a in diag["arrows"]:
        src_side = a["source"].get("side")
        tgt_side = a["target"].get("side")
        if src_side:
            sides.add(src_side)
        if tgt_side:
            sides.add(tgt_side)

    for role in ["left", "top", "right", "bottom"]:
        assert role in sides

    # Verify Manhattan orthogonality of all points
    for arr in diag["arrows"]:
        pts = arr["points"]
        assert len(pts) >= 2
        for i in range(len(pts) - 1):
            assert pts[i][0] == pts[i + 1][0] or pts[i][1] == pts[i + 1][1]


def test_smoke_sample_decomp_diagram(sample_decomp_diagram_dict: Dict[str, Any]) -> None:
    """Smoke test: sample_decomp_diagram_dict satisfies 3-6 boxes rule, dominance diagonal, and 30px stubs."""
    decomp = sample_decomp_diagram_dict
    assert decomp["node_number"] == "A0"
    activities = decomp["activities"]
    assert 3 <= len(activities) <= 6

    # Verify dominance diagonal layout: x and y strictly increasing
    for i in range(len(activities) - 1):
        assert activities[i]["bounds"]["x"] < activities[i + 1]["bounds"]["x"]
        assert activities[i]["bounds"]["y"] < activities[i + 1]["bounds"]["y"]

    # Verify Manhattan orthogonality of all arrows
    for arr in decomp["arrows"]:
        pts = arr["points"]
        assert len(pts) >= 2
        for i in range(len(pts) - 1):
            assert pts[i][0] == pts[i + 1][0] or pts[i][1] == pts[i + 1][1]

    # Verify 30px boundary stubs
    for arr in decomp["arrows"]:
        if arr["source"]["type"] == "boundary":
            p0, p1 = arr["points"][0], arr["points"][1]
            dist = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            assert dist == pytest.approx(30.0), f"Boundary entry stub for {arr['name']} is {dist}px, expected 30.0px"
        elif arr["target"]["type"] == "boundary":
            p0, p1 = arr["points"][-2], arr["points"][-1]
            dist = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            assert dist == pytest.approx(30.0), f"Boundary exit stub for {arr['name']} is {dist}px, expected 30.0px"

    # Verify feedback loop exists (from downstream act_4 back to upstream act_1 with 6 points)
    feedback_arrows = [
        a for a in decomp["arrows"]
        if a["source"].get("activity_id") == "act_4" and a["target"].get("activity_id") == "act_1"
    ]
    assert len(feedback_arrows) >= 1
    assert len(feedback_arrows[0]["points"]) == 6


def test_smoke_sample_model_dict(
    sample_model_dict: Dict[str, Any],
    sample_idef0_model_dict: Dict[str, Any],
) -> None:
    """Smoke test: sample_model_dict contains complete valid root document embedding both diagrams."""
    assert sample_model_dict["schema_version"] == "1.0.0"
    assert "metadata" in sample_model_dict
    assert "streams" in sample_model_dict and len(sample_model_dict["streams"]) >= 7
    assert "model" in sample_model_dict
    assert "context_diagram" in sample_model_dict["model"]
    assert len(sample_model_dict["model"]["decompositions"]) >= 1

    # Verify alias returns equivalent structure
    assert sample_model_dict == sample_idef0_model_dict


def test_smoke_sample_rsf_bytes_v1(sample_rsf_bytes_v1: bytes) -> None:
    """Smoke test: sample_rsf_bytes_v1 is a valid ZIP archive containing v1 visual datas XML."""
    assert zipfile.is_zipfile(io.BytesIO(sample_rsf_bytes_v1))
    with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v1)) as z:
        names = z.namelist()
        assert "data/application_metadata.xml" in names
        assert "data/IDEF0/attribute_visual_datas.xml" in names
        # v1 archives do not have separate relational sector points/properties tables
        assert "data/IDEF0/attribute_sector_points.xml" not in names


def test_smoke_sample_rsf_bytes_v2(sample_rsf_bytes_v2: bytes) -> None:
    """Smoke test: sample_rsf_bytes_v2 is a valid ZIP archive containing v2 tabular sector XMLs."""
    assert zipfile.is_zipfile(io.BytesIO(sample_rsf_bytes_v2))
    with zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v2)) as z:
        names = z.namelist()
        assert "data/application_metadata.xml" in names
        assert "data/IDEF0/attribute_sector_points.xml" in names
        assert "data/IDEF0/attribute_sector_properties.xml" in names
        # Check that TEXT_HIEGHT column is present in attribute_sector_properties.xml
        props_content = z.read("data/IDEF0/attribute_sector_properties.xml").decode("utf-8")
        assert "TEXT_HIEGHT" in props_content


def test_smoke_build_synthetic_rsf_v1() -> None:
    """Smoke test: build_synthetic_rsf_v1 produces valid in-memory v1 archive directly."""
    data = build_synthetic_rsf_v1()
    assert zipfile.is_zipfile(io.BytesIO(data))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        assert "data/application_metadata.xml" in names
        assert "data/IDEF0/attribute_visual_datas.xml" in names
        assert "data/IDEF0/attribute_sector_points.xml" not in names


def test_smoke_build_synthetic_rsf_v2() -> None:
    """Smoke test: build_synthetic_rsf_v2 produces valid in-memory v2 archive directly."""
    data = build_synthetic_rsf_v2()
    assert zipfile.is_zipfile(io.BytesIO(data))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        assert "data/application_metadata.xml" in names
        assert "data/IDEF0/attribute_sector_points.xml" in names
        assert "data/IDEF0/attribute_sector_properties.xml" in names
        props_content = z.read("data/IDEF0/attribute_sector_properties.xml").decode("utf-8")
        assert "TEXT_HIEGHT" in props_content


def test_smoke_reference_bytea_codec(reference_bytea_codec: Any) -> None:
    """Smoke test: reference_bytea_codec implements +128/-128 signed byte hex codec."""
    # 256-byte round trip
    raw = bytes(range(256))
    encoded = reference_bytea_codec.encode(raw)
    decoded = reference_bytea_codec.decode(encoded)
    assert decoded == raw

    # Signed byte boundary values
    assert reference_bytea_codec.encode(bytes([0])) == "80"
    assert reference_bytea_codec.decode("80") == bytes([0])
    assert reference_bytea_codec.encode(bytes([127])) == "FF"
    assert reference_bytea_codec.decode("FF") == bytes([127])
    assert reference_bytea_codec.encode(bytes([128])) == "00"
    assert reference_bytea_codec.decode("00") == bytes([128])
    assert reference_bytea_codec.encode(bytes([255])) == "7F"
    assert reference_bytea_codec.decode("7F") == bytes([255])

    # Module helper functions
    assert encode_bytea_hex(bytes([0])) == "80"
    assert decode_bytea_hex("80") == bytes([0])

    # Empty inputs
    assert reference_bytea_codec.encode(b"") == ""
    assert reference_bytea_codec.decode("") == b""

    # Error handling
    with pytest.raises(ValueError, match="even"):
        reference_bytea_codec.decode("808")
    with pytest.raises(ValueError, match="Invalid hexadecimal"):
        reference_bytea_codec.decode("8G")
    with pytest.raises(TypeError):
        reference_bytea_codec.encode("not bytes")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        reference_bytea_codec.decode(123)  # type: ignore[arg-type]

    # Strict hex validation (disallowing whitespace and signs)
    for bad in ["8\n", "8\t", "+8", " 8", "8 ", "-8", "80  ", "80\n\n", "80+0"]:
        with pytest.raises(ValueError, match="Invalid hexadecimal"):
            reference_bytea_codec.decode(bad)


def test_smoke_reference_icom_validator(
    reference_icom_validator: Any,
    sample_context_diagram_dict: Dict[str, Any],
    sample_decomp_diagram_dict: Dict[str, Any],
    sample_model_dict: Dict[str, Any],
) -> None:
    """Smoke test: reference_icom_validator checks balance report structure and discrepancy logic."""
    # 1. Balanced baseline (passing diagram dicts)
    res = reference_icom_validator(sample_context_diagram_dict, sample_decomp_diagram_dict)
    assert res["is_balanced"] is True
    assert res["context_boundary_arrows_count"] == 7
    assert res["decomposition_boundary_arrows_count"] == 7
    assert "missing_on_decomp" in res
    assert "phantom_on_decomp" in res
    assert "missing_on_decomposition" in res
    assert "phantom_on_decomposition" in res
    assert len(res["missing_on_decomp"]) == 0
    assert len(res["phantom_on_decomp"]) == 0
    assert len(res["side_mismatches"]) == 0
    assert res["dangling_sectors_count"] == 0

    # 2. Balanced baseline (passing arrows lists)
    res_arrows = reference_icom_validator(sample_context_diagram_dict["arrows"], sample_decomp_diagram_dict["arrows"])
    assert res_arrows["is_balanced"] is True

    # 3. Balanced baseline (passing full model dict)
    res_model = reference_icom_validator(sample_model_dict)
    assert res_model["is_balanced"] is True

    # 4. Missing arrow detection
    decomp_missing = copy.deepcopy(sample_decomp_diagram_dict)
    decomp_missing["arrows"] = [a for a in decomp_missing["arrows"] if a["name"] != "Quality Standards"]
    res_missing = reference_icom_validator(sample_context_diagram_dict, decomp_missing)
    assert res_missing["is_balanced"] is False
    assert "Quality Standards" in res_missing["missing_on_decomposition"]

    # 5. Phantom arrow detection
    decomp_phantom = copy.deepcopy(sample_decomp_diagram_dict)
    decomp_phantom["arrows"].append({
        "id": "phantom_arr",
        "stream_ref": "phantom_stream",
        "name": "Phantom Stream",
        "source": {"type": "boundary", "side": "left"},
        "target": {"type": "activity", "activity_id": "act_1", "side": "left"},
        "points": [[40.0, 110.0], [70.0, 110.0], [80.0, 110.0]]
    })
    res_phantom = reference_icom_validator(sample_context_diagram_dict, decomp_phantom)
    assert res_phantom["is_balanced"] is False
    assert "Phantom Stream" in res_phantom["phantom_on_decomposition"]

    # 6. Side mismatch detection
    decomp_mismatch = copy.deepcopy(sample_decomp_diagram_dict)
    for a in decomp_mismatch["arrows"]:
        if a["name"] == "Quality Standards":
            a["source"]["side"] = "left"
    res_mismatch = reference_icom_validator(sample_context_diagram_dict, decomp_mismatch)
    assert res_mismatch["is_balanced"] is False
    assert "Quality Standards (Context: top, Decomp: left)" in res_mismatch["side_mismatches"]

    # 7. Dangling sector detection
    decomp_dangling = copy.deepcopy(sample_decomp_diagram_dict)
    decomp_dangling["arrows"].append({
        "id": "dangling_arr",
        "stream_ref": "dangling_stream",
        "name": "Dangling Stream",
        "source": {"type": "boundary", "side": "left"},
        "target": {"type": "activity", "activity_id": "nonexistent_activity", "side": "left"},
        "points": [[40.0, 110.0], [80.0, 110.0]]
    })
    res_dangling = reference_icom_validator(sample_context_diagram_dict, decomp_dangling)
    assert res_dangling["is_balanced"] is False
    assert res_dangling["dangling_sectors_count"] == 1


def test_smoke_reference_icom_validator_domain_objects(reference_icom_validator: Any) -> None:
    """Smoke test: reference_icom_validator with pure-Python domain metamodel objects.

    Exercises:
    1. Balanced baseline covering all 4 ICOM roles (Input, Output, Control, Mechanism)
    2. Missing arrow detection on decomposition
    3. Phantom arrow detection on decomposition
    4. Side mismatch detection on decomposition
    5. Dangling sector detection with missing / invalid activity_id
    6. Tunneling exclusion: soft-tunneled context arrow & hard-tunneled decomposition arrow
    """
    # 1. Balanced baseline
    ctx = Diagram(id="ctx", title="A-0 Context", node_index="A-0")
    b0 = ActivityBox(id="act_0", node_number="A0", name="Context Activity", bounds=FRectangle(100, 100, 120, 80))
    ctx.add_activity(b0)

    # 4 ICOM boundary arrows
    # Input (side=LEFT=2, start=BORDER=0, end=FUNCTION=1)
    ctx.add_segment(ArrowSegment("a_in", "s_in", "Input Flow",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_0"),
        points=[Point(0, 140), Point(100, 140)]))
    # Output (side=RIGHT=0, start=FUNCTION=1, end=BORDER=0)
    ctx.add_segment(ArrowSegment("a_out", "s_out", "Output Flow",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_0"),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        points=[Point(220, 140), Point(320, 140)]))
    # Control (side=TOP=3, start=BORDER=0, end=FUNCTION=1)
    ctx.add_segment(ArrowSegment("a_ctrl", "s_ctrl", "Control Flow",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="act_0"),
        points=[Point(160, 0), Point(160, 100)]))
    # Mechanism (side=BOTTOM=1, start=BORDER=0, end=FUNCTION=1)
    ctx.add_segment(ArrowSegment("a_mech", "s_mech", "Mechanism Flow",
        start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="act_0"),
        points=[Point(160, 180), Point(160, 260)]))

    # Child decomposition diagram
    decomp = Diagram(id="decomp", title="A0 Decomposition", node_index="A0", parent_activity_id="act_0")
    b1 = ActivityBox(id="act_1", node_number="A1", name="Step 1", bounds=FRectangle(60, 60, 80, 50))
    b2 = ActivityBox(id="act_2", node_number="A2", name="Step 2", bounds=FRectangle(180, 150, 80, 50))
    decomp.add_activity(b1)
    decomp.add_activity(b2)

    decomp.add_segment(ArrowSegment("c_in", "s_in", "Input Flow",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_1"),
        points=[Point(0, 85), Point(60, 85)]))
    decomp.add_segment(ArrowSegment("c_ctrl", "s_ctrl", "Control Flow",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="act_1"),
        points=[Point(100, 0), Point(100, 60)]))
    decomp.add_segment(ArrowSegment("c_out", "s_out", "Output Flow",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_2"),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        points=[Point(260, 175), Point(320, 175)]))
    decomp.add_segment(ArrowSegment("c_mech", "s_mech", "Mechanism Flow",
        start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="act_2"),
        points=[Point(220, 200), Point(220, 260)]))
    # Internal flow between b1 and b2
    decomp.add_segment(ArrowSegment("c_internal", "s_int", "Internal State",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_2"),
        points=[Point(140, 85), Point(160, 85), Point(160, 175), Point(180, 175)]))

    res_baseline = reference_icom_validator(ctx, decomp)
    assert res_baseline["is_balanced"] is True
    assert res_baseline["context_boundary_arrows_count"] == 4
    assert res_baseline["decomposition_boundary_arrows_count"] == 4
    assert len(res_baseline["missing_on_decomposition"]) == 0
    assert len(res_baseline["phantom_on_decomposition"]) == 0
    assert len(res_baseline["side_mismatches"]) == 0
    assert res_baseline["dangling_sectors_count"] == 0

    # 2. Missing arrow detection
    decomp_missing = Diagram(id="decomp_missing", node_index="A0", parent_activity_id="act_0")
    decomp_missing.add_activity(b1)
    decomp_missing.add_activity(b2)
    # Add all except Output Flow
    for seg in decomp.segments:
        if seg.stream_name != "Output Flow":
            decomp_missing.add_segment(seg)

    res_missing = reference_icom_validator(ctx, decomp_missing)
    assert res_missing["is_balanced"] is False
    assert res_missing["missing_on_decomposition"] == ["Output Flow"]
    assert res_missing["decomposition_boundary_arrows_count"] == 3

    # 3. Phantom arrow detection
    decomp_phantom = Diagram(id="decomp_phantom", node_index="A0", parent_activity_id="act_0")
    decomp_phantom.add_activity(b1)
    decomp_phantom.add_activity(b2)
    for seg in decomp.segments:
        decomp_phantom.add_segment(seg)
    decomp_phantom.add_segment(ArrowSegment("c_extra", "s_extra", "Extra Flow",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_1"),
        points=[Point(0, 95), Point(60, 95)]))

    res_phantom = reference_icom_validator(ctx, decomp_phantom)
    assert res_phantom["is_balanced"] is False
    assert res_phantom["phantom_on_decomposition"] == ["Extra Flow"]
    assert res_phantom["decomposition_boundary_arrows_count"] == 5

    # 4. Side mismatch detection
    decomp_mismatch = Diagram(id="decomp_mismatch", node_index="A0", parent_activity_id="act_0")
    decomp_mismatch.add_activity(b1)
    decomp_mismatch.add_activity(b2)
    for seg in decomp.segments:
        if seg.stream_name == "Input Flow":
            # Change boundary port side from LEFT (2) to TOP (3)
            decomp_mismatch.add_segment(ArrowSegment("c_in_mis", "s_in", "Input Flow",
                start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
                end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_1"),
                points=[Point(80, 0), Point(80, 60)]))
        else:
            decomp_mismatch.add_segment(seg)

    res_mismatch = reference_icom_validator(ctx, decomp_mismatch)
    assert res_mismatch["is_balanced"] is False
    assert "Input Flow (Context: left, Decomp: top)" in res_mismatch["side_mismatches"]

    # 5. Dangling sector detection
    decomp_dangling = Diagram(id="decomp_dangling", node_index="A0", parent_activity_id="act_0")
    decomp_dangling.add_activity(b1)
    decomp_dangling.add_activity(b2)
    for seg in decomp.segments:
        decomp_dangling.add_segment(seg)
    decomp_dangling.add_segment(ArrowSegment("c_dang", "s_dang", "Dangling Flow",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="nonexistent_act"),
        points=[Point(0, 110), Point(60, 110)]))

    res_dangling = reference_icom_validator(ctx, decomp_dangling)
    assert res_dangling["is_balanced"] is False
    assert res_dangling["dangling_sectors_count"] == 1

    # 6. Tunneling exclusion
    ctx_tun = Diagram(id="ctx_tun", node_index="A-0")
    ctx_tun.add_activity(b0)
    for seg in ctx.segments:
        ctx_tun.add_segment(seg)
    # Add soft-tunneled guideline on parent (omitted on child)
    ctx_tun.add_segment(ArrowSegment("a_tun", "s_tun", "Soft Tunneled Parent Guideline",
        start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER, tunnel_type=TunnelType.SOFT),
        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="act_0"),
        points=[Point(180, 0), Point(180, 100)]))

    decomp_tun = Diagram(id="decomp_tun", node_index="A0", parent_activity_id="act_0")
    decomp_tun.add_activity(b1)
    decomp_tun.add_activity(b2)
    for seg in decomp.segments:
        decomp_tun.add_segment(seg)
    # Add hard-tunneled stub on child (untracked on parent)
    decomp_tun.add_segment(ArrowSegment("c_hard", "s_hard", "Hard Tunneled Child Stub",
        start_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.BORDER, tunnel_type=TunnelType.HARD),
        end_port=Port(side=PortSide.BOTTOM, connection_type=ConnectionType.FUNCTION, activity_id="act_2"),
        points=[Point(240, 200), Point(240, 260)]))

    res_tun = reference_icom_validator(ctx_tun, decomp_tun)
    assert res_tun["is_balanced"] is True
    assert res_tun["context_boundary_arrows_count"] == 4
    assert res_tun["decomposition_boundary_arrows_count"] == 4
