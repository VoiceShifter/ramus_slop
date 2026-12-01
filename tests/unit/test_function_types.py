"""Ramus' F_TYPE: what an activity box represents.

Values 0-4 are process classifications and draw as ordinary IDEF0 boxes; from
``EXTERNAL_REFERENCE`` up the row is not a process at all - Ramus refuses to
decompose it and gives it its own outline. The value lives in
``attribute_function_types.xml`` (one row per function, ``TYPE`` column) and an
**absent row means TYPE_PROCESS**, exactly like ``NFunction.getType``.
"""

from __future__ import annotations

import json
import zipfile

import pytest

from slop_ramus.core.enums import ConnectionType, FunctionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from slop_ramus.persistence.json_persistence import (
    activity_from_json,
    activity_to_json,
    validate_idef0_json,
)
from slop_ramus.persistence.rsf_archive import (
    load_rsf,
    load_rsf_with_archive,
    open_rsf,
    save_rsf,
)

TYPE_TABLE = "data/IDEF0/attribute_function_types.xml"


def test_enum_values_match_ramus() -> None:
    """Function.TYPE_* integers, including Ramus' own PROCESS_KOMPLEX spelling."""
    assert int(FunctionType.PROCESS_KOMPLEX) == 0
    assert int(FunctionType.PROCESS) == 1
    assert int(FunctionType.PROCESS_PART) == 2
    assert int(FunctionType.OPERATION) == 3
    assert int(FunctionType.ACTION) == 4
    assert int(FunctionType.EXTERNAL_REFERENCE) == 1001
    assert int(FunctionType.DATA_STORE) == 1002
    assert int(FunctionType.DFDS_ROLE) == 1003


def test_only_processes_can_be_decomposed() -> None:
    process = ActivityBox("a", "A1", "One", FRectangle(0, 0, 10, 10))
    store = ActivityBox(
        "a", "A1", "One", FRectangle(0, 0, 10, 10),
        function_type=FunctionType.DATA_STORE,
    )

    assert process.function_type.is_process is True
    assert process.can_decompose is True
    assert store.function_type.is_process is False
    assert store.can_decompose is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("process", FunctionType.PROCESS),
        ("process_part", FunctionType.PROCESS_PART),
        ("data-store", FunctionType.DATA_STORE),
        ("EXTERNAL_REFERENCE", FunctionType.EXTERNAL_REFERENCE),
        ("1002", FunctionType.DATA_STORE),
        (4, FunctionType.ACTION),
    ],
)
def test_names_and_integers_parse(raw, expected) -> None:
    assert FunctionType.from_str(raw) == expected


def test_unknown_name_is_an_error() -> None:
    with pytest.raises(ValueError):
        FunctionType.from_str("wibble")


def _diagram() -> Diagram:
    """One box of every interesting type, plus an arrow to keep it realistic."""
    diagram = Diagram(id="d", title="Sheet", node_index="A0")
    for index, function_type in enumerate(
        (
            FunctionType.PROCESS,
            FunctionType.OPERATION,
            FunctionType.EXTERNAL_REFERENCE,
            FunctionType.DATA_STORE,
        ),
        start=1,
    ):
        diagram.add_activity(
            ActivityBox(
                f"a{index}",
                f"A{index}",
                ftype_label(function_type),
                FRectangle(100.0 * index, 120.0, 160.0, 80.0),
                function_type=function_type,
            )
        )
    diagram.add_segment(
        ArrowSegment(
            "s1",
            "st1",
            "Flow",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a2"),
            points=[Point(260.0, 160.0), Point(300.0, 160.0)],
        )
    )
    return diagram


def ftype_label(function_type: FunctionType) -> str:
    return function_type.label


def test_default_type_is_process() -> None:
    """An absent F_TYPE row means TYPE_PROCESS (NFunction.getType)."""
    box = ActivityBox("a", "A1", "One", FRectangle(0, 0, 10, 10))

    assert box.function_type is FunctionType.PROCESS
    assert "function_type" not in box.to_dict(), (
        "the default must not be serialised, so old files stay unchanged"
    )


def test_dict_round_trip_keeps_non_defaults() -> None:
    box = ActivityBox(
        "a", "A1", "One", FRectangle(0, 0, 10, 10),
        function_type=FunctionType.EXTERNAL_REFERENCE,
    )

    assert box.to_dict()["function_type"] == 1001
    assert ActivityBox.from_dict(box.to_dict()).function_type is (
        FunctionType.EXTERNAL_REFERENCE
    )


def test_rsf_round_trip_keeps_every_type(tmp_path) -> None:
    path = tmp_path / "model.rsf"
    save_rsf(_diagram(), str(path))

    back = load_rsf(str(path))
    types = [a.function_type for a in back.activities]

    assert types == [
        FunctionType.PROCESS,
        FunctionType.OPERATION,
        FunctionType.EXTERNAL_REFERENCE,
        FunctionType.DATA_STORE,
    ]


def test_only_non_default_types_are_written(tmp_path) -> None:
    """A PROCESS box has no row: writing one would edit files we didn't change."""
    path = tmp_path / "model.rsf"
    save_rsf(_diagram(), str(path))

    table = open_rsf(str(path)).get_table(TYPE_TABLE)
    assert table is not None
    stored = {int(row["TYPE"]) for row in table.rows}

    assert 1 not in stored, "the default type must not be stored"
    assert stored == {3, 1001, 1002}


def test_no_op_save_leaves_the_type_table_byte_identical(tmp_path) -> None:
    """Load -> save must not rewrite F_TYPE when no type changed."""
    source = tmp_path / "source.rsf"
    save_rsf(_diagram(), str(source))
    before = zipfile.ZipFile(source).read(TYPE_TABLE)

    diagram, archive = load_rsf_with_archive(str(source))
    target = tmp_path / "saved.rsf"
    save_rsf(diagram, str(target), original_archive=archive)

    assert zipfile.ZipFile(target).read(TYPE_TABLE) == before


def test_changing_a_type_rewrites_the_row(tmp_path) -> None:
    source = tmp_path / "source.rsf"
    save_rsf(_diagram(), str(source))

    diagram, archive = load_rsf_with_archive(str(source))
    # Element ids are renumbered by the archive; the first box is the one
    # that was saved as PROCESS (index 0 in _diagram()).
    first = diagram.activities[0]
    assert first.function_type is FunctionType.PROCESS
    first.function_type = FunctionType.DATA_STORE
    target = tmp_path / "saved.rsf"
    save_rsf(diagram, str(target), original_archive=archive)

    back = load_rsf(str(target))
    assert back.activities[0].function_type is FunctionType.DATA_STORE
    # a1 was PROCESS and had no row; it now has one, and the old data store
    # row is still there under its own element.
    table = open_rsf(str(target)).get_table(TYPE_TABLE)
    assert table is not None
    assert sum(1 for row in table.rows if int(row["TYPE"]) == 1002) == 2


def test_returning_a_box_to_process_drops_its_row(tmp_path) -> None:
    source = tmp_path / "source.rsf"
    save_rsf(_diagram(), str(source))

    diagram, archive = load_rsf_with_archive(str(source))
    for box in diagram.activities:
        box.function_type = FunctionType.PROCESS
    target = tmp_path / "saved.rsf"
    save_rsf(diagram, str(target), original_archive=archive)

    table = open_rsf(str(target)).get_table(TYPE_TABLE)
    assert table is not None
    assert table.rows == []


def test_document_format_round_trip() -> None:
    from slop_ramus.editor import diagram_to_doc, doc_to_diagram

    arrow_doc = diagram_to_doc(_diagram())
    names = [a["function_type"] for a in arrow_doc["activities"]]

    assert names == ["process", "operation", "external_reference", "data_store"]

    back = doc_to_diagram(arrow_doc)
    assert [a.function_type for a in back.activities] == [
        FunctionType.PROCESS,
        FunctionType.OPERATION,
        FunctionType.EXTERNAL_REFERENCE,
        FunctionType.DATA_STORE,
    ]


def test_json_format_round_trip_and_schema() -> None:
    for index, function_type in enumerate(FunctionType):
        box = ActivityBox(
            f"a{index}", f"A{index}", "One", FRectangle(0, 0, 10, 10),
            function_type=function_type,
        )

        raw = activity_to_json(box)
        assert raw["function_type"] == int(function_type)
        assert activity_from_json(raw).function_type is function_type

def test_idef0_json_round_trip_validates(tmp_path) -> None:
    """The native format keeps the type and passes its own JSON Schema."""
    from slop_ramus.persistence.json_persistence import load_json, save_json

    source = _diagram()
    path = tmp_path / "model.idef0.json"
    save_json(source, str(path))

    back = load_json(str(path))
    assert [a.function_type for a in back.activities] == [
        FunctionType.PROCESS,
        FunctionType.OPERATION,
        FunctionType.EXTERNAL_REFERENCE,
        FunctionType.DATA_STORE,
    ]
    # load_json validates against the schema; a bad type must fail there.
    payload = json.loads(path.read_text(encoding="utf-8"))
    # The model nests the context sheet: model.context_diagram.activities.
    payload["model"]["context_diagram"]["activities"][0]["function_type"] = "wibble"
    with pytest.raises(Exception):
        validate_idef0_json(payload)
