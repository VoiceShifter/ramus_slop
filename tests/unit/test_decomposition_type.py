"""Decomposition type: DFD/DFDS levels exist instead of loading as IDEF0.

The type belongs to the decomposed function (Ramus stores it per element in
attribute_decomposition_types), and the child level inherits it - without it a
DFD level is indistinguishable from an IDEF0 one.
"""

from __future__ import annotations

from slop_ramus.core.decomposition import decompose_activity
from slop_ramus.core.enums import DiagramType
from slop_ramus.core.geometry import FRectangle
from slop_ramus.core.metamodel import ActivityBox, Diagram
from slop_ramus.persistence.rsf_archive import load_rsf, save_rsf


def test_parse_names_codes_and_junk() -> None:
    assert DiagramType.from_str("idef0") is DiagramType.IDEF0
    assert DiagramType.from_str("DFD") is DiagramType.DFD
    assert DiagramType.from_str("dfds") is DiagramType.DFDS
    assert DiagramType.from_str(1) is DiagramType.DFD
    assert DiagramType.from_str("nonsense") is DiagramType.IDEF0


def test_activity_defaults_to_idef0() -> None:
    box = ActivityBox("a1", "A1", "One", FRectangle(0, 0, 10, 10))
    assert box.decomposition_type is DiagramType.IDEF0


def test_round_trips_through_a_blank_archive(tmp_path) -> None:
    diagram = Diagram(id="d", title="Sheet", node_index="A0")
    diagram.add_activity(
        ActivityBox(
            "a1", "A1", "One", FRectangle(10, 10, 160, 80),
            decomposition_type=DiagramType.DFD,
        )
    )
    path = tmp_path / "model.rsf"
    save_rsf(diagram, str(path))

    assert load_rsf(str(path)).activities[0].decomposition_type is DiagramType.DFD


def test_child_level_inherits_the_type() -> None:
    parent = Diagram(id="p", title="Parent", node_index="A0")
    parent.add_activity(
        ActivityBox(
            "a1", "A1", "One", FRectangle(10, 10, 160, 80),
            decomposition_type=DiagramType.DFDS,
        )
    )

    child = decompose_activity(parent, "a1")

    assert child.decomposition_type is DiagramType.DFDS


def test_document_format_carries_it() -> None:
    from slop_ramus.editor import diagram_to_doc, doc_to_diagram

    diagram = Diagram(id="d", title="Sheet", node_index="A0")
    diagram.add_activity(
        ActivityBox(
            "a1", "A1", "One", FRectangle(10, 10, 160, 80),
            decomposition_type=DiagramType.DFD,
        )
    )

    arrow = diagram_to_doc(diagram)["activities"][0]
    assert arrow["decomposition_type"] == "dfd"

    back = doc_to_diagram(diagram_to_doc(diagram)).activities[0]
    assert back.decomposition_type is DiagramType.DFD
