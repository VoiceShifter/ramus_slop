"""RSF compatibility with the original Ramus application.

A file saved from this editor must open in the original Ramus. Its open path
(FileIEngineImpl.open) loads qualifiers, attributes, qualifiers_attributes,
elements, streams, branches, formulas and the history/metadata tables, and
attaches attributes to qualifiers through qualifiers_attributes; a save that
rebuilt a blank archive dropped all of those. These tests pin the fix: the
editor keeps the loaded archive and save updates it in place, re-serializing
only the tables it manages.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port
from slop_ramus.persistence import (
    load_rsf_with_archive,
    save_rsf,
)
from slop_ramus.persistence.rsf_archive import PropertiesCodec

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Tables FileIEngineImpl.open loads directly; missing ones are skipped, but
# qualifiers_attributes is what attaches attributes to qualifiers.
ORIGINAL_OPEN_TABLES = [
    "data/branches.xml",
    "data/qualifiers.xml",
    "data/attributes.xml",
    "data/qualifiers_attributes.xml",
    "data/elements.xml",
    "data/application_preferencies.xml",
    "data/streams.xml",
    "data/formulas.xml",
    "data/formula_dependences.xml",
    "data/attributes_data_metadata.xml",
    "data/attributes_history.xml",
    "data/qualifiers_history.xml",
    "data/formulas_data_metadata.xml",
    "data/formula_dependences_data_metadata.xml",
]


def test_saved_file_preserves_original_structure(tmp_path: Path) -> None:
    if not (PROJECT_ROOT / "as_is.rsf").exists():
        pytest.skip("as_is.rsf not on disk")
    """A load+save round trip keeps every file of the original archive and
    re-serializes only the tables the save manages."""
    diagram, archive = load_rsf_with_archive(PROJECT_ROOT / "as_is.rsf")
    out = tmp_path / "roundtrip.rsf"
    save_rsf(diagram, out, original_archive=archive)

    orig = zipfile.ZipFile(PROJECT_ROOT / "as_is.rsf")
    saved = zipfile.ZipFile(out)

    orig_names = set(orig.namelist())
    saved_names = set(saved.namelist())
    assert not (orig_names - saved_names), (
        f"files lost on save: {sorted(orig_names - saved_names)}"
    )

    # Everything except the managed tables + metadata/sequences must be
    # byte-identical - including qualifiers, attributes,
    # qualifiers_attributes, user files and properties/idef0.xml.
    managed = {
        "data/elements.xml",
        "data/Core/attribute_texts.xml",
        "data/Core/attribute_other_elements.xml",
        "data/Core/attribute_hierarchicals.xml",
        "data/IDEF0/attribute_rectangles.xml",
        "data/IDEF0/attribute_colors.xml",
        "data/IDEF0/attribute_fonts.xml",
        "data/IDEF0/attribute_sectors.xml",
        "data/IDEF0/attribute_sector_borders.xml",
        "data/IDEF0/attribute_sector_points.xml",
        "data/IDEF0/attribute_sector_properties.xml",
        "data/IDEF0/attribute_visual_datas.xml",
        "data/IDEF0/attribute_model_preferences.xml",
        "data/application_metadata.xml",
        "data/sequences.xml",
    }
    for name in sorted(orig_names & saved_names):
        if name not in managed:
            assert orig.read(name) == saved.read(name), (
                f"untouched file changed on save: {name}"
            )

    # The plugin list must survive (the original refuses files whose
    # plugins it does not know).
    po = PropertiesCodec.decode(orig.read("data/application_metadata.xml"))
    pn = PropertiesCodec.decode(saved.read("data/application_metadata.xml"))
    o_plugins = {po[k] for k in po if k.startswith("Plugin_")}
    n_plugins = {pn[k] for k in pn if k.startswith("Plugin_")}
    assert o_plugins == n_plugins


def test_saved_file_has_original_open_tables(tmp_path: Path) -> None:
    if not (PROJECT_ROOT / "as_is.rsf").exists():
        pytest.skip("as_is.rsf not on disk")
    """Every table the original's open path loads exists after our save."""
    diagram, archive = load_rsf_with_archive(PROJECT_ROOT / "as_is.rsf")
    out = tmp_path / "roundtrip.rsf"
    save_rsf(diagram, out, original_archive=archive)

    names = set(zipfile.ZipFile(out).namelist())
    for table in ORIGINAL_OPEN_TABLES:
        assert table in names, f"{table} is missing from the saved file"


def test_saved_file_keeps_unmodelled_elements(tmp_path: Path) -> None:
    if not (PROJECT_ROOT / "as_is.rsf").exists():
        pytest.skip("as_is.rsf not on disk")
    """Elements this model does not own (the model tree root, other
    qualifiers) survive the merge - only owned rows are replaced."""
    from slop_ramus.persistence import open_rsf

    diagram, archive = load_rsf_with_archive(PROJECT_ROOT / "as_is.rsf")
    out = tmp_path / "merged.rsf"
    save_rsf(diagram, out, original_archive=archive)

    orig_table = open_rsf(PROJECT_ROOT / "as_is.rsf").get_table(
        "data/elements.xml"
    )
    saved_table = open_rsf(out).get_table("data/elements.xml")
    assert orig_table is not None and saved_table is not None
    orig_rows = orig_table.rows
    saved_rows = saved_table.rows

    model_tree = [r for r in orig_rows if r["QUALIFIER_ID"] == 9]
    assert model_tree, "premise: the original file has a model tree element"
    saved_tree = [r for r in saved_rows if r["QUALIFIER_ID"] == 9]
    assert saved_tree == model_tree

    # No element qualifier disappears.
    assert {r["QUALIFIER_ID"] for r in orig_rows} == {
        r["QUALIFIER_ID"] for r in saved_rows
    }


_QAPP = None  # holds the QApplication for this module's lifetime


def test_editor_save_keeps_original_archive(tmp_path: Path) -> None:
    if not (PROJECT_ROOT / "as_is.rsf").exists():
        pytest.skip("as_is.rsf not on disk")
    """The editor holds the loaded archive and passes it on save, so its
    .rsf output keeps the original's structure."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from slop_ramus.editor import EditorWindow

    # Keep a module-level reference: a QApplication that is only created
    # inline gets garbage-collected, and the next widget construction aborts
    # the interpreter (SIGABRT). That is why this test passed alone but took
    # the whole suite down when run after other Qt tests.
    global _QAPP
    if QApplication.instance() is None:
        _QAPP = QApplication([])
    src = PROJECT_ROOT / "as_is.rsf"
    dst = tmp_path / "edited.rsf"
    win = EditorWindow(str(src))
    assert win._rsf_archive is not None
    assert win._save_to(str(dst), "rsf")

    orig = zipfile.ZipFile(src)
    saved = zipfile.ZipFile(dst)
    assert not (set(orig.namelist()) - set(saved.namelist()))
    # A table we never touch is byte-identical.
    assert orig.read("data/streams.xml") == saved.read("data/streams.xml")
    po = PropertiesCodec.decode(orig.read("data/application_metadata.xml"))
    pn = PropertiesCodec.decode(saved.read("data/application_metadata.xml"))
    assert {k: v for k, v in po.items() if k.startswith("Plugin_")} == {
        k: v for k, v in pn.items() if k.startswith("Plugin_")
    }


def test_blank_archive_has_original_infrastructure(tmp_path: Path) -> None:
    """A brand-new file (no loaded archive) carries the tables the original
    needs to function: qualifier-attribute links and the open-path tables."""
    d = Diagram(id="d1", title="New", node_index="A0")
    d.add_activity(
        ActivityBox(
            id="a1", node_number="1", name="A",
            bounds=FRectangle(10.0, 10.0, 100.0, 50.0),
        )
    )
    d.add_segment(
        ArrowSegment(
            id="s1", stream_id="st1", stream_name="F",
            start_port=Port(
                side=PortSide.LEFT, connection_type=ConnectionType.BORDER
            ),
            end_port=Port(
                side=PortSide.RIGHT,
                connection_type=ConnectionType.FUNCTION,
                activity_id="a1",
            ),
            points=[Point(10.0, 80.0), Point(60.0, 80.0)],
        )
    )
    out = tmp_path / "new.rsf"
    save_rsf(d, out)

    names = set(zipfile.ZipFile(out).namelist())
    for table in ORIGINAL_OPEN_TABLES:
        assert table in names, f"{table} missing from a new archive"

    meta = PropertiesCodec.decode(
        zipfile.ZipFile(out).read("data/application_metadata.xml")
    )
    plugins = {v for k, v in meta.items() if k.startswith("Plugin_")}
    # Only plugins the current Ramus source actually registers
    # (verified by running its engine; TextLabel was never in this codebase).
    for p in plugins:
        assert p != "Attribute.IDEF0.TextLabel", (
            "blank archives must not declare plugins the original source "
            "does not register"
        )

    from slop_ramus.persistence import open_rsf

    archive = open_rsf(out)
    qa = archive.get_table("data/qualifiers_attributes.xml")
    assert qa is not None and len(qa.rows) > 0
    # F_BASE_FUNCTIONS must carry the IDEF0 visual attributes.
    qual_table = archive.get_table("data/qualifiers.xml")
    assert qual_table is not None
    base_qid = next(
        r["QUALIFIER_ID"]
        for r in qual_table.rows
        if r["QUALIFIER_NAME"] == "F_BASE_FUNCTIONS"
    )
    linked = {r["ATTRIBUTE_ID"] for r in qa.rows if r["QUALIFIER_ID"] == base_qid}
    assert linked  # the qualifier has attributes attached
