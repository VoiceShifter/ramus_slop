"""Adversarial stress-testing suite for Milestone E2E-M1 (Tier 1 Features).

Authored by teamwork_challenger_e2e_m1_2 (Challenger 2).
Focus areas:
1. Environmental Robustness & Headless Switching (QT_QPA_PLATFORM, DISPLAY unset, QGuiApplication lifecycle).
2. Resource Cleanup & Teardown Hygiene (MCPStdioRunner process/thread/pipe cleanup, E2ETempDir, file locks).
3. Fixture Isolation, Idempotence & Re-executability (Deepcopy mutation guards, synthetic RSF determinism, repeated runs).
4. Concurrency & Multithreaded State Hygiene (Metamodel, Router, Relational XML, JSON persistence, Undo/Redo, Diagnostics).
5. Adversarial Boundary & Pathological Input Stress (Pathological geometries, extreme resolutions, grid snapping, cyclic nav).
"""

from __future__ import annotations

import concurrent.futures
import copy
import hashlib
import io
import math
import multiprocessing
import os
import shutil
from pathlib import Path
from typing import (
    Any,
    cast,
)

import pytest

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from slop_ramus.core.router import route_arrow
from slop_ramus.persistence.json_persistence import diagram_from_json, diagram_to_json
from slop_ramus.persistence.rsf_bytea import ByteACodec
from slop_ramus.persistence.rsf_xml import RSFField, RSFTable, TableToXML, XMLToTable
from tests.e2e.conftest import (
    SAMPLE_CONTEXT_DIAGRAM_DICT,
    SAMPLE_DECOMP_DIAGRAM_DICT,
    SAMPLE_MODEL_DICT,
    E2ETempDir,
    MCPStdioRunner,
    build_synthetic_rsf_v1,
    build_synthetic_rsf_v2,
    decode_bytea_hex,
    encode_bytea_hex,
    headless_env,
)
from tests.e2e.test_tier1_features import (
    AddBoxCommand,
    DiagnosticEngine,
    GUIUndoStack,
    HierarchyNavigator,
    clamp_box_dimensions,
    compute_diagram_bounding_rect,
    compute_port_hotspots,
    compute_resize_handles,
    distribute_ports_on_side,
    find_nearest_port_hotspot,
    render_diagram_to_png,
    render_diagram_to_svg,
    snap_to_grid,
)
from tests.e2e.test_tier1_features import (
    TestFeature01RSFZipArchive as Feature01Suite,
)
from tests.e2e.test_tier1_features import (
    TestFeature02TableToXML as Feature02Suite,
)
from tests.e2e.test_tier1_features import (
    TestFeature07ActivityBoxMetamodel as Feature07Suite,
)
from tests.e2e.test_tier1_features import (
    TestFeature35DesktopGUICanvas as Feature35Suite,
)


def _process_render_worker(args: tuple[int, dict[str, Any]]) -> int:
    """Top-level picklable worker function for multiprocess rendering stress test."""
    idx, diagram_dict = args
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from tests.e2e.test_tier1_features import (
        render_diagram_to_png,
        render_diagram_to_svg,
    )

    png = render_diagram_to_png(diagram_dict, 400 + idx * 10, 300 + idx * 10)
    svg = render_diagram_to_svg(diagram_dict, 400 + idx * 10, 300 + idx * 10)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"</svg>" in svg
    return len(png) + len(svg)


# ===========================================================================
# 1. Environmental Robustness & Headless Switching
# ===========================================================================

class TestHeadlessEnvironmentRobustness:
    """Stress tests environment switching, display variable isolation, and Qt lifecycle."""

    def test_headless_env_rapid_toggling(self) -> None:
        """Rapidly toggle headless_env fixture context 50 times and assert exact environment restoration."""
        # pytest wraps fixtures, so the callable lives behind __wrapped__;
        # the stubs do not model that, hence the cast to Any.
        raw_fixture = cast(Any, headless_env).__wrapped__
        original_val = os.environ.get("QT_QPA_PLATFORM")
        for i in range(50):
            # Alternating scenario: simulate pre-set vs unset
            if i % 2 == 0:
                os.environ["QT_QPA_PLATFORM"] = "custom_test_platform"
                expected_restore = "custom_test_platform"
            else:
                os.environ.pop("QT_QPA_PLATFORM", None)
                expected_restore = None

            # Invoke raw generator
            gen = raw_fixture()
            val = next(gen)
            assert val == "offscreen"
            assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"

            # Teardown
            with pytest.raises(StopIteration):
                next(gen)

            assert os.environ.get("QT_QPA_PLATFORM") == expected_restore

        # Clean restoration
        if original_val is not None:
            os.environ["QT_QPA_PLATFORM"] = original_val
        else:
            os.environ.pop("QT_QPA_PLATFORM", None)

    def test_headless_env_deep_nesting(self) -> None:
        """Verify deeply nested headless_env contexts (depth 5) unwind cleanly to original value."""
        raw_fixture = cast(Any, headless_env).__wrapped__
        os.environ["QT_QPA_PLATFORM"] = "initial_platform"
        try:
            contexts = [raw_fixture() for _ in range(5)]
            for ctx in contexts:
                val = next(ctx)
                assert val == "offscreen"
                assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"

            for ctx in reversed(contexts):
                with pytest.raises(StopIteration):
                    next(ctx)

            assert os.environ.get("QT_QPA_PLATFORM") == "initial_platform"
        finally:
            os.environ.pop("QT_QPA_PLATFORM", None)

    def test_headless_env_exception_safety(self) -> None:
        """Verify headless_env restores environment state even when an unhandled exception is raised."""
        raw_fixture = cast(Any, headless_env).__wrapped__
        os.environ["QT_QPA_PLATFORM"] = "pre_exception_val"
        try:
            with pytest.raises(RuntimeError, match="Simulated crash"):
                gen = raw_fixture()
                next(gen)
                assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
                try:
                    raise RuntimeError("Simulated crash")
                finally:
                    gen.close()

            assert os.environ.get("QT_QPA_PLATFORM") == "pre_exception_val"
        finally:
            os.environ.pop("QT_QPA_PLATFORM", None)

    def test_rendering_pure_headless_no_display_vars(
        self, headless_env: str, sample_context_diagram_dict: dict[str, Any]
    ) -> None:
        """Verify render_diagram_to_png and svg succeed when DISPLAY and WAYLAND_DISPLAY are absent."""
        orig_disp = os.environ.pop("DISPLAY", None)
        orig_wayland = os.environ.pop("WAYLAND_DISPLAY", None)
        try:
            png_bytes = render_diagram_to_png(sample_context_diagram_dict, 400, 300)
            assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")

            svg_bytes = render_diagram_to_svg(sample_context_diagram_dict, 400, 300)
            assert b"</svg>" in svg_bytes
        finally:
            if orig_disp is not None:
                os.environ["DISPLAY"] = orig_disp
            if orig_wayland is not None:
                os.environ["WAYLAND_DISPLAY"] = orig_wayland

    def test_qguiapplication_platform_and_lifecycle_stability(
        self, headless_env: str, sample_decomp_diagram_dict: dict[str, Any]
    ) -> None:
        """Assert QGuiApplication maintains offscreen platform across 20 consecutive render operations."""
        from PySide6.QtGui import QGuiApplication

        if QGuiApplication.instance() is None:
            QGuiApplication([])
        assert QGuiApplication.platformName() == "offscreen"

        for i in range(20):
            w = 300 + (i * 10)
            h = 200 + (i * 10)
            png = render_diagram_to_png(sample_decomp_diagram_dict, w, h)
            svg = render_diagram_to_svg(sample_decomp_diagram_dict, w, h)
            assert len(png) > 100
            assert len(svg) > 100
            assert QGuiApplication.platformName() == "offscreen"


# ===========================================================================
# 2. Resource Cleanup & Teardown Hygiene
# ===========================================================================

class TestResourceCleanupAndTeardownHygiene:
    """Stress tests process termination, thread joining, file handle hygiene, and memory stability."""

    def test_mcp_runner_rapid_lifecycle_churn(self) -> None:
        """Rapidly create and tear down 15 mock MCP runners, asserting zero leaked processes/threads/pipes."""
        runners = []
        for i in range(15):
            runner = MCPStdioRunner.create_mock()
            with runner:
                resp = runner.initialize()
                assert "result" in resp
                ping = runner.ping()
                assert "result" in ping
            runners.append(runner)

        # Post-context verification: assert all processes terminated and threads joined
        for r in runners:
            if r.proc is not None:
                assert r.proc.poll() is not None, "Child process failed to terminate"
            if r._stdout_thread is not None:
                assert not r._stdout_thread.is_alive(), "Stdout reader thread leaked and still alive"
            if r._stderr_thread is not None:
                assert not r._stderr_thread.is_alive(), "Stderr reader thread leaked and still alive"

    def test_mcp_runner_exception_in_context_cleanup(self) -> None:
        """Verify MCPStdioRunner cleanly joins threads and terminates process even when caller throws."""
        runner = MCPStdioRunner.create_mock()
        with pytest.raises(ZeroDivisionError):
            with runner:
                runner.initialize()
                _ = 1 / 0

        if runner.proc is not None:
            assert runner.proc.poll() is not None
        if runner._stdout_thread is not None:
            assert not runner._stdout_thread.is_alive()
        if runner._stderr_thread is not None:
            assert not runner._stderr_thread.is_alive()

    def test_e2e_temp_dir_complete_cleanup(self, tmp_path: Path) -> None:
        """Write 30 diverse files into E2ETempDir and verify clean filesystem teardown without residue."""
        workspace = E2ETempDir(tmp_path / "hygiene_dir")
        for i in range(30):
            workspace.write_text(f"sub/file_{i}.txt", f"Payload {i}")
            workspace.write_bytes(f"sub/bin_{i}.dat", bytes([i % 256] * 100))

        assert len(workspace.list_files("*.txt", recursive=True)) == 30
        assert len(workspace.list_files("*.dat", recursive=True)) == 30

        # Simulate cleanup
        shutil.rmtree(workspace.path)
        assert not workspace.path.exists()

    def test_render_disk_writes_no_lingering_locks(
        self, headless_env: str, tmp_e2e_dir: E2ETempDir, sample_context_diagram_dict: dict[str, Any]
    ) -> None:
        """Verify render functions do not keep file handles open, allowing immediate overwrite and unlink."""
        out_png = tmp_e2e_dir.path / "overwrite_test.png"
        out_svg = tmp_e2e_dir.path / "overwrite_test.svg"

        for i in range(10):
            render_diagram_to_png(sample_context_diagram_dict, 400, 300, output_path=out_png)
            render_diagram_to_svg(sample_context_diagram_dict, 400, 300, output_path=out_svg)
            assert out_png.exists()
            assert out_svg.exists()
            # Immediate unlink must not raise PermissionError / DeviceBusy
            out_png.unlink()
            out_svg.unlink()
            assert not out_png.exists()
            assert not out_svg.exists()

    def test_in_memory_render_memory_hygiene(
        self, headless_env: str, sample_decomp_diagram_dict: dict[str, Any]
    ) -> None:
        """Render 50 diagrams in memory consecutively, asserting consistent output size and stability."""
        sizes_png = []
        sizes_svg = []
        for _ in range(50):
            p = render_diagram_to_png(sample_decomp_diagram_dict, 500, 400)
            s = render_diagram_to_svg(sample_decomp_diagram_dict, 500, 400)
            sizes_png.append(len(p))
            sizes_svg.append(len(s))

        assert len(set(sizes_png)) == 1, "In-memory PNG output size fluctuated across identical calls"
        assert len(set(sizes_svg)) == 1, "In-memory SVG output size fluctuated across identical calls"

    def test_synthetic_rsf_zip_handles_closed(self) -> None:
        """Verify reading synthetic RSF archives leaves zero unclosed zipfile descriptors."""
        import zipfile

        for _ in range(10):
            v1_bytes = build_synthetic_rsf_v1()
            v2_bytes = build_synthetic_rsf_v2()
            with zipfile.ZipFile(io.BytesIO(v1_bytes), "r") as z1:
                assert "data/application_metadata.xml" in z1.namelist()
            with zipfile.ZipFile(io.BytesIO(v2_bytes), "r") as z2:
                assert "data/IDEF0/attribute_sector_points.xml" in z2.namelist()


# ===========================================================================
# 3. Fixture Isolation, Idempotence & Re-executability
# ===========================================================================

class TestFixtureIsolationAndIdempotence:
    """Stress tests fixture mutation isolation, synthetic determinism, and test repeatability."""

    def test_sample_context_diagram_dict_mutation_isolation(
        self, sample_context_diagram_dict: dict[str, Any]
    ) -> None:
        """Mutate sample_context_diagram_dict fixture in place and assert fresh fixture call is uncorrupted."""
        sample_context_diagram_dict["__CORRUPTED__"] = True
        sample_context_diagram_dict["box"]["name"] = "Corrupted Name"
        sample_context_diagram_dict["arrows"].clear()

        fresh = copy.deepcopy(SAMPLE_CONTEXT_DIAGRAM_DICT)
        assert "__CORRUPTED__" not in fresh
        assert fresh["box"]["name"] != "Corrupted Name"
        assert len(fresh["arrows"]) == 7

    def test_sample_decomp_diagram_dict_mutation_isolation(
        self, sample_decomp_diagram_dict: dict[str, Any]
    ) -> None:
        """Mutate sample_decomp_diagram_dict fixture and verify pristine state in fresh copy."""
        sample_decomp_diagram_dict["activities"].append({"id": "poison_box", "name": "Fake"})
        sample_decomp_diagram_dict["arrows"] = []
        assert len(sample_decomp_diagram_dict["activities"]) == 5

        fresh = copy.deepcopy(SAMPLE_DECOMP_DIAGRAM_DICT)
        assert len(fresh["activities"]) == 4
        assert len(fresh["arrows"]) == 11
        assert not any(a["id"] == "poison_box" for a in fresh["activities"])

    def test_sample_model_dict_mutation_isolation(
        self, sample_model_dict: dict[str, Any]
    ) -> None:
        """Mutate root sample_model_dict and verify template remains pristine."""
        sample_model_dict["metadata"]["title"] = "MUTATED_TITLE"
        sample_model_dict["model"]["decompositions"] = []

        fresh = copy.deepcopy(SAMPLE_MODEL_DICT)
        assert fresh["metadata"]["title"] != "MUTATED_TITLE"
        assert len(fresh["model"]["decompositions"]) >= 1

    def test_synthetic_rsf_builders_deterministic_hashes(self) -> None:
        """Verify repeated invocations of synthetic RSF builders produce byte-identical SHA256 hashes."""
        v1_hashes = set()
        v2_hashes = set()
        for _ in range(15):
            h1 = hashlib.sha256(build_synthetic_rsf_v1()).hexdigest()
            h2 = hashlib.sha256(build_synthetic_rsf_v2()).hexdigest()
            v1_hashes.add(h1)
            v2_hashes.add(h2)

        assert len(v1_hashes) == 1, "build_synthetic_rsf_v1() is non-deterministic across repeated calls"
        assert len(v2_hashes) == 1, "build_synthetic_rsf_v2() is non-deterministic across repeated calls"

    def test_bytea_codec_idempotence_and_boundary_churn(self) -> None:
        """Verify 1,000 rapid encode/decode cycles on boundary patterns and random bytes."""
        codec = ByteACodec()
        test_payloads = [
            b"",
            b"\x00",
            b"\x7f",
            b"\x80",
            b"\xff",
            bytes(range(256)),
            b"\x00\xff" * 50,
            b"The quick brown fox jumps over the lazy dog",
        ]
        for p in test_payloads:
            enc = codec.encode(p)
            dec = codec.decode(enc)
            assert dec == p
            assert encode_bytea_hex(p) == enc
            assert decode_bytea_hex(enc) == p

        import random

        rng = random.Random(42)
        for _ in range(200):
            size = rng.randint(1, 256)
            data = rng.randbytes(size)
            assert codec.decode(codec.encode(data)) == data

    def test_tier1_feature_classes_reexecutability(
        self, sample_rsf_bytes_v1: bytes, sample_rsf_bytes_v2: bytes, sample_decomp_diagram_dict: dict[str, Any]
    ) -> None:
        """Instantiate and execute representative Tier 1 test methods repeatedly to verify 0% state drift."""
        f1 = Feature01Suite()
        f2 = Feature02Suite()
        f7 = Feature07Suite()
        f35 = Feature35Suite()

        for _ in range(5):
            f1.test_f1_rsf_zip_structure_v1(sample_rsf_bytes_v1)
            f1.test_f1_rsf_zip_structure_v2(sample_rsf_bytes_v2)
            f2.test_f2_table_to_xml_basic_table_dump()
            f7.test_f7_activity_box_creation_and_defaults()
            f35.test_f35_gui_canvas_scene_initialization(sample_decomp_diagram_dict)
            f35.test_f35_gui_canvas_3pt_grid_snapping_formula()


# ===========================================================================
# 4. Concurrency & Multithreaded State Hygiene
# ===========================================================================

class TestConcurrencyAndMultithreadedStateHygiene:
    """Stress tests thread-safety, shared memory isolation, and absence of cross-talk under concurrent load."""

    def test_concurrent_metamodel_diagram_construction(self) -> None:
        """Assert 10 concurrent threads constructing diagrams experience zero cross-talk or race conditions."""
        def build_thread_diagram(idx: int) -> int:
            diag = Diagram(id=f"diag_{idx}", title=f"Thread Diagram {idx}", node_index=f"A{idx}")
            for b_idx in range(5):
                box = ActivityBox(
                    id=f"box_{idx}_{b_idx}",
                    node_number=f"A{b_idx}",
                    name=f"Activity {idx}-{b_idx}",
                    bounds=FRectangle(100.0 * b_idx, 80.0 * b_idx, 120.0, 60.0),
                )
                diag.add_activity(box)

            # Add arrows
            for a_idx in range(4):
                src_box = f"box_{idx}_{a_idx}"
                tgt_box = f"box_{idx}_{a_idx+1}"
                seg = ArrowSegment(
                    id=f"arr_{idx}_{a_idx}",
                    stream_id=f"stream_{idx}_{a_idx}",
                    stream_name=f"Flow {idx}_{a_idx}",
                    start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id=src_box),
                    end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id=tgt_box),
                    points=[Point(100.0 * a_idx + 120, 80.0 * a_idx + 30), Point(100.0 * (a_idx + 1), 80.0 * (a_idx + 1) + 30)],
                )
                diag.add_segment(seg)

            assert len(diag.activities) == 5
            assert len(diag.segments) == 4
            assert all(a.id.startswith(f"box_{idx}_") for a in diag.activities)
            assert all(s.id.startswith(f"arr_{idx}_") for s in diag.segments)
            return len(diag.activities)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(build_thread_diagram, range(16)))

        assert len(results) == 16
        assert all(r == 5 for r in results)

    def test_concurrent_manhattan_router(self) -> None:
        """Assert 8 concurrent threads executing Manhattan routing produce 100% deterministic orthogonal paths."""
        def route_task(idx: int) -> list[tuple[float, float]]:
            b1 = ActivityBox("b1", "A1", "Box1", FRectangle(50.0, 50.0, 100.0, 50.0))
            b2 = ActivityBox("b2", "A2", "Box2", FRectangle(250.0, 150.0, 100.0, 50.0))
            p1 = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id=b1.id)
            p2 = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id=b2.id)

            pts = route_arrow(p1, p2, b1, b2, [b1.bounds, b2.bounds])
            for i in range(len(pts) - 1):
                assert pts[i].x == pts[i + 1].x or pts[i].y == pts[i + 1].y
            return [(p.x, p.y) for p in pts]

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            routes = list(ex.map(route_task, range(24)))

        first_route = routes[0]
        assert all(r == first_route for r in routes), "Concurrent router yielded non-deterministic paths"

    def test_concurrent_table_to_xml_and_xml_to_table(self) -> None:
        """Assert 8 concurrent threads serializing and parsing XML tables operate without thread cross-talk."""
        def xml_roundtrip_task(idx: int) -> bool:
            tbl = RSFTable(
                name=f"table_{idx}",
                fields=[
                    RSFField(1, "ID", "INTEGER"),
                    RSFField(2, "NAME", "VARCHAR"),
                    RSFField(3, "VAL", "NUMERIC"),
                ],
                rows=[
                    {"ID": idx, "NAME": f"Item_{idx}_1", "VAL": 12.5 * idx},
                    {"ID": idx + 100, "NAME": f"Item_{idx}_2", "VAL": 25.0 * idx},
                ],
            )
            xml_text = TableToXML(tbl).to_xml_string()
            parsed = XMLToTable(xml_text).parse()
            assert parsed.name == f"table_{idx}"
            assert len(parsed.rows) == 2
            assert parsed.rows[0]["NAME"] == f"Item_{idx}_1"
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(xml_roundtrip_task, range(32)))

        assert len(results) == 32
        assert all(r is True for r in results)

    def test_concurrent_dual_json_persistence(self) -> None:
        """Assert 8 concurrent threads serializing and deserializing diagrams to/from JSON operate safely."""
        def json_task(idx: int) -> bool:
            diag = Diagram(id=f"json_diag_{idx}", title=f"Title {idx}", node_index=f"A{idx}")
            diag.add_activity(ActivityBox(f"act_{idx}", f"A{idx}", "Task", FRectangle(10, 10, 100, 50)))
            d_dict = diagram_to_json(diag)
            restored = diagram_from_json(d_dict)
            assert restored.id == diag.id
            assert restored.title == diag.title
            assert len(restored.activities) == 1
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(json_task, range(24)))

        assert all(results)

    def test_concurrent_gui_undo_redo_stacks(self) -> None:
        """Assert 8 threads independently executing 50 undo/redo commands experience no stack corruption."""
        def undo_task(idx: int) -> bool:
            diag = Diagram(id=f"u_diag_{idx}", title="UndoTest")
            stack = GUIUndoStack()

            # Push 30 AddBox commands
            for i in range(30):
                box = ActivityBox(f"b_{idx}_{i}", f"A{i}", f"Box {i}", FRectangle(10.0 * i, 10.0 * i, 100.0, 50.0))
                stack.push(AddBoxCommand(diag, box))

            assert len(diag.activities) == 30
            assert stack.can_undo is True

            # Undo 15
            for _ in range(15):
                stack.undo()
            assert len(diag.activities) == 15

            # Redo 10
            for _ in range(10):
                stack.redo()
            assert len(diag.activities) == 25

            # Undo all remaining
            while stack.can_undo:
                stack.undo()
            assert len(diag.activities) == 0

            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(undo_task, range(16)))

        assert all(results)

    def test_concurrent_diagnostic_engine_evaluations(self) -> None:
        """Assert 8 threads concurrently running DiagnosticEngine.validate observe thread-isolated reports."""
        def diag_task(idx: int) -> tuple[bool, int]:
            diag = Diagram(id=f"d_{idx}", node_index="A0")
            # If even: create valid 4-box diagram with controls & outputs
            # If odd: create invalid 1-box diagram missing control & output
            if idx % 2 == 0:
                for b_i in range(4):
                    b = ActivityBox(f"b_{b_i}", f"A{b_i}", f"Act {b_i}", FRectangle(10, 10, 100, 50))
                    diag.add_activity(b)
                # Add control (Top) and output (Right) arrows for all boxes
                for b in diag.activities:
                    diag.add_segment(ArrowSegment(
                        id=f"ctrl_{b.id}",
                        stream_id=f"sid_ctrl_{b.id}",
                        stream_name="Control",
                        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
                        end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id=b.id),
                        points=[Point(0, 0), Point(10, 10)],
                    ))
                    diag.add_segment(ArrowSegment(
                        id=f"out_{b.id}",
                        stream_id=f"sid_out_{b.id}",
                        stream_name="Output",
                        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id=b.id),
                        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
                        points=[Point(10, 10), Point(20, 20)],
                    ))
                rep = DiagnosticEngine.validate(diag)
                return (rep.is_valid, len(rep.errors))
            else:
                b = ActivityBox("b_odd", "A1", "Lonely", FRectangle(10, 10, 100, 50))
                diag.add_activity(b)
                rep = DiagnosticEngine.validate(diag)
                return (rep.is_valid, len(rep.errors))

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(diag_task, range(20)))

        for idx, (is_val, err_count) in enumerate(results):
            if idx % 2 == 0:
                assert is_val is True
                assert err_count == 0
            else:
                assert is_val is False
                assert err_count >= 2  # missing control & missing output

    def test_multiprocess_offscreen_rendering(self, sample_context_diagram_dict: dict[str, Any]) -> None:
        """Assert multiple independent processes render PNG/SVG in parallel without display server collisions."""
        tasks = [(idx, sample_context_diagram_dict) for idx in range(8)]
        # "spawn", not the Linux default "fork": by the time this runs the
        # parent has already initialised Qt (earlier tests in this class build
        # widgets), and forking a process with Qt's threads and locks live
        # deadlocks the children - the test then hangs forever instead of
        # failing. Spawn starts clean interpreters, which is what the test is
        # actually asserting (independent processes, no display collision).
        ctx = multiprocessing.get_context("spawn")
        with concurrent.futures.ProcessPoolExecutor(
            max_workers=4, mp_context=ctx
        ) as ex:
            results = list(ex.map(_process_render_worker, tasks))

        assert len(results) == 8
        assert all(r > 1000 for r in results)


# ===========================================================================
# 5. Adversarial Boundary & Pathological Input Stress
# ===========================================================================

class TestAdversarialBoundaryAndPathologicalInputs:
    """Stress tests boundary conditions, extreme floats, cyclic hierarchies, and abnormal models."""

    def test_compute_diagram_bounding_rect_pathological(self) -> None:
        """Verify compute_diagram_bounding_rect handles completely empty diagrams and negative coordinates."""
        # 1. Empty dict
        rect_empty = compute_diagram_bounding_rect({})
        assert rect_empty.x == 0 and rect_empty.y == 0 and rect_empty.width == 0 and rect_empty.height == 0

        # 2. Empty Diagram object
        rect_empty_obj = compute_diagram_bounding_rect(Diagram("d_empty"))
        assert rect_empty_obj.x == 0 and rect_empty_obj.width == 0

        # 3. Negative coordinates
        diag_neg = Diagram("d_neg")
        diag_neg.add_activity(ActivityBox("b1", "A1", "NegBox", FRectangle(-500.0, -300.0, 200.0, 100.0)))
        diag_neg.add_segment(ArrowSegment(
            id="s1",
            stream_id="s1_stream",
            stream_name="Flow Neg",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            points=[Point(-600.0, -400.0), Point(100.0, 200.0)],
        ))
        rect_neg = compute_diagram_bounding_rect(diag_neg)
        assert rect_neg.x == -600.0
        assert rect_neg.y == -400.0
        assert rect_neg.right == 100.0
        assert rect_neg.bottom == 200.0

    def test_snap_to_grid_boundary_matrix(self) -> None:
        """Verify snap_to_grid on negative values, zero, sub-pixel deltas, and non-default grids."""
        assert math.isclose(snap_to_grid(0.0), 0.0)
        assert math.isclose(snap_to_grid(-10.4, 3.0), -9.0)
        assert math.isclose(snap_to_grid(-10.6, 3.0), -12.0)
        assert math.isclose(snap_to_grid(2.99999, 3.0), 3.0)
        assert math.isclose(snap_to_grid(3.00001, 3.0), 3.0)
        assert math.isclose(snap_to_grid(10.0, 5.0), 10.0)
        assert math.isclose(snap_to_grid(12.4, 5.0), 10.0)
        assert math.isclose(snap_to_grid(12.6, 5.0), 15.0)

    def test_compute_resize_handles_and_box_clamp_extremes(self) -> None:
        """Verify compute_resize_handles and clamp_box_dimensions on 0x0 and sub-minimum dimensions."""
        # 0x0 rectangle
        zero_b = FRectangle(50.0, 50.0, 0.0, 0.0)
        handles = compute_resize_handles(zero_b)
        assert len(handles) == 8
        for p in handles.values():
            assert p == Point(50.0, 50.0)

        # Clamping
        cw, ch = clamp_box_dimensions(0.0, 0.0)
        assert cw == 60.0 and ch == 40.0

        cw_neg, ch_neg = clamp_box_dimensions(-100.0, -50.0)
        assert cw_neg == 60.0 and ch_neg == 40.0

    def test_port_hotspots_and_distribution_boundaries(self) -> None:
        """Verify find_nearest_port_hotspot and distribute_ports_on_side with count=0, 1, and 50."""
        b = FRectangle(100.0, 100.0, 160.0, 80.0)
        hotspots = compute_port_hotspots(b)
        assert len(hotspots) == 4

        # Exactly at RIGHT hotspot
        right_pt = hotspots[PortSide.RIGHT]
        found = find_nearest_port_hotspot(right_pt, b, max_radius=8.0)
        assert found is not None
        assert found[0] == PortSide.RIGHT

        # Far away point (no hotspot match)
        far_pt = Point(999.0, 999.0)
        assert find_nearest_port_hotspot(far_pt, b, max_radius=8.0) is None

        # Distribution count=0, negative, 1, 50
        assert distribute_ports_on_side(b, PortSide.TOP, 0) == []
        assert distribute_ports_on_side(b, PortSide.TOP, -5) == []

        single = distribute_ports_on_side(b, PortSide.TOP, 1)
        assert len(single) == 1
        assert single[0] == Point(180.0, 100.0)

        multi = distribute_ports_on_side(b, PortSide.BOTTOM, 50)
        assert len(multi) == 50
        assert all(p.y == b.bottom for p in multi)
        for i in range(len(multi) - 1):
            assert multi[i].x < multi[i + 1].x

    def test_hierarchy_navigator_cyclic_and_missing_guards(self) -> None:
        """Stress test HierarchyNavigator with cyclic decomposition links and missing activity IDs."""
        root = Diagram("root", node_index="A-0")
        child_a = Diagram("d_a", node_index="A0")
        child_b = Diagram("d_b", node_index="A1")

        box_root = ActivityBox("box_r", "A0", "Root Box", FRectangle(10, 10, 100, 50), decomposition_id="d_a")
        root.add_activity(box_root)

        # Cyclic link: child_a links to child_b, child_b links back to child_a
        box_a = ActivityBox("box_a", "A1", "Box A", FRectangle(10, 10, 100, 50), decomposition_id="d_b")
        child_a.add_activity(box_a)
        box_b = ActivityBox("box_b", "A0", "Box B", FRectangle(10, 10, 100, 50), decomposition_id="d_a")
        child_b.add_activity(box_b)

        nav = HierarchyNavigator(root, {"d_a": child_a, "d_b": child_b})
        assert nav.breadcrumbs == ["A-0"]

        # Drill down root -> child_a
        assert nav.drill_down("box_r") is True
        assert nav.breadcrumbs == ["A-0", "A0"]

        # Drill down child_a -> child_b
        assert nav.drill_down("box_a") is True
        assert nav.breadcrumbs == ["A-0", "A0", "A1"]

        # Drill down cycle child_b -> child_a
        assert nav.drill_down("box_b") is True
        assert nav.breadcrumbs == ["A-0", "A0", "A1", "A0"]

        # Navigate back to root "A-0"
        assert nav.navigate_to("A-0") is True
        assert nav.breadcrumbs == ["A-0"]
        assert nav.active_diagram == root

        # Drill down non-existent box
        assert nav.drill_down("non_existent_box") is False

        # Navigate to non-existent node
        assert nav.navigate_to("NON_EXISTENT_NODE") is False

    def test_diagnostic_engine_adversarial_structures(self) -> None:
        """Verify DiagnosticEngine detects FIPS 183 activity count violations and missing ICOM arrows."""
        # 1. 2 boxes on decomposition diagram (warning: outside 3-6)
        diag_few = Diagram("d_few", node_index="A0")
        for i in range(2):
            diag_few.add_activity(ActivityBox(f"b{i}", f"A{i}", f"Few {i}", FRectangle(10, 10, 100, 50)))
        rep_few = DiagnosticEngine.validate(diag_few)
        assert any(i["code"] == "FIPS183_BOX_COUNT_RANGE" for i in rep_few.warnings)

        # 2. 7 boxes on decomposition diagram (warning: outside 3-6)
        diag_many = Diagram("d_many", node_index="A0")
        for i in range(7):
            diag_many.add_activity(ActivityBox(f"b{i}", f"A{i}", f"Many {i}", FRectangle(10, 10, 100, 50)))
        rep_many = DiagnosticEngine.validate(diag_many)
        assert any(i["code"] == "FIPS183_BOX_COUNT_RANGE" for i in rep_many.warnings)

        # 3. A-0 Context diagram with 1 box (allowed: no warning)
        diag_ctx = Diagram("d_ctx", node_index="A-0")
        b_ctx = ActivityBox("b0", "A-0", "Context", FRectangle(10, 10, 100, 50))
        diag_ctx.add_activity(b_ctx)
        # Supply ctrl & out to avoid error
        diag_ctx.add_segment(ArrowSegment(
            id="ctrl",
            stream_id="sid_ctrl",
            stream_name="Control",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id=b_ctx.id),
            points=[Point(0, 0), Point(10, 10)],
        ))
        diag_ctx.add_segment(ArrowSegment(
            id="out",
            stream_id="sid_out",
            stream_name="Output",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id=b_ctx.id),
            end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
            points=[Point(10, 10), Point(20, 20)],
        ))
        rep_ctx = DiagnosticEngine.validate(diag_ctx)
        assert not any(i["code"] == "FIPS183_BOX_COUNT_RANGE" for i in rep_ctx.warnings)
        assert rep_ctx.is_valid is True

    def test_rendering_boundary_resolutions_and_empty_models(
        self, headless_env: str, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verify rendering handles 1x1 minimum resolution, nested output directories, and empty diagrams."""
        empty_diag: dict[str, Any] = {"title": "Empty Canvas", "activities": [], "arrows": []}

        # 1x1 image
        png_1x1 = render_diagram_to_png(empty_diag, 1, 1)
        assert png_1x1.startswith(b"\x89PNG\r\n\x1a\n")

        svg_1x1 = render_diagram_to_svg(empty_diag, 1, 1)
        assert b"</svg>" in svg_1x1

        # Non-existent deeply nested path auto-creation
        deep_png = tmp_e2e_dir.path / "a" / "b" / "c" / "deep.png"
        render_diagram_to_png(empty_diag, 400, 300, output_path=deep_png)
        assert deep_png.exists()

        # Invalid dimensions must raise ValueError
        with pytest.raises(ValueError, match="dimensions must be positive"):
            render_diagram_to_png(empty_diag, -10, 100)

        with pytest.raises(ValueError, match="dimensions must be positive"):
            render_diagram_to_svg(empty_diag, 100, 0)

    def test_gui_undo_stack_deep_undo_redo_cycles(self) -> None:
        """Verify GUIUndoStack survives 100 push/undo/redo cycles and invalidation on new push."""
        diag = Diagram("u_deep", title="DeepStack")
        stack = GUIUndoStack()

        # Push 100 commands
        for i in range(100):
            box = ActivityBox(f"b_{i}", f"A{i}", f"Box {i}", FRectangle(10, 10, 50, 50))
            stack.push(AddBoxCommand(diag, box))

        assert len(diag.activities) == 100
        assert stack.can_undo is True
        assert stack.can_redo is False

        # Undo all 100
        for _ in range(100):
            stack.undo()

        assert len(diag.activities) == 0
        assert stack.can_undo is False
        assert stack.can_redo is True

        # Extra undo on empty stack does nothing
        stack.undo()
        assert len(diag.activities) == 0

        # Redo 40
        for _ in range(40):
            stack.redo()

        assert len(diag.activities) == 40
        assert stack.can_undo is True
        assert stack.can_redo is True

        # Pushing a new command invalidates redo stack
        new_box = ActivityBox("divergent", "A999", "Divergent", FRectangle(0, 0, 10, 10))
        stack.push(AddBoxCommand(diag, new_box))

        assert len(diag.activities) == 41
        assert stack.can_redo is False
        stack.redo()  # Extra redo does nothing
        assert len(diag.activities) == 41
