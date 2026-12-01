"""Border-attached arrow ends stay on their edge.

Ramus pins border sectors: the end may slide *along* its edge, but never leave
it. Two rules follow from that, and both matter for how an edit feels:

* the perpendicular coordinate must not change, so a drag cannot walk the end
  into the middle of the sheet;
* it must *keep the inset the arrow already has*. Snapping every end to
  ``PART_SPACE`` moved ends that sat exactly on the frame 7 px inward, which
  looked like the arrow had shortened, and it made the two ends of a straight
  arrow move by different amounts - so the label no longer followed.
"""

from __future__ import annotations

from .decomposition import PART_SPACE
from .enums import ConnectionType, PortSide
from .geometry import Point
from .metamodel import ArrowSegment

_EDGES = (ConnectionType.BORDER,)


def _pinned(
    side: PortSide,
    point: Point,
    width: float,
    client_h: float,
    reference: Point | None,
) -> Point:
    """Force a point onto its edge, keeping its own inset when known."""
    if side is PortSide.LEFT:
        return Point(reference.x if reference else PART_SPACE, point.y)
    if side is PortSide.RIGHT:
        return Point(
            reference.x if reference else width - PART_SPACE, point.y
        )
    if side is PortSide.TOP:
        return Point(point.x, reference.y if reference else PART_SPACE)
    return Point(point.x, reference.y if reference else client_h - PART_SPACE)


def pinned_border_points(
    segment: ArrowSegment,
    points: list[Point],
    width: float,
    client_h: float,
    originals: list[Point] | None = None,
) -> list[Point]:
    """Return ``points`` with border-attached ends snapped back onto their edge.

    ``originals`` (the polyline before the edit) supply each end's own inset,
    so an end that sits on the frame stays there instead of jumping inwards.
    """
    if not points:
        return list(points)
    pinned = [Point(p.x, p.y) for p in points]
    for index, port in (
        (0, segment.start_port),
        (len(pinned) - 1, segment.end_port),
    ):
        if port.connection_type not in _EDGES:
            continue
        reference: Point | None = None
        if originals is not None and len(originals) == len(points):
            reference = originals[index]
        pinned[index] = _pinned(
            port.side, pinned[index], width, client_h, reference
        )
    return pinned


def constrained_translation(
    segment: ArrowSegment, dx: float, dy: float
) -> tuple[float, float]:
    """Drop the part of a move that would pull a border end off its edge.

    A bottom- or top-border end can only slide sideways, a left- or right-border
    end only up and down, so a move perpendicular to that edge is refused
    instead of shortening the arrow.
    """
    for port in (segment.start_port, segment.end_port):
        if port.connection_type not in _EDGES:
            continue
        if port.side in (PortSide.TOP, PortSide.BOTTOM):
            dy = 0.0
        else:
            dx = 0.0
    return dx, dy
