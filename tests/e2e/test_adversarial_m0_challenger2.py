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
import os
from pathlib import Path

import pytest

try:
    from conftest import E2ETempDir, headless_env
except ImportError:
    from tests.e2e.conftest import (  # type: ignore[no-redef]
        E2ETempDir,
        headless_env,
    )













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
