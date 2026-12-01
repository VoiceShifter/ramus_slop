"""A straight arrow carries its label; a bent one leaves it behind."""

from __future__ import annotations

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ArrowSegment, Port
from slop_ramus.editor import ArrowPointsCommand, straight_arrow_label_delta


def _segment(points: list[Point], bounds: FRectangle | None) -> ArrowSegment:
    return ArrowSegment(
        "s1",
        "st1",
        "Flow",
        Port(PortSide.LEFT, ConnectionType.BORDER),
        Port(PortSide.RIGHT, ConnectionType.BORDER),
        points=points,
        text="Flow",
        text_bounds=bounds,
    )


def test_straight_arrow_reports_its_translation() -> None:
    old = [Point(40.0, 60.0), Point(400.0, 60.0)]
    new = [Point(40.0, 75.0), Point(400.0, 75.0)]

    assert straight_arrow_label_delta(old, new) == (0.0, 15.0)


def test_bent_arrow_has_no_delta() -> None:
    old = [Point(40.0, 60.0), Point(400.0, 60.0), Point(400.0, 200.0)]
    new = [Point(40.0, 75.0), Point(400.0, 75.0), Point(400.0, 200.0)]

    assert straight_arrow_label_delta(old, new) is None


def test_unequal_shift_has_no_delta() -> None:
    old = [Point(40.0, 60.0), Point(400.0, 60.0)]
    new = [Point(40.0, 75.0), Point(410.0, 75.0)]

    assert straight_arrow_label_delta(old, new) is None


def test_no_movement_has_no_delta() -> None:
    points = [Point(40.0, 60.0), Point(400.0, 60.0)]
    assert straight_arrow_label_delta(points, list(points)) is None


def test_command_moves_the_label_with_the_arrow() -> None:
    bounds = FRectangle(120.0, 40.0, 90.0, 16.0)
    seg = _segment([Point(40.0, 60.0), Point(400.0, 60.0)], bounds)
    command = ArrowPointsCommand(
        seg,
        [Point(40.0, 80.0), Point(400.0, 80.0)],
        label_delta=(0.0, 20.0),
    )

    command.execute()
    moved = seg.text_bounds
    assert moved is not None
    assert (moved.x, moved.y) == (120.0, 60.0)

    command.undo()
    restored = seg.text_bounds
    assert restored is not None
    assert (restored.x, restored.y) == (120.0, 40.0)


def test_command_without_delta_leaves_the_label_alone() -> None:
    bounds = FRectangle(120.0, 40.0, 90.0, 16.0)
    seg = _segment([Point(40.0, 60.0), Point(400.0, 60.0)], bounds)

    ArrowPointsCommand(seg, [Point(200.0, 60.0), Point(400.0, 60.0)]).execute()

    kept = seg.text_bounds
    assert kept is not None
    assert (kept.x, kept.y) == (120.0, 40.0)


def test_command_tolerates_a_label_without_stored_bounds() -> None:
    seg = _segment([Point(40.0, 60.0), Point(400.0, 60.0)], None)

    command = ArrowPointsCommand(
        seg, [Point(40.0, 80.0), Point(400.0, 80.0)], label_delta=(0.0, 20.0)
    )
    command.execute()
    command.undo()

    assert seg.text_bounds is None
