"""GUI tests for slop_ramus.editor (IDEF0 diagram editor).

Isolation strategy (per AGENTS.md GUI Application Isolation):
  - In-process widget tests run under QT_QPA_PLATFORM=offscreen.
  - One subprocess smoke test launches the real app under ``xvfb-run -a``
    (auto-selected isolated virtual display, offscreen platform inside since
    this sandbox lacks libxcb-cursor0).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.editor import (
    DiagnosticEngine,
    EditorCanvas,
    EditorWindow,
    diagram_to_doc,
    doc_to_diagram,
    snap_to_grid,
)
from slop_ramus.persistence import load_json, load_rsf

# conftest.py already inserts the project root into sys.path.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def qapp(headless_env: str):
    """Single QApplication for widget tests, guarded against a pre-existing
    non-QApplication QGuiApplication from earlier tests in this process."""
    inst = QApplication.instance()
    if inst is not None and not isinstance(inst, QApplication):
        pytest.skip(
            "a plain QGuiApplication instance from earlier tests in this "
            "process blocks widget creation; run editor tests in isolation"
        )
    yield inst if inst is not None else QApplication([])


def _write_doc_model(path: Path) -> None:
    """Two boxes + one routed arrow in MCP document JSON format."""
    doc = {
        "model_name": "Editor Test Model",
        "activities": [
            {"name": "First", "x": 100.0, "y": 100.0,
             "width": 160.0, "height": 80.0},
            {"name": "Second", "x": 400.0, "y": 260.0,
             "width": 160.0, "height": 80.0},
        ],
        "arrows": [
            {
                "name": "Flow",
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


def _patch_modal_dialogs(monkeypatch) -> list[str]:
    """Neutralize modal QMessageBox dialogs (they block forever offscreen)."""
    calls: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(
            lambda *a, **k: calls.append("critical") or QMessageBox.StandardButton.Ok
        ),
    )
    return calls


def _loaded_window(qapp, tmp_e2e_dir, monkeypatch) -> EditorWindow:
    """EditorWindow with the two-box doc model loaded."""
    _patch_modal_dialogs(monkeypatch)
    path = tmp_e2e_dir.file_path("editor_model.rsf")
    _write_doc_model(Path(path))
    win = EditorWindow(str(path))
    win.show()
    qapp.processEvents()
    return win


def _mouse(canvas: EditorCanvas, kind: QEvent.Type, x: float, y: float) -> None:
    """Synthesize a mouse event at logical canvas coordinates."""
    pos = canvas.map_to_widget(x, y)
    event = QMouseEvent(
        kind,
        pos,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        (
            Qt.MouseButton.LeftButton
            if kind != QEvent.Type.MouseButtonRelease
            else Qt.MouseButton.NoButton
        ),
        Qt.KeyboardModifier.NoModifier,
    )
    if kind == QEvent.Type.MouseButtonPress:
        canvas.mousePressEvent(event)
    elif kind == QEvent.Type.MouseMove:
        canvas.mouseMoveEvent(event)
    else:
        canvas.mouseReleaseEvent(event)


# ---------------------------------------------------------------------------
# Format conversion
# ---------------------------------------------------------------------------


def test_editor_doc_to_diagram_mapping(tmp_e2e_dir) -> None:
    """doc_to_diagram maps activities, segments, and ICOM ports faithfully."""
    path = tmp_e2e_dir.file_path("map_model.rsf")
    _write_doc_model(Path(path))
    doc = json.loads(Path(path).read_text(encoding="utf-8"))

    diag = doc_to_diagram(doc)
    assert len(diag.activities) == 2
    assert diag.activities[0].name == "First"
    assert diag.activities[1].bounds == FRectangle(400.0, 260.0, 160.0, 80.0)
    assert len(diag.segments) == 1
    seg = diag.segments[0]
    assert seg.start_port.connection_type == ConnectionType.FUNCTION
    assert seg.start_port.activity_id == diag.activities[0].id
    assert seg.start_port.side == PortSide.RIGHT
    assert seg.end_port.side == PortSide.LEFT
    assert len(seg.points) == 4


def test_editor_doc_round_trip(tmp_e2e_dir) -> None:
    """diagram_to_doc(doc_to_diagram(doc)) preserves the editing-relevant fields."""
    path = tmp_e2e_dir.file_path("rt_model.rsf")
    _write_doc_model(Path(path))
    original = json.loads(Path(path).read_text(encoding="utf-8"))

    round_tripped = diagram_to_doc(doc_to_diagram(original))
    assert round_tripped["model_name"] == original["model_name"]
    assert len(round_tripped["activities"]) == 2
    assert round_tripped["activities"][0]["name"] == "First"
    assert len(round_tripped["arrows"]) == 1
    arrow = round_tripped["arrows"][0]
    assert arrow["name"] == "Flow"
    assert arrow["source"] == original["arrows"][0]["source"]
    assert arrow["target"] == original["arrows"][0]["target"]
    assert arrow["points"] == original["arrows"][0]["points"]


# ---------------------------------------------------------------------------
# Box authoring (feature 36)
# ---------------------------------------------------------------------------


def test_editor_add_box_undo_redo(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """add_box_at creates a box; undo removes it; redo restores it."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    n_before = len(diag.activities)

    win.add_box_at(300.0, 200.0)
    assert len(diag.activities) == n_before + 1
    box = diag.activities[-1]
    # The box center is snapped, then the default size is centered on it
    assert box.bounds.x == snap_to_grid(300.0) - 80.0

    win.undo()
    assert len(diag.activities) == n_before
    win.redo()
    assert len(diag.activities) == n_before + 1


def test_editor_move_box_snapped_undo(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Dragging a box moves it on the 3pt grid; undo restores the position."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]
    orig = (box.bounds.x, box.bounds.y)

    _mouse(canvas, QEvent.Type.MouseButtonPress, 180.0, 140.0)  # box center
    _mouse(canvas, QEvent.Type.MouseMove, 200.0, 160.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 200.0, 160.0)

    assert (box.bounds.x, box.bounds.y) == (orig[0] + 20.0, orig[1] + 20.0)
    assert box.bounds.x % 3.0 == 0.0 and box.bounds.y % 3.0 == 0.0

    win.undo()
    assert (box.bounds.x, box.bounds.y) == orig


def test_editor_resize_box_min_clamped_undo(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Resizing via the SE handle clamps to 60x40 minimum; undo restores."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]
    orig = box.bounds

    # Select the box first
    _mouse(canvas, QEvent.Type.MouseButtonPress, 180.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 180.0, 140.0)
    assert win.selected_id() == box.id

    # Drag SE handle (260, 180) far inside -> clamped to minimum size
    _mouse(canvas, QEvent.Type.MouseButtonPress, 260.0, 180.0)
    _mouse(canvas, QEvent.Type.MouseMove, 110.0, 110.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 110.0, 110.0)

    assert box.bounds.width == 60.0
    assert box.bounds.height == 40.0
    assert box.bounds.x == orig.x and box.bounds.y == orig.y

    win.undo()
    assert box.bounds == orig


def test_editor_rename_activity(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """rename_selected updates the activity name."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    box = diag.activities[0]
    win.select(box.id)

    win.rename_selected("Renamed Activity")
    assert box.name == "Renamed Activity"


def test_editor_delete_activity_cascades_arrows_undo(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Deleting a box removes its connected arrows too; undo restores both."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    box = diag.activities[0]
    win.select(box.id)

    n_segments = len(diag.segments)
    assert n_segments == 1

    win.delete_selected()
    assert diag.find_activity(box.id) is None
    assert len(diag.segments) == 0

    win.undo()
    assert diag.find_activity(box.id) is not None
    assert len(diag.segments) == n_segments


# ---------------------------------------------------------------------------
# Arrow authoring (features 37-38)
# ---------------------------------------------------------------------------


def test_editor_draw_arrow_between_boxes(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Hotspot-to-hotspot drag creates a Manhattan-routed FUNCTION-to-FUNCTION arrow."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    # Press on First's right hotspot (260, 140), release on Second's left (400, 300)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 260.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseMove, 350.0, 220.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 400.0, 300.0)

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.FUNCTION
    assert seg.start_port.activity_id == diag.activities[0].id
    assert seg.start_port.side == PortSide.RIGHT
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.activity_id == diag.activities[1].id
    assert len(seg.points) >= 2

    win.undo()
    assert len(diag.segments) == n_segments


def test_editor_draw_arrow_to_border(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Grabbing a box's BOTTOM (mechanism) hotspot creates a strict IDEF0
    mechanism arrow: FROM the bottom border INTO the box."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    # Press on Second's bottom hotspot (480, 340), release anywhere empty
    _mouse(canvas, QEvent.Type.MouseButtonPress, 480.0, 340.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 550.0, 500.0)

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.start_port.side == PortSide.BOTTOM
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.activity_id == diag.activities[1].id
    assert seg.end_port.side == PortSide.BOTTOM


def test_editor_input_arrow_from_left_border(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Grabbing the LEFT (input) hotspot makes an input arrow: from the LEFT
    border into the box (strict IDEF0: inputs come from the left side)."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    # Press First's left hotspot (100, 140), release on empty space to the left
    _mouse(canvas, QEvent.Type.MouseButtonPress, 100.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 40.0, 140.0)

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.start_port.side == PortSide.LEFT
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.activity_id == diag.activities[0].id
    assert seg.end_port.side == PortSide.LEFT


def test_editor_output_arrow_to_right_border(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Grabbing the RIGHT (output) hotspot makes an output arrow: from the box
    to the RIGHT border (strict IDEF0: outputs leave to the right side)."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    _mouse(canvas, QEvent.Type.MouseButtonPress, 260.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 700.0, 140.0)

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.FUNCTION
    assert seg.start_port.activity_id == diag.activities[0].id
    assert seg.start_port.side == PortSide.RIGHT
    assert seg.end_port.connection_type == ConnectionType.BORDER
    assert seg.end_port.side == PortSide.RIGHT


def test_editor_control_arrow_from_top_border(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Grabbing the TOP (control) hotspot makes a control arrow: from the TOP
    border into the box."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    _mouse(canvas, QEvent.Type.MouseButtonPress, 180.0, 100.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 180.0, 40.0)

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.start_port.side == PortSide.TOP
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.activity_id == diag.activities[0].id
    assert seg.end_port.side == PortSide.TOP


def test_editor_icom_semantics_between_boxes(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Grabbing First's LEFT (input) hotspot and releasing on Second's RIGHT
    (output) hotspot creates an arrow that FLOWS Second -> First (the input
    enters First)."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    _mouse(canvas, QEvent.Type.MouseButtonPress, 100.0, 140.0)  # First LEFT
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 560.0, 300.0)  # Second RIGHT

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.FUNCTION
    assert seg.start_port.activity_id == diag.activities[1].id  # Second
    assert seg.start_port.side == PortSide.RIGHT
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.activity_id == diag.activities[0].id  # First
    assert seg.end_port.side == PortSide.LEFT


def test_editor_staircase_placement(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """add_box_staircase places new boxes along the dominance diagonal."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    n = len(diag.activities)

    win.add_box_staircase()
    win.add_box_staircase()

    added = diag.activities[n:]
    assert len(added) == 2
    # Snap-aligned staircase slots with channel gaps (see STAIR_* constants)
    assert added[0].bounds.x == 102.0 + n * 150.0
    assert added[0].bounds.y == 42.0 + n * 80.0
    assert added[1].bounds.x == 102.0 + (n + 1) * 150.0
    assert added[1].bounds.y == 42.0 + (n + 1) * 80.0
    # Consecutive boxes keep a routing channel (no overlap)
    assert added[1].bounds.x >= added[0].bounds.right + 30.0
    # Strictly increasing diagonal (dominance)
    assert added[0].bounds.x < added[1].bounds.x
    assert added[0].bounds.y < added[1].bounds.y


def test_editor_label_click_selects_arrow(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Clicking an arrow's label rect selects the arrow (label is grabbable)."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]
    assert seg.text_bounds is not None
    assert seg.text_bounds.contains_point(Point(320.0, 128.0))

    _mouse(canvas, QEvent.Type.MouseButtonPress, 320.0, 128.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 320.0, 128.0)

    assert win.selected_id() == seg.id


def test_editor_label_drag_moves(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Dragging a label moves its bounds rect; undo restores it."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]
    orig = seg.text_bounds
    assert orig is not None

    _mouse(canvas, QEvent.Type.MouseButtonPress, 320.0, 128.0)
    _mouse(canvas, QEvent.Type.MouseMove, 340.0, 148.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 340.0, 148.0)

    assert seg.text_bounds is not None
    assert seg.text_bounds.x == orig.x + 20.0  # 300 lands on the 3pt grid
    assert seg.text_bounds.y == orig.y + 21.0  # 140 snaps to 141
    assert seg.text_bounds.width == orig.width

    win.undo()
    assert seg.text_bounds == orig


def test_editor_label_resize(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """The selected arrow's label has a resize handle; dragging it resizes
    the bounds; undo restores."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]
    orig = seg.text_bounds
    assert orig is not None
    win.select(seg.id)

    # Label handle sits at the bounds' bottom-right corner
    _mouse(canvas, QEvent.Type.MouseButtonPress, orig.right, orig.bottom)
    _mouse(canvas, QEvent.Type.MouseMove, orig.right + 40.0, orig.bottom + 36.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, orig.right + 40.0, orig.bottom + 36.0)

    assert seg.text_bounds is not None
    assert seg.text_bounds.width == orig.width + 40.0  # 120 on the grid
    assert seg.text_bounds.height == orig.height + 35.0  # 52 snaps to 51
    assert seg.text_bounds.x == orig.x
    assert seg.text_bounds.y == orig.y

    win.undo()
    assert seg.text_bounds == orig


def test_editor_toolbar_and_modes(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """The editor has a toolbar with drawing-tool mode buttons."""
    from PySide6.QtWidgets import QToolBar

    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    tb = win.findChild(QToolBar)
    assert tb is not None
    assert set(win._mode_actions) == {"select", "box", "arrow"}

    assert win.mode == "select"
    win.set_mode("box")
    assert win.mode == "box"
    assert win._mode_actions["box"].isChecked()
    assert not win._mode_actions["select"].isChecked()
    win.set_mode("select")
    assert win._mode_actions["select"].isChecked()


def test_editor_box_mode_click_adds(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """In Box mode, clicking empty canvas adds a box at the click point."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n = len(diag.activities)

    win.set_mode("box")
    _mouse(canvas, QEvent.Type.MouseButtonPress, 300.0, 200.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 300.0, 200.0)

    assert len(diag.activities) == n + 1
    box = diag.activities[-1]
    assert box.bounds.x == 220.0  # center snap(300)=300, minus half width
    win.set_mode("select")


def test_editor_arrow_mode_two_clicks(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """In Arrow mode: click the source box, click the target box -> arrow
    with IDEF0 semantics (output side -> input side)."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    win.set_mode("arrow")
    # Click near First's RIGHT hotspot, then near Second's LEFT hotspot
    _mouse(canvas, QEvent.Type.MouseButtonPress, 255.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 255.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 405.0, 300.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 405.0, 300.0)

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.activity_id == diag.activities[0].id
    assert seg.start_port.side == PortSide.RIGHT
    assert seg.end_port.activity_id == diag.activities[1].id
    assert seg.end_port.side == PortSide.LEFT
    win.set_mode("select")


def test_mcp_staircase_defaults(tmp_e2e_dir) -> None:
    """MCP create_diagram places activities without explicit x/y along the
    dominance diagonal (no more boxes floating in the top-left corner)."""
    import json

    from slop_ramus.mcp.server import _tool_create_diagram

    path = str(tmp_e2e_dir.file_path("staircase_model.rsf"))
    content, is_error = _tool_create_diagram(
        {
            "file_path": path,
            "model_name": "Staircase",
            "activities": [{"name": "A"}, {"name": "B"}, {"name": "C"}],
        }
    )
    assert is_error is False
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    xs = [a["x"] for a in doc["activities"]]
    ys = [a["y"] for a in doc["activities"]]
    assert xs == [100.0, 300.0, 500.0]
    assert ys == [50.0, 170.0, 290.0]
    # Consecutive boxes keep a routing channel (no horizontal overlap)
    for i in range(len(xs) - 1):
        assert xs[i + 1] >= xs[i] + 160.0 + 30.0
    # Strictly increasing diagonal
    assert xs == sorted(xs) and ys == sorted(ys)


def test_editor_snap_toggle(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """With snapping disabled, box moves land on unsnapped coordinates."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]

    win._snap_action.setChecked(False)
    assert win.snap_enabled is False

    _mouse(canvas, QEvent.Type.MouseButtonPress, 180.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseMove, 181.0, 141.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 181.0, 141.0)

    # Uns +1 drag delta from (100, 100)
    assert box.bounds.x == 101.0
    assert box.bounds.y == 101.0


# ---------------------------------------------------------------------------
# Saving (all three formats)
# ---------------------------------------------------------------------------


def test_editor_save_doc_format(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """save() writes the doc format and the file reloads with edits intact."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win.add_box_at(300.0, 200.0)
    assert win.save() is True

    reloaded = EditorWindow(win._path)
    assert len(reloaded.active_diagram().activities) == 3


def test_editor_save_idef0_json(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """_save_to('idef0') writes schema-valid .idef0.json reloadable via load_json."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    path = tmp_e2e_dir.file_path("saved_model.idef0.json")
    assert win._save_to(str(path), "idef0") is True

    diagram = load_json(str(path))
    assert len(diagram.activities) == 2
    assert len(diagram.segments) == 1


def test_editor_save_rsf(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """_save_to('rsf') writes a legacy archive reloadable via load_rsf."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    path = tmp_e2e_dir.file_path("saved_model.rsf")
    assert win._save_to(str(path), "rsf") is True

    diagram = load_rsf(str(path))
    assert len(diagram.activities) == 2


# ---------------------------------------------------------------------------
# Hierarchy (feature 39) and diagnostics (feature 41)
# ---------------------------------------------------------------------------


def test_editor_decompose_and_navigate(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Decompose creates a child with boundary stubs; drill down / go up navigates."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    box = diag.activities[0]
    win.select(box.id)

    win.decompose_selected()
    assert box.decomposition_id is not None
    child = diag.find_diagram(box.decomposition_id)
    assert child is not None
    assert child.node_index == "A1"
    # The parent's outgoing arrow becomes a boundary stub in the child:
    # inner crosspoint (SPOT) -> diagram border (BORDER)
    assert len(child.segments) == 1
    stub = child.segments[0]
    assert stub.start_port.connection_type == ConnectionType.SPOT
    assert stub.end_port.connection_type == ConnectionType.BORDER

    win.drill_down()
    assert win.active_diagram() is child
    win.go_up()
    assert win.active_diagram() is diag

    win.undo()  # undo the decomposition
    assert box.decomposition_id is None
    assert diag.child_diagrams == []


def test_editor_diagnostics_reports(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Diagnostics lists missing Control/Output errors and the box-count warning."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()

    report = DiagnosticEngine.validate(diag)
    codes = {i["code"] for i in report.issues}
    assert "ICOM_CONTROL_MISSING" in codes
    assert "ICOM_OUTPUT_MISSING" in codes
    assert "FIPS183_BOX_COUNT_RANGE" in codes
    assert report.is_valid is False

    win.run_diagnostics()
    text = win.properties.toPlainText()
    assert "ICOM_CONTROL_MISSING" in text


# ---------------------------------------------------------------------------
# Subprocess smoke test on an isolated Xvfb display
# ---------------------------------------------------------------------------


def test_editor_launches_under_xvfb(tmp_e2e_dir) -> None:
    """The real editor app launches and stays alive on an isolated Xvfb display."""
    if shutil.which("xvfb-run") is None:
        pytest.skip("xvfb-run not available")

    model_path = tmp_e2e_dir.file_path("xvfb_editor_model.rsf")
    _write_doc_model(Path(model_path))

    env = os.environ.copy()
    # This sandbox blocks unix-socket creation, so Xvfb cannot listen on
    # /tmp/.X11-unix (libxcb-cursor0 IS installed; Qt's error message is a
    # red herring). Run the child on the offscreen platform inside the
    # isolated xvfb-run -a harness; on a real desktop the editor uses the
    # native platform. Real-display rendering works via TCP Xvfb
    # (-nolisten unix -listen tcp -ac, DISPLAY=127.0.0.1:N).
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.Popen(
        ["xvfb-run", "-a", sys.executable, "-m", "slop_ramus.editor", str(model_path)],
        cwd=str(_PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        time.sleep(3.0)
        assert proc.poll() is None, "editor exited early (see stderr below)"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5.0)

    stderr_pipe = proc.stderr
    stderr = stderr_pipe.read().decode("utf-8", errors="replace") if stderr_pipe else ""
    assert "Traceback" not in stderr, f"editor crashed:\n{stderr[:800]}"

def test_editor_border_strip_input_arrow(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Pressing in the LEFT border strip and releasing on a box spawns an
    input arrow from the LEFT border into the box - no mode change."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    # Release on the box BODY (what users actually aim at), not a hotspot
    _mouse(canvas, QEvent.Type.MouseButtonPress, 10.0, 140.0)  # LEFT strip
    _mouse(canvas, QEvent.Type.MouseMove, 60.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 180.0, 140.0)  # First BODY

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.start_port.side == PortSide.LEFT
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.activity_id == diag.activities[0].id


def test_editor_border_strip_control_arrow(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Pressing in the TOP border strip and releasing on a box spawns a
    control arrow from the TOP border into the box."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    _mouse(canvas, QEvent.Type.MouseButtonPress, 180.0, 10.0)  # TOP strip
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 180.0, 130.0)  # First BODY

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.start_port.side == PortSide.TOP
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.activity_id == diag.activities[0].id


def test_editor_border_strip_output_arrow(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Pressing in the RIGHT border strip and releasing on a box spawns an
    output arrow FROM the box TO the RIGHT border."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    _mouse(canvas, QEvent.Type.MouseButtonPress, 1090.0, 300.0)  # RIGHT strip
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 480.0, 300.0)  # Second BODY

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.FUNCTION
    assert seg.start_port.activity_id == diag.activities[1].id
    assert seg.end_port.connection_type == ConnectionType.BORDER
    assert seg.end_port.side == PortSide.RIGHT


def test_editor_border_strip_release_empty_cancels(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Releasing a border-strip drag on empty space creates nothing."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    _mouse(canvas, QEvent.Type.MouseButtonPress, 10.0, 300.0)  # LEFT strip
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 300.0, 500.0)  # empty space

    assert len(diag.segments) == n_segments


def test_editor_shaft_drag_inserts_break(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Dragging the middle of a straight shaft inserts a break point there
    (the arrow bends at the grab point, like the original's splitSector);
    the polyline stays strictly Manhattan; undo restores the original."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]  # Flow: [260,140],[330,140],[330,300],[400,300]
    original = list(seg.points)
    assert len(original) == 4

    # Press mid-shaft on the first (horizontal) segment, drag down, release
    _mouse(canvas, QEvent.Type.MouseButtonPress, 295.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseMove, 295.0, 180.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 295.0, 180.0)

    assert len(seg.points) > len(original)  # a break was inserted
    assert seg.is_manhattan()  # strictly orthogonal
    assert win.selected_id() == seg.id

    win.undo()
    assert [p.to_list() for p in seg.points] == [p.to_list() for p in original]


def test_editor_waypoint_drag_moves_bend(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Dragging an existing interior waypoint moves it; the polyline stays
    Manhattan; undo restores the original geometry."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]
    original = [p.to_list() for p in seg.points]
    # Interior waypoint of Flow at index 1: (330, 140)
    assert seg.points[1].x == 330.0 and seg.points[1].y == 140.0

    _mouse(canvas, QEvent.Type.MouseButtonPress, 330.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseMove, 360.0, 170.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 360.0, 170.0)

    assert seg.is_manhattan()
    assert [p.to_list() for p in seg.points] != original  # geometry changed
    assert any(
        math.isclose(p.x, 360.0, abs_tol=1e-6) and math.isclose(p.y, 171.0, abs_tol=1e-6)
        for p in seg.points
    )  # the dragged (snapped) position is in the polyline

    win.undo()
    assert [p.to_list() for p in seg.points] == original

def test_editor_strip_to_box_body_real_events(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """END-TO-END with real Qt event delivery (QTest): pressing in the LEFT
    border strip and releasing on a box BODY spawns the input arrow. This is
    the exact interaction that regressed when release targets were
    hotspot-only."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    press = canvas.map_to_widget(10.0, 140.0)  # LEFT strip
    release = canvas.map_to_widget(180.0, 140.0)  # First box BODY

    QTest.mousePress(
        canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(press.x()), int(press.y()))
    )
    qapp.processEvents()
    QTest.mouseMove(canvas, QPoint(int(release.x()), int(release.y())))
    qapp.processEvents()
    QTest.mouseRelease(
        canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(release.x()), int(release.y()))
    )
    qapp.processEvents()

    assert len(diag.segments) == n_segments + 1
    seg = diag.segments[-1]
    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.start_port.side == PortSide.LEFT
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.activity_id == diag.activities[0].id

