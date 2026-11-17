"""Unit tests for rectangular overlap detection (boxes and arrow labels)."""

from __future__ import annotations

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from slop_ramus.core.overlaps import (
    MIN_OVERLAP,
    collect_objects,
    find_overlaps,
    find_overlaps_all,
    intersection,
)


def _diagram() -> Diagram:
    return Diagram(id="d", title="Sheet", node_index="A0")


def _box(box_id: str, name: str, rect: FRectangle) -> ActivityBox:
    return ActivityBox(id=box_id, node_number=box_id, name=name, bounds=rect)


def _arrow(
    seg_id: str, label: str, text_bounds: FRectangle | None, show: bool = True
) -> ArrowSegment:
    return ArrowSegment(
        id=seg_id,
        stream_id=f"st_{seg_id}",
        stream_name=label,
        start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
        end_port=Port(PortSide.RIGHT, ConnectionType.BORDER),
        points=[Point(10.0, 10.0), Point(200.0, 10.0)],
        text=label,
        text_bounds=text_bounds,
        show_text=show,
    )


# ---------------------------------------------------------------------------
# Rectangle maths
# ---------------------------------------------------------------------------


def test_intersection_returns_overlapping_area() -> None:
    a = FRectangle(0, 0, 100, 100)
    b = FRectangle(50, 25, 100, 100)
    overlap = intersection(a, b)
    assert overlap is not None
    assert (overlap.x, overlap.y) == (50, 25)
    assert (overlap.width, overlap.height) == (50, 75)


def test_touching_edges_are_not_an_overlap() -> None:
    """A label flush against a box border is legal layout, not a collision."""
    a = FRectangle(0, 0, 100, 100)
    assert intersection(a, FRectangle(100, 0, 100, 100)) is None  # right edge
    assert intersection(a, FRectangle(0, 100, 100, 100)) is None  # bottom edge
    assert intersection(a, FRectangle(-100, 0, 100, 100)) is None  # left edge


def test_sliver_overlap_below_tolerance_is_ignored() -> None:
    a = FRectangle(0, 0, 100, 100)
    tiny = FRectangle(100 - MIN_OVERLAP / 2, 0, 100, 100)
    assert intersection(a, tiny) is None


def test_disjoint_rects_have_no_overlap() -> None:
    assert intersection(FRectangle(0, 0, 10, 10), FRectangle(50, 50, 10, 10)) is None


# ---------------------------------------------------------------------------
# Diagram scanning
# ---------------------------------------------------------------------------


def test_collect_objects_includes_boxes_and_labels() -> None:
    diag = _diagram()
    diag.add_activity(_box("b1", "Alpha", FRectangle(0, 0, 100, 50)))
    diag.add_segment(_arrow("s1", "Flow", FRectangle(10, 10, 40, 12)))
    objects = collect_objects(diag)
    assert [(o.kind, o.id) for o in objects] == [("box", "b1"), ("label", "s1")]
    assert objects[1].name == "Flow"


def test_hidden_labels_are_not_scannable() -> None:
    """show_text=False means the label is not drawn, so it cannot collide."""
    diag = _diagram()
    diag.add_segment(_arrow("s1", "Hidden", FRectangle(0, 0, 50, 50), show=False))
    assert collect_objects(diag) == []


def test_boxes_overlapping_are_reported() -> None:
    diag = _diagram()
    diag.add_activity(_box("b1", "Alpha", FRectangle(0, 0, 100, 100)))
    diag.add_activity(_box("b2", "Beta", FRectangle(50, 50, 100, 100)))
    report = find_overlaps(diag)
    assert len(report.pairs) == 1
    pair = report.pairs[0]
    assert {pair.first.id, pair.second.id} == {"b1", "b2"}
    assert (pair.overlap.width, pair.overlap.height) == (50, 50)
    assert report.flagged_ids == {"b1", "b2"}
    assert report.is_clean is False


def test_two_labels_in_the_same_place_are_reported() -> None:
    """The user's case: two text blocks sitting inside one another."""
    diag = _diagram()
    diag.add_segment(_arrow("s1", "First", FRectangle(100, 40, 120, 16)))
    diag.add_segment(_arrow("s2", "Second", FRectangle(150, 45, 120, 16)))
    report = find_overlaps(diag)
    assert len(report.pairs) == 1
    assert {report.pairs[0].first.kind, report.pairs[0].second.kind} == {"label"}
    assert report.flagged_ids == {"s1", "s2"}


def test_label_overlapping_a_box_is_reported() -> None:
    diag = _diagram()
    diag.add_activity(_box("b1", "Alpha", FRectangle(100, 100, 160, 80)))
    diag.add_segment(_arrow("s1", "Flow", FRectangle(150, 150, 80, 16)))
    report = find_overlaps(diag)
    assert len(report.pairs) == 1
    kinds = {report.pairs[0].first.kind, report.pairs[0].second.kind}
    assert kinds == {"box", "label"}


def test_clean_sheet_reports_nothing() -> None:
    diag = _diagram()
    diag.add_activity(_box("b1", "Alpha", FRectangle(0, 0, 100, 100)))
    diag.add_activity(_box("b2", "Beta", FRectangle(300, 0, 100, 100)))
    report = find_overlaps(diag)
    assert report.is_clean is True
    assert report.pairs == []
    assert report.flagged_ids == set()


def test_three_overlapping_objects_produce_all_pairs() -> None:
    diag = _diagram()
    for i in range(3):
        diag.add_activity(
            _box(f"b{i}", f"Box{i}", FRectangle(0 + i * 10, 0 + i * 10, 100, 100))
        )
    report = find_overlaps(diag)
    assert len(report.pairs) == 3, "three mutually overlapping boxes = 3 pairs"
    assert report.flagged_ids == {"b0", "b1", "b2"}


def test_label_without_bounds_falls_back_to_a_shaft_anchor_box() -> None:
    """The renderer draws unbounded labels near the shaft start, so detection
    must use the same footprint rather than skipping the label."""
    diag = _diagram()
    diag.add_segment(_arrow("s1", "Flow", None))
    objects = collect_objects(diag)
    assert len(objects) == 1
    bounds = objects[0].bounds
    assert bounds.width > 0 and bounds.height > 0


def test_reports_serialise_for_mcp() -> None:
    diag = _diagram()
    diag.add_activity(_box("b1", "Alpha", FRectangle(0, 0, 100, 100)))
    diag.add_activity(_box("b2", "Beta", FRectangle(50, 50, 100, 100)))
    data = find_overlaps(diag).to_dict()
    assert data["node"] == "A0"
    assert data["clean"] is False
    assert data["pair_count"] == 1
    assert data["flagged"] == ["b1", "b2"]
    first = data["pairs"][0]["first"]
    assert set(first) == {"kind", "id", "name", "bounds"}
    assert set(data["pairs"][0]["overlap"]) == {"x", "y", "width", "height"}


def test_find_overlaps_all_skips_clean_levels() -> None:
    clean = _diagram()
    clean.add_activity(_box("c1", "Clean", FRectangle(0, 0, 50, 50)))
    dirty = _diagram()
    dirty.node_index = "A1"
    dirty.add_activity(_box("d1", "One", FRectangle(0, 0, 100, 100)))
    dirty.add_activity(_box("d2", "Two", FRectangle(10, 10, 100, 100)))
    reports = find_overlaps_all([clean, dirty])
    assert [r.node_index for r in reports] == ["A1"]
