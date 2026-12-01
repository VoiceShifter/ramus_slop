"""Border-attached arrow ends may slide along their edge, never leave it."""

from __future__ import annotations

from slop_ramus.core.borders import (
    constrained_translation,
    pinned_border_points,
)
from slop_ramus.core.decomposition import PART_SPACE
from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from slop_ramus.persistence.rsf_archive import load_rsf, save_rsf
from slop_ramus.render import sheet_metrics

WIDTH, CLIENT_H = 800.0, 444.0


def _segment(start: PortSide, end: PortSide) -> ArrowSegment:
    return ArrowSegment(
        "s1",
        "st1",
        "Flow",
        Port(start, ConnectionType.BORDER),
        Port(end, ConnectionType.BORDER),
        points=[],
    )


def _border_to_activity(border: PortSide, activity: PortSide) -> ArrowSegment:
    """A border end plus an activity end - the shape a mechanism arrow has."""
    return ArrowSegment(
        "s1",
        "st1",
        "Flow",
        Port(border, ConnectionType.BORDER),
        Port(activity, ConnectionType.FUNCTION, activity_id="a1"),
        points=[],
    )


def test_top_border_end_returns_to_the_edge() -> None:
    seg = _segment(PortSide.TOP, PortSide.BOTTOM)
    moved = [Point(320.0, 27.0), Point(320.0, 430.0)]

    pinned = pinned_border_points(seg, moved, WIDTH, CLIENT_H)

    assert (pinned[0].x, pinned[0].y) == (320.0, PART_SPACE)
    assert (pinned[-1].x, pinned[-1].y) == (320.0, CLIENT_H - PART_SPACE)


def test_left_and_right_ends_keep_their_height() -> None:
    seg = _segment(PortSide.LEFT, PortSide.RIGHT)
    moved = [Point(310.0, 180.0), Point(500.0, 180.0)]

    pinned = pinned_border_points(seg, moved, WIDTH, CLIENT_H)

    assert (pinned[0].x, pinned[0].y) == (PART_SPACE, 180.0)
    assert (pinned[-1].x, pinned[-1].y) == (WIDTH - PART_SPACE, 180.0)


def test_activity_ends_are_never_moved() -> None:
    seg = ArrowSegment(
        "s1",
        "st1",
        "Flow",
        Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1"),
        Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a2"),
        points=[],
    )
    points = [Point(260.0, 140.0), Point(420.0, 140.0)]

    assert pinned_border_points(seg, points, WIDTH, CLIENT_H) == points


def test_reloaded_border_sides_follow_the_edges(tmp_path) -> None:
    """A bottom-border pin sits at client_h, not at the sheet bottom.

    Older files leave BORDER_TYPE at 0 (right) even for top/bottom arrows, so
    the side has to come from the geometry; a fixed "y >= 500" test missed the
    bottom edge (client_h = 444 on an 800x555 sheet) and called it "left".
    """
    diag = Diagram(id="d", title="Sheet", node_index="A0")
    diag.add_activity(ActivityBox("a1", "A1", "One", FRectangle(300, 150, 160, 80)))
    client_h = sheet_metrics(800.0, 555.0).client_h
    cases = {
        "left": ([Point(PART_SPACE, 180.0), Point(300.0, 180.0)], PortSide.LEFT),
        "top": ([Point(380.0, PART_SPACE), Point(380.0, 150.0)], PortSide.TOP),
        "bottom": ([Point(380.0, client_h - PART_SPACE), Point(380.0, 230.0)], PortSide.BOTTOM),
        "right": ([Point(620.0, 180.0), Point(800.0 - PART_SPACE, 180.0)], PortSide.RIGHT),
    }
    for name, (points, side) in cases.items():
        start = side if name in ("left", "top") else PortSide.LEFT
        end = side if name in ("right", "bottom") else PortSide.RIGHT
        diag.add_segment(
            ArrowSegment(
                name,
                f"st_{name}",
                name,
                Port(start, ConnectionType.BORDER),
                Port(end, ConnectionType.BORDER),
                points=points,
            )
        )
    path = tmp_path / "model.rsf"
    save_rsf(diag, str(path))
    back = load_rsf(str(path))

    for name, (_points, side) in cases.items():
        # Element ids are renumbered by the archive; the stream name survives.
        seg = next((s for s in back.segments if s.stream_name == name), None)
        assert seg is not None, f"{name}: segment did not survive the round-trip"
        sides = {seg.start_port.side, seg.end_port.side}
        assert side in sides, f"{name}: expected {side}, got {sides}"


def test_pinning_keeps_the_ends_own_inset() -> None:
    """An end sitting on the frame must not jump PART_SPACE inwards.

    Snapping to PART_SPACE made a moved arrow 7 px shorter than an untouched
    one - and made the two ends shift by different amounts, which stopped the
    label from following.
    """
    seg = _border_to_activity(PortSide.BOTTOM, PortSide.BOTTOM)
    moved = [Point(495.0, 437.0), Point(495.0, 270.0)]   # already slid inwards
    originals = [Point(475.0, 444.0), Point(475.0, 270.0)]  # sat on the frame

    pinned = pinned_border_points(seg, moved, WIDTH, CLIENT_H, originals=originals)

    assert pinned[0] == Point(495.0, CLIENT_H), "the end kept the wrong inset"


def test_pinning_without_originals_falls_back_to_part_space() -> None:
    seg = _border_to_activity(PortSide.BOTTOM, PortSide.BOTTOM)
    pinned = pinned_border_points(seg, [Point(300.0, 400.0), Point(300.0, 200.0)], WIDTH, CLIENT_H)
    assert pinned[0].y == CLIENT_H - PART_SPACE


def test_translation_perpendicular_to_the_border_is_refused() -> None:
    """A bottom-border arrow cannot be dragged off the bottom edge."""
    bottom = _border_to_activity(PortSide.BOTTOM, PortSide.BOTTOM)
    assert constrained_translation(bottom, 0.0, -20.0) == (0.0, 0.0)
    assert constrained_translation(bottom, 20.0, -20.0) == (20.0, 0.0)

    left = _border_to_activity(PortSide.LEFT, PortSide.LEFT)
    assert constrained_translation(left, 20.0, 5.0) == (0.0, 5.0)


def test_free_arrows_translate_on_both_axes() -> None:
    seg = ArrowSegment(
        "s1",
        "st1",
        "Flow",
        Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1"),
        Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a2"),
        points=[],
    )
    assert constrained_translation(seg, 12.0, -7.0) == (12.0, -7.0)


def test_sliding_a_border_arrow_moves_both_ends_equally() -> None:
    """The label-follow rule depends on both ends shifting by the same vector."""
    from slop_ramus.editor import straight_arrow_label_delta

    seg = _border_to_activity(PortSide.BOTTOM, PortSide.BOTTOM)
    originals = [Point(475.0, CLIENT_H), Point(475.0, 270.0)]
    dx, dy = constrained_translation(seg, 20.0, 0.0)
    moved = [Point(p.x + dx, p.y + dy) for p in originals]
    pinned = pinned_border_points(seg, moved, WIDTH, CLIENT_H, originals=originals)

    assert straight_arrow_label_delta(originals, pinned) == (20.0, 0.0)
