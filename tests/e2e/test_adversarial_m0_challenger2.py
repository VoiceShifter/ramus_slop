"""Adversarial stress-testing suite for Milestone E2E-M0 deliverables.

Authored by teamwork_challenger_e2e_m0_2 (Challenger 2).
Covers:
1. MCPStdioRunner:
   - Rapid call bursts (sequential high-frequency requests)
   - Large payload handling (100KB, 500KB, 1MB, 2MB round-trips)
   - Abrupt server crash recovery (clean exit, error exit, SIGKILL mid-flight)
   - Timeout expiration and recovery from late responses
   - Thread lifecycle, zombie process prevention, and queue cleanup
2. headless_env:
   - Repeated context manager cycles
   - Environment restoration (unset, existing platform, nested context)
   - Exception safety
3. E2ETempDir:
   - Concurrent multithreaded writes and reads
   - Path-like protocol (os.fspath, Path, open, truediv)
   - Unicode, deep directories, list_files consistency
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

try:
    from conftest import E2ETempDir, MCPStdioRunner, headless_env, tmp_e2e_dir
except ImportError:
    from tests.e2e.conftest import (  # type: ignore[no-redef]
        E2ETempDir,
        MCPStdioRunner,
        headless_env,
        tmp_e2e_dir,
    )


# ===========================================================================
# GROUP 1: MCPStdioRunner Adversarial Stress Tests
# ===========================================================================

class TestMCPStdioRunnerBursts:
    """Stress tests high-frequency bursts and rapid sequential requests."""

    def test_rapid_burst_100_sequential_requests(self) -> None:
        """Send 100 requests in rapid succession and verify every response matches."""
        runner = MCPStdioRunner.create_mock()
        with runner:
            init_resp = runner.initialize()
            assert "result" in init_resp

            t0 = time.monotonic()
            count = 100
            for i in range(count):
                resp = runner.ping()
                assert resp.get("id") is not None
                assert "result" in resp

            duration = time.monotonic() - t0
            avg_ms = (duration / count) * 1000
            print(f"\n[Burst 100] Total: {duration:.3f}s, Avg per ping: {avg_ms:.2f}ms")
            assert duration < 5.0, f"100 pings took {duration:.2f}s, expected < 5s"

    def test_concurrent_send_request_thread_safety(self) -> None:
        """Adversarial test: concurrent callers to send_request on a single runner.

        Checks whether send_request() serializes concurrent calls or experiences
        packet stealing / desynchronization in _stdout_queue.
        """
        runner = MCPStdioRunner.create_mock()
        with runner:
            runner.initialize()
            num_callers = 10
            calls_per_caller = 5
            results: List[Dict[str, Any]] = []
            errors: List[Exception] = []

            def caller(caller_id: int) -> None:
                try:
                    for _ in range(calls_per_caller):
                        resp = runner.ping(timeout=2.0)
                        results.append(resp)
                except Exception as ex:
                    errors.append(ex)

            threads = [threading.Thread(target=caller, args=(i,)) for i in range(num_callers)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            assert len(errors) == 0, f"Concurrent callers experienced errors: {errors}"
            assert len(results) == num_callers * calls_per_caller
            ids = [r.get("id") for r in results]
            assert None not in ids
            assert len(set(ids)) == num_callers * calls_per_caller

    def test_high_concurrency_mixed_requests_200_calls(self) -> None:
        """Adversarial stress test: 20 concurrent threads issuing 200 mixed requests simultaneously."""
        runner = MCPStdioRunner.create_mock()
        with runner:
            runner.initialize()
            num_threads = 20
            calls_per_thread = 10
            results: List[Dict[str, Any]] = []
            errors: List[Exception] = []
            lock = threading.Lock()

            def worker(tid: int) -> None:
                for it in range(calls_per_thread):
                    try:
                        if it % 2 == 0:
                            resp = runner.ping(timeout=5.0)
                        else:
                            resp = runner.call_tool("create_diagram", {"model_name": f"model_{tid}_{it}"}, timeout=5.0)
                        with lock:
                            results.append(resp)
                    except Exception as ex:
                        with lock:
                            errors.append(ex)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            assert len(errors) == 0, f"Encountered {len(errors)} errors during 200 concurrent requests: {errors[:5]}"
            assert len(results) == num_threads * calls_per_thread
            ids = [r.get("id") for r in results]
            assert len(set(ids)) == num_threads * calls_per_thread


class TestMCPStdioRunnerPayloads:
    """Stress tests large payloads (100KB, 500KB, 1MB, 2MB)."""

    def test_large_request_payload_100kb_to_mock(self) -> None:
        """Send 100KB payload in arguments to mock server."""
        runner = MCPStdioRunner.create_mock()
        with runner:
            runner.initialize()
            payload = "A" * (100 * 1024)  # 100 KB string
            resp = runner.call_tool("create_diagram", {"payload": payload})
            assert "result" in resp
            assert not resp["result"]["isError"]

    def test_large_request_payload_500kb_to_mock(self) -> None:
        """Send 500KB payload in arguments to mock server."""
        runner = MCPStdioRunner.create_mock()
        with runner:
            runner.initialize()
            payload = "B" * (500 * 1024)  # 500 KB string
            resp = runner.call_tool("create_diagram", {"payload": payload})
            assert "result" in resp
            assert not resp["result"]["isError"]

    def test_large_bidirectional_echo_payload_1mb(self) -> None:
        """Spawn custom echo MCP server and round-trip a 1MB payload on stdout."""
        server_code = """
import sys, json

while True:
    line = sys.stdin.readline()
    if not line:
        break
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
    except Exception:
        continue
    cid = req.get("id")
    if cid is None:
        continue
    params = req.get("params", {})
    echo_data = params.get("data", "")
    resp = {
        "jsonrpc": "2.0",
        "id": cid,
        "result": {
            "echo_len": len(echo_data),
            "echo_data": echo_data,
        }
    }
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""
        cmd = [sys.executable, "-u", "-c", server_code]
        runner = MCPStdioRunner(command=cmd)
        with runner:
            # 1 MB data string
            data_1mb = "X" * (1024 * 1024)
            resp = runner.send_request("echo", {"data": data_1mb}, timeout=10.0)
            assert "result" in resp
            assert resp["result"]["echo_len"] == len(data_1mb)
            assert resp["result"]["echo_data"] == data_1mb

    def test_large_response_payload_2mb(self) -> None:
        """Server generates and transmits a 2MB response to verify pipe buffers."""
        server_code = """
import sys, json

while True:
    line = sys.stdin.readline()
    if not line:
        break
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
    except Exception:
        continue
    cid = req.get("id")
    if cid is None:
        continue
    size = req.get("params", {}).get("size", 1024)
    big_chunk = "Z" * size
    resp = {"jsonrpc": "2.0", "id": cid, "result": {"chunk": big_chunk}}
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""
        cmd = [sys.executable, "-u", "-c", server_code]
        runner = MCPStdioRunner(command=cmd)
        with runner:
            two_mb = 2 * 1024 * 1024
            resp = runner.send_request("generate", {"size": two_mb}, timeout=10.0)
            assert "result" in resp
            assert len(resp["result"]["chunk"]) == two_mb


class TestMCPStdioRunnerCrashRecovery:
    """Stress tests abrupt server termination, SIGKILL, and crash scenarios."""

    def test_abrupt_sigkill_while_idle(self) -> None:
        """Simulate SIGKILL while process is idle; check runner detection and stop cleanly."""
        runner = MCPStdioRunner.create_mock()
        runner.start()
        assert runner.is_alive()
        assert runner.proc is not None

        # Terminate via SIGKILL
        runner.proc.kill()
        runner.proc.wait(timeout=2.0)
        assert not runner.is_alive()

        # Subsequent requests must raise RuntimeError immediately without hanging
        with pytest.raises(RuntimeError) as exc_info:
            runner.send_request("ping", timeout=2.0)
        assert "Server process is not running" in str(exc_info.value)

        # Calling stop() on an already killed process must not throw
        runner.stop()
        assert runner.proc is None

    def test_server_abrupt_exit_mid_request(self) -> None:
        """Server terminates with sys.exit(42) upon receiving specific request."""
        server_code = """
import sys, json

while True:
    line = sys.stdin.readline()
    if not line:
        break
    req = json.loads(line)
    if req.get("method") == "crash_now":
        sys.stderr.write("FATAL CRASH SIMULATED\\n")
        sys.stderr.flush()
        sys.exit(42)
    resp = {"jsonrpc": "2.0", "id": req.get("id"), "result": "ok"}
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""
        cmd = [sys.executable, "-u", "-c", server_code]
        runner = MCPStdioRunner(command=cmd)
        with runner:
            ok_resp = runner.send_request("ping")
            assert ok_resp.get("result") == "ok"

            # Request causes server to crash.
            # Depending on timing, this triggers TimeoutError (or RuntimeError)
            with pytest.raises((TimeoutError, RuntimeError)):
                runner.send_request("crash_now", timeout=1.0)

            # Let process exit register
            time.sleep(0.1)
            assert not runner.is_alive()
            assert "FATAL CRASH SIMULATED" in runner.get_stderr()

    def test_server_malformed_stdout_recovery(self) -> None:
        """Server emits invalid JSON lines mixed with valid JSON-RPC responses."""
        server_code = """
import sys, json

while True:
    line = sys.stdin.readline()
    if not line:
        break
    req = json.loads(line)
    # Emit garbage before valid response
    sys.stdout.write("GARBAGE LOG LINE NOT JSON\\n")
    sys.stdout.write("{\\n")  # Broken JSON fragment
    sys.stdout.flush()
    # Emit valid response
    resp = {"jsonrpc": "2.0", "id": req.get("id"), "result": {"echo": req.get("method")}}
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""
        cmd = [sys.executable, "-u", "-c", server_code]
        runner = MCPStdioRunner(command=cmd)
        with runner:
            for m in ["req1", "req2", "req3"]:
                resp = runner.send_request(m, timeout=2.0)
                assert resp["result"]["echo"] == m


class TestMCPStdioRunnerTimeoutAndLateResponses:
    """Stress tests timeout expiration and proper handling of late responses."""

    def test_timeout_followed_by_late_response_recovery(self) -> None:
        """Test that a timed-out request does NOT corrupt subsequent request matching.

        Scenario:
        1. Client sends 'sleep 0.4s' with timeout 0.1s -> Client raises TimeoutError.
        2. Client waits 0.5s for server to finish sleep and push late response to queue.
        3. Client sends 'ping' (cid=2).
        4. Runner must ignore stale response (cid=1) and return ping response (cid=2).
        """
        runner = MCPStdioRunner.create_mock()
        with runner:
            # Step 1: timeout
            with pytest.raises(TimeoutError):
                runner.send_request("sleep", {"seconds": 0.4}, timeout=0.1)

            # Step 2: wait for mock server to finish sleeping and write response
            time.sleep(0.5)

            # Step 3: send regular request
            resp = runner.ping(timeout=2.0)
            assert "result" in resp
            # Verify id is 2 (the ping), not 1 (the sleep)
            assert resp.get("id") == 2

    def test_multiple_timeouts_in_row(self) -> None:
        """Test multiple consecutive timeouts do not crash runner."""
        runner = MCPStdioRunner.create_mock()
        with runner:
            for _ in range(3):
                with pytest.raises(TimeoutError):
                    runner.send_request("sleep", {"seconds": 0.3}, timeout=0.05)

            time.sleep(0.4)
            # Normal ping works after consecutive timeouts
            resp = runner.ping()
            assert "result" in resp


class TestMCPStdioRunnerThreadQueueLifecycle:
    """Stress tests thread count, process lifecycle, and context managers."""

    def test_threads_and_process_cleanup_on_stop(self) -> None:
        """Verify threads terminate and subprocess is cleanly reaped after stop()."""
        initial_threads = threading.active_count()
        runners: List[MCPStdioRunner] = []

        # Create and stop 10 runners
        for _ in range(10):
            r = MCPStdioRunner.create_mock()
            r.start()
            assert r.is_alive()
            r.ping()
            r.stop()
            assert not r.is_alive()
            runners.append(r)

        # Allow brief grace period for daemon threads to finish
        time.sleep(0.2)
        active_threads = threading.active_count()
        # Thread count should return close to initial (<= initial + 1 due to runtime fluctuations)
        assert active_threads <= initial_threads + 2, (
            f"Possible thread leak: initial={initial_threads}, active={active_threads}"
        )

    def test_idempotent_stop_and_start(self) -> None:
        """Calling stop() or start() multiple times is safe and idempotent."""
        runner = MCPStdioRunner.create_mock()
        # start twice
        runner.start()
        p1 = runner.proc
        runner.start()
        assert runner.proc is p1

        # stop twice
        runner.stop()
        assert runner.proc is None
        runner.stop()
        assert runner.proc is None

    def test_100_consecutive_start_stop_cycles_clean_teardown(self) -> None:
        """Adversarial requirement: 100 consecutive start/stop cycles with zero thread crashes and zero warnings."""
        thread_errors: List[BaseException] = []
        old_excepthook = threading.excepthook

        def _challenger_hook(args: threading.ExceptHookArgs) -> None:
            thread_errors.append(args.exc_value)

        threading.excepthook = _challenger_hook
        try:
            for cycle in range(100):
                runner = MCPStdioRunner.create_mock()
                runner.start()
                assert runner.is_alive()
                resp = runner.ping(timeout=2.0)
                assert "result" in resp
                runner.stop()
                assert not runner.is_alive()
                assert runner.proc is None

            # Brief grace period for daemon thread join/cleanup
            time.sleep(0.3)
            assert len(thread_errors) == 0, (
                f"Encountered {len(thread_errors)} unhandled thread errors during 100 start/stop cycles: "
                f"{[str(e) for e in thread_errors[:5]]}"
            )
        finally:
            threading.excepthook = old_excepthook


# ===========================================================================
# GROUP 2: headless_env Adversarial Stress Tests
# ===========================================================================

class TestHeadlessEnvStress:
    """Stress tests headless_env fixture and context manager behavior."""

    @pytest.mark.parametrize("cycle", range(10))
    def test_repeated_fixture_cycles_via_pytest(self, cycle: int, headless_env: str) -> None:
        """Verify pytest cleanly runs headless_env fixture setup/teardown across repeated cycles."""
        assert headless_env == "offscreen"
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"

    def test_repeated_context_manager_cycles(self) -> None:
        """Run underlying headless_env generator across 25 cycles, asserting strict restoration."""
        import contextlib
        cm_func = contextlib.contextmanager(headless_env.__wrapped__)

        original = os.environ.get("QT_QPA_PLATFORM")
        try:
            # Force known baseline
            os.environ.pop("QT_QPA_PLATFORM", None)

            for i in range(25):
                with cm_func() as val:
                    assert val == "offscreen"
                    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
                assert "QT_QPA_PLATFORM" not in os.environ

        finally:
            if original is not None:
                os.environ["QT_QPA_PLATFORM"] = original
            else:
                os.environ.pop("QT_QPA_PLATFORM", None)

    def test_environment_restoration_preexisting_value(self) -> None:
        """Ensure preexisting non-offscreen value (e.g. 'xcb' or 'wayland') is restored."""
        import contextlib
        cm_func = contextlib.contextmanager(headless_env.__wrapped__)

        original = os.environ.get("QT_QPA_PLATFORM")
        try:
            os.environ["QT_QPA_PLATFORM"] = "wayland_test"

            with cm_func() as val:
                assert val == "offscreen"
                assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"

            assert os.environ.get("QT_QPA_PLATFORM") == "wayland_test"
        finally:
            if original is not None:
                os.environ["QT_QPA_PLATFORM"] = original
            else:
                os.environ.pop("QT_QPA_PLATFORM", None)

    def test_exception_safety_in_context(self) -> None:
        """Ensure exception inside consumer block does not prevent environment cleanup."""
        import contextlib
        cm_func = contextlib.contextmanager(headless_env.__wrapped__)

        original = os.environ.get("QT_QPA_PLATFORM")
        try:
            os.environ.pop("QT_QPA_PLATFORM", None)

            with pytest.raises(ValueError):
                with cm_func():
                    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
                    raise ValueError("Simulated failure inside consumer block")

            assert "QT_QPA_PLATFORM" not in os.environ
        finally:
            if original is not None:
                os.environ["QT_QPA_PLATFORM"] = original
            else:
                os.environ.pop("QT_QPA_PLATFORM", None)

    def test_nested_context_manager_usage(self) -> None:
        """Verify nested headless_env invocations properly restore inner and outer platforms."""
        import contextlib
        cm_func = contextlib.contextmanager(headless_env.__wrapped__)

        original = os.environ.get("QT_QPA_PLATFORM")
        try:
            os.environ["QT_QPA_PLATFORM"] = "initial_display"

            with cm_func() as outer_val:
                assert outer_val == "offscreen"
                assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"

                with cm_func() as inner_val:
                    assert inner_val == "offscreen"
                    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"

                # After inner exit: should still be offscreen because outer was offscreen
                assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"

            # After outer exit: should be restored to initial_display
            assert os.environ.get("QT_QPA_PLATFORM") == "initial_display"
        finally:
            if original is not None:
                os.environ["QT_QPA_PLATFORM"] = original
            else:
                os.environ.pop("QT_QPA_PLATFORM", None)


# ===========================================================================
# GROUP 3: E2ETempDir Adversarial Stress Tests
# ===========================================================================

class TestE2ETempDirStress:
    """Stress tests E2ETempDir concurrency, path protocols, and boundaries."""

    def test_concurrent_multithreaded_writes_and_reads(self, tmp_path: Path) -> None:
        """Spawn 20 threads writing and reading independent files concurrently."""
        temp_dir = E2ETempDir(tmp_path / "concurrent_test")
        num_threads = 20
        iterations = 10

        def worker(thread_id: int) -> None:
            for it in range(iterations):
                # Write text
                fname = f"thread_{thread_id}/iter_{it}.txt"
                content = f"thread_{thread_id}_iter_{it}_data"
                temp_dir.write_text(fname, content)
                assert temp_dir.read_text(fname) == content

                # Write JSON
                jname = f"thread_{thread_id}/iter_{it}.json"
                jdata = {"t": thread_id, "i": it, "payload": [1, 2, 3]}
                temp_dir.write_json(jname, jdata)
                assert temp_dir.read_json(jname) == jdata

                # Write bytes
                bname = f"thread_{thread_id}/iter_{it}.bin"
                bdata = bytes([thread_id % 256, it % 256, 0xFF])
                temp_dir.write_bytes(bname, bdata)
                assert temp_dir.read_bytes(bname) == bdata

        with concurrent.futures.ThreadPoolExecutor(max_workers=num_threads) as pool:
            futures = [pool.submit(worker, tid) for tid in range(num_threads)]
            for fut in concurrent.futures.as_completed(futures):
                fut.result()

        files = temp_dir.list_files(pattern="*.txt", recursive=True)
        assert len(files) == num_threads * iterations

    def test_path_like_protocol_and_division_chaining(self, tmp_path: Path) -> None:
        """Verify __fspath__, __str__, __truediv__, and interoperability with open/Path."""
        temp_dir = E2ETempDir(tmp_path / "path_test")

        # 1. os.fspath compatibility
        fspath = os.fspath(temp_dir)
        assert isinstance(fspath, str)
        assert fspath == str(temp_dir.path)

        # 2. Path wrapping
        wrapped_path = Path(temp_dir)
        assert wrapped_path == temp_dir.path

        # 3. Chained division operator
        deep_target = temp_dir / "nested" / "sub" / "file.txt"
        assert isinstance(deep_target, Path)
        deep_target.parent.mkdir(parents=True, exist_ok=True)
        deep_target.write_text("chained division", encoding="utf-8")
        assert deep_target.read_text(encoding="utf-8") == "chained division"

        # 4. Standard open() with division
        test_file = temp_dir / "direct_open.txt"
        with open(test_file, "w", encoding="utf-8") as f:
            f.write("direct open test")
        assert test_file.read_text(encoding="utf-8") == "direct open test"

    def test_unicode_and_special_characters(self, tmp_path: Path) -> None:
        """Verify handling of unicode filenames, spaces, and non-ascii content."""
        temp_dir = E2ETempDir(tmp_path / "unicode_test")

        # Unicode filename with cyrillic, spaces, and punctuation
        rel_path = "Диаграмма Процесса #1/Блок-Схема (v1.2).json"
        data = {"название": "Тестовый процесс", "блоки": [1, 2, 3]}

        temp_dir.write_json(rel_path, data)
        assert temp_dir.exists(rel_path)
        read_back = temp_dir.read_json(rel_path)
        assert read_back == data

    def test_list_files_patterns_and_recursion(self, tmp_path: Path) -> None:
        """Verify pattern filtering and recursive vs flat listing."""
        temp_dir = E2ETempDir(tmp_path / "listing_test")

        temp_dir.write_text("root_a.txt", "a")
        temp_dir.write_text("root_b.log", "b")
        temp_dir.write_text("sub1/sub_a.txt", "sub_a")
        temp_dir.write_text("sub1/sub_b.json", "{}")
        temp_dir.write_text("sub1/deep/deep_a.txt", "deep")

        # Flat listing (only root files)
        flat_txt = temp_dir.list_files("*.txt", recursive=False)
        assert len(flat_txt) == 1
        assert flat_txt[0].name == "root_a.txt"

        # Recursive listing
        rec_txt = temp_dir.list_files("*.txt", recursive=True)
        assert len(rec_txt) == 3
        rec_names = {p.name for p in rec_txt}
        assert rec_names == {"root_a.txt", "sub_a.txt", "deep_a.txt"}

    def test_path_traversal_relative_escapes(self, tmp_path: Path) -> None:
        """Adversarial stress test: relative traversal escapes ('../') must be rejected across all methods."""
        temp_dir = E2ETempDir(tmp_path / "traversal_rel_test")
        escape_candidates = [
            "../outside.txt",
            "../../outside.txt",
            "../../../etc/shadow",
            "sub/../../outside.txt",
            "sub/nested/../../../outside.txt",
            "sub/nested/../../../../etc/passwd",
            Path("../outside.bin"),
            Path("sub/../../escape.json"),
        ]

        for bad in escape_candidates:
            # 1. file_path
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.file_path(bad)

            # 2. write_text
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.write_text(bad, "malicious payload")

            # 3. read_text
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.read_text(bad)

            # 4. write_bytes
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.write_bytes(bad, b"\x00\x01\x02")

            # 5. read_bytes
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.read_bytes(bad)

            # 6. write_json
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.write_json(bad, {"evil": True})

            # 7. read_json
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.read_json(bad)

            # 8. exists
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.exists(bad)

            # 9. mkdir
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.mkdir(bad)

            # 10. truediv
            with pytest.raises(ValueError, match="Path traversal detected"):
                _ = temp_dir / bad

    def test_path_traversal_absolute_escapes(self, tmp_path: Path) -> None:
        """Adversarial stress test: absolute path escapes ('/') must be rejected across all methods."""
        temp_dir = E2ETempDir(tmp_path / "traversal_abs_test")
        abs_candidates = [
            "/",
            "//",
            "/etc/passwd",
            "/etc/shadow",
            "/tmp",
            "/dev/null",
            Path("/root/.ssh/id_rsa"),
            Path("/var/log/syslog"),
        ]

        for bad in abs_candidates:
            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.file_path(bad)

            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.write_text(bad, "override")

            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.read_text(bad)

            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.write_bytes(bad, b"override")

            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.read_bytes(bad)

            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.write_json(bad, {"pwn": True})

            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.read_json(bad)

            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.exists(bad)

            with pytest.raises(ValueError, match="Path traversal detected"):
                temp_dir.mkdir(bad)

            with pytest.raises(ValueError, match="Path traversal detected"):
                _ = temp_dir / bad

    def test_path_traversal_symlink_escapes(self, tmp_path: Path) -> None:
        """Adversarial stress test: symlinks pointing outside the sandbox must be rejected on dereference."""
        temp_dir = E2ETempDir(tmp_path / "sandbox")
        external_dir = tmp_path / "external_forbidden"
        external_dir.mkdir(parents=True, exist_ok=True)
        secret_file = external_dir / "secret.txt"
        secret_file.write_text("classified data", encoding="utf-8")

        # Create symlink inside sandbox pointing outside
        link_name = temp_dir.path / "external_link"
        os.symlink(external_dir, link_name)

        target_through_link = "external_link/secret.txt"
        with pytest.raises(ValueError, match="Path traversal detected"):
            temp_dir.file_path(target_through_link)

        with pytest.raises(ValueError, match="Path traversal detected"):
            temp_dir.read_text(target_through_link)

        with pytest.raises(ValueError, match="Path traversal detected"):
            temp_dir.write_text(target_through_link, "overwrite")

        with pytest.raises(ValueError, match="Path traversal detected"):
            _ = temp_dir / target_through_link

    def test_legitimate_relative_and_canonical_paths_permitted(self, tmp_path: Path) -> None:
        """Verify valid internal relative paths (including benign internal parent backtracking) are allowed."""
        temp_dir = E2ETempDir(tmp_path / "valid_paths_test")

        # 1. Normal files
        p1 = temp_dir.write_text("normal.txt", "content1")
        assert temp_dir.read_text("normal.txt") == "content1"

        # 2. Leading ./
        p2 = temp_dir.write_text("./dot_normal.txt", "content2")
        assert temp_dir.read_text("./dot_normal.txt") == "content2"

        # 3. Benign internal backtracking that stays inside sandbox
        p3 = temp_dir.write_text("sub/inner/../inner/valid.txt", "content3")
        assert temp_dir.read_text("sub/inner/valid.txt") == "content3"

        # 4. Root resolution
        assert temp_dir.file_path("").resolve() == temp_dir.path
        assert temp_dir.file_path(".").resolve() == temp_dir.path

        # 5. Absolute path that happens to be inside self.path
        abs_inside = temp_dir.path / "abs_inside.txt"
        temp_dir.write_text(abs_inside, "inside")
        assert temp_dir.read_text(abs_inside) == "inside"
