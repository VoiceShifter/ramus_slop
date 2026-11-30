"""The file-based MCP server exposes arrow styling and tunnel brackets."""

from __future__ import annotations

import json
from pathlib import Path

from slop_ramus.mcp import server


def _make_doc(tmp_path: Path) -> Path:
    path = tmp_path / "model.json"
    server._tool_create_diagram(
        {
            "file_path": str(path),
            "activities": [
                {"name": "One", "x": 100, "y": 100, "width": 160, "height": 80}
            ],
            "arrows": [
                {
                    "name": "Flow",
                    "source": {"type": "border", "side": "left"},
                    "target": {
                        "type": "activity",
                        "activity_name": "One",
                        "side": "left",
                    },
                }
            ],
        }
    )
    return path


def _arrow(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["arrows"][0]


def test_new_arrows_are_self_describing(tmp_path: Path) -> None:
    """Styling and per-end tunnels must be present, not implied."""
    arrow = _arrow(_make_doc(tmp_path))

    assert arrow["source"]["tunnel"] == "none"
    assert arrow["target"]["tunnel"] == "none"
    assert arrow["stroke_style"] == 0
    # Legacy Ramus DEFAULT_ARROW_FONT is Dialog 8pt.
    assert (arrow["font_name"], arrow["font_size"], arrow["font_style"]) == (
        "Arial",
        8,
        "plain",
    )


def test_set_arrow_properties_accepts_fonts_stroke_and_tunnels(
    tmp_path: Path,
) -> None:
    path = _make_doc(tmp_path)

    server._tool_set_arrow_properties(
        {
            "file_path": str(path),
            "stream_name": "Flow",
            "font_name": "Times New Roman",
            "font_size": 11,
            "font_style": "italic",
            "stroke_style": 3,
            "start_tunnel": "hard",
            "end_tunnel": "none",
        }
    )

    arrow = _arrow(path)
    assert (arrow["font_name"], arrow["font_size"], arrow["font_style"]) == (
        "Times New Roman",
        11,
        "italic",
    )
    assert arrow["stroke_style"] == 3
    assert arrow["source"]["tunnel"] == "hard"
    assert arrow["target"]["tunnel"] == "none"


def test_set_arrow_properties_keeps_tunnels_when_omitted(tmp_path: Path) -> None:
    path = _make_doc(tmp_path)
    server._tool_set_arrow_properties(
        {"file_path": str(path), "stream_name": "Flow", "start_tunnel": "soft"}
    )

    server._tool_set_arrow_properties(
        {"file_path": str(path), "stream_name": "Flow", "color": "#123456"}
    )

    arrow = _arrow(path)
    assert arrow["color"] == "#123456"
    assert arrow["source"]["tunnel"] == "soft"

