"""Overlapping-object detection for IDEF0 sheets.

Two kinds of rectangular objects can collide on a sheet: activity boxes and
arrow labels (text blocks). This module finds every pair whose areas actually
overlap, so the editor can outline them and an MCP client can read the same
information as text.

Touching edges do NOT count: a label sitting flush against a box border is
legal layout, not a collision. The overlap must be strictly positive on both
axes, with a small tolerance to absorb float noise.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from slop_ramus.core.geometry import FRectangle, Point

# Overlaps thinner than this are treated as "just touching" and ignored.
MIN_OVERLAP = 0.5


@dataclass(slots=True)
class OverlapObject:
    """One rectangular object that can collide with another."""

    kind: str  # "box" | "label"
    id: str
    name: str
    bounds: FRectangle

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.id,
            "name": self.name,
            "bounds": {
                "x": self.bounds.x,
                "y": self.bounds.y,
                "width": self.bounds.width,
                "height": self.bounds.height,
            },
        }


@dataclass(slots=True)
class OverlapPair:
    """Two objects whose areas overlap, with the overlapping rectangle."""

    first: OverlapObject
    second: OverlapObject
    overlap: FRectangle

    def to_dict(self) -> dict[str, Any]:
        return {
            "first": self.first.to_dict(),
            "second": self.second.to_dict(),
            "overlap": {
                "x": self.overlap.x,
                "y": self.overlap.y,
                "width": self.overlap.width,
                "height": self.overlap.height,
            },
        }


@dataclass(slots=True)
class OverlapReport:
    """Every overlapping pair on one sheet."""

    node_index: str
    pairs: list[OverlapPair] = field(default_factory=list)

    @property
    def flagged_ids(self) -> set[str]:
        """Ids of every object involved in at least one overlap."""
        ids: set[str] = set()
        for pair in self.pairs:
            ids.add(pair.first.id)
            ids.add(pair.second.id)
        return ids

    @property
    def is_clean(self) -> bool:
        return not self.pairs

    def to_dict(self) -> dict[str, Any]:
        return {
            "node": self.node_index,
            "clean": self.is_clean,
            "pair_count": len(self.pairs),
            "flagged_count": len(self.flagged_ids),
            "flagged": sorted(self.flagged_ids),
            "pairs": [pair.to_dict() for pair in self.pairs],
        }


def intersection(first: FRectangle, second: FRectangle) -> FRectangle | None:
    """Overlapping rectangle of two rects, or None when they only touch."""
    left = max(first.x, second.x)
    top = max(first.y, second.y)
    right = min(first.right, second.right)
    bottom = min(first.bottom, second.bottom)
    width = right - left
    height = bottom - top
    if width <= MIN_OVERLAP or height <= MIN_OVERLAP:
        return None
    return FRectangle(left, top, width, height)


def labels_spanning_points(
    points: list[Point], bounds: FRectangle | None
) -> FRectangle | None:
    """Label rect for an arrow, mirroring the renderer's fallback rule.

    A stored ``text_bounds`` wins; otherwise the renderer draws unclipped text
    anchored just above the shaft's first point, so treat a small box there as
    the label's footprint. Returns None when the arrow has no geometry.
    """
    if bounds is not None:
        return bounds
    if not points:
        return None
    first = points[0]
    return FRectangle(first.x + 4.0, first.y - 16.0, 80.0, 16.0)


def collect_objects(diagram: Any) -> list[OverlapObject]:
    """Every collidable object on a diagram: boxes and arrow labels."""
    objects: list[OverlapObject] = []
    for box in diagram.activities:
        objects.append(
            OverlapObject("box", box.id, box.name, box.bounds)
        )
    for seg in diagram.segments:
        if not seg.show_text:
            continue  # a hidden label cannot collide with anything
        name = seg.text or seg.stream_name
        if not name:
            continue
        rect = labels_spanning_points(seg.points, seg.text_bounds)
        if rect is None:
            continue
        objects.append(OverlapObject("label", seg.id, name, rect))
    return objects


def find_overlaps(diagram: Any) -> OverlapReport:
    """All overlapping object pairs on one diagram (boxes and labels)."""
    objects = collect_objects(diagram)
    pairs: list[OverlapPair] = []
    for i in range(len(objects)):
        for j in range(i + 1, len(objects)):
            first, second = objects[i], objects[j]
            rect = intersection(first.bounds, second.bounds)
            if rect is not None:
                pairs.append(OverlapPair(first, second, rect))
    return OverlapReport(
        node_index=str(getattr(diagram, "node_index", "") or ""), pairs=pairs
    )


def find_overlaps_all(diagrams: list[Any]) -> list[OverlapReport]:
    """Overlap reports for every level, skipping clean ones."""
    reports = [find_overlaps(diag) for diag in diagrams]
    return [report for report in reports if not report.is_clean]
