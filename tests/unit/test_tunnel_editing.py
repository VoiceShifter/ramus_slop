"""Tunnel bracket editing and its persistence.

IDEF0 tunnels mark an arrow that crosses a level boundary without being drawn
on the parent diagram: ``[]`` (HARD) or ``()`` (SOFT). The original stores
the type on the border end of the sector (``NSectorBorder.getTunnelSoft``)
and edits one end at a time via ``ArrowTunnelDialog``; the model keeps it on
``Port.tunnel_type``, so the arrow-level accessors must mirror the ports.
"""

from __future__ import annotations

import pytest

from slop_ramus.core.enums import ConnectionType, PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from slop_ramus.editor import diagram_to_doc
from slop_ramus.persistence import load_json, save_json


def _diagram(start: TunnelType, end: TunnelType) -> tuple[Diagram, ArrowSegment]:
    diagram = Diagram(id="d1", title="Tunnels", node_index="A0")
    diagram.activities.append(
        ActivityBox(
            id="b1", node_number="1", name="Box", bounds=FRectangle(450, 170, 120, 80)
        )
    )
    segment = ArrowSegment(
        id="s1",
        stream_id="st1",
        stream_name="Flow",
        start_port=Port(
            side=PortSide.LEFT,
            connection_type=ConnectionType.BORDER,
            tunnel_type=start,
        ),
        end_port=Port(
            side=PortSide.RIGHT,
            connection_type=ConnectionType.FUNCTION,
            activity_id="b1",
            tunnel_type=end,
        ),
        points=[Point(100.0, 200.0), Point(450.0, 200.0)],
    )
    diagram.segments.append(segment)
    return diagram, segment


def test_arrow_tunnel_accessors_mirror_ports() -> None:
    """start_tunnel / end_tunnel are views onto the ports, not copies."""
    _, seg = _diagram(TunnelType.HARD, TunnelType.NONE)

    assert seg.start_tunnel is TunnelType.HARD
    assert seg.end_tunnel is TunnelType.NONE

    seg.start_tunnel = TunnelType.SOFT
    assert seg.start_port.tunnel_type is TunnelType.SOFT

    # The raw int form is tolerated (TunnelType is an IntEnum).
    seg.end_tunnel = 0
    assert seg.end_port.tunnel_type is TunnelType.HARD
    seg.end_tunnel = TunnelType.SIMPLE_SOFT
    assert seg.end_port.tunnel_type is TunnelType.SIMPLE_SOFT


def test_diagram_to_doc_carries_tunnels_per_end() -> None:
    """The renderer needs the type AND the face for each end."""
    diagram, _ = _diagram(TunnelType.HARD, TunnelType.SOFT)
    arrow = diagram_to_doc(diagram)["arrows"][0]

    assert arrow["start_tunnel"] == "hard"
    assert arrow["end_tunnel"] == "soft"
    assert arrow["start_side"] == "left"
    assert arrow["end_side"] == "right"


def test_doc_reports_none_for_untunneled_ends() -> None:
    diagram, _ = _diagram(TunnelType.NONE, TunnelType.NONE)
    arrow = diagram_to_doc(diagram)["arrows"][0]
    assert arrow["start_tunnel"] == "none"
    assert arrow["end_tunnel"] == "none"


@pytest.mark.parametrize(
    "tunnel",
    [TunnelType.HARD, TunnelType.SOFT, TunnelType.SIMPLE_SOFT, TunnelType.NONE],
)
def test_tunnel_survives_json_round_trip(tmp_path, tunnel: TunnelType) -> None:
    """Every bracket type must persist through the native JSON format."""
    diagram, _ = _diagram(tunnel, tunnel)
    path = tmp_path / "model.idef0.json"
    save_json(diagram, path)
    restored = load_json(path)

    assert restored.segments[0].start_tunnel is tunnel
    assert restored.segments[0].end_tunnel is tunnel
