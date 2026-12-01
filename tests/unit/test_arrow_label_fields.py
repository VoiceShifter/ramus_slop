"""Arrow label fields we used to rewrite blindly.

Ramus stores ALTERNATIVE_TEXT (label override), TEXT_ALIGMENT (0/1/2) and
TRANSPARENT per sector. We read none of them and wrote fixed values back, so a
save edited formatting the editor could not even show.
"""

from __future__ import annotations

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ArrowSegment, Diagram, Port
from slop_ramus.persistence.json_persistence import (
    segment_from_json,
    segment_to_json,
)
from slop_ramus.persistence.rsf_archive import load_rsf, open_rsf, save_rsf


def _segment(**overrides) -> ArrowSegment:
    values = {
        "id": "s1",
        "stream_id": "st1",
        "stream_name": "Flow",
        "start_port": Port(PortSide.LEFT, ConnectionType.BORDER),
        "end_port": Port(PortSide.RIGHT, ConnectionType.BORDER),
        "points": [Point(30.0, 60.0), Point(600.0, 60.0)],
        "text": "Flow",
        "text_bounds": FRectangle(40.0, 40.0, 120.0, 18.0),
    }
    values.update(overrides)
    return ArrowSegment(**values)


def _diagram() -> Diagram:
    diagram = Diagram(id="d", title="Sheet", node_index="A0")
    diagram.add_segment(_segment())
    return diagram


def test_defaults_are_the_ordinary_ramus_values() -> None:
    seg = _segment()
    assert seg.alternative_text == ""
    assert seg.text_alignment == "left"
    assert seg.transparent_label is False


def test_rsf_round_trip_keeps_label_fields(tmp_path) -> None:
    diagram = _diagram()
    diagram.segments[0].alternative_text = "Alt label"
    diagram.segments[0].text_alignment = "right"
    diagram.segments[0].transparent_label = True

    path = tmp_path / "model.rsf"
    save_rsf(diagram, str(path))

    back = load_rsf(str(path)).segments[0]
    assert back.alternative_text == "Alt label"
    assert back.text_alignment == "right"
    assert back.transparent_label is True


def test_save_writes_the_model_values_not_constants(tmp_path) -> None:
    """The writer used to force stream name / 0 / 0 for every sector."""
    diagram = _diagram()  # defaults: "", left(0), False(0)
    path = tmp_path / "model.rsf"
    save_rsf(diagram, str(path))

    archive = open_rsf(str(path))
    sectors = archive.get_table("data/IDEF0/attribute_sectors.xml")
    props = archive.get_table("data/IDEF0/attribute_sector_properties.xml")
    assert sectors is not None and props is not None
    assert sectors.rows[0].get("ALTERNATIVE_TEXT") == ""
    assert sectors.rows[0].get("TEXT_ALIGMENT") == 0
    assert props.rows[0].get("TRANSPARENT") == 0


def test_rsf_round_trip_of_non_defaults_does_not_drift(tmp_path) -> None:
    diagram = _diagram()
    diagram.segments[0].text_alignment = "center"
    path = tmp_path / "model.rsf"
    save_rsf(diagram, str(path))

    archive = open_rsf(str(path))
    sectors = archive.get_table("data/IDEF0/attribute_sectors.xml")
    assert sectors is not None
    assert sectors.rows[0].get("TEXT_ALIGMENT") == 1  # 1 = centre


def test_document_format_round_trip() -> None:
    from slop_ramus.editor import diagram_to_doc, doc_to_diagram

    diagram = _diagram()
    seg = diagram.segments[0]
    seg.alternative_text = "Alt"
    seg.text_alignment = "center"
    seg.transparent_label = True

    arrow = diagram_to_doc(diagram)["arrows"][0]
    assert arrow["alternative_text"] == "Alt"
    assert arrow["text_alignment"] == "center"
    assert arrow["transparent_label"] is True

    back = doc_to_diagram(diagram_to_doc(diagram)).segments[0]
    assert (back.alternative_text, back.text_alignment, back.transparent_label) == (
        "Alt",
        "center",
        True,
    )


def test_json_format_round_trip() -> None:
    seg = _segment(alternative_text="Alt", text_alignment="right", transparent_label=True)
    back = segment_from_json(segment_to_json(seg))
    assert (back.alternative_text, back.text_alignment, back.transparent_label) == (
        "Alt",
        "right",
        True,
    )
