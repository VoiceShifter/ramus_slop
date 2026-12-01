"""Border-attached arrow ends stay on their edge.

Ramus pins border sectors: the end may slide *along* its edge, but never leave
it (`MovingArea` forces left/top pins to ``PART_SPACE`` and right/bottom pins
to ``width - PART_SPACE`` / ``client_h - PART_SPACE`` whenever a sector is
moved). Without that, dragging an arrow walks its border end into the middle of
the sheet.
"""

from __future__ import annotations

from .decomposition import PART_SPACE
from .enums import ConnectionType, PortSide
from .geometry import Point
from .metamodel import ArrowSegment


def _pinned(side: PortSide, point: Point, width: float, client_h: float) -> Point:
    """The point forced onto the given edge, inset by ``PART_SPACE``."""
    if side is PortSide.LEFT:
        return Point(PART_SPACE, point.y)
    if side is PortSide.RIGHT:
        return Point(width - PART_SPACE, point.y)
    if side is PortSide.TOP:
        return Point(point.x, PART_SPACE)
    return Point(point.x, client_h - PART_SPACE)


def pinned_border_points(
    segment: ArrowSegment,
    points: list[Point],
    width: float,
    client_h: float,
) -> list[Point]:
    """Return ``points`` with border-attached ends snapped back onto their edge."""
    if not points:
        return list(points)
    pinned = [Point(p.x, p.y) for p in points]
    if segment.start_port.connection_type is ConnectionType.BORDER:
        pinned[0] = _pinned(segment.start_port.side, pinned[0], width, client_h)
    if segment.end_port.connection_type is ConnectionType.BORDER:
        pinned[-1] = _pinned(segment.end_port.side, pinned[-1], width, client_h)
    return pinned
