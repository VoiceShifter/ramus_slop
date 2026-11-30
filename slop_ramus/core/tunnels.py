"""Tunnel storage vs. drawn state.

Ramus stores a raw ``tunnelSoft`` value per sector border, using its own
constants (``TUNNEL_HARD = 0``, ``TUNNEL_SOFT = 1``, ``TUNNEL_NONE = 2``,
``TUNNEL_SIMPLE_SOFT = 3``), and a *fresh* sector border has the field at ``0``.
Nearly every arrow in a real model therefore stores ``0``, which means HARD --
so the stored value is not the display state, and rendering it directly turns
every arrow in every model into a tunnel.

Ramus decides what to draw per end:

* ``AbstractCrosspoint.getTunnelType`` returns NONE at a junction that both
  receives and emits sectors. Its ``isDLevel`` guard collapses to that same
  case: ``ins.length > 0 && outs.length > 0`` already yields NONE, and a
  crosspoint carrying sectors on one side only is always d-level.
* ``PaintSector.getStartTunnelType`` / ``getEndTunnelType`` force NONE for a
  border end on the top-level diagram, and for an end attached to a function
  that has no decomposition of its own.

Balance accounting uses a different rule (``AbstractCrosspoint.isTunnelSoft``):
only SOFT and SIMPLE_SOFT ends are excluded from the level boundary, and not at
a junction.
"""

from __future__ import annotations

from .enums import ConnectionType, TunnelType
from .metamodel import ActivityBox, ArrowSegment, Crosspoint, Diagram

# ``AbstractCrosspoint.isTunnelSoft``: the tunnel kinds Ramus leaves out of
# boundary (ICOM) accounting.
SOFT_TUNNELS = (TunnelType.SOFT, TunnelType.SIMPLE_SOFT)


def _crosspoint(diagram: Diagram, segment: ArrowSegment, at_start: bool) -> Crosspoint | None:
    port = segment.start_port if at_start else segment.end_port
    if port.crosspoint_id is None:
        return None
    return diagram.find_crosspoint(port.crosspoint_id)


def _is_junction(crosspoint: Crosspoint | None) -> bool:
    return (
        crosspoint is not None
        and bool(crosspoint.in_segment_ids)
        and bool(crosspoint.out_segment_ids)
    )


def effective_tunnel_type(
    diagram: Diagram, segment: ArrowSegment, at_start: bool
) -> TunnelType:
    """The bracket type to draw at one end of ``segment`` (NONE when none)."""
    port = segment.start_port if at_start else segment.end_port
    stored = port.tunnel_type
    if stored == TunnelType.NONE:
        return TunnelType.NONE

    # AbstractCrosspoint.getTunnelType: a missing crosspoint or a junction
    # never draws brackets.
    crosspoint = _crosspoint(diagram, segment, at_start)
    if crosspoint is None or _is_junction(crosspoint):
        return TunnelType.NONE

    # PaintSector: a top-level border end is an ordinary boundary arrow.
    if (
        diagram.parent_activity_id is None
        and port.connection_type == ConnectionType.BORDER
    ):
        return TunnelType.NONE

    # PaintSector: a function without children of its own is drawn plain.
    if port.activity_id is not None:
        activity: ActivityBox | None = diagram.find_activity(port.activity_id)
        if activity is not None and not activity.is_decomposed:
            return TunnelType.NONE

    return stored


def is_soft_tunnel(
    diagram: Diagram, segment: ArrowSegment, at_start: bool
) -> bool:
    """Whether this end is a soft tunnel, i.e. excluded from ICOM balance.

    Mirrors ``AbstractCrosspoint.isTunnelSoft``: the stored kind decides, and a
    junction is never treated as a tunnel.
    """
    port = segment.start_port if at_start else segment.end_port
    if port.tunnel_type not in SOFT_TUNNELS:
        return False
    return not _is_junction(_crosspoint(diagram, segment, at_start))
