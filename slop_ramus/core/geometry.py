"""Core Geometric Primitives and Ordinate Tracking.

Zero GUI dependencies. Pure Python 3.12+ standard library.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
import math
from typing import Any


class OrdinateType(IntEnum):
    """Ordinate coordinate axis type matching legacy Ramus Ordinate:

    - X = 0: X-coordinate ordinate (vertical guide line)
    - Y = 1: Y-coordinate ordinate (horizontal guide line)
    """

    X = 0
    Y = 1


@dataclass(slots=True)
class Ordinate:
    """Shared 1D coordinate axis maintaining collinear alignment across points."""

    id: int
    type: OrdinateType
    value: float

    def __post_init__(self) -> None:
        if isinstance(self.type, int) and not isinstance(self.type, OrdinateType):
            object.__setattr__(self, "type", OrdinateType(self.type))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": int(self.type),
            "value": self.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Ordinate:
        return cls(
            id=int(data["id"]),
            type=OrdinateType(int(data["type"])),
            value=float(data["value"]),
        )


@dataclass(slots=True)
class Point:
    """Double-precision 2D point with optional shared ordinate references."""

    x: float
    y: float
    x_ordinate_id: int = -1
    y_ordinate_id: int = -1

    def as_tuple(self) -> tuple[float, float]:
        """Return (x, y) tuple."""
        return (self.x, self.y)

    def to_list(self) -> list[float]:
        """Return [x, y] list."""
        return [self.x, self.y]

    def distance_to(self, other: Point) -> float:
        """Euclidean distance between two points."""
        return math.hypot(self.x - other.x, self.y - other.y)

    def manhattan_distance_to(self, other: Point) -> float:
        """Manhattan (L1) distance: |dx| + |dy|."""
        return abs(self.x - other.x) + abs(self.y - other.y)

    def is_collinear_with(self, other: Point, tol: float = 1e-5) -> bool:
        """Check if two points form a strictly horizontal or vertical segment."""
        return (
            math.isclose(self.x, other.x, abs_tol=tol)
            or math.isclose(self.y, other.y, abs_tol=tol)
        )

    def is_close_to(self, other: Point, tol: float = 1e-5) -> bool:
        """Check if two points are approximately coincident."""
        return (
            math.isclose(self.x, other.x, abs_tol=tol)
            and math.isclose(self.y, other.y, abs_tol=tol)
        )

    def offset(self, dx: float, dy: float) -> Point:
        """Return a new Point translated by (dx, dy). Ordinate IDs reset to -1."""
        return Point(self.x + dx, self.y + dy)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"x": self.x, "y": self.y}
        if self.x_ordinate_id != -1:
            d["x_ordinate_id"] = self.x_ordinate_id
        if self.y_ordinate_id != -1:
            d["y_ordinate_id"] = self.y_ordinate_id
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Point:
        return cls(
            x=float(data["x"]),
            y=float(data["y"]),
            x_ordinate_id=int(data.get("x_ordinate_id", -1)),
            y_ordinate_id=int(data.get("y_ordinate_id", -1)),
        )

    @classmethod
    def from_list(cls, coords: list[float] | tuple[float, float]) -> Point:
        return cls(x=float(coords[0]), y=float(coords[1]))


@dataclass(slots=True)
class FRectangle:
    """Double-precision bounding rectangle matching legacy Ramus FRectangle."""

    x: float
    y: float
    width: float
    height: float

    @property
    def left(self) -> float:
        """Left edge X coordinate."""
        return self.x

    @property
    def right(self) -> float:
        """Right edge X coordinate."""
        return self.x + self.width

    @property
    def top(self) -> float:
        """Top edge Y coordinate."""
        return self.y

    @property
    def bottom(self) -> float:
        """Bottom edge Y coordinate."""
        return self.y + self.height

    @property
    def center(self) -> Point:
        """Geometric center point."""
        return Point(self.x + self.width / 2.0, self.y + self.height / 2.0)

    @property
    def top_left(self) -> Point:
        return Point(self.left, self.top)

    @property
    def top_right(self) -> Point:
        return Point(self.right, self.top)

    @property
    def bottom_left(self) -> Point:
        return Point(self.left, self.bottom)

    @property
    def bottom_right(self) -> Point:
        return Point(self.right, self.bottom)

    def contains_point(self, p: Point | tuple[float, float]) -> bool:
        """Check if a point is contained within this rectangle (inclusive)."""
        px, py = (p.x, p.y) if isinstance(p, Point) else p
        return self.left <= px <= self.right and self.top <= py <= self.bottom

    def contains_rect(self, other: FRectangle) -> bool:
        """Check if other rectangle is completely inside this rectangle."""
        return (
            other.left >= self.left
            and other.top >= self.top
            and other.right <= self.right
            and other.bottom <= self.bottom
        )

    def intersects(self, other: FRectangle) -> bool:
        """Check if this rectangle overlaps with another rectangle."""
        return not (
            other.left > self.right
            or other.right < self.left
            or other.top > self.bottom
            or other.bottom < self.top
        )

    def expanded_by(self, margin: float) -> FRectangle:
        """Return a new rectangle expanded outward by margin on all four sides."""
        return FRectangle(
            x=self.x - margin,
            y=self.y - margin,
            width=self.width + 2.0 * margin,
            height=self.height + 2.0 * margin,
        )

    def clamp_point(self, p: Point) -> Point:
        """Clamp point to the nearest point on or within this rectangle."""
        cx = min(max(p.x, self.left), self.right)
        cy = min(max(p.y, self.top), self.bottom)
        return Point(cx, cy)

    def to_tuple(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.width, self.height)

    def to_dict(self) -> dict[str, float]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FRectangle:
        return cls(
            x=float(data["x"]),
            y=float(data["y"]),
            width=float(data["width"]),
            height=float(data["height"]),
        )
