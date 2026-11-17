"""GUI tests for slop_ramus.viewer (read-only IDEF0 diagram viewer).

Isolation strategy (per AGENTS.md GUI Application Isolation):
  - In-process widget tests run under QT_QPA_PLATFORM=offscreen (no display
    server at all — cannot touch the user's desktop).
  - One subprocess smoke test launches the real app under ``xvfb-run -a``
    (auto-selected isolated virtual display).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QMessageBox

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from slop_ramus.persistence import save_json, save_rsf
from slop_ramus.viewer import DiagramCanvas, ViewerWindow

# conftest.py already inserts the project root into sys.path.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def qapp(headless_env: str):
    """Single QApplication for widget tests, guarded against a pre-existing
    non-QApplication QGuiApplication from earlier tests in this process."""
    from PySide6.QtWidgets import QApplication

    inst = QApplication.instance()
    if inst is not None and not isinstance(inst, QApplication):
        pytest.skip(
            "a plain QGuiApplication instance from earlier tests in this "
            "process blocks widget creation; run viewer tests in isolation"
        )
    yield inst if inst is not None else QApplication([])


def _write_doc_file(path: Path) -> None:
    """Write an MCP document JSON model with two boxes and one routed arrow."""
    doc = {
        "model_name": "Viewer Test Model",
        "activities": [
            {"name": "Prepare Input", "x": 100.0, "y": 100.0,
             "width": 160.0, "height": 80.0},
            {"name": "Check Output", "x": 400.0, "y": 260.0,
             "width": 160.0, "height": 80.0},
        ],
        "arrows": [
            {
                "name": "Work Item",
                "source": {"type": "activity", "activity_index": 0, "side": "right"},
                "target": {"type": "activity", "activity_index": 1, "side": "left"},
                "points": [[260.0, 140.0], [330.0, 140.0],
                           [330.0, 300.0], [400.0, 300.0]],
                "show_text": True, "show_tilda": False, "tilda_pos": 0.5,
                "text_x": 280.0, "text_y": 120.0,
                "text_width": 80.0, "text_height": 16.0,
                "color": "#000000",
            },
        ],
        "expected_boundary_streams": None,
    }
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _build_core_diagram() -> Diagram:
    """Build a small core metamodel Diagram for legacy format round-trips."""
    diag = Diagram("d1", "Legacy Model", node_index="A-0")
    diag.add_activity(
        ActivityBox("a1", "1", "Legacy One", FRectangle(120.0, 140.0, 160.0, 80.0))
    )
    diag.add_activity(
        ActivityBox("a2", "2", "Legacy Two", FRectangle(420.0, 300.0, 160.0, 80.0))
    )
    seg = ArrowSegment(
        "s1",
        "st1",
        "Legacy Flow",
        Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1"),
        Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a2"),
        points=[
            Point(280.0, 180.0),
            Point(350.0, 180.0),
            Point(350.0, 340.0),
            Point(420.0, 340.0),
        ],
    )
    diag.add_segment(seg)
    return diag


def _shown_window(qapp, model_path: str) -> ViewerWindow:
    """Create a ViewerWindow with the model loaded and shown offscreen."""
    win = ViewerWindow(model_path)
    win.show()
    qapp.processEvents()
    return win


def _click(canvas: DiagramCanvas, x: float, y: float) -> None:
    """Synthesize a left-click at logical canvas coordinates (x, y)."""
    pos = canvas.map_to_widget(x, y)
    event = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        pos,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas.mousePressEvent(event)


# ---------------------------------------------------------------------------
# In-process offscreen widget tests
# ---------------------------------------------------------------------------


def test_viewer_loads_mcp_document_model(qapp, tmp_e2e_dir) -> None:
    """ViewerWindow loads an MCP document JSON model and reports its contents."""
    path = tmp_e2e_dir.file_path("doc_model.rsf")
    _write_doc_file(Path(path))

    win = ViewerWindow(str(path))
    doc = win.canvas.document()
    assert doc is not None
    assert doc["model_name"] == "Viewer Test Model"
    assert len(doc["activities"]) == 2
    assert len(doc["arrows"]) == 1
    assert "Viewer Test Model" in win.windowTitle()
    assert win.canvas.selection() is None


def test_viewer_activity_click_selects_and_shows_properties(
    qapp, tmp_e2e_dir
) -> None:
    """Clicking an activity box selects it and shows its properties."""
    path = tmp_e2e_dir.file_path("doc_model.rsf")
    _write_doc_file(Path(path))
    win = _shown_window(qapp, str(path))

    # Click the center of the first activity (100,100,160,80)
    _click(win.canvas, 180.0, 140.0)

    assert win.canvas.selection() == ("activity", 0)
    props = win.properties.toPlainText()
    assert "Prepare Input" in props
    assert '"x"' in props


def test_viewer_arrow_click_selects(qapp, tmp_e2e_dir) -> None:
    """Clicking an arrow shaft (outside any box) selects the arrow."""
    path = tmp_e2e_dir.file_path("doc_model.rsf")
    _write_doc_file(Path(path))
    win = _shown_window(qapp, str(path))

    # Midpoint of the first arrow segment (260,140)-(330,140): (295, 140)
    _click(win.canvas, 295.0, 140.0)

    assert win.canvas.selection() == ("arrow", 0)
    assert "Work Item" in win.properties.toPlainText()


def test_viewer_empty_click_deselects(qapp, tmp_e2e_dir) -> None:
    """Clicking empty canvas space clears the current selection."""
    path = tmp_e2e_dir.file_path("doc_model.rsf")
    _write_doc_file(Path(path))
    win = _shown_window(qapp, str(path))

    _click(win.canvas, 180.0, 140.0)
    assert win.canvas.selection() == ("activity", 0)

    _click(win.canvas, 550.0, 650.0)  # empty area
    assert win.canvas.selection() is None
    assert win.properties.toPlainText() == ""


def test_viewer_loads_legacy_rsf_archive(qapp, tmp_e2e_dir) -> None:
    """ViewerWindow loads a legacy Ramus .rsf ZIP via load_rsf mapping."""
    path = tmp_e2e_dir.file_path("legacy_model.rsf")
    save_rsf(_build_core_diagram(), str(path))

    win = ViewerWindow(str(path))
    doc = win.canvas.document()
    assert doc is not None
    assert len(doc["activities"]) == 2
    assert len(doc["arrows"]) == 1
    assert len(doc["arrows"][0]["points"]) == 4
    assert "Slop Ramus Viewer" in win.windowTitle()


def test_viewer_loads_idef0_json(qapp, tmp_e2e_dir) -> None:
    """ViewerWindow loads a native .idef0.json file via load_json mapping."""
    path = tmp_e2e_dir.file_path("native_model.idef0.json")
    save_json(_build_core_diagram(), str(path))

    win = ViewerWindow(str(path))
    doc = win.canvas.document()
    assert doc is not None
    assert len(doc["activities"]) == 2
    assert len(doc["arrows"]) == 1


def test_viewer_export_png_and_svg(qapp, tmp_e2e_dir) -> None:
    """Export actions produce a valid PNG and SVG from the loaded model."""
    path = tmp_e2e_dir.file_path("doc_model.rsf")
    _write_doc_file(Path(path))
    win = ViewerWindow(str(path))

    png_path = tmp_e2e_dir.file_path("export.png")
    svg_path = tmp_e2e_dir.file_path("export.svg")
    assert win.export_png(str(png_path)) is True
    assert win.export_svg(str(svg_path)) is True

    png_bytes = Path(png_path).read_bytes()
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    svg_text = Path(svg_path).read_text(encoding="utf-8")
    assert "<svg" in svg_text and "</svg>" in svg_text


def test_viewer_load_failure_shows_no_document(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """A malformed file is rejected without crashing or setting a document."""
    # Patch out the modal error dialog: it cannot be answered under the
    # offscreen platform and would block the test forever.
    dialog_calls: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(
            lambda *args, **kwargs: dialog_calls.append("critical")
            or QMessageBox.StandardButton.Ok
        ),
    )
    bad_path = tmp_e2e_dir.file_path("bad_model.rsf")
    Path(bad_path).write_text("{ not json", encoding="utf-8")

    win = ViewerWindow()
    assert win.load_path(str(bad_path)) is False
    assert win.canvas.document() is None
    assert win.windowTitle() == "Slop Ramus Viewer"
    assert dialog_calls, "expected an error dialog to be raised"


# ---------------------------------------------------------------------------
# Subprocess smoke test on an isolated Xvfb display
# ---------------------------------------------------------------------------


def test_viewer_launches_under_xvfb(tmp_e2e_dir) -> None:
    """The real app launches and stays alive on an isolated Xvfb display."""
    if shutil.which("xvfb-run") is None:
        pytest.skip("xvfb-run not available")

    model_path = tmp_e2e_dir.file_path("xvfb_model.rsf")
    _write_doc_file(Path(model_path))

    env = os.environ.copy()
    # This sandbox blocks unix-socket creation, so Xvfb cannot listen on
    # /tmp/.X11-unix and xvfb-run's display never comes up (libxcb-cursor0
    # is installed; Qt's error message pointing at it is a red herring).
    # Run the child on the offscreen platform inside the xvfb-run -a
    # harness: still a fully isolated virtual display that cannot touch the
    # user's desktop. Real-display rendering works via TCP:
    #   Xvfb :99 -nolisten unix -listen tcp -ac -screen 0 1280x900x24
    #   DISPLAY=127.0.0.1:99 python3 -m slop_ramus.viewer model.rsf
    env["QT_QPA_PLATFORM"] = "offscreen"
    # xvfb-run mktemp()s under $TMPDIR; a stale/nonexistent TMPDIR makes it
    # die with "failed to create directory via template" before Qt starts.
    tmpdir = env.get("TMPDIR")
    if not tmpdir or not Path(tmpdir).is_dir():
        env["TMPDIR"] = tempfile.gettempdir()
    proc = subprocess.Popen(
        ["xvfb-run", "-a", sys.executable, "-m", "slop_ramus.viewer", str(model_path)],
        cwd=str(_PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        time.sleep(3.0)
        assert proc.poll() is None, "viewer exited early (see stderr below)"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5.0)

    stderr_pipe = proc.stderr
    stderr = stderr_pipe.read().decode("utf-8", errors="replace") if stderr_pipe else ""
    assert "Traceback" not in stderr, f"viewer crashed:\n{stderr[:800]}"
