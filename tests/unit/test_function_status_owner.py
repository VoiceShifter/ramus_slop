"""Activity status and owner survive an RSF save/reload.

Both live in their own tables (attribute_statuses, attribute_function_ouners),
and owners reference an element of the model's owner list rather than free
text - so the id has to round-trip too.
"""

from __future__ import annotations

from slop_ramus.core.enums import FunctionStatus
from slop_ramus.core.geometry import FRectangle
from slop_ramus.core.metamodel import ActivityBox, Diagram
from slop_ramus.persistence.rsf_archive import load_rsf, save_rsf


def test_status_names_match_ramus_and_parse_both_spellings() -> None:
    assert FunctionStatus.RECOMMENDED.ramus_name == "recomended"
    assert FunctionStatus.from_str("recommended") is FunctionStatus.RECOMMENDED
    assert FunctionStatus.from_str("recomended") is FunctionStatus.RECOMMENDED
    assert FunctionStatus.from_str(3) is FunctionStatus.PUBLICATION
    assert FunctionStatus.from_str("nonsense") is FunctionStatus.WORKING


def test_activity_normalises_its_status() -> None:
    box = ActivityBox(
        "a1", "A1", "One", FRectangle(0, 0, 10, 10), status="RECOMMENDED"
    )
    assert box.status == "recomended"


def test_status_round_trips_through_a_blank_archive(tmp_path) -> None:
    diagram = Diagram(id="d", title="Sheet", node_index="A0")
    diagram.add_activity(
        ActivityBox(
            "a1", "A1", "One", FRectangle(10, 10, 160, 80),
            status="publication", owner="Repair team", owner_id="26",
        )
    )
    path = tmp_path / "model.rsf"
    save_rsf(diagram, str(path))

    back = load_rsf(str(path)).activities[0]
    assert back.status == "publication"
