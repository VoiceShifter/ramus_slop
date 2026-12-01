"""Self-contained RSF samples for the persistence and cross-format tests.

These tests used to point at absolute paths under ``/home/username/Projects/
ramus`` — a reference checkout that only exists on one machine, and at files
under its ``build/tmp`` (deleted from this repo). Every one of them therefore
skipped, which is how the RSF loader accumulated bugs nobody noticed.

The corpus below is built from this project's own writer plus the hand-authored
legacy archives, so it runs anywhere:

``rich``        three activities, four arrows, four streams — the shape the
                cross-format fidelity tests compare.
``legacy-v1``   a hand-written Version 1 archive (visual data stream), which
                exercises the legacy parsing path real Ramus files take.
``legacy-v2``   a hand-written Version 2 archive (points/properties tables).

A real Ramus file has no ``attribute_sector_points`` table, so the loader treats
it as legacy; ``legacy-v1`` covers that branch without shipping a model.
"""

from __future__ import annotations

import io
import tempfile
import zipfile
from pathlib import Path

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import (
    ActivityBox,
    ArrowSegment,
    Diagram,
    Port,
    Stream,
)
from slop_ramus.persistence.rsf_archive import save_rsf

SAMPLE_NAMES = ("rich", "legacy-v1", "legacy-v2")


def _rich_diagram() -> Diagram:
    """Three activities, four arrows, four streams — the fidelity fixture."""
    diagram = Diagram(id="1", title="Sample Model", node_index="A0")
    boxes = [
        ("10", "1", "Activity 1: Manage Orders", FRectangle(80, 80, 160, 70)),
        ("11", "2", "Activity 2: Assemble Goods", FRectangle(320, 80, 160, 70)),
        ("12", "3", "Activity 3: Ship Goods", FRectangle(560, 80, 160, 70)),
    ]
    for box_id, number, name, bounds in boxes:
        diagram.add_activity(
            ActivityBox(id=box_id, node_number=number, name=name, bounds=bounds)
        )

    streams = [
        ("s1", "Customer Order"),
        ("s2", "Assembled Goods"),
        ("s3", "Shipped Goods"),
        ("s4", "Schedule"),
    ]
    for stream_id, name in streams:
        diagram.streams.append(Stream(id=stream_id, name=name))

    arrows = [
        # order in from the left border
        (
            "20",
            "s1",
            Port(PortSide.LEFT, ConnectionType.BORDER),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="10"),
            [Point(7.0, 115.0), Point(80.0, 115.0)],
        ),
        # activity 1 -> activity 2
        (
            "21",
            "s2",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="10"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="11"),
            [Point(240.0, 115.0), Point(320.0, 115.0)],
        ),
        # activity 2 -> activity 3
        (
            "22",
            "s3",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="11"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="12"),
            [Point(480.0, 115.0), Point(560.0, 115.0)],
        ),
        # shipped goods out to the right border
        (
            "23",
            "s4",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="12"),
            Port(PortSide.RIGHT, ConnectionType.BORDER),
            [Point(720.0, 115.0), Point(793.0, 115.0)],
        ),
    ]
    for index, (seg_id, stream_id, start_port, end_port, points) in enumerate(arrows):
        # Every sector end carries a crosspoint in a real archive, so the
        # round-trip tests compare them too (two per arrow, eight in total).
        start_port.crosspoint_id = str(900 + index)
        end_port.crosspoint_id = str(950 + index)
        diagram.add_segment(
            ArrowSegment(
                id=seg_id,
                stream_id=stream_id,
                stream_name=next(n for s, n in streams if s == stream_id),
                start_port=start_port,
                end_port=end_port,
                points=points,
                text=next(n for s, n in streams if s == stream_id),
                text_bounds=FRectangle(points[0].x + 4.0, points[0].y - 18.0, 90.0, 16.0),
            )
        )
    return diagram


def _legacy_archive(kind: str) -> bytes:
    """The hand-authored legacy archives from the e2e conftest.

    Loaded from the file by path: ``tests/e2e`` has no ``__init__.py``, so the
    module's importability depends on which directory pytest happened to put on
    ``sys.path`` for the test that asked.
    """
    import importlib.util

    source = Path(__file__).parent / "e2e" / "conftest.py"
    spec = importlib.util.spec_from_file_location("_e2e_conftest_samples", source)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {source}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    builder = (
        module.build_synthetic_rsf_v1 if kind == "v1" else module.build_synthetic_rsf_v2
    )
    return builder()


def sample_bytes(name: str, tmp_path: Path | None = None) -> bytes:
    """Return ``name`` as RSF bytes, writing through a temporary file if needed."""
    if name == "rich":
        target = Path(tmp_path or tempfile.mkdtemp()) / "rich_sample.rsf"
        save_rsf(_rich_diagram(), str(target))
        return target.read_bytes()
    if name == "legacy-v1":
        return _legacy_archive("v1")
    if name == "legacy-v2":
        return _legacy_archive("v2")
    raise KeyError(f"unknown sample {name!r}")


def write_sample(name: str, directory: Path) -> Path:
    """Write ``name`` into ``directory`` and return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    if name == "renumbered":
        return renumbered_sample(directory)
    path = directory / f"{name}.rsf"
    path.write_bytes(sample_bytes(name, directory))
    return path


def sample_zip_names(blob: bytes) -> list[str]:
    """Archive member names (handy for asserting the two encodings differ)."""
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        return archive.namelist()


# Attribute and qualifier numbering differs between Ramus builds: the reference
# samples use 32/33/28 where a blank archive of ours uses 41/42/35. Anything that
# keys off a fixed number loads those files wrongly (every sector degrades to a
# border port), so the reader must resolve ids by NAME.
RENUMBER_ATTRIBUTES = 1000
RENUMBER_QUALIFIERS = 2000


def renumbered_sample(directory: Path) -> Path:
    """``rich`` with every attribute and qualifier id shifted.

    The data tables are rewritten so the numbers stay internally consistent -
    only the *values* change, which is exactly the situation a file written by a
    different Ramus build presents.
    """
    from slop_ramus.persistence.rsf_archive import open_rsf

    source = write_sample("rich", directory)
    archive = open_rsf(source)

    attribute_rows = archive.get_table("data/attributes.xml")
    qualifier_rows = archive.get_table("data/qualifiers.xml")
    attribute_ids = {
        int(row["ATTRIBUTE_ID"])
        for row in (attribute_rows.rows if attribute_rows else [])
        if row.get("ATTRIBUTE_ID") is not None
    }
    qualifier_ids = {
        int(row["QUALIFIER_ID"])
        for row in (qualifier_rows.rows if qualifier_rows else [])
        if row.get("QUALIFIER_ID") is not None
    }

    def remap(value, table):
        try:
            number = int(value)
        except (TypeError, ValueError):
            return value
        return table.get(number, value)

    attribute_map = {old: old + RENUMBER_ATTRIBUTES for old in attribute_ids}
    qualifier_map = {old: old + RENUMBER_QUALIFIERS for old in qualifier_ids}

    for name in list(archive._tables):
        table = archive.get_table(name)
        if table is None:
            continue
        changed = False
        for row in table.rows:
            if row.get("ATTRIBUTE_ID") is not None:
                row["ATTRIBUTE_ID"] = remap(row["ATTRIBUTE_ID"], attribute_map)
                changed = True
            if row.get("QUALIFIER_ID") is not None:
                row["QUALIFIER_ID"] = remap(row["QUALIFIER_ID"], qualifier_map)
                changed = True
        if changed:
            archive.mark_table_dirty(name)

    target = directory / "renumbered.rsf"
    archive.save(target)
    return target


FOREIGN_ENTRIES = {
    "properties/plugin.xml": b"<plugin name=\"foreign\"/>",
    "user/notes.txt": b"notes that this app does not understand\n",
    "META-INF/MANIFEST.MF": b"Manifest-Version: 1.0\n",
    "data/attached/readme.txt": b"attached file, not a table\n",
}


def sample_with_foreign_entries(directory: Path) -> Path:
    """``rich`` plus archive members the app must copy through untouched.

    A real Ramus archive carries plugin and user files; the merge-style save has
    to keep them byte-identical instead of writing a clean archive.
    """
    blob = sample_bytes("rich", directory)
    target = directory / "with_foreign_entries.rsf"
    with zipfile.ZipFile(io.BytesIO(blob)) as source, zipfile.ZipFile(
        target, "w", zipfile.ZIP_DEFLATED
    ) as dest:
        for item in source.infolist():
            dest.writestr(item, source.read(item.filename))
        for name, payload in FOREIGN_ENTRIES.items():
            dest.writestr(name, payload)
    return target
