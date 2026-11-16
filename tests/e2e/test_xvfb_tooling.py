"""Tests for the TCP-Xvfb screenshot tooling (tools/xvfb_screenshot.py).

These exercise the REAL X display path: Xvfb over TCP (the sandbox blocks
unix-socket creation, so /tmp/.X11-unix listening is impossible), the app on
the xcb platform, xwd capture, and ffmpeg conversion.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from PIL import Image

from tools.xvfb_screenshot import capture, find_free_display


def _require_tools() -> None:
    """Skip the test when Xvfb, xwd, or ffmpeg is not installed."""
    missing = [t for t in ("Xvfb", "xwd", "ffmpeg") if shutil.which(t) is None]
    if missing:
        pytest.skip(f"required tools missing: {', '.join(missing)}")


def test_find_free_display_returns_positive_number() -> None:
    """find_free_display returns a display whose TCP port was bindable."""
    display = find_free_display()
    assert display >= 0


def test_capture_viewer_screenshot(tmp_e2e_dir) -> None:
    """capture() launches the viewer on a real TCP Xvfb display and produces
    a valid PNG screenshot dominated by the white IDEF0 sheet."""
    _require_tools()

    model = tmp_e2e_dir.file_path("tool_model.rsf")
    doc = {
        "model_name": "Tooling Test",
        "width": 800.0,
        "height": 555.0,
        "activities": [
            {
                "name": "First Step",
                "node_number": "1",
                "x": 100.0, "y": 100.0,
                "width": 160.0, "height": 80.0,
            },
        ],
        "arrows": [],
        "expected_boundary_streams": None,
    }
    Path(model).write_text(json.dumps(doc), encoding="utf-8")

    out = tmp_e2e_dir.file_path("tool_shot.png")
    png = capture("viewer", str(model), str(out), wait=5.0)

    data = Path(png).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"

    # The white sheet must dominate the capture (the area outside the app
    # window is Xvfb's black root background, so >25% white is a safe bound).
    img = Image.open(png).convert("RGB")
    samples = [
        img.getpixel((x, y))
        for x in range(0, img.width, 8)
        for y in range(0, img.height, 8)
    ]
    # The sheet is cream (255, 255, 235), not pure white - count it too.
    sheet = sum(1 for p in samples if all(c > 230 for c in p))
    assert sheet / len(samples) > 0.25


def test_capture_rejects_unknown_app(tmp_e2e_dir) -> None:
    """capture() raises ValueError for an unknown app name."""
    with pytest.raises(ValueError, match="Unknown app"):
        capture("nonexistent_app", None, str(tmp_e2e_dir.file_path("x.png")))
