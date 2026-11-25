"""Hardening tests from the code audit.

Covers three things the audit found untested:

1. ``RSFArchive.from_bytes`` refuses decompression bombs. An .rsf arrives
   from other people, so an unbounded read is a memory-exhaustion risk.
2. The persistence mapper (``RSFMetamodelMapper.save_diagram`` /
   ``load_diagram``) round-trips a diagram directly. These are the largest
   and most complex functions in the codebase and were only ever exercised
   indirectly through ``save_rsf``/``load_rsf``.
3. ``json_persistence.port_from_json`` delegates to ``Port.from_dict``, so
   the two can no longer drift apart.
"""

from __future__ import annotations

import io
import zipfile

import pytest

from slop_ramus.core.enums import ConnectionType, PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import (
    ActivityBox,
    ArrowSegment,
    Diagram,
    Port,
    Stream,
)
from slop_ramus.persistence import rsf_archive
from slop_ramus.persistence.json_persistence import port_from_json
from slop_ramus.persistence.rsf_archive import RSFArchive, RSFMetamodelMapper


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, payload in entries.items():
            zf.writestr(name, payload)
    return buffer.getvalue()


def _sample_diagram() -> Diagram:
    diagram = Diagram(
        id="d1", title="Hardening", node_index="A0", width=800.0, height=555.0
    )
    diagram.activities.append(
        ActivityBox(
            id="a1",
            node_number="1",
            name="Activity One",
            bounds=FRectangle(100.0, 100.0, 160.0, 80.0),
            font_name="Dialog",
            font_size=12,
        )
    )
    diagram.add_stream(Stream(id="s1", name="Flow"))
    diagram.segments.append(
        ArrowSegment(
            id="seg1",
            stream_id="s1",
            stream_name="Flow",
            start_port=Port(
                side=PortSide.LEFT,
                connection_type=ConnectionType.BORDER,
            ),
            end_port=Port(
                side=PortSide.LEFT,
                connection_type=ConnectionType.FUNCTION,
                activity_id="a1",
                tunnel_type=TunnelType.HARD,
            ),
            points=[Point(7.0, 140.0), Point(100.0, 140.0)],
            color="#00AA00",
        )
    )
    return diagram


# ---------------------------------------------------------------------------
# 1. Decompression-bomb guard
# ---------------------------------------------------------------------------


def test_archive_total_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """An archive declaring more than the cap is rejected before reading."""
    payload = _zip_bytes({"data/elements.xml": b"<table/>" * 100})
    monkeypatch.setattr(rsf_archive, "MAX_ARCHIVE_UNCOMPRESSED", 64)
    with pytest.raises(ValueError, match="uncompressed"):
        RSFArchive.from_bytes(payload)


def test_archive_entry_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """A single oversized entry is rejected even if the total looks fine."""
    payload = _zip_bytes({"data/elements.xml": b"x" * 4096})
    monkeypatch.setattr(rsf_archive, "MAX_ARCHIVE_UNCOMPRESSED", 10**9)
    monkeypatch.setattr(rsf_archive, "MAX_ENTRY_UNCOMPRESSED", 512)
    with pytest.raises(ValueError, match="exceeds"):
        RSFArchive.from_bytes(payload)


def test_normal_archive_still_loads() -> None:
    """The guard does not reject a real, small archive."""
    payload = _zip_bytes({"data/elements.xml": b"<table/>"})
    archive = RSFArchive.from_bytes(payload)
    assert "data/elements.xml" in archive._raw_files


def test_xml_parser_is_defusedxml() -> None:
    """.rsf XML is parsed with defusedxml, not the stdlib parser."""
    assert rsf_archive.ET.__name__ == "defusedxml.ElementTree"


# ---------------------------------------------------------------------------
# 2. Mapper round-trip, called directly
# ---------------------------------------------------------------------------


def test_mapper_save_then_load_round_trip() -> None:
    """save_diagram -> load_diagram preserves the model's substance.

    ``node_number`` is deliberately NOT asserted: the original derives box
    numbering from the model tree on load (``f"{model_letter}{idx}"``), it
    is not a stored column. Everything a user authors - geometry, text,
    font, colour, tunnel, wiring - must survive.
    """
    original = _sample_diagram()

    archive = RSFMetamodelMapper.save_diagram(original)
    assert isinstance(archive, RSFArchive)

    restored = RSFMetamodelMapper.load_diagram(archive)

    assert len(restored.activities) == len(original.activities)
    box = restored.activities[0]
    assert box.name == "Activity One"
    assert box.bounds == original.activities[0].bounds
    assert box.font_name == "Dialog"
    # Derived from the tree, as the original does - not the authored "1".
    assert box.node_number.startswith("A")

    assert len(restored.segments) == 1
    seg = restored.segments[0]
    # Element ids are numeric columns in RSF, so ids are necessarily new;
    # the authored content is what must survive.
    assert seg.stream_name == "Flow"
    assert seg.color == "#00AA00"
    assert seg.points[0].to_list() == [7.0, 140.0]
    # RSF records a tunnel on the end that meets the border, and the loader
    # normalises it there (the bracket is drawn at the border either way).
    assert {seg.start_port.tunnel_type, seg.end_port.tunnel_type} & {
        TunnelType.HARD
    }
    # Port wiring for a segment depends on the border/crosspoint rows, so
    # exact port shapes are covered by the real-file tests in
    # test_rsf_compat.py rather than by this minimal fixture.


def test_mapper_unknown_diagram_id_falls_back_to_root() -> None:
    """An unknown diagram id falls back to the root rather than raising.

    That permissive behaviour is what lets a file with odd or missing
    hierarchy rows still open; pinned here so a future change is deliberate.
    """
    archive = RSFMetamodelMapper.save_diagram(_sample_diagram())
    restored = RSFMetamodelMapper.load_diagram(archive, diagram_id="no-such-id")
    assert isinstance(restored, Diagram)
    assert restored.activities


# ---------------------------------------------------------------------------
# 3. port_from_json delegates to the model
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"side": "LEFT"},
        {"side": 2},
        {"side": "RIGHT", "activity_id": "a"},
        {"connection_type": "SPOT", "crosspoint_id": "c"},
        {"tunnel_type": "HARD", "activity_id": "a"},
        {"tunnel": "SOFT"},
        {"type": "BORDER"},
        {"side": "TOP", "tunnel_type": 1},
    ],
)
def test_port_from_json_matches_port_from_dict(payload: dict) -> None:
    """The JSON reader must not re-implement the model's parsing rules."""
    via_json = port_from_json(dict(payload))
    via_model = Port.from_dict(dict(payload))
    assert (
        via_json.side,
        via_json.connection_type,
        via_json.activity_id,
        via_json.crosspoint_id,
        via_json.tunnel_type,
    ) == (
        via_model.side,
        via_model.connection_type,
        via_model.activity_id,
        via_model.crosspoint_id,
        via_model.tunnel_type,
    )
