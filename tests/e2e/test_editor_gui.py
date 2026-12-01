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
import signal
import subprocess
import sys
import tempfile
import time
from itertools import pairwise
from pathlib import Path
from typing import ClassVar

import pytest
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QFontMetrics, QMouseEvent
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from slop_ramus.core.enums import (
    ConnectionType,
    CrosspointType,
    DiagramType,
    FunctionType,
    PortSide,
    TunnelType,
)
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from slop_ramus.dialogs import ActivityPropertiesDialog, ArrowPropertiesDialog
from slop_ramus.editor import (
    DETACH_STUB_LENGTH,
    CreateJunctionCommand,
    DiagnosticEngine,
    EditorCanvas,
    EditorWindow,
    compute_port_hotspots,
    compute_resize_handles,
    diagram_to_doc,
    doc_to_diagram,
    fit_box_to_text,
    project_onto_face,
    reattach_points_for_bounds,
    snap_to_grid,
    split_polyline_at,
    text_height_at,
    text_min_width,
)
from slop_ramus.persistence import load_json, load_rsf
from slop_ramus.render import BOX_TEXT_MARGIN, effective_label_bounds, qfont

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


def _mouse(
    canvas: EditorCanvas,
    kind: QEvent.Type,
    x: float,
    y: float,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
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
        modifiers,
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


def test_project_onto_face(qapp) -> None:
    """project_onto_face attaches where the user drops, not the centre.

    Regression: every arrow-creation path used compute_port_hotspots (the
    face CENTRE), so arrows were always glued to the middle of the box and
    couldn't be routed to avoid other boxes. The original Ramus positions
    the entry point wherever you release along the face.
    """
    b = FRectangle(100.0, 200.0, 160.0, 80.0)

    # TOP face: x from the drop, y at the face
    p = project_onto_face(Point(150.0, 205.0), b, PortSide.TOP)
    assert p.x == 150.0 and p.y == 200.0

    # BOTTOM face
    p = project_onto_face(Point(150.0, 275.0), b, PortSide.BOTTOM)
    assert p.x == 150.0 and p.y == 280.0

    # LEFT face: y from the drop, x at the face
    p = project_onto_face(Point(105.0, 240.0), b, PortSide.LEFT)
    assert p.x == 100.0 and p.y == 240.0

    # RIGHT face
    p = project_onto_face(Point(255.0, 240.0), b, PortSide.RIGHT)
    assert p.x == 260.0 and p.y == 240.0

    # Clamping: drop past the face edge clamps to the edge
    p = project_onto_face(Point(50.0, 205.0), b, PortSide.TOP)
    assert p.x == 100.0  # clamped to left edge
    p = project_onto_face(Point(300.0, 205.0), b, PortSide.TOP)
    assert p.x == 260.0  # clamped to right edge
    p = project_onto_face(Point(105.0, 150.0), b, PortSide.LEFT)
    assert p.y == 200.0  # clamped to top edge

    # Centre IS returned when the drop IS at the centre
    p = project_onto_face(Point(180.0, 205.0), b, PortSide.TOP)
    assert p.x == 180.0  # centre x = 100 + 160/2 = 180


def test_arrow_attaches_at_drop_position_not_centre(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Drawing an arrow onto a box body attaches at the drop position.

    The _drop_target_at path (tip re-attach) and _create_arrow both used
    compute_port_hotspots (face centre) — releasing at x=150 on a box whose
    centre is x=180 produced an arrow glued to x=180. Now the endpoint
    lands at x=150, matching the original Ramus behaviour.
    """
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[1]  # Second: (400, 260, 160, 80)
    b = box.bounds
    centre_x = b.x + b.width / 2  # 480

    # Drop on Second's TOP face at x=460 (NOT the centre 480).
    # x=460 is near the top centre (480,260) so TOP wins the nearest-face
    # check, but it is 20px left of the centre.
    drop_x = 460.0
    tgt = canvas._drop_target_at(Point(drop_x, b.y + 5))
    assert tgt is not None
    tgt_box, tgt_side, tgt_pt = tgt
    assert tgt_box is box
    assert tgt_side == PortSide.TOP
    assert tgt_pt.x == pytest.approx(drop_x), (
        f"endpoint glued to centre: x={tgt_pt.x}, expected {drop_x}"
    )
    assert tgt_pt.x != pytest.approx(centre_x), (
        "endpoint should NOT be at the face centre"
    )
    assert tgt_pt.y == pytest.approx(b.y)  # on the top face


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

    # The handle sits on the VISIBLE label rect (the text's tight bounds),
    # not on the stored height - the stored height is deliberately ignored
    # now so labels hug their text.
    shown = canvas._label_bounds(seg)

    _mouse(canvas, QEvent.Type.MouseButtonPress, shown.right, shown.bottom)
    _mouse(canvas, QEvent.Type.MouseMove, shown.right + 40.0, shown.bottom + 36.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, shown.right + 40.0, shown.bottom + 36.0)

    assert seg.text_bounds is not None
    assert seg.text_bounds.width == shown.width + 40.0  # 120 on the grid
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


def _terminate_group(proc: subprocess.Popen) -> None:
    """Kill ``proc`` and every process it started (its whole session).

    ``xvfb-run`` spawns Xvfb and then the editor, so terminating only the
    wrapper leaves both running - after a few suite runs that showed up as a
    process table full of orphaned editors.
    """
    if proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = None
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            if pgid is not None:
                os.killpg(pgid, sig)
            else:
                proc.send_signal(sig)
        except OSError:
            return
        try:
            proc.wait(timeout=5.0)
            return
        except subprocess.TimeoutExpired:
            continue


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
    # xvfb-run mktemp()s under $TMPDIR; a stale/nonexistent TMPDIR makes it
    # die with "failed to create directory via template" before Qt starts.
    tmpdir = env.get("TMPDIR")
    if not tmpdir or not Path(tmpdir).is_dir():
        env["TMPDIR"] = tempfile.gettempdir()
    proc = subprocess.Popen(
        ["xvfb-run", "-a", sys.executable, "-m", "slop_ramus.editor", str(model_path)],
        cwd=str(_PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        # xvfb-run is a shell wrapper: terminating it alone leaves the editor
        # (and Xvfb) running as orphans, which is how earlier runs littered
        # the process table. Own the whole group so it can be reaped.
        start_new_session=True,
    )
    try:
        time.sleep(3.0)
        assert proc.poll() is None, "editor exited early (see stderr below)"
    finally:
        _terminate_group(proc)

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
    """An output starts at the box and ends on the RIGHT strip.

    Ramus makes the strips directional (MovingArea.getBorderType): on an IDEF0
    level a sector may start only from the left/top/bottom border and end only
    at the right one, so pressing the right strip first is refused - the output
    gesture is box -> strip.
    """
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    n_segments = len(diag.segments)

    # Output: grab the box's RIGHT hotspot in arrow mode, drop on the strip.
    second = diag.activities[1]
    hx = second.bounds.right - 1.0
    hy = second.bounds.y + second.bounds.height / 2.0
    win.set_mode("arrow")
    _mouse(canvas, QEvent.Type.MouseButtonPress, hx, hy)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, hx, hy)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 1090.0, 300.0)   # RIGHT strip
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 1090.0, 300.0)
    win.set_mode("select")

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


def test_editor_shaft_drag_moves_segment(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Dragging the middle of a straight shaft now MOVES the grabbed
    segment (perpendicular slide) instead of inserting a break: the point
    count is unchanged, the box-face attachment glides along the face and
    clamps at its edge (legacy PaintSector.Pin.move semantics); undo
    restores the original geometry."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]  # Flow: [260,140],[330,140],[330,300],[400,300]
    original = [p.to_list() for p in seg.points]
    assert len(original) == 4

    # Press mid-shaft on the first (horizontal) segment, drag down past the
    # First box's bottom face edge (y=180), release
    _mouse(canvas, QEvent.Type.MouseButtonPress, 295.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseMove, 295.0, 185.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 295.0, 185.0)

    # No break inserted: same point count, the segment slid instead
    assert len(seg.points) == 4
    assert seg.points[0].x == 260.0  # attachment stays on the right face
    assert seg.points[0].y == pytest.approx(180.0)  # clamped to face bottom
    assert seg.points[1].y == pytest.approx(180.0)
    assert seg.is_manhattan()  # strictly orthogonal
    assert win.selected_id() == seg.id

    win.undo()
    assert [p.to_list() for p in seg.points] == original


def test_editor_shaft_ctrl_drag_inserts_break(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Ctrl+drag on the shaft inserts a break point there (the pre-change
    default): the arrow bends at the grab point, stays Manhattan, and undo
    restores the original polyline."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]  # Flow: [260,140],[330,140],[330,300],[400,300]
    original = [p.to_list() for p in seg.points]
    assert len(original) == 4

    ctrl = Qt.KeyboardModifier.ControlModifier
    _mouse(canvas, QEvent.Type.MouseButtonPress, 295.0, 140.0, modifiers=ctrl)
    _mouse(canvas, QEvent.Type.MouseMove, 295.0, 180.0, modifiers=ctrl)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 295.0, 180.0, modifiers=ctrl)

    assert len(seg.points) > 4  # a break was inserted
    assert seg.is_manhattan()  # strictly orthogonal
    assert win.selected_id() == seg.id

    win.undo()
    assert [p.to_list() for p in seg.points] == original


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


def _select_flow_arrow(canvas: EditorCanvas) -> None:
    """Plain click on the Flow shaft: selects the arrow (no edit happens)."""
    _mouse(canvas, QEvent.Type.MouseButtonPress, 295.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 295.0, 140.0)


def test_editor_endpoint_drag_reattaches_to_box(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Dragging the selected arrow's tip handle onto another face
    re-attaches it: the end port moves to the new box/side and the arrow
    re-routes; undo restores the original attachment and geometry."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]
    original = [p.to_list() for p in seg.points]
    # End tip sits on Second's left face at (400, 300)
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.side == PortSide.LEFT

    _select_flow_arrow(canvas)
    assert win.selected_id() == seg.id

    # Grab the tip and drop it on Second's TOP face hotspot (480, 260)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 405.0, 305.0)
    _mouse(canvas, QEvent.Type.MouseMove, 480.0, 265.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 480.0, 265.0)

    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.activity_id == diag.activities[1].id
    assert seg.end_port.side == PortSide.TOP
    assert seg.points[-1].x == pytest.approx(480.0)
    assert seg.points[-1].y == pytest.approx(260.0)
    assert seg.points[0].x == pytest.approx(260.0)  # start end untouched
    assert seg.is_manhattan()

    win.undo()
    assert seg.end_port.side == PortSide.LEFT
    assert [p.to_list() for p in seg.points] == original


def test_editor_endpoint_drag_reattaches_to_border(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Dragging the arrow's tail handle off its box onto the left border
    turns it into a boundary arrow (BORDER port on the border line);
    undo restores the box attachment."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]
    original = [p.to_list() for p in seg.points]
    # Start tip sits on First's right face at (260, 140)
    assert seg.start_port.connection_type == ConnectionType.FUNCTION

    _select_flow_arrow(canvas)

    _mouse(canvas, QEvent.Type.MouseButtonPress, 262.0, 142.0)
    _mouse(canvas, QEvent.Type.MouseMove, 10.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 10.0, 140.0)

    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.start_port.side == PortSide.LEFT
    assert seg.points[0].x == pytest.approx(7.0)  # PART_SPACE border line
    assert seg.points[0].y == pytest.approx(140.0)
    assert seg.is_manhattan()

    win.undo()
    assert seg.start_port.connection_type == ConnectionType.FUNCTION
    assert [p.to_list() for p in seg.points] == original


def test_editor_endpoint_drag_empty_space_cancels(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Releasing an endpoint drag on empty canvas snaps the arrow back:
    ports and geometry are unchanged and nothing lands on the undo stack."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]
    original = [p.to_list() for p in seg.points]

    _select_flow_arrow(canvas)

    _mouse(canvas, QEvent.Type.MouseButtonPress, 405.0, 305.0)
    _mouse(canvas, QEvent.Type.MouseMove, 600.0, 500.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 600.0, 500.0)

    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.end_port.side == PortSide.LEFT
    assert [p.to_list() for p in seg.points] == original
    assert not win.undo()  # nothing was pushed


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


# ---------------------------------------------------------------------------
# Pop-up property editors (dialogs.py + edit_selected wiring)
# ---------------------------------------------------------------------------


class _StubActivityDialog:
    """Test double for ActivityPropertiesDialog.

    ``values()`` must mirror the real dialog: it is fed straight into
    ActivityPropertiesCommand, whose FIELDS are required keys.
    """
    """Test double for ActivityPropertiesDialog; records construction."""

    instances: ClassVar[list[_StubActivityDialog]] = []
    result: int = QDialog.DialogCode.Accepted

    def __init__(self, parent, activity) -> None:
        self.activity = activity
        type(self).instances.append(self)

    def exec(self) -> int:
        return type(self).result

    def values(self) -> dict:
        return {
            "name": "Dialog Name",
            "node_number": "9",
            "background_color": "#123456",
            "foreground_color": "#654321",
            "font_name": "Times New Roman",
            "font_size": 14,
            "font_style": "bold",
            "function_type": FunctionType.OPERATION,
            "decomposition_type": DiagramType.DFD,
            "status": "draft",
            "owner_id": "26",
        }


class _StubArrowDialog:
    """Test double for ArrowPropertiesDialog; records construction."""

    instances: ClassVar[list[_StubArrowDialog]] = []
    result: int = QDialog.DialogCode.Accepted

    def __init__(self, parent, segment) -> None:
        self.segment = segment
        type(self).instances.append(self)

    def exec(self) -> int:
        return type(self).result

    def values(self) -> dict:
        return {
            "text": "Dialog Label",
            "stream_name": "Dialog Label",
            "show_text": False,
            "show_tilda": True,
            "tilda_pos": 0.3,
            "start_tunnel": TunnelType.HARD,
            "end_tunnel": TunnelType.SOFT,
            "color": "#FF0000",
            "stroke_style": 5,
            "text_bounds": None,
            "font_name": "Courier New",
            "font_size": 11,
            "font_style": "italic",
            "alternative_text": "Alt",
            "text_alignment": "center",
            "transparent_label": True,
        }


def _make_segment(text_bounds=None) -> ArrowSegment:
    return ArrowSegment(
        id="s1",
        stream_id="st1",
        stream_name="Old",
        start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
        end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER),
        points=[Point(10.0, 10.0), Point(100.0, 10.0)],
        text="Old",
        show_text=True,
        show_tilda=False,
        tilda_pos=0.5,
        stroke_style=0,
        color="#000000",
        text_bounds=text_bounds,
    )


def test_activity_dialog_collects_values(qapp) -> None:
    """The activity dialog prefills from the box and reports edited values."""
    box = ActivityBox(
        id="a1",
        node_number="1",
        name="Old Name",
        bounds=FRectangle(0.0, 0.0, 160.0, 80.0),
        background_color="#FFFFFF",
        foreground_color="#000000",
    )
    dlg = ActivityPropertiesDialog(None, box)
    dlg._name_edit.setPlainText("New Name")
    dlg._node_edit.setText("A1")
    values = dlg.values()
    assert values["name"] == "New Name"
    assert values["node_number"] == "A1"
    assert values["background_color"].upper() == "#FFFFFF"
    assert values["foreground_color"].upper() == "#000000"


def test_arrow_dialog_collects_values(qapp) -> None:
    """The arrow dialog prefills from the segment and reports edited values."""
    seg = _make_segment()
    dlg = ArrowPropertiesDialog(None, seg)
    dlg._text_edit.setPlainText("New Label")
    dlg._show_text_check.setChecked(False)
    dlg._show_tilda_check.setChecked(True)
    dlg._tilda_pos_spin.setValue(0.25)
    dlg._style_combo.setCurrentIndex(5)
    dlg._font_size_spin.setValue(12)
    dlg._bold_check.setChecked(True)
    dlg._bounds_spins["X"].setValue(24.0)
    values = dlg.values()
    assert values["text"] == "New Label"
    assert values["stream_name"] == "New Label"
    assert values["show_text"] is False
    assert values["show_tilda"] is True
    assert values["tilda_pos"] == pytest.approx(0.25)
    assert values["stroke_style"] == 5
    assert values["font_name"] == "Arial"
    assert values["font_size"] == 12
    assert values["font_style"] == "bold"
    # Prefill is the effective (measured) extent of the unclipped label at
    # the segment's own font (default Arial 8); X was edited to 24
    fm = QFontMetrics(qfont(seg.font_name, int(seg.font_size)))
    flags = int(
        Qt.AlignmentFlag.AlignLeft
        | Qt.AlignmentFlag.AlignTop
        | Qt.TextFlag.TextWordWrap
    )
    _ex, ey, ew, eh = effective_label_bounds(fm, "Old", 14.0, -6.0, 0.0, 16.0, flags)
    assert values["text_bounds"] == FRectangle(24.0, ey, ew, eh)


def test_arrow_dialog_collects_tunnels(qapp) -> None:
    """Both ends offer None / Hard [] / Soft () / Soft local ()."""
    from slop_ramus.core.enums import TunnelType

    seg = _make_segment()
    dlg = ArrowPropertiesDialog(None, seg)
    values = dlg.values()
    assert values["start_tunnel"] is TunnelType.NONE
    assert values["end_tunnel"] is TunnelType.NONE

    dlg._tunnel_combos["start_tunnel"].setCurrentIndex(
        dlg._tunnel_combos["start_tunnel"].findData(int(TunnelType.HARD))
    )
    dlg._tunnel_combos["end_tunnel"].setCurrentIndex(
        dlg._tunnel_combos["end_tunnel"].findData(int(TunnelType.SIMPLE_SOFT))
    )
    values = dlg.values()
    assert values["start_tunnel"] is TunnelType.HARD
    assert values["end_tunnel"] is TunnelType.SIMPLE_SOFT


def test_tunnel_change_is_undoable(qapp) -> None:
    """Setting a tunnel through the arrow command is one undo step."""
    from slop_ramus.core.enums import TunnelType
    from slop_ramus.editor import ArrowPropertiesCommand

    seg = _make_segment()
    old = {f: getattr(seg, f) for f in ArrowPropertiesCommand.FIELDS}
    new = dict(old)
    new["start_tunnel"] = TunnelType.HARD
    new["end_tunnel"] = TunnelType.SOFT

    cmd = ArrowPropertiesCommand(seg, old, new)
    cmd.execute()
    assert seg.start_tunnel is TunnelType.HARD
    assert seg.end_tunnel is TunnelType.SOFT
    assert seg.start_port.tunnel_type is TunnelType.HARD

    cmd.undo()
    assert seg.start_tunnel is TunnelType.NONE
    assert seg.end_tunnel is TunnelType.NONE


def test_arrow_dialog_keeps_unstored_bounds(qapp) -> None:
    """A segment without stored bounds keeps them unstored when the bounds
    fields are untouched (the label keeps rendering unclipped)."""
    seg = _make_segment(text_bounds=None)
    dlg = ArrowPropertiesDialog(None, seg)
    dlg._text_edit.setPlainText("Renamed")  # touch only the text
    assert dlg.values()["text_bounds"] is None


def test_arrow_dialog_stores_edited_bounds(qapp) -> None:
    """Editing a bounds field stores explicit bounds."""
    seg = _make_segment(text_bounds=None)
    dlg = ArrowPropertiesDialog(None, seg)
    dlg._bounds_spins["Width"].setValue(120.0)
    fm = QFontMetrics(qfont(seg.font_name, int(seg.font_size)))
    flags = int(
        Qt.AlignmentFlag.AlignLeft
        | Qt.AlignmentFlag.AlignTop
        | Qt.TextFlag.TextWordWrap
    )
    ex, ey, _ew, eh = effective_label_bounds(fm, "Old", 14.0, -6.0, 0.0, 16.0, flags)
    assert dlg.values()["text_bounds"] == FRectangle(ex, ey, 120.0, eh)


def test_edit_selected_box_applies_dialog_values(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """edit_selected on a box opens the dialog and applies its values as one
    undoable command."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    box = diag.activities[0]
    win.select(box.id)

    _StubActivityDialog.instances.clear()
    monkeypatch.setattr(
        "slop_ramus.editor.ActivityPropertiesDialog", _StubActivityDialog
    )
    win.edit_selected()

    assert len(_StubActivityDialog.instances) == 1
    assert box.name == "Dialog Name"
    assert box.node_number == "9"
    assert box.background_color == "#123456"
    assert box.foreground_color == "#654321"
    assert box.font_name == "Times New Roman"
    assert box.font_size == 14
    assert box.font_style == "bold"

    win.undo()
    assert box.name == "First"
    assert box.node_number == "A1"
    assert box.background_color == "#FFFFFF"
    assert box.font_name == "Arial"
    assert box.font_size == 12
    assert box.font_style == "plain"


def test_edit_selected_arrow_applies_dialog_values(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """edit_selected on an arrow opens the dialog and applies label,
    tilda, color and line style as one undoable command."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    seg = diag.segments[0]
    win.select(seg.id)

    _StubArrowDialog.instances.clear()
    monkeypatch.setattr("slop_ramus.editor.ArrowPropertiesDialog", _StubArrowDialog)
    win.edit_selected()

    assert len(_StubArrowDialog.instances) == 1
    assert seg.text == "Dialog Label"
    assert seg.stream_name == "Dialog Label"
    assert seg.show_text is False
    assert seg.show_tilda is True
    assert seg.tilda_pos == pytest.approx(0.3)
    assert seg.color == "#FF0000"
    assert seg.stroke_style == 5
    assert seg.font_name == "Courier New"
    assert seg.font_size == 11
    assert seg.font_style == "italic"
    assert seg.start_tunnel is TunnelType.HARD
    assert seg.end_tunnel is TunnelType.SOFT

    win.undo()
    assert seg.text == "Flow"
    assert seg.show_tilda is False
    assert seg.start_tunnel is TunnelType.NONE
    assert seg.end_tunnel is TunnelType.NONE
    assert seg.stroke_style == 0
    assert seg.font_name == "Arial"
    assert seg.font_size == 8
    assert seg.font_style == "plain"


def test_edit_selected_cancel_changes_nothing(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """A cancelled dialog leaves the model untouched (nothing to undo)."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    box = diag.activities[0]
    win.select(box.id)

    _StubActivityDialog.instances.clear()
    monkeypatch.setattr(
        "slop_ramus.editor.ActivityPropertiesDialog", _StubActivityDialog
    )
    monkeypatch.setattr(_StubActivityDialog, "result", QDialog.DialogCode.Rejected)
    win.edit_selected()

    assert len(_StubActivityDialog.instances) == 1
    assert box.name == "First"
    assert not win.undo()  # nothing was pushed


def _dblclick(canvas: EditorCanvas, x: float, y: float) -> None:
    """Synthesize a double-click event at logical canvas coordinates."""
    pos = canvas.map_to_widget(x, y)
    event = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        pos,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas.mouseDoubleClickEvent(event)


def test_double_click_box_opens_property_editor(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Double-clicking a box opens the pop-up editor (the original's
    editActive flow) and applies the dialog's values."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]

    _StubActivityDialog.instances.clear()
    monkeypatch.setattr(
        "slop_ramus.editor.ActivityPropertiesDialog", _StubActivityDialog
    )
    _dblclick(canvas, 180.0, 140.0)  # First box body

    assert len(_StubActivityDialog.instances) == 1
    assert win.selected_id() == box.id
    assert box.name == "Dialog Name"


def test_editor_doc_round_trip_preserves_font(qapp, tmp_e2e_dir) -> None:
    """The per-activity font survives the doc format round trip."""
    diag = Diagram(id="d1", title="Font Doc", node_index="A0")
    diag.add_activity(
        ActivityBox(
            id="a1",
            node_number="1",
            name="Fonted",
            bounds=FRectangle(0.0, 0.0, 100.0, 50.0),
            font_name="Times New Roman",
            font_size=11,
            font_style="bold",
        )
    )
    doc = diagram_to_doc(diag)
    assert doc["activities"][0]["font_name"] == "Times New Roman"
    assert doc["activities"][0]["font_size"] == 11
    assert doc["activities"][0]["font_style"] == "bold"

    restored = doc_to_diagram(doc)
    box = restored.activities[0]
    assert box.font_name == "Times New Roman"
    assert box.font_size == 11
    assert box.font_style == "bold"


def test_editor_label_marks_match_rendered_text(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Regression: the label sizing marks enclose the rendered text. The
    editor's label bounds grow the stored height to fit the wrapped label,
    exactly like the renderer - not the stale stored height."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]
    # A long label in far-too-small stored bounds (40x10): at 40px wide the
    # text wraps to two lines (18px), so the drawn rect must grow.
    seg.text = "Критерии приемки"
    seg.stream_name = "Критерии приемки"
    seg.text_bounds = FRectangle(280.0, 120.0, 40.0, 10.0)

    fm = QFontMetrics(qfont(seg.font_name, int(seg.font_size)))
    flags = int(
        Qt.AlignmentFlag.AlignLeft
        | Qt.AlignmentFlag.AlignTop
        | Qt.TextFlag.TextWordWrap
    )
    ex, ey, ew, eh = effective_label_bounds(
        fm, "Критерии приемки", 280.0, 120.0, 40.0, 10.0, flags
    )
    assert eh > 10.0  # premise: the stored height is too small
    assert canvas._label_bounds(seg) == FRectangle(ex, ey, ew, eh)


def test_double_click_arrow_opens_property_editor(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Double-clicking an arrow shaft opens the arrow pop-up editor."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]

    _StubArrowDialog.instances.clear()
    monkeypatch.setattr("slop_ramus.editor.ArrowPropertiesDialog", _StubArrowDialog)
    _dblclick(canvas, 295.0, 140.0)  # Flow shaft (below the label bounds)

    assert len(_StubArrowDialog.instances) == 1
    assert win.selected_id() == seg.id
    assert seg.text == "Dialog Label"


# ---------------------------------------------------------------------------
# Settings drawer + auto-fit block size to text
# ---------------------------------------------------------------------------


def test_settings_drawer_toggles(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """The settings drawer exists, starts hidden, and slides in/out."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    drawer = win._settings_drawer
    assert drawer is not None
    assert not drawer.isVisible()
    assert not win._settings_open

    win.toggle_settings_drawer()
    assert win._settings_open
    assert drawer.isVisible()

    win.toggle_settings_drawer()
    assert not win._settings_open


def test_settings_drawer_has_autoscale_toggle(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """The drawer exposes the auto-fit checkbox, off by default."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    check = win._autoscale_check
    assert check is not None
    assert check.text() == "Auto-fit block size to text"
    assert not check.isChecked()
    assert not win.autoscale_blocks


def test_autoscale_grows_box_to_fit_text(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Enabling auto-fit grows a box until its whole name fits at the set
    font size; undo restores the original bounds."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    box = diag.activities[0]
    box.name = "Очень длинное название деятельности с множеством слов"
    box.font_size = 12
    # A real-model-sized box (110x55): the name does not fit at 12pt there.
    box.bounds = FRectangle(100.0, 100.0, 110.0, 55.0)
    original = box.bounds
    assert fit_box_to_text(box) != original  # premise: it does not fit

    win.set_autoscale_blocks(True)
    assert win.autoscale_blocks
    grown = box.bounds
    assert grown.height > original.height
    assert grown.x == original.x and grown.y == original.y  # grows in place

    # The name now fits at the requested size (renderer will not shrink it),
    # and the box is tight: the interior holds the text with ~1px slack.
    fm = QFontMetrics(qfont(box.font_name, int(box.font_size)))
    flags = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
    needed = fm.boundingRect(
        QRectF(
            0.0, 0.0, grown.width - 2 * BOX_TEXT_MARGIN, 100000.0
        ).toRect(),
        flags,
        box.name,
    ).height()
    assert needed + 2 * BOX_TEXT_MARGIN <= grown.height + 0.5
    assert (
        grown.height - 2 * BOX_TEXT_MARGIN - needed <= 1.5
    )  # no dead space

    win.undo()
    assert box.bounds == original


def test_autoscale_off_leaves_bounds_alone(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """With auto-fit off (default) nothing is resized - text shrinks instead."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    box = diag.activities[0]
    box.name = "Очень длинное название деятельности с множеством слов"
    original = box.bounds

    assert not win.autoscale_blocks
    win.apply_autoscale()  # explicit call must be a no-op when disabled
    assert box.bounds == original


def test_fit_box_to_text_only_grows(qapp) -> None:
    """The fitter never shrinks a box that already fits."""
    box = ActivityBox(
        id="a1",
        node_number="1",
        name="Short",
        bounds=FRectangle(10.0, 20.0, 400.0, 300.0),
    )
    assert fit_box_to_text(box) == box.bounds


def test_fit_box_to_text_is_tight(qapp) -> None:
    """The grown box holds the text with no dead space.

    Regression: the fitter reserved the node-code strip (+~16px) on top of
    the text height, so every grown box was ~16px taller than needed.
    """
    # 110x45 is too short for the name at 12px, so the fitter must grow it.
    box = ActivityBox(
        id="a1",
        node_number="5",
        name="Принимать результаты и закрывать проект",
        bounds=FRectangle(10.0, 20.0, 110.0, 45.0),
        font_size=12,
    )
    fitted = fit_box_to_text(box)
    assert fitted.height > 45.0  # premise: the box had to grow
    fm = QFontMetrics(qfont(box.font_name, int(box.font_size)))
    flags = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
    text_h = fm.boundingRect(
        QRectF(
            0.0, 0.0, fitted.width - 2 * BOX_TEXT_MARGIN, 100000.0
        ).toRect(),
        flags,
        box.name,
    ).height()
    # The interior must hold the text with at most ~1px slack.
    assert fitted.height - 2 * BOX_TEXT_MARGIN - text_h <= 1.5, (
        f"box is {fitted.height - 10.0 - text_h:.1f}px taller than the text"
    )


def test_autoscale_resize_clamps_to_text_minimum(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """With auto-fit on, shrinking a box cannot force the font down: the
    resize clamps at the size the name needs at its own font size."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]
    box.name = "Очень длинное название деятельности с множеством слов"
    box.font_size = 12
    win.set_autoscale_blocks(True)  # grows the box to fit
    required = fit_box_to_text(box)
    assert box.bounds.height >= required.height - 0.5

    win.select(box.id)
    se = compute_resize_handles(box.bounds)["SE"]
    # Drag the SE handle far inside, trying to shrink well below the minimum.
    _mouse(canvas, QEvent.Type.MouseButtonPress, se.x, se.y)
    _mouse(
        canvas,
        QEvent.Type.MouseMove,
        box.bounds.x + 20.0,
        box.bounds.y + 20.0,
    )
    _mouse(
        canvas,
        QEvent.Type.MouseButtonRelease,
        box.bounds.x + 20.0,
        box.bounds.y + 20.0,
    )

    # However the clamp landed, the text still fits at the set font size
    # (the renderer will not shrink it) and the fit is exact - no waste.
    assert box.bounds.width >= text_min_width(box) - 0.5
    assert box.bounds.height >= text_height_at(box, box.bounds.width) - 0.5
    assert fit_box_to_text(box) == box.bounds


def test_move_box_carries_arrows(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Moving a box carries its connected arrows along: the attached
    endpoint rides onto the new face; undo restores both."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False  # exact positions for the assertions
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]
    seg = diag.segments[0]  # Flow: start on First's RIGHT face at (260, 140)
    assert seg.points[0].to_list() == [260.0, 140.0]
    assert seg.points[-1].to_list() == [400.0, 300.0]

    # Drag the First box 60px right
    _mouse(canvas, QEvent.Type.MouseButtonPress, 180.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseMove, 240.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 240.0, 140.0)

    assert box.bounds.x == 160.0 and box.bounds.y == 100.0
    # The start endpoint rode along onto the new right face (x=320)
    assert seg.points[0].x == pytest.approx(320.0)
    assert seg.points[0].y == pytest.approx(140.0)
    assert seg.is_manhattan()
    # The end endpoint (on the unmoved Second box) is untouched
    assert seg.points[-1].to_list() == [400.0, 300.0]

    win.undo()
    assert box.bounds.x == 100.0 and box.bounds.y == 100.0
    assert seg.points[0].to_list() == [260.0, 140.0]


def test_move_box_up_preserves_pin_positions(qapp) -> None:
    """Moving a block must not pile its arrows onto the edge it moved past.

    Two inputs attach to the LEFT face at 20% and 80%. Moving the block up
    far enough that the old attachment y's both fall below the new bottom
    used to clamp every pin to the bottom edge, collapsing them together.
    ``IDEF0Object.setAddedSectorPosWC`` preserves the FRACTION along the
    face instead:  ``t = newTop + newHeight * (y - oldTop) / oldHeight``.
    """
    old = FRectangle(200.0, 200.0, 200.0, 160.0)
    segs = []
    for sid, y in (("upper", 232.0), ("lower", 328.0)):  # 20% and 80% of 160
        segs.append(
            ArrowSegment(
                id=sid,
                stream_id="s",
                stream_name=sid,
                start_port=Port(
                    side=PortSide.LEFT, connection_type=ConnectionType.BORDER
                ),
                end_port=Port(
                    side=PortSide.LEFT,
                    connection_type=ConnectionType.FUNCTION,
                    activity_id="block",
                ),
                points=[Point(7.0, y), Point(200.0, y)],
            )
        )

    # Move far up: the box now spans -400..-240, well above both pins.
    new = FRectangle(200.0, -400.0, 200.0, 160.0)
    ys = {}
    for seg in segs:
        pts = reattach_points_for_bounds(seg, "block", old, new)
        ys[seg.id] = pts[-1].y
        assert pts[-1].x == pytest.approx(new.left)
        for a, b in pairwise(pts):
            assert math.isclose(a.x, b.x, abs_tol=1e-6) or math.isclose(
                a.y, b.y, abs_tol=1e-6
            ), f"non-Manhattan leg in {seg.id}"

    # Still two distinct pins, still at 20% and 80% of the face.
    assert ys["upper"] == pytest.approx(-400.0 + 0.2 * 160.0)
    assert ys["lower"] == pytest.approx(-400.0 + 0.8 * 160.0)
    assert ys["upper"] != pytest.approx(ys["lower"])
    assert ys["lower"] < new.bottom  # not clamped onto the bottom edge


def test_resize_box_carries_arrows(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Resizing a box carries its connected arrows along; undo restores
    both the bounds and the arrow geometry."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False  # exact positions for the assertions
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]
    seg = diag.segments[0]

    # Select First, then drag its SE handle out to (300, 220)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 180.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 180.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 260.0, 180.0)
    _mouse(canvas, QEvent.Type.MouseMove, 300.0, 220.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 300.0, 220.0)

    assert box.bounds == FRectangle(100.0, 100.0, 200.0, 120.0)
    # The start endpoint rode onto the new right face (x=300) and kept its
    # FRACTION down that face, not its absolute y: 50% of the old 80px height
    # is 50% of the new 120px, so 100 + 120*0.5 = 160 (IDEF0Object.
    # setAddedSectorPosWC). Clamping the absolute y would have pinned it at 140.
    assert seg.points[0].x == pytest.approx(300.0)
    assert seg.points[0].y == pytest.approx(160.0)
    assert seg.is_manhattan()

    win.undo()
    assert box.bounds == FRectangle(100.0, 100.0, 160.0, 80.0)
    assert seg.points[0].to_list() == [260.0, 140.0]


def test_autoscale_carries_arrows(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Auto-fit growth carries connected arrows along; undo restores both."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    box = diag.activities[0]
    seg = diag.segments[0]
    box.name = "Дефибрилляционными процессами"
    box.font_size = 24  # wide enough that the box must grow in width
    old_start = seg.points[0].to_list()

    win.set_autoscale_blocks(True)
    assert box.bounds.right > 260.0  # the box grew in width
    # The start endpoint rode along onto the new right face
    assert seg.points[0].x == pytest.approx(box.bounds.right)
    assert seg.is_manhattan()

    win.undo()
    assert seg.points[0].to_list() == old_start


def test_top_edge_attachment_survives_autoscale_and_move(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Regression: an arrow ending on the box's TOP edge whose port metadata
    says LEFT (as in original files) must stay on the top edge - auto-fit
    must not snap it to the corner, and moving the box must carry it along
    the top edge keeping the vertical approach.
    """
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False  # exact positions for the assertions
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]
    seg = diag.segments[0]
    # Endpoint on the TOP edge at x=140 (inside the face), LEFT port side,
    # vertical approach from above - exactly the original-file geometry
    # that used to snap to the corner with a diagonal.
    seg.start_port = Port(
        side=PortSide.LEFT,
        connection_type=ConnectionType.FUNCTION,
        activity_id=box.id,
    )
    seg.points = [Point(140.0, 100.0), Point(140.0, 40.0), Point(60.0, 40.0)]

    # Auto-fit grows the box downward: the top edge does not move, so the
    # endpoint must stay exactly where it is.
    box.name = "Очень длинное название деятельности с множеством слов"
    box.font_size = 12
    box.bounds = FRectangle(100.0, 100.0, 110.0, 55.0)  # real-model size
    win.set_autoscale_blocks(True)
    assert box.bounds.height > 55.0  # the box grew
    assert seg.points[0].to_list() == [140.0, 100.0]  # still on the top edge
    assert seg.points[0].y == pytest.approx(box.bounds.top)
    assert seg.is_manhattan()

    # Moving the box down carries the endpoint along the top edge.
    _mouse(canvas, QEvent.Type.MouseButtonPress, 180.0, 160.0)
    _mouse(canvas, QEvent.Type.MouseMove, 180.0, 200.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 180.0, 200.0)
    assert box.bounds.y == 140.0
    assert seg.points[0].to_list() == [140.0, 140.0]
    assert seg.points[0].y == pytest.approx(box.bounds.top)
    # The vertical approach is preserved: the neighbor shares x.
    assert seg.points[1].x == pytest.approx(140.0)
    assert seg.is_manhattan()

    win.undo()  # undo the move
    win.undo()  # undo the autoscale
    assert seg.points[0].to_list() == [140.0, 100.0]


def test_shaft_slide_moves_endpoint_along_geometric_face(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Regression: sliding the last segment moves the arrowhead along the
       ACTUAL face it sits on, not the face the port metadata claims.

       Original files can end an arrow on the TOP edge with a LEFT port
       side (segment 234 in a user-supplied model). The slide's face_slide_range used
       the port metadata, saw LEFT, decided the face was vertical, and
       since the slide axis was horizontal it PINNED the endpoint —
       keeping the old face-centre position and inserting an elbow back
       to it. The geometric face detection (via _face_at_point) fixes
       this: the endpoint glides along the top face and clamps at its
       edges.
    """
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False  # exact positions for the assertions
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]  # First: (100, 100, 160, 80)
    seg = diag.segments[0]  # Flow

    # Rebuild the arrow: endpoint on the TOP face at x=140, LEFT port
    # metadata, vertical approach from above — the exact geometry from
    # segment 234 of the user-supplied model that triggered the bug.
    seg.start_port = Port(
        side=PortSide.LEFT,
        connection_type=ConnectionType.FUNCTION,
        activity_id=box.id,
    )
    seg.end_port = Port(
        side=PortSide.RIGHT,
        connection_type=ConnectionType.BORDER,
    )
    # Top face of box: y=100. Endpoint at (140, 100) — on the top face,
    # 40px from the left corner, NOT at the centre (180).
    seg.points = [Point(140.0, 100.0), Point(140.0, 40.0), Point(60.0, 40.0)]
    n_before = len(seg.points)

    # Grab the vertical segment (140,40)→(140,100) at its middle and
    # slide it right by 30px.
    _mouse(canvas, QEvent.Type.MouseButtonPress, 140.0, 70.0)
    _mouse(canvas, QEvent.Type.MouseMove, 170.0, 70.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 170.0, 70.0)

    # The endpoint must have MOVED to x=170 — no extra point, no elbow
    # back to the centre. The point count stays the same.
    assert len(seg.points) == n_before, (
        f"an elbow was inserted: {len(seg.points)} points (was {n_before})"
    )
    assert seg.points[0].x == pytest.approx(170.0), (
        f"endpoint pinned: x={seg.points[0].x}, expected 170"
    )
    assert seg.points[0].y == pytest.approx(100.0)  # still on the top face
    assert seg.is_manhattan()

    # Slide past the face edge (box right = 260): clamps at 260.
    _mouse(canvas, QEvent.Type.MouseButtonPress, 170.0, 70.0)
    _mouse(canvas, QEvent.Type.MouseMove, 300.0, 70.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 300.0, 70.0)
    assert seg.points[0].x == pytest.approx(260.0), (
        f"endpoint not clamped: x={seg.points[0].x}, expected 260 (box right)"
    )

    # Undo restores the original position.
    win.undo()
    win.undo()
    assert seg.points[0].to_list() == [140.0, 100.0]


def test_shift_drag_grabs_shaft_not_endpoint(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Regression: Shift+drag on the shaft ALWAYS grabs the shaft.

    The endpoint re-attach drag (step 0 in mousePressEvent) runs BEFORE the
    shaft grab (step 3b) and triggers whenever the press is within
    ENDPOINT_GRAB_RADIUS of the arrow's tip — even when the user is aiming
    at the shaft. This made it impossible to slide a segment near an
    endpoint without detaching it. Shift bypasses the endpoint check so
    the shaft is always grabbed.
    """
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]  # Flow: endpoint at (400, 300)
    win.select(seg.id)
    original = [p.to_list() for p in seg.points]

    # Press on the shaft 6px from the endpoint (within ENDPOINT_GRAB_RADIUS)
    # WITHOUT Shift: the endpoint drag should trigger.
    near_end = (seg.points[-1].x - 6.0, seg.points[-1].y)
    _mouse(canvas, QEvent.Type.MouseButtonPress, near_end[0], near_end[1])
    assert canvas._state == "endpoint_drag", (
        f"without Shift, expected endpoint_drag, got {canvas._state}"
    )
    _mouse(canvas, QEvent.Type.MouseButtonRelease, near_end[0], near_end[1])
    canvas._cancel_interactions()

    # Press the same spot WITH Shift: the shaft must be grabbed instead.
    shift = Qt.KeyboardModifier.ShiftModifier
    _mouse(canvas, QEvent.Type.MouseButtonPress, near_end[0], near_end[1], modifiers=shift)
    assert canvas._state != "endpoint_drag", (
        f"with Shift, endpoint_drag still triggered (state={canvas._state})"
    )
    assert canvas._state in ("shaft_move", "waypoint_drag", "shaft_drag"), (
        f"with Shift, expected a shaft state, got {canvas._state}"
    )
    # Clean up without committing any change.
    canvas._cancel_interactions()
    assert [p.to_list() for p in seg.points] == original


# ---------------------------------------------------------------------------
# Arrow junctions (crosspoints)
# ---------------------------------------------------------------------------


def test_split_polyline_at(qapp) -> None:
    """split_polyline_at cuts a polyline at a point on one of its segments."""
    pts = [Point(0.0, 0.0), Point(100.0, 0.0), Point(100.0, 50.0)]
    split = split_polyline_at(pts, Point(40.0, 0.0))
    assert split is not None
    first, second = split
    assert [p.to_list() for p in first] == [[0.0, 0.0], [40.0, 0.0]]
    assert [p.to_list() for p in second] == [[40.0, 0.0], [100.0, 0.0], [100.0, 50.0]]

    # A point off the polyline yields None.
    assert split_polyline_at(pts, Point(40.0, 40.0)) is None


def test_create_junction_command(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """CreateJunctionCommand splits a shaft, creates a crosspoint, rewires
    both arrows to it, and undo restores everything."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    # Flow: [260,140] -> [330,140] -> [330,300] -> [400,300]
    target = diag.segments[0]
    original_points = [p.to_list() for p in target.points]
    original_end = target.end_port
    split_at = Point(295.0, 140.0)  # on the first horizontal run

    moving = ArrowSegment(
        id="jm",
        stream_id="st_jm",
        stream_name="Joiner",
        start_port=Port(
            side=PortSide.LEFT, connection_type=ConnectionType.BORDER
        ),
        end_port=Port(
            side=PortSide.LEFT, connection_type=ConnectionType.SPOT
        ),
        points=[Point(295.0, 60.0), Point(295.0, 140.0)],
        show_text=False,
    )

    n_seg, n_cp = len(diag.segments), len(diag.crosspoints)
    win.push_command(
        CreateJunctionCommand(
            diag,
            moving,
            "end",
            target,
            split_at,
            new_seg_id="jsecond",
            cp_id="jcp",
            add_moving=True,
        )
    )

    # One new segment (the shaft's second half) and one crosspoint.
    assert len(diag.segments) == n_seg + 2  # second half + the moving arrow
    assert len(diag.crosspoints) == n_cp + 1
    cp = diag.find_crosspoint("jcp")
    assert cp is not None
    # Two arrows arrive, one leaves -> a join.
    assert cp.type == CrosspointType.ONE_OUT
    assert set(cp.in_segment_ids) == {target.id, "jm"}
    assert cp.out_segment_ids == ["jsecond"]

    # The target now ends at the junction; its second half starts there.
    assert target.end_port.connection_type == ConnectionType.SPOT
    assert target.end_port.crosspoint_id == "jcp"
    assert target.points[-1].to_list() == [295.0, 140.0]
    second = diag.find_segment("jsecond")
    assert second is not None
    assert second.start_port.connection_type == ConnectionType.SPOT
    assert second.start_port.crosspoint_id == "jcp"
    assert second.points[0].to_list() == [295.0, 140.0]
    # The second half keeps the original far end.
    assert second.points[-1].to_list() == [400.0, 300.0]

    # The moving arrow's end is rewired to the junction.
    assert moving.end_port.connection_type == ConnectionType.SPOT
    assert moving.end_port.crosspoint_id == "jcp"
    assert moving.points[-1].to_list() == [295.0, 140.0]

    # Everything stays strictly orthogonal.
    for seg in (target, second, moving):
        assert seg.is_manhattan()

    win.undo()
    assert diag.find_crosspoint("jcp") is None
    assert diag.find_segment("jsecond") is None
    assert diag.find_segment("jm") is None
    assert [p.to_list() for p in target.points] == original_points
    assert target.end_port == original_end


def test_junction_is_a_fork_when_arrow_leaves(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Attaching an arrow's START to a shaft makes a fork (ONE_IN)."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    diag = win.active_diagram()
    target = diag.segments[0]
    split_at = Point(295.0, 140.0)

    moving = ArrowSegment(
        id="fm",
        stream_id="st_fm",
        stream_name="Forker",
        start_port=Port(
            side=PortSide.LEFT, connection_type=ConnectionType.SPOT
        ),
        end_port=Port(
            side=PortSide.RIGHT, connection_type=ConnectionType.BORDER
        ),
        points=[Point(295.0, 140.0), Point(295.0, 60.0)],
        show_text=False,
    )
    win.push_command(
        CreateJunctionCommand(
            diag,
            moving,
            "start",
            target,
            split_at,
            new_seg_id="fsecond",
            cp_id="fcp",
            add_moving=True,
        )
    )
    cp = diag.find_crosspoint("fcp")
    assert cp is not None
    # One arrow arrives, two leave -> a fork.
    assert cp.type == CrosspointType.ONE_IN
    assert cp.in_segment_ids == [target.id]
    assert set(cp.out_segment_ids) == {"fsecond", "fm"}
    assert moving.start_port.connection_type == ConnectionType.SPOT
    assert moving.start_port.crosspoint_id == "fcp"


def test_drag_endpoint_onto_shaft_creates_junction(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Interactive: dragging an arrow's tip onto another arrow's shaft
    creates a junction (the original's 'point on another sector')."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False
    canvas = win.canvas
    diag = win.active_diagram()

    target = diag.segments[0]  # Flow, first run is horizontal at y=140
    victim = ArrowSegment(
        id="v1",
        stream_id="st_v1",
        stream_name="Victim",
        start_port=Port(
            side=PortSide.LEFT, connection_type=ConnectionType.BORDER
        ),
        end_port=Port(
            side=PortSide.RIGHT, connection_type=ConnectionType.BORDER
        ),
        points=[Point(100.0, 300.0), Point(200.0, 300.0)],
        show_text=False,
    )
    diag.add_segment(victim)

    n_cp = len(diag.crosspoints)
    win.select(victim.id)
    # Drag the victim's tip (200,300) onto Flow's first run at (295,140)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 200.0, 300.0)
    _mouse(canvas, QEvent.Type.MouseMove, 295.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 295.0, 140.0)

    assert len(diag.crosspoints) == n_cp + 1, "no junction was created"
    cp = next(
        c for c in diag.crosspoints if victim.id in c.in_segment_ids
    )
    assert target.id in cp.in_segment_ids
    assert cp.type == CrosspointType.ONE_OUT
    assert victim.end_port.connection_type == ConnectionType.SPOT
    assert victim.end_port.crosspoint_id == cp.id
    assert victim.points[-1].to_list() == [295.0, 140.0]
    assert victim.is_manhattan()
    assert target.is_manhattan()


def _draw_arrow_onto_shaft(
    win, canvas, diag, src_pt: tuple[float, float], at: tuple[float, float]
) -> ArrowSegment:
    """Draw a new arrow from src_pt and release it on a shaft at `at`.

    Returns the new (moving) segment — the one attached to a box, as opposed
    to the split's second half which has no box port.
    """
    before = {s.id for s in diag.segments}
    _mouse(canvas, QEvent.Type.MouseButtonPress, src_pt[0], src_pt[1])
    _mouse(canvas, QEvent.Type.MouseMove, at[0], at[1])
    _mouse(canvas, QEvent.Type.MouseButtonRelease, at[0], at[1])
    new = [s for s in diag.segments if s.id not in before]
    assert len(new) == 2, f"expected split half + new arrow, got {len(new)}"
    # CreateJunctionCommand adds the split's second half first and the moving
    # arrow last, so new[-1] is the arrow the user drew.
    return new[-1]


def test_new_arrow_onto_shaft_inherits_stream_and_styling(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Regression: an arrow drawn onto another arrow's shaft inherits that
    arrow's stream and styling instead of becoming a nameless 'Arrow N'."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False
    canvas = win.canvas
    diag = win.active_diagram()
    target = diag.segments[0]  # Flow
    target.color = "#123456"
    target.stroke_style = 5
    target.font_size = 11

    box = diag.activities[0]  # First: (100,100,160,80)
    b = box.bounds
    moving = _draw_arrow_onto_shaft(
        win, canvas, diag, (b.right, b.y + b.height / 2.0), (295.0, 140.0)
    )

    assert moving.stream_id == target.stream_id
    assert moving.stream_name == target.stream_name
    assert moving.color == "#123456"
    assert moving.stroke_style == 5
    assert moving.font_size == 11
    assert moving.is_manhattan()


def test_new_arrow_onto_shaft_keeps_icom_direction(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Regression: the arrowhead must land on the box when the grabbed port
    is an input/control/mechanism, and the arrow must end at the junction
    when the grabbed port is an output."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]  # First: (100,100,160,80)
    b = box.bounds

    # TOP = control: the arrow ENTERS the box, so its head is on the box.
    moving = _draw_arrow_onto_shaft(
        win, canvas, diag, (b.x + b.width / 2.0, b.y), (295.0, 140.0)
    )
    assert moving.start_port.connection_type == ConnectionType.SPOT
    assert moving.end_port.connection_type == ConnectionType.FUNCTION
    assert moving.end_port.activity_id == box.id
    assert moving.end_port.side == PortSide.TOP
    # A junction where one arrow arrives and two leave is a fork.
    cp = next(
        c for c in diag.crosspoints if moving.id in c.out_segment_ids
    )
    assert cp.type == CrosspointType.ONE_IN

    # RIGHT = output: the arrow LEAVES the box and ends at the junction.
    win2 = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win2._snap = False
    canvas2 = win2.canvas
    diag2 = win2.active_diagram()
    box2 = diag2.activities[0]
    b2 = box2.bounds
    moving2 = _draw_arrow_onto_shaft(
        win2,
        canvas2,
        diag2,
        (b2.right, b2.y + b2.height / 2.0),
        (295.0, 140.0),
    )
    assert moving2.start_port.connection_type == ConnectionType.FUNCTION
    assert moving2.start_port.activity_id == box2.id
    assert moving2.end_port.connection_type == ConnectionType.SPOT
    # A junction where two arrows arrive and one leaves is a join.
    cp2 = next(
        c for c in diag2.crosspoints if moving2.id in c.in_segment_ids
    )
    assert cp2.type == CrosspointType.ONE_OUT


def test_port_hotspot_click_starts_sticky_arrow(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Regression: a plain click on a port hotspot arms arrow drawing and the
    next click completes it (the original's click-click flow).

    Previously the click created a degenerate one-point arrow that silently
    joined whatever arrow already touched that face — visually nothing
    happened, but the model was polluted.
    """
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False
    canvas = win.canvas
    diag = win.active_diagram()
    first, second = diag.activities[0], diag.activities[1]
    pt = compute_port_hotspots(first.bounds)[PortSide.RIGHT]
    n0 = len(diag.segments)

    # 1. Plain click on the hotspot: nothing created, arrow armed.
    _mouse(canvas, QEvent.Type.MouseButtonPress, pt.x, pt.y)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, pt.x, pt.y)
    assert len(diag.segments) == n0, "a click must not create an arrow"
    assert canvas._pending_arrow is not None, "click did not arm the arrow"

    # 2. Moving tracks the cursor for the preview.
    _mouse(canvas, QEvent.Type.MouseMove, 400.0, 300.0)
    assert canvas._arrow_cur.to_list() == [400.0, 300.0]

    # 3. Second click on another box completes it.
    tb = second.bounds
    _mouse(
        canvas,
        QEvent.Type.MouseButtonPress,
        tb.x + tb.width / 2.0,
        tb.y + tb.height / 2.0,
    )
    assert canvas._pending_arrow is None
    assert len(diag.segments) == n0 + 1
    seg = diag.segments[-1]
    assert seg.start_port.activity_id == first.id
    assert seg.end_port.activity_id == second.id
    assert seg.is_manhattan()


def test_sticky_arrow_cancels_on_empty_space(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Clicking empty canvas while a sticky arrow is armed cancels it."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False
    canvas = win.canvas
    diag = win.active_diagram()
    first = diag.activities[0]
    pt = compute_port_hotspots(first.bounds)[PortSide.RIGHT]

    _mouse(canvas, QEvent.Type.MouseButtonPress, pt.x, pt.y)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, pt.x, pt.y)
    assert canvas._pending_arrow is not None

    n0 = len(diag.segments)
    # A point inside the client area, clear of every box and border strip.
    _mouse(canvas, QEvent.Type.MouseButtonPress, 760.0, 200.0)
    assert canvas._pending_arrow is None
    assert len(diag.segments) == n0, "cancel must not create an arrow"


def test_line_width_setting(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """The settings-drawer arrow thickness is clamped and carried into the
    document the renderer/export uses."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    assert win.line_width == 1.0

    win.set_line_width(3.0)
    assert win.line_width == 3.0
    win.set_line_width(99.0)
    assert win.line_width == 6.0  # clamped high
    win.set_line_width(0.1)
    assert win.line_width == 0.5  # clamped low

    doc = diagram_to_doc(win.active_diagram(), line_width=win.line_width)
    assert doc["line_width"] == 0.5
    # Omitted -> no key, so the renderer keeps its 1px default.
    assert "line_width" not in diagram_to_doc(win.active_diagram())


def test_junction_onto_top_face_approaches_from_above(
    qapp, tmp_e2e_dir, monkeypatch
) -> None:
    """Regression: joining a shaft that sits BELOW a box's top face must
    route around and approach the face from above.

    A naive L-route went from the junction up to the face from inside the
    box, so the arrowhead pointed up out of the box. The Manhattan router
    goes around instead.
    """
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]  # First: (100,100,160,80)
    b = box.bounds

    # A shaft below the box's top face (y=140 > top=100).
    shaft = ArrowSegment(
        id="sh1",
        stream_id="st_sh1",
        stream_name="Shaft",
        start_port=Port(
            side=PortSide.LEFT, connection_type=ConnectionType.BORDER
        ),
        end_port=Port(
            side=PortSide.RIGHT, connection_type=ConnectionType.BORDER
        ),
        points=[Point(60.0, 300.0), Point(400.0, 300.0)],
        show_text=False,
    )
    diag.add_segment(shaft)

    # Draw from the box's TOP port onto that shaft.
    before = {s.id for s in diag.segments}
    _mouse(canvas, QEvent.Type.MouseButtonPress, b.x + b.width / 2.0, b.y)
    _mouse(canvas, QEvent.Type.MouseMove, 250.0, 300.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 250.0, 300.0)

    new = [s for s in diag.segments if s.id not in before]
    assert len(new) == 2
    moving = new[-1]
    assert moving.end_port.connection_type == ConnectionType.FUNCTION
    assert moving.end_port.side == PortSide.TOP
    # The final leg must come DOWN onto the top face, not up into it.
    prev, end = moving.points[-2], moving.points[-1]
    assert end.y == pytest.approx(b.y), "arrow does not end on the top face"
    assert prev.y < end.y, (
        f"arrow approaches the top face from below: {prev.to_list()} -> "
        f"{end.to_list()}"
    )
    assert moving.is_manhattan()


def test_resize_can_shrink_back_after_growing(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Regression: after growing a box by dragging, it can be shrunk back.

    The resize minimum used the grow-only fitter, whose floor is the CURRENT
    size - so once grown, the box could never shrink again.
    """
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    win._snap = False  # exact positions for the assertions
    canvas = win.canvas
    diag = win.active_diagram()
    box = diag.activities[0]
    win.set_autoscale_blocks(True)  # short names: nothing grows yet

    # Select First, then grow it by dragging SE out to (380, 280)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 180.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 180.0, 140.0)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 260.0, 180.0)
    _mouse(canvas, QEvent.Type.MouseMove, 380.0, 280.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 380.0, 280.0)
    assert box.bounds == FRectangle(100.0, 100.0, 280.0, 180.0)

    # Now drag SE back inside: the box must shrink (not stay clamped at 280)
    _mouse(canvas, QEvent.Type.MouseButtonPress, 380.0, 280.0)
    _mouse(canvas, QEvent.Type.MouseMove, 130.0, 130.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 130.0, 130.0)

    req_w, req_h = (60.0, 40.0)  # max(MIN_BOX, text_required("First"))
    assert box.bounds.width == pytest.approx(req_w)
    assert box.bounds.height == pytest.approx(req_h)

def test_editor_shaft_drag_wins_over_overlapping_label(qapp, tmp_e2e_dir, monkeypatch) -> None:
    """Regression: clicking the arrow LINE where its label overlaps must grab
    the shaft (and slide it), not the label. Labels sit on top of their own
    line, so the label hit-test used to steal every shaft drag."""
    win = _loaded_window(qapp, tmp_e2e_dir, monkeypatch)
    canvas = win.canvas
    diag = win.active_diagram()
    seg = diag.segments[0]
    original = [p.to_list() for p in seg.points]

    # Put the label ON the line (the common case: labels are drawn over
    # their own shaft), then grab the line at that spot.
    mid_x = (seg.points[0].x + seg.points[1].x) / 2.0
    mid_y = seg.points[0].y
    seg.text_bounds = FRectangle(mid_x - 20.0, mid_y - 6.0, 60.0, 14.0)
    assert seg.text_bounds.contains_point(Point(mid_x, mid_y)), (
        "premise: the label rect covers the line at the grab point"
    )

    _mouse(canvas, QEvent.Type.MouseButtonPress, mid_x, mid_y)
    assert canvas._state == "shaft_move", (
        f"shaft drag must win over the label, got state {canvas._state!r}"
    )
    _mouse(canvas, QEvent.Type.MouseMove, mid_x, mid_y - 24.0)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, mid_x, mid_y - 24.0)

    assert [p.to_list() for p in seg.points] != original
    assert seg.is_manhattan()
    win.undo()
    assert [p.to_list() for p in seg.points] == original


def test_editor_slide_segment_perpendicular_port_keeps_anchor(qapp) -> None:
    """A segment whose attachment face is perpendicular to the drag must still
    move: the port anchor stays put and an elbow is inserted, instead of the
    edit being refused by an internal routing rule."""
    from slop_ramus.core.enums import ConnectionType, PortSide
    from slop_ramus.core.geometry import FRectangle, Point
    from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port

    win = EditorWindow()
    win.resize(1180, 760)
    win.show()
    qapp.processEvents()
    diag = win.active_diagram()
    diag.add_activity(ActivityBox("b1", "A1", "Box", FRectangle(200, 100, 160, 80)))

    # Arrow anchored on the box's TOP face but whose first segment is
    # horizontal - the perpendicular case that used to be refused.
    seg = ArrowSegment(
        "s1", "st1", "Perp",
        Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="b1"),
        Port(PortSide.RIGHT, ConnectionType.BORDER),
        points=[Point(280, 100), Point(400, 100), Point(400, 300)],
    )
    diag.add_segment(seg)
    canvas = win.canvas

    slid = canvas._slide_segment(seg, 0, Point(340, 100), Point(340, 140))

    assert [p.to_list() for p in slid] != [p.to_list() for p in seg.points], (
        "the drag was refused - user input must win"
    )
    # Port anchor preserved, and the grabbed segment moved down.
    assert slid[0].x == 280.0 and slid[0].y == 100.0
    assert any(abs(p.y - 139.0) < 0.01 for p in slid), (
        f"segment did not move to the drag position: {[p.to_list() for p in slid]}"
    )

def test_toolbar_icons_visible_in_light_and_dark_themes(qapp) -> None:
    """Regression: Breeze SVGs paint with fill:currentColor + a fixed dark
    grey, so on a dark UI theme the icons were dark-on-dark and invisible.
    The loader must recolour them to the palette's text colour."""
    from PySide6.QtGui import QColor, QPalette

    from slop_ramus.icons import icon

    def rendered_color() -> tuple[int, int, int] | None:
        ico = icon("save")
        assert ico is not None, "bundled save icon missing"
        img = ico.pixmap(22, 22).toImage()
        counts: dict[tuple[int, int, int], int] = {}
        for x in range(img.width()):
            for y in range(img.height()):
                c = img.pixelColor(x, y)
                if c.alpha() > 128:
                    key = (c.red(), c.green(), c.blue())
                    counts[key] = counts.get(key, 0) + 1
        if not counts:
            return None
        return max(counts, key=lambda k: counts[k])

    original = qapp.palette()

    # Light theme: dark strokes on a light toolbar
    light = QPalette(original)
    light.setColor(QPalette.ColorRole.Window, QColor("#efefef"))
    light.setColor(QPalette.ColorRole.WindowText, QColor("#000000"))
    qapp.setPalette(light)
    light_fg = rendered_color()
    assert light_fg is not None, "icon rendered no visible pixels (light theme)"
    assert sum(light_fg) < 300, f"light theme icon not dark enough: {light_fg}"

    # Dark theme: light strokes on a dark toolbar
    dark = QPalette(original)
    dark.setColor(QPalette.ColorRole.Window, QColor("#2b2b2b"))
    dark.setColor(QPalette.ColorRole.WindowText, QColor("#f0f0f0"))
    qapp.setPalette(dark)
    dark_fg = rendered_color()
    assert dark_fg is not None, "icon rendered no visible pixels (dark theme)"
    assert sum(dark_fg) > 450, f"dark theme icon not light enough: {dark_fg}"

    qapp.setPalette(original)

def test_editor_canvas_panning(qapp) -> None:
    """Middle-click and space+click both start a canvas pan; zoom_fit resets it."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    win = EditorWindow()
    win.resize(1180, 760)
    win.show()
    qapp.processEvents()
    canvas = win.canvas

    # Middle-click pan
    QTest.mousePress(canvas, Qt.MouseButton.MiddleButton, pos=QPoint(400, 300))
    qapp.processEvents()
    assert canvas._panning is True
    QTest.mouseMove(canvas, QPoint(450, 350))
    qapp.processEvents()
    assert win._pan_x == -50.0 and win._pan_y == -50.0
    QTest.mouseRelease(canvas, Qt.MouseButton.MiddleButton, pos=QPoint(450, 350))
    qapp.processEvents()
    assert canvas._panning is False

    # Reset and test space+click pan
    win._pan_x = 0.0
    win._pan_y = 0.0
    QTest.keyPress(canvas, Qt.Key.Key_Space)
    qapp.processEvents()
    assert canvas._space_held is True
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QPoint(400, 300))
    qapp.processEvents()
    assert canvas._panning is True, "space+click must start a pan"
    QTest.mouseMove(canvas, QPoint(380, 320))
    qapp.processEvents()
    assert win._pan_x == 20.0 and win._pan_y == -20.0
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QPoint(380, 320))
    qapp.processEvents()
    QTest.keyRelease(canvas, Qt.Key.Key_Space)
    qapp.processEvents()
    assert canvas._panning is False
    assert canvas._space_held is False

    # zoom_fit resets pan
    win._pan_x = 100.0
    win._pan_y = 50.0
    win.zoom_fit()
    assert win._pan_x == 0.0 and win._pan_y == 0.0

def _two_box_arrow_window(qapp) -> tuple[EditorWindow, Diagram, ArrowSegment]:
    """Editor with box1.RIGHT -> box2.LEFT and that arrow selected."""
    from slop_ramus.core.enums import ConnectionType, PortSide
    from slop_ramus.core.geometry import FRectangle, Point
    from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port

    win = EditorWindow()
    win.resize(1180, 760)
    win.show()
    qapp.processEvents()
    diag = win.active_diagram()
    diag.add_activity(ActivityBox("b1", "A1", "Box1", FRectangle(100, 100, 160, 80)))
    diag.add_activity(ActivityBox("b2", "A2", "Box2", FRectangle(500, 300, 160, 80)))
    seg = ArrowSegment(
        "s1", "st1", "Flow",
        Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"),
        Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2"),
        # Manhattan: right, down, into box2's left face
        points=[Point(260, 140), Point(420, 140), Point(420, 340), Point(500, 340)],
    )
    diag.add_segment(seg)
    win.select(seg.id)
    return win, diag, seg


def test_detach_start_endpoint_from_block(qapp) -> None:
    """Detaching the start makes it a boundary arrow from the LEFT edge (the
    direction the arrow flows), and undo restores the box attachment."""
    from slop_ramus.core.enums import ConnectionType, PortSide

    win, _diag, seg = _two_box_arrow_window(qapp)
    assert seg.start_port.connection_type == ConnectionType.FUNCTION

    win.detach_endpoint("start")

    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.start_port.side == PortSide.LEFT
    assert seg.start_port.activity_id is None
    assert seg.end_port.connection_type == ConnectionType.FUNCTION
    assert seg.is_manhattan()
    # The end RETRACTS by the stub length instead of flying to the sheet edge
    assert seg.points[0].x == pytest.approx(260.0 + DETACH_STUB_LENGTH)
    assert seg.points[0].y == pytest.approx(140.0)

    win.undo()
    assert seg.start_port.connection_type == ConnectionType.FUNCTION
    assert seg.start_port.activity_id == "b1"


def test_detach_end_endpoint_from_block(qapp) -> None:
    """Detaching the end makes it a boundary arrow to the RIGHT edge."""
    from slop_ramus.core.enums import ConnectionType, PortSide

    win, _diag, seg = _two_box_arrow_window(qapp)
    win.detach_endpoint("end")

    assert seg.end_port.connection_type == ConnectionType.BORDER
    assert seg.end_port.side == PortSide.RIGHT
    assert seg.start_port.connection_type == ConnectionType.FUNCTION
    # Retracted backwards along the final leg, not moved to the sheet edge
    assert seg.points[-1].x == pytest.approx(500.0 - DETACH_STUB_LENGTH)
    assert seg.points[-1].y == pytest.approx(340.0)


def test_detach_both_ends(qapp) -> None:
    """Detaching both ends leaves a clean border-to-border arrow."""
    from slop_ramus.core.enums import ConnectionType, PortSide

    win, _diag, seg = _two_box_arrow_window(qapp)
    win.detach_endpoint("both")

    assert seg.start_port.connection_type == ConnectionType.BORDER
    assert seg.start_port.side == PortSide.LEFT
    assert seg.end_port.connection_type == ConnectionType.BORDER
    assert seg.end_port.side == PortSide.RIGHT
    assert seg.is_manhattan()
    # Both ends retract by the stub length and stay near their blocks
    assert seg.points[0].x == pytest.approx(260.0 + DETACH_STUB_LENGTH)
    assert seg.points[-1].x == pytest.approx(500.0 - DETACH_STUB_LENGTH)

    win.undo()
    assert seg.start_port.activity_id == "b1"
    assert seg.end_port.activity_id == "b2"


def test_detach_already_detached_is_noop(qapp) -> None:
    """Detaching an end that is not on a block changes nothing."""
    win, _diag, seg = _two_box_arrow_window(qapp)
    win.detach_endpoint("start")
    before_port = seg.start_port
    before_points = [p.to_list() for p in seg.points]

    win.detach_endpoint("start")

    assert seg.start_port == before_port
    assert [p.to_list() for p in seg.points] == before_points

def test_context_menu_offers_detach_for_attached_arrow(qapp) -> None:
    """Right-clicking an attached arrow offers the detach actions; an arrow
    with both ends on blocks enables all three."""
    win, _diag, _seg = _two_box_arrow_window(qapp)
    canvas = win.canvas

    menu, acts = canvas._build_context_menu(Point(380.0, 240.0))
    try:
        assert set(acts) == {"detach_start", "detach_end", "detach_both", "delete"}
        assert acts["detach_start"].isEnabled() is True
        assert acts["detach_end"].isEnabled() is True
        assert acts["detach_both"].isEnabled() is True
    finally:
        menu.deleteLater()

    # After detaching the start, that action is disabled but the end one is not
    win.detach_endpoint("start")
    menu2, acts2 = canvas._build_context_menu(Point(380.0, 240.0))
    try:
        assert acts2["detach_start"].isEnabled() is False
        assert acts2["detach_end"].isEnabled() is True
        assert acts2["detach_both"].isEnabled() is True
    finally:
        menu2.deleteLater()


def test_context_menu_on_empty_canvas_offers_add_block(qapp) -> None:
    """Right-clicking empty canvas offers Add Block Here."""
    win, _diag, _seg = _two_box_arrow_window(qapp)
    canvas = win.canvas
    # The menu falls back to the selected element, so clear the selection
    # first - otherwise the still-selected arrow's actions are offered.
    win.select(None)
    menu, acts = canvas._build_context_menu(Point(900.0, 600.0))
    try:
        assert set(acts) == {"add"}
    finally:
        menu.deleteLater()

# ---------------------------------------------------------------------------
# Overlap highlighting
# ---------------------------------------------------------------------------


def _overlap_window(qapp) -> EditorWindow:
    """Editor with two overlapping boxes and two overlapping labels."""
    from slop_ramus.core.enums import ConnectionType, PortSide
    from slop_ramus.core.geometry import FRectangle, Point
    from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Port

    win = EditorWindow()
    win.resize(1180, 760)
    win.show()
    qapp.processEvents()
    diag = win.active_diagram()
    diag.add_activity(ActivityBox("b1", "A1", "Alpha", FRectangle(100, 100, 160, 80)))
    diag.add_activity(ActivityBox("b2", "A2", "Beta", FRectangle(180, 140, 160, 80)))
    diag.add_activity(ActivityBox("b3", "A3", "Clean", FRectangle(600, 400, 160, 80)))
    for seg_id, label, bounds in (
        ("s1", "LabelOne", FRectangle(95, 30, 120, 16)),
        ("s2", "LabelTwo", FRectangle(150, 36, 120, 16)),
    ):
        diag.add_segment(
            ArrowSegment(
                seg_id, f"st{seg_id}", label,
                Port(PortSide.RIGHT, ConnectionType.BORDER),
                Port(PortSide.RIGHT, ConnectionType.BORDER),
                points=[Point(40.0, 50.0), Point(300.0, 50.0)],
                text=label,
                text_bounds=bounds,
            )
        )
    win.modelChanged.emit()
    return win


def test_overlap_toggle_flags_colliding_objects(qapp) -> None:
    win = _overlap_window(qapp)
    assert win.show_overlaps is False
    assert win.overlap_report() is None

    win.toggle_overlaps(True)

    report = win.overlap_report()
    assert report is not None
    assert len(report.pairs) == 2  # box<->box and label<->label
    assert report.flagged_ids == {"b1", "b2", "s1", "s2"}
    assert "b3" not in report.flagged_ids, "the clean box must not be flagged"


def test_overlap_outlines_follow_edits_live(qapp) -> None:
    """Moving an object clears its outline without re-toggling."""
    from slop_ramus.core.geometry import FRectangle

    win = _overlap_window(qapp)
    win.toggle_overlaps(True)
    assert "b2" in win.overlap_report().flagged_ids

    moved = win.active_diagram().find_activity("b2")
    assert moved is not None
    moved.bounds = FRectangle(700, 100, 160, 80)
    win.modelChanged.emit()

    assert "b2" not in win.overlap_report().flagged_ids
    assert "b1" not in win.overlap_report().flagged_ids
    assert win.overlap_report().flagged_ids == {"s1", "s2"}  # labels still collide


def test_overlap_toggle_off_clears_then_rechecks_on_next_click(qapp) -> None:
    from slop_ramus.core.geometry import FRectangle

    win = _overlap_window(qapp)
    win.toggle_overlaps(True)
    assert len(win.overlap_report().pairs) == 2

    win.toggle_overlaps(False)
    assert win.show_overlaps is False
    assert win.overlap_report() is None, "outlines must be cleared when off"

    # Put the boxes back together while highlighting is off, then re-enable:
    # the fresh check must see them again (no stale cache).
    restored = win.active_diagram().find_activity("b2")
    assert restored is not None
    restored.bounds = FRectangle(180, 140, 160, 80)
    win.modelChanged.emit()
    win.toggle_overlaps(True)
    assert len(win.overlap_report().pairs) == 2


def test_overlap_toolbar_action_is_checkable(qapp) -> None:
    win = _overlap_window(qapp)
    assert win._overlap_action.isCheckable() is True
    assert win._overlap_action.isChecked() is False

    win._overlap_action.setChecked(True)
    qapp.processEvents()
    assert win.show_overlaps is True
    assert win.overlap_report() is not None

    win._overlap_action.setChecked(False)
    qapp.processEvents()
    assert win.show_overlaps is False


def test_overlap_outlines_are_painted_red(qapp) -> None:
    """The canvas must actually draw red pixels for a colliding object."""
    win = _overlap_window(qapp)
    win.toggle_overlaps(True)
    qapp.processEvents()

    image = win.canvas.grab().toImage()

    red = 0
    for x in range(image.width()):
        for y in range(image.height()):
            c = image.pixelColor(x, y)
            if c.red() > 150 and c.green() < 90 and c.blue() < 90:
                red += 1
    assert red > 50, f"expected red overlap outlines, found {red} red pixels"

def test_canvas_reuses_rendered_sheet_between_frames(qapp, monkeypatch) -> None:
    """The sheet (frame, boxes, arrows) must be rendered once, not per frame.

    Re-rendering it on every mouse-move is what made dragging a box feel
    laggy: at 60 boxes / 120 arrows a full paint measured ~25 ms (40 fps).
    The canvas now caches the rendered sheet and only redraws the interactive
    overlays - selection, drag ghost, arrow preview.
    """
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    import slop_ramus.editor as editor_module

    win = _overlap_window(qapp)
    canvas = win.canvas

    renders: list[int] = []
    real = editor_module.paint_scene

    def counting(painter, doc, *args, **kwargs):
        renders.append(1)
        return real(painter, doc, *args, **kwargs)

    monkeypatch.setattr(editor_module, "paint_scene", counting)

    canvas.grab()
    assert len(renders) == 1, "first paint must render the sheet"

    canvas.grab()
    assert len(renders) == 1, "an unchanged canvas must reuse the rendered sheet"

    # Selection is an overlay: it must not force a sheet re-render.
    win.select("b1")
    canvas.grab()
    assert len(renders) == 1, "selection change re-rendered the sheet"

    # A drag only moves the ghost preview until the mouse is released.
    box = win.active_diagram().find_activity("b3")
    assert box is not None
    p1 = canvas.map_to_widget(box.bounds.center.x, box.bounds.center.y)
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(p1.x()), int(p1.y())))
    qapp.processEvents()
    for step in range(1, 6):
        QTest.mouseMove(canvas, QPoint(int(p1.x() + step * 4), int(p1.y() + step * 2)))
        qapp.processEvents()
        canvas.grab()
    assert len(renders) == 1, f"dragging re-rendered the sheet {len(renders) - 1} times"
    QTest.mouseRelease(
        canvas, Qt.MouseButton.LeftButton,
        pos=QPoint(int(p1.x() + 20), int(p1.y() + 10)),
    )

    # A document change must invalidate it.
    before = len(renders)
    win.push_command(
        editor_module.AddBoxCommand(
            win.active_diagram(),
            editor_module.ActivityBox(
                "new", "A9", "New", editor_module.FRectangle(600, 400, 120, 60)
            ),
        )
    )
    canvas.grab()
    assert len(renders) == before + 1, "a document change must re-render the sheet"

    # So must zoom, pan and the arrow line width.
    before = len(renders)
    win.zoom_in()
    canvas.grab()
    assert len(renders) == before + 1, "zoom must re-render the sheet"

    before = len(renders)
    win.pan_by(30, 0)
    canvas.grab()
    assert len(renders) == before + 1, "pan must re-render the sheet"

    before = len(renders)
    win.set_line_width(3.0)
    canvas.grab()
    assert len(renders) == before + 1, "line width must re-render the sheet"


def test_canvas_sheet_cache_keeps_the_diagram_visible(qapp, monkeypatch) -> None:
    """Caching must not lose ink: the sheet is still fully drawn after hits."""
    win = _overlap_window(qapp)
    canvas = win.canvas

    def dark_pixels(image) -> int:
        return sum(
            1
            for x in range(0, image.width(), 3)
            for y in range(0, image.height(), 3)
            if image.pixelColor(x, y).red() < 120
        )

    first = canvas.grab().toImage()
    second = canvas.grab().toImage()  # cache hit path
    assert dark_pixels(first) > 200, "expected the sheet's ink"
    assert dark_pixels(second) == dark_pixels(first), (
        "the cached repaint lost ink compared with the first paint"
    )

def test_drag_damages_only_the_ghost_region(qapp, monkeypatch) -> None:
    """A drag must repaint the ghost area, not the whole canvas.

    Blitting the cached sheet at full size defeats the cache on a HiDPI
    display: a 1296x900 canvas has a 2592x1800 backdrop (19 MB), and on a real
    X server that measured 10.8 ms per move versus 7.3 ms for drawing from
    scratch - i.e. slower than no cache at all. Damage is now bounded to what
    the drag actually changes.
    """
    from PySide6.QtCore import QPoint, QRect, Qt
    from PySide6.QtTest import QTest

    win = _overlap_window(qapp)
    canvas = win.canvas
    canvas.resize(900, 600)
    qapp.processEvents()

    damaged: list = []
    real_update = type(canvas).update

    def spy(self, *args):
        damaged.append(args[0] if args and isinstance(args[0], QRect) else None)
        return real_update(self, *args)

    monkeypatch.setattr(type(canvas), "update", spy)

    box = win.active_diagram().find_activity("b3")
    assert box is not None
    p1 = canvas.map_to_widget(box.bounds.x + 10, box.bounds.y + 10)
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(p1.x()), int(p1.y())))
    qapp.processEvents()
    assert canvas._state == "move", "the drag did not engage"

    damaged.clear()
    for step in range(1, 6):
        QTest.mouseMove(canvas, QPoint(int(p1.x() + step * 5), int(p1.y() + step * 3)))
        qapp.processEvents()

    rects = [r for r in damaged if r is not None]
    assert rects, "the drag damaged the whole canvas instead of the ghost region"
    whole_canvas = canvas.width() * canvas.height()
    largest = max(r.width() * r.height() for r in rects)
    assert largest < whole_canvas * 0.5, (
        f"drag damaged {largest} px of a {whole_canvas} px canvas"
    )
    QTest.mouseRelease(
        canvas, Qt.MouseButton.LeftButton,
        pos=QPoint(int(p1.x() + 25), int(p1.y() + 15)),
    )

