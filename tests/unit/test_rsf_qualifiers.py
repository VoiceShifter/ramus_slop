"""Qualifier ids are archive-specific; a save must never assume them.

Real Ramus files name the sector qualifier ``F_SECTORS`` but number it 5, and
``F_STREAMS`` 6 - while this writer's canonical constants are 6 and 7. Stamping
the constants re-labelled every sector element as a stream (and moved activities
onto an unrelated qualifier), which rewrote a third of the elements table on
every save of a real model.
"""

from __future__ import annotations

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import (
    ActivityBox,
    ArrowSegment,
    Diagram,
    Port,
    Stream,
)
from slop_ramus.persistence.rsf_archive import (
    RSFMetamodelMapper,
    open_rsf,
    save_rsf,
)


def _diagram() -> Diagram:
    diagram = Diagram(id="d", title="Model", node_index="A0")
    # A stream element row is only written for a stream the model holds.
    diagram.add_stream(Stream("st1", "Flow"))
    diagram.add_activity(ActivityBox("a1", "A1", "One", FRectangle(100, 100, 160, 80)))
    diagram.add_activity(ActivityBox("a2", "A2", "Two", FRectangle(400, 100, 160, 80)))
    diagram.add_segment(
        ArrowSegment(
            "s1",
            "st1",
            "Flow",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a2"),
            points=[Point(260.0, 140.0), Point(400.0, 140.0)],
        )
    )
    return diagram


def _renumber(archive, mapping: dict[str, int]) -> None:
    for row in archive.get_table("data/qualifiers.xml").rows:
        if row["QUALIFIER_NAME"] in mapping:
            row["QUALIFIER_ID"] = mapping[row["QUALIFIER_NAME"]]


def test_save_uses_the_archives_own_qualifier_ids(tmp_path) -> None:
    archive = RSFMetamodelMapper._create_blank_archive()
    # The numbering both shipped Ramus files use, not this writer's constants.
    _renumber(archive, {"F_SECTORS": 5, "F_STREAMS": 6})

    path = tmp_path / "model.rsf"
    save_rsf(_diagram(), path, original_archive=archive)

    # Sector and stream rows share a name, so count the row types instead.
    rows = open_rsf(path).get_table("data/elements.xml").rows
    quals = [row["QUALIFIER_ID"] for row in rows]
    assert quals.count(5) == 1, f"the one sector must be F_SECTORS (5): {quals}"
    assert quals.count(6) == 1, f"the one stream must be F_STREAMS (6): {quals}"
    assert 7 not in quals, (
        f"7 was the writer's old hardcoded F_STREAMS id: {quals}"
    )
    # Two boxes plus the diagram element, all F_BASE_FUNCTIONS (8).
    assert quals.count(8) == 3, f"activities must stay F_BASE_FUNCTIONS: {quals}"


def test_existing_element_row_types_are_preserved(tmp_path) -> None:
    """A save keeps the qualifier each element already had in the archive."""
    archive = RSFMetamodelMapper._create_blank_archive()
    diagram = _diagram()
    first = tmp_path / "first.rsf"
    save_rsf(diagram, first, original_archive=archive)

    # Re-open what we wrote, move every element to a distinctive qualifier, and
    # save again: nothing may be re-classified.
    from slop_ramus.persistence import load_rsf_with_archive

    loaded, reopened = load_rsf_with_archive(first)
    elements = reopened.get_table("data/elements.xml")
    assert elements is not None
    for row in elements.rows:
        row["QUALIFIER_ID"] = 42

    second = tmp_path / "second.rsf"
    save_rsf(loaded, second, original_archive=reopened)

    rows = open_rsf(second).get_table("data/elements.xml").rows
    assert {row["QUALIFIER_ID"] for row in rows} == {42}, (
        "an element's stored row type was rewritten on save"
    )
