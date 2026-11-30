"""Tunnel storage vs. drawn state.

Real Ramus files store ``TUNNEL_SOFT = 0`` (i.e. HARD) as the ordinary default
for every sector border, so rendering the stored value turns every arrow into a
tunnel. Ramus therefore decides per end whether to draw brackets, and the value
it writes back must round-trip unchanged.
"""

from __future__ import annotations

from slop_ramus.core.enums import (
    ConnectionType,
    CrosspointType,
    PortSide,
    TunnelType,
)
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import (
    ActivityBox,
    ArrowSegment,
    Crosspoint,
    Diagram,
    Port,
)
from slop_ramus.core.tunnels import effective_tunnel_type, is_soft_tunnel
from slop_ramus.editor import diagram_to_doc
from slop_ramus.persistence.rsf_archive import load_rsf, open_rsf, save_rsf


def _diagram(
    parent_activity_id: str | None = "pa",
    decomposed: bool = True,
    ins: tuple[str, ...] = ("other",),
    outs: tuple[str, ...] = (),
    stored: TunnelType = TunnelType.HARD,
) -> tuple[Diagram, ArrowSegment]:
    diagram = Diagram(
        id="d", title="Sheet", node_index="A1", parent_activity_id=parent_activity_id
    )
    diagram.add_activity(
        ActivityBox(
            "a1",
            "A11",
            "One",
            FRectangle(100, 100, 120, 60),
            decomposition_id="child" if decomposed else None,
        )
    )
    diagram.crosspoints.append(
        Crosspoint(
            "cp1",
            CrosspointType.ONE_IN,
            in_segment_ids=list(ins),
            out_segment_ids=list(outs),
        )
    )
    segment = ArrowSegment(
        "s1",
        "st1",
        "Flow",
        Port(
            PortSide.LEFT,
            ConnectionType.FUNCTION,
            activity_id="a1",
            crosspoint_id="cp1",
            tunnel_type=stored,
        ),
        Port(PortSide.LEFT, ConnectionType.BORDER),
        points=[Point(20, 120), Point(100, 120)],
    )
    diagram.add_segment(segment)
    return diagram, segment


def test_brackets_drawn_on_decomposition_level_towards_decomposed_box() -> None:
    diagram, segment = _diagram()
    assert effective_tunnel_type(diagram, segment, True) == TunnelType.HARD


def test_no_brackets_for_a_box_without_decomposition() -> None:
    diagram, segment = _diagram(decomposed=False)
    assert effective_tunnel_type(diagram, segment, True) == TunnelType.NONE


def test_no_brackets_at_a_junction() -> None:
    diagram, segment = _diagram(ins=("a",), outs=("b",))
    assert effective_tunnel_type(diagram, segment, True) == TunnelType.NONE


def test_no_brackets_on_the_top_level_diagram() -> None:
    diagram, segment = _diagram(parent_activity_id=None)
    segment.start_port = Port(
        PortSide.LEFT,
        ConnectionType.BORDER,
        crosspoint_id="cp1",
        tunnel_type=TunnelType.HARD,
    )
    assert effective_tunnel_type(diagram, segment, True) == TunnelType.NONE


def test_no_brackets_without_a_crosspoint() -> None:
    diagram, segment = _diagram()
    segment.start_port.crosspoint_id = None
    assert effective_tunnel_type(diagram, segment, True) == TunnelType.NONE


def test_soft_tunnel_is_the_only_kind_excluded_from_balance() -> None:
    soft, soft_segment = _diagram(stored=TunnelType.SOFT)
    hard, hard_segment = _diagram(stored=TunnelType.HARD)
    assert is_soft_tunnel(soft, soft_segment, True) is True
    assert is_soft_tunnel(hard, hard_segment, True) is False


def test_stored_tunnel_types_survive_a_save_and_reload(tmp_path) -> None:
    """The stored field must round-trip; a NONE must never come back as HARD.

    The loader used to read 2 as HARD while the writer stored NONE as 2, so
    every arrow in every saved model came back bracketed.
    """
    diagram, _ = _diagram(stored=TunnelType.HARD)
    diagram.add_segment(
        ArrowSegment(
            "s2",
            "st2",
            "Plain",
            Port(PortSide.LEFT, ConnectionType.BORDER, tunnel_type=TunnelType.NONE),
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1"),
            points=[Point(300, 120), Point(220, 120)],
        )
    )
    path = tmp_path / "model.rsf"
    save_rsf(diagram, str(path))

    reloaded = load_rsf(str(path))
    stored = {
        (segment.start_port.tunnel_type, segment.end_port.tunnel_type)
        for segment in reloaded.segments
    }
    assert (TunnelType.HARD, TunnelType.NONE) in stored
    assert (TunnelType.NONE, TunnelType.NONE) in stored


def test_saved_tunnel_column_uses_ramus_encoding(tmp_path) -> None:
    """Ramus constants: HARD=0, SOFT=1, NONE=2, SIMPLE_SOFT=3."""
    diagram, _ = _diagram(stored=TunnelType.HARD)
    path = tmp_path / "model.rsf"
    save_rsf(diagram, str(path))

    archive = open_rsf(str(path))
    table = archive.get_table("data/IDEF0/attribute_sector_borders.xml")
    assert table is not None
    values = {row.get("TUNNEL_SOFT") for row in table.rows}
    # 0 is the ordinary default in real files; NONE must be written as 2.
    assert 0 in values
    assert values <= {0, 1, 2, 3}


def test_document_carries_both_stored_and_drawn_tunnel_types() -> None:
    diagram, _ = _diagram(decomposed=False)
    arrow = diagram_to_doc(diagram)["arrows"][0]
    assert arrow["start_tunnel"] == "hard"  # stored value is preserved
    assert arrow["start_tunnel_drawn"] == "none"
