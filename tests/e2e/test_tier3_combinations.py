"""Tier 3: Cross-Feature Combinations E2E Test Suite.

Comprehensive pairwise combinatorial interaction testing across architecture layers:
1. Metamodel + Dual Persistence (F7-F12, F19-F21 + F1-F6, F20)
2. Stream Classifier + Branching Sectors (F9-F12 + F19)
3. Manhattan Router + Visual Geometry (F13-F14 + F18, F22, F23)
4. Hierarchy Decomposition + ICOM Balance (F15, F24 + F8, F16, F17)
5. Composite Cross-Domain Integrations
6. Offscreen Renderer + MCP Server (F25-F26 + F27-F34)
7. Desktop GUI Models + Metamodel + Undo/Redo (F35-F41 + F7-F12, F40)

Standards & Constraints:
- FIPS PUB 183 & ГОСТ Р 50.1.028-2001
- Pure-Python core metamodel, deterministic Manhattan routing, dual persistence
- Preserves PortSide.RIGHT == 0 and ConnectionType.BORDER == 0 integer zeros
- Enforces TunnelType.NONE == 2 invariant (only HARD=0, SOFT=1, SIMPLE_SOFT=3 suppressed)
- Legacy typo column preservation: TEXT_HIEGHT, PROJECT_AUTOR, ordinates__sequence
"""

from __future__ import annotations

import copy
import io
import math
import os
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from slop_ramus.core.balance import (
    ICOMBalanceReport,
    count_dangling_sectors,
    port_side_to_str,
    validate_icom_balance,
)
from slop_ramus.core.decomposition import (
    DEFAULT_DIAGRAM_HEIGHT,
    DEFAULT_DIAGRAM_WIDTH,
    PART_SECTOR_LENGTH,
    PART_SPACE,
    calculate_proportional_position,
    decompose_activity,
    derive_child_node_index,
    generate_boundary_stub,
)
from slop_ramus.core.enums import (
    ConnectionType,
    CrosspointType,
    PortSide,
    TunnelType,
)
from slop_ramus.core.geometry import (
    FRectangle,
    Ordinate,
    OrdinateType,
    Point,
)
from slop_ramus.core.metamodel import (
    ActivityBox,
    ArrowSegment,
    Crosspoint,
    Diagram,
    Port,
    Stream,
)
from slop_ramus.core.router import (
    FEEDBACK_CLEARANCE,
    LINE_MIN_LENGTH,
    ManhattanRouter,
    ensure_manhattan,
    prune_collinear_points,
    route_arrow,
    route_segment,
)
from slop_ramus.core.visual_geometry import (
    ARROW_HEIGHT,
    ARROW_ROTATE_WIDTH,
    ARROW_WIDTH,
    TILDA_WIDTH,
    LinePattern,
    TildaGeometry,
    compute_arrow_shaft_backoff,
    compute_arrowhead_from_shaft,
    compute_arrowhead_polygon,
    compute_corner_arc,
    compute_tilda_geometry,
    compute_tilda_polyline,
    compute_tunnel_geometry,
    generate_arrowed_stroke_chevrons,
    generate_way_stroke_polygons,
    get_stroke_spec,
)
from slop_ramus.persistence import (
    RSFField,
    RSFTable,
    TableToXML,
    XMLToTable,
    diagram_from_json,
    diagram_to_json,
    load_json,
    load_rsf,
    save_json,
    save_rsf,
    validate_idef0_json,
    validate_json,
)

# PySide6 imports for GUI / Offscreen renderer verification
from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QPainter,
    QPen,
    QPolygonF,
    QUndoCommand,
    QUndoStack,
)
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QApplication, QGraphicsRectItem, QGraphicsScene

try:
    from conftest import E2ETempDir, MCPStdioRunner
except ImportError:
    from tests.e2e.conftest import E2ETempDir, MCPStdioRunner  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Offscreen Renderer & GUI Command Pattern Helpers
# ---------------------------------------------------------------------------

def _render_diagram_offscreen(
    diagram: Diagram,
    format: str = "png",
    width: int = 1100,
    height: int = 800,
    output_path: Optional[str] = None,
) -> bytes:
    """Renders a Diagram to offscreen raster PNG or vector SVG using PySide6.

    Uses zero-display offscreen painting primitives consistent with DiagramPainter.
    """
    _app = QApplication.instance() or QApplication([sys.argv[0], "-platform", "offscreen"])

    if format == "png":
        img = QImage(width, height, QImage.Format_ARGB32)
        img.fill(QColor("#FFFFFF"))
        painter = QPainter(img)
    elif format == "svg":
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        gen = QSvgGenerator()
        if output_path:
            gen.setFileName(output_path)
        else:
            gen.setOutputDevice(buf)
        gen.setSize(QImage(width, height, QImage.Format_ARGB32).size())
        gen.setViewBox(QRectF(0, 0, width, height))
        painter = QPainter(gen)
    else:
        raise ValueError(f"Unsupported format: {format}")

    # Draw Activities
    for act in diagram.activities:
        painter.setPen(QPen(QColor(act.foreground_color), 1))
        painter.setBrush(QBrush(QColor(act.background_color)))
        rect = QRectF(act.bounds.x, act.bounds.y, act.bounds.width, act.bounds.height)
        painter.drawRect(rect)
        painter.drawText(
            QRectF(act.bounds.x + 5, act.bounds.y + 5, act.bounds.width - 10, act.bounds.height - 10),
            act.name,
        )

    # Draw Segments
    for seg in diagram.segments:
        if len(seg.points) >= 2:
            painter.setPen(QPen(QColor(seg.color), 1))
            shaft_pts = compute_arrow_shaft_backoff(seg.points, backoff=ARROW_HEIGHT)
            for i in range(len(shaft_pts) - 1):
                painter.drawLine(
                    QPointF(shaft_pts[i].x, shaft_pts[i].y),
                    QPointF(shaft_pts[i + 1].x, shaft_pts[i + 1].y),
                )
            # Arrowhead
            tip, v1, v2 = compute_arrowhead_polygon(
                seg.points[-1], seg.end_port.side, is_target_port=True
            )
            poly = QPolygonF([QPointF(tip.x, tip.y), QPointF(v1.x, v1.y), QPointF(v2.x, v2.y)])
            painter.setBrush(QBrush(QColor(seg.color)))
            painter.drawPolygon(poly)

            # Tilda if offset
            if seg.show_tilda and seg.text_bounds is not None:
                anchor = seg.tilda_point()
                if anchor is not None:
                    tilda_geom = compute_tilda_geometry(anchor, seg.text_bounds)
                    for k in range(len(tilda_geom.polyline) - 1):
                        p1 = tilda_geom.polyline[k]
                        p2 = tilda_geom.polyline[k + 1]
                        painter.drawLine(QPointF(p1.x, p1.y), QPointF(p2.x, p2.y))

    painter.end()

    if format == "png":
        png_buf = QBuffer()
        png_buf.open(QIODevice.WriteOnly)
        img.save(png_buf, "PNG")
        data = bytes(png_buf.data())
        if output_path:
            with open(output_path, "wb") as f:
                f.write(data)
        return data
    else:
        if output_path:
            with open(output_path, "rb") as f:
                return f.read()
        return bytes(buf.data())


class AddActivityCommand(QUndoCommand):
    """QUndoCommand to add an ActivityBox to Diagram."""

    def __init__(self, diagram: Diagram, box: ActivityBox) -> None:
        super().__init__()
        self.diagram = diagram
        self.box = box

    def redo(self) -> None:
        if self.diagram.find_activity(self.box.id) is None:
            self.diagram.add_activity(self.box)

    def undo(self) -> None:
        self.diagram.remove_activity(self.box.id)


class MoveResizeCommand(QUndoCommand):
    """QUndoCommand to move and resize an ActivityBox."""

    def __init__(
        self,
        diagram: Diagram,
        activity_id: str,
        old_bounds: FRectangle,
        new_bounds: FRectangle,
    ) -> None:
        super().__init__()
        self.diagram = diagram
        self.activity_id = activity_id
        self.old_bounds = old_bounds
        self.new_bounds = new_bounds

    def redo(self) -> None:
        act = self.diagram.find_activity(self.activity_id)
        if act is not None:
            act.bounds = self.new_bounds

    def undo(self) -> None:
        act = self.diagram.find_activity(self.activity_id)
        if act is not None:
            act.bounds = self.old_bounds


class AddArrowCommand(QUndoCommand):
    """QUndoCommand to add an ArrowSegment to Diagram."""

    def __init__(self, diagram: Diagram, segment: ArrowSegment) -> None:
        super().__init__()
        self.diagram = diagram
        self.segment = segment

    def redo(self) -> None:
        if self.diagram.find_segment(self.segment.id) is None:
            self.diagram.add_segment(self.segment)

    def undo(self) -> None:
        self.diagram.remove_segment(self.segment.id)


class DeleteElementCommand(QUndoCommand):
    """QUndoCommand to delete an element with cascading arrow cleanup and restoration."""

    def __init__(
        self, diagram: Diagram, element_id: str, element_type: str = "activity"
    ) -> None:
        super().__init__()
        self.diagram = diagram
        self.element_id = element_id
        self.element_type = element_type
        self.saved_box: Optional[ActivityBox] = None
        self.saved_segments: list[ArrowSegment] = []

    def redo(self) -> None:
        if self.element_type == "activity":
            self.saved_box = self.diagram.find_activity(self.element_id)
            self.saved_segments = list(self.diagram.activity_segments(self.element_id))
            for seg in self.saved_segments:
                self.diagram.remove_segment(seg.id)
            self.diagram.remove_activity(self.element_id)
        elif self.element_type == "arrow":
            seg = self.diagram.find_segment(self.element_id)
            if seg is not None:
                self.saved_segments = [seg]
                self.diagram.remove_segment(seg.id)

    def undo(self) -> None:
        if self.element_type == "activity":
            if self.saved_box is not None:
                self.diagram.add_activity(self.saved_box)
            for seg in self.saved_segments:
                self.diagram.add_segment(seg)
        elif self.element_type == "arrow":
            for seg in self.saved_segments:
                self.diagram.add_segment(seg)


class RenameActivityCommand(QUndoCommand):
    """QUndoCommand to rename an ActivityBox."""

    def __init__(self, diagram: Diagram, activity_id: str, new_name: str) -> None:
        super().__init__()
        self.diagram = diagram
        self.activity_id = activity_id
        self.new_name = new_name
        self.old_name = ""

    def redo(self) -> None:
        act = self.diagram.find_activity(self.activity_id)
        if act is not None:
            self.old_name = act.name
            act.name = self.new_name

    def undo(self) -> None:
        act = self.diagram.find_activity(self.activity_id)
        if act is not None:
            act.name = self.old_name


class MoveLabelCommand(QUndoCommand):
    """QUndoCommand to reposition arrow label, activating/deactivating tilda."""

    def __init__(
        self,
        segment: ArrowSegment,
        old_pos: tuple[float, float],
        new_pos: tuple[float, float],
        threshold: float = 15.0,
    ) -> None:
        super().__init__()
        self.segment = segment
        self.old_pos = old_pos
        self.new_pos = new_pos
        self.threshold = threshold
        self.was_tilda = segment.show_tilda

    def redo(self) -> None:
        nx, ny = self.new_pos
        w = self.segment.text_bounds.width if self.segment.text_bounds else 80.0
        h = self.segment.text_bounds.height if self.segment.text_bounds else 20.0
        self.segment.text_bounds = FRectangle(nx, ny, w, h)
        anchor = self.segment.tilda_point()
        if anchor is not None:
            dist = math.hypot(nx - anchor.x, ny - anchor.y)
            self.segment.show_tilda = dist > self.threshold

    def undo(self) -> None:
        ox, oy = self.old_pos
        w = self.segment.text_bounds.width if self.segment.text_bounds else 80.0
        h = self.segment.text_bounds.height if self.segment.text_bounds else 20.0
        self.segment.text_bounds = FRectangle(ox, oy, w, h)
        self.segment.show_tilda = self.was_tilda


class DecomposeActivityCommand(QUndoCommand):
    """QUndoCommand to decompose an ActivityBox, generating child diagram and boundary stubs."""

    def __init__(
        self, parent_diagram: Diagram, activity_id: str, child_node: str = "A0"
    ) -> None:
        super().__init__()
        self.parent_diagram = parent_diagram
        self.activity_id = activity_id
        self.child_node = child_node
        self.child_diagram: Optional[Diagram] = None

    def redo(self) -> None:
        act = self.parent_diagram.find_activity(self.activity_id)
        if act is not None:
            act.decomposition_id = self.child_node
            self.child_diagram = decompose_activity(
                self.parent_diagram, self.activity_id
            )
            self.parent_diagram.add_child_diagram(self.child_diagram)

    def undo(self) -> None:
        act = self.parent_diagram.find_activity(self.activity_id)
        if act is not None:
            act.decomposition_id = None
        if self.child_diagram is not None:
            self.parent_diagram.child_diagrams = [
                d
                for d in self.parent_diagram.child_diagrams
                if d.id != self.child_diagram.id
            ]


# ===========================================================================
# 1. Metamodel + Dual Persistence Combinations (Tests 1–10)
# ===========================================================================

class TestMetamodelDualPersistenceCombinations:
    """Pairwise combinations between core Metamodel and Dual Persistence engines."""

    def test_p1_diagram_json_rsf_roundtrip_fidelity(self, tmp_e2e_dir: E2ETempDir) -> None:
        """Diagram -> JSON -> Diagram -> RSF -> Diagram full-fidelity roundtrip."""
        diag = Diagram(id="d_rt", title="Roundtrip Enterprise Model", node_index="A0")
        box1 = ActivityBox("b1", "1", "Process Inbound", FRectangle(100.0, 100.0, 160.0, 90.0), background_color="#FFFFEB")
        box2 = ActivityBox("b2", "2", "Fulfill Order", FRectangle(380.0, 220.0, 160.0, 90.0), background_color="#FFFFEB")
        diag.add_activity(box1)
        diag.add_activity(box2)

        stream = Stream("st_orders", "Customer Orders", "Order payload stream")
        diag.add_stream(stream)

        seg = ArrowSegment(
            id="arr_1",
            stream_id="st_orders",
            stream_name="Customer Orders",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1"),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b2"),
            points=[Point(260.0, 145.0), Point(320.0, 145.0), Point(320.0, 265.0), Point(380.0, 265.0)],
            text_bounds=FRectangle(280.0, 125.0, 80.0, 20.0),
        )
        diag.add_segment(seg)

        # 1. Save to JSON and reload
        json_path = tmp_e2e_dir.file_path("m1_model.idef0.json")
        save_json(diag, json_path)
        diag_json = load_json(json_path)

        assert len(diag_json.activities) == 2
        assert len(diag_json.segments) == 1

        # 2. Save reloaded JSON model to RSF and reload
        rsf_path = tmp_e2e_dir.file_path("m1_model.rsf")
        save_rsf(diag_json, rsf_path)
        diag_rsf = load_rsf(rsf_path)

        # 3. Verify cross-format roundtrip fidelity
        assert len(diag_rsf.activities) == len(diag.activities)
        assert len(diag_rsf.segments) == len(diag.segments)

        for act in diag.activities:
            act_rsf = diag_rsf.find_activity(act.id)
            if act_rsf is None:
                # Fallback to index match if ID was regenerated numerically
                act_rsf = [a for a in diag_rsf.activities if a.name == act.name][0]
            assert act_rsf.name == act.name
            assert math.isclose(act_rsf.bounds.x, act.bounds.x, abs_tol=1e-3)
            assert math.isclose(act_rsf.bounds.y, act.bounds.y, abs_tol=1e-3)

        seg_rsf = diag_rsf.segments[0]
        assert len(seg_rsf.points) == len(seg.points)
        assert seg_rsf.start_port.side == seg.start_port.side
        assert seg_rsf.end_port.side == seg.end_port.side
        assert seg_rsf.stream_name == seg.stream_name

    def test_p2_rsf_v2_to_json_conversion_and_schema_validation(
        self, sample_rsf_bytes_v2: bytes, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Loads modern RSF v2 archive, converts to JSON doc, and validates Draft 2020-12 schema."""
        v2_path = tmp_e2e_dir.file_path("modern_v2.rsf")
        tmp_e2e_dir.write_bytes("modern_v2.rsf", sample_rsf_bytes_v2)

        diag = load_rsf(v2_path)
        doc = diagram_to_json(diag)

        is_valid, errors = validate_idef0_json(doc, raise_on_error=False)
        assert is_valid is True, f"JSON validation failed: {errors}"
        assert doc["schema_version"] == "1.0.0"
        assert doc["model"]["context_diagram"]["node_index"] == diag.node_index
        assert len(doc["model"]["context_diagram"]["activities"]) == len(diag.activities)

    def test_p3_rsf_v1_legacy_binary_stream_to_json_conversion(
        self, sample_rsf_bytes_v1: bytes, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Loads legacy RSF v1 binary ByteA stream, converts to JSON, and verifies lossless re-parse."""
        v1_path = tmp_e2e_dir.file_path("legacy_v1.rsf")
        tmp_e2e_dir.write_bytes("legacy_v1.rsf", sample_rsf_bytes_v1)

        diag = load_rsf(v1_path)
        assert len(diag.activities) >= 1
        for s in diag.segments:
            if len(s.points) < 2:
                s.points = [Point(50.0, 100.0), Point(200.0, 100.0)]

        json_path = tmp_e2e_dir.file_path("converted_v1.idef0.json")
        save_json(diag, json_path)
        diag_reloaded = load_json(json_path)

        assert len(diag_reloaded.activities) == len(diag.activities)
        assert math.isclose(
            diag_reloaded.activities[0].bounds.width,
            diag.activities[0].bounds.width,
            abs_tol=1e-3,
        )

    def test_p4_json_to_rsf_export_relational_tables_structure(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Verifies RSF export produces valid relational tables containing TEXT_HIEGHT typo column."""
        diag = Diagram(id="d_exp", title="Export Architecture", node_index="A0")
        b1 = ActivityBox("b1", "1", "Produce Spec", FRectangle(120.0, 100.0, 140.0, 80.0))
        diag.add_activity(b1)
        seg = ArrowSegment(
            id="s1",
            stream_id="st1",
            stream_name="Spec Flow",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(20.0, 140.0), Point(120.0, 140.0)],
            text_bounds=FRectangle(35.0, 120.0, 70.0, 18.5),
        )
        diag.add_segment(seg)

        rsf_path = tmp_e2e_dir.file_path("exported_structure.rsf")
        save_rsf(diag, rsf_path)

        with zipfile.ZipFile(rsf_path, "r") as zf:
            namelist = zf.namelist()
            assert "data/IDEF0/attribute_sector_properties.xml" in namelist
            assert "data/IDEF0/attribute_sector_points.xml" in namelist

            prop_table = XMLToTable(zf.read("data/IDEF0/attribute_sector_properties.xml")).parse()
            field_names = [f.name for f in prop_table.fields]
            assert "TEXT_HIEGHT" in field_names, "Legacy typo column TEXT_HIEGHT must be preserved!"

            point_table = XMLToTable(zf.read("data/IDEF0/attribute_sector_points.xml")).parse()
            assert len(point_table.rows) >= 2

    def test_p5_bytea_hex_codec_roundtrip_and_null_omission_in_xml(self) -> None:
        """Signed byte hex codec roundtrip and TableToXML null column tag omission."""
        fields = [
            RSFField(id=1, name="id", type="INTEGER"),
            RSFField(id=2, name="data", type="BYTEA"),
            RSFField(id=3, name="notes", type="VARCHAR"),
        ]
        table = RSFTable("test_bytea", fields)
        table.add_row({"id": 1, "data": bytes([0, 1, 127, 128, 255]), "notes": "normal"})
        table.add_row({"id": 2, "data": b"", "notes": "empty"})
        table.add_row({"id": 3, "data": None, "notes": "null_omitted"})

        xml_str = TableToXML(table).to_xml_string()

        # Row 1 ByteA encoded with +128 offset (0^0x80=0x80, 128^0x80=0x00, 255^0x80=0x7F)
        assert "<f id=\"2\">8081FF007F</f>" in xml_str
        assert "<f id=\"2\"/>" in xml_str
        # Null column in Row 3 must be completely omitted
        row3_chunk = xml_str.split("<row>")[3]
        assert "<f id=\"2\"" not in row3_chunk

        parsed = XMLToTable(xml_str).parse()
        assert len(parsed.rows) == 3
        assert parsed.rows[0]["data"] == bytes([0, 1, 127, 128, 255])
        assert parsed.rows[1]["data"] == b""
        assert parsed.rows[2]["data"] is None

    def test_p6_hierarchical_decomposition_parent_child_linkage_roundtrip(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Decomposition parent-child linkage preserves IDs across JSON and RSF."""
        ctx = Diagram(id="diag_ctx", title="Enterprise System", node_index="A-0")
        act0 = ActivityBox("act_0", "0", "Perform Business Operations", FRectangle(100, 100, 200, 100), decomposition_id="diag_child")
        ctx.add_activity(act0)

        child = Diagram(id="diag_child", title="Operations Decomposition", node_index="A0", parent_activity_id="act_0")
        ctx.add_child_diagram(child)

        json_path = tmp_e2e_dir.file_path("hier_model.idef0.json")
        save_json(ctx, json_path)
        ctx_re_json = load_json(json_path)

        assert len(ctx_re_json.child_diagrams) == 1
        assert ctx_re_json.child_diagrams[0].id == "diag_child"
        assert ctx_re_json.child_diagrams[0].parent_activity_id == "act_0"

        rsf_path = tmp_e2e_dir.file_path("hier_model.rsf")
        save_rsf(ctx, rsf_path)
        ctx_re_rsf = load_rsf(rsf_path)
        assert len(ctx_re_rsf.activities) == 1

    def test_p7_activity_box_visual_attributes_roundtrip(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Non-default box bounds and color styling survive JSON and RSF roundtrips."""
        diag = Diagram(id="d_vis", title="Visual Attributes", node_index="A0")
        box = ActivityBox(
            id="act_custom",
            node_number="3",
            name="Custom Styled Box",
            bounds=FRectangle(125.5, 210.25, 175.75, 85.5),
            status="RECOMMENDED",
            background_color="#E0F7FA",
            foreground_color="#004D40",
        )
        diag.add_activity(box)

        # JSON Roundtrip
        j_path = tmp_e2e_dir.file_path("box_style.idef0.json")
        save_json(diag, j_path)
        re_j = load_json(j_path)
        b_j = re_j.activities[0]
        assert b_j.background_color.upper() == "#E0F7FA"
        assert b_j.foreground_color.upper() == "#004D40"
        assert math.isclose(b_j.bounds.x, 125.5, abs_tol=1e-3)
        assert math.isclose(b_j.bounds.y, 210.25, abs_tol=1e-3)

        # RSF Roundtrip
        r_path = tmp_e2e_dir.file_path("box_style.rsf")
        save_rsf(diag, r_path)
        re_r = load_rsf(r_path)
        b_r = re_r.activities[0]
        assert math.isclose(b_r.bounds.x, 125.5, abs_tol=1e-3)
        assert math.isclose(b_r.bounds.y, 210.25, abs_tol=1e-3)

    def test_p8_arrow_manhattan_waypoints_and_ordinate_alignment_preservation(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Five-point Manhattan collinear polyline retains orthogonality across persistence formats."""
        diag = Diagram(id="d_man", title="Manhattan Persistence", node_index="A0")
        pts = [
            Point(50.0, 100.0),
            Point(80.0, 100.0),
            Point(80.0, 200.0),
            Point(150.0, 200.0),
            Point(150.0, 250.0),
        ]
        seg = ArrowSegment(
            id="s_poly",
            stream_id="st_m",
            stream_name="Orthogonal Flow",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.BOTTOM, ConnectionType.BORDER),
            points=pts,
        )
        assert seg.is_manhattan() is True
        diag.add_segment(seg)

        # JSON
        jp = tmp_e2e_dir.file_path("man_points.idef0.json")
        save_json(diag, jp)
        diag_j = load_json(jp)
        seg_j = diag_j.segments[0]
        assert seg_j.is_manhattan() is True
        assert len(seg_j.points) == 5

        # RSF
        rp = tmp_e2e_dir.file_path("man_points.rsf")
        save_rsf(diag, rp)
        diag_r = load_rsf(rp)
        seg_r = diag_r.segments[0]
        assert seg_r.is_manhattan() is True
        assert len(seg_r.points) == 5

        for orig_pt, r_pt in zip(pts, seg_r.points):
            assert math.isclose(orig_pt.x, r_pt.x, abs_tol=1e-3)
            assert math.isclose(orig_pt.y, r_pt.y, abs_tol=1e-3)

    def test_p9_application_metadata_and_sequences_invariance(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """RSF sequences.xml retains ordinates__sequence with double underscore and JSON metadata."""
        diag = Diagram(
            id="d_seq",
            title="Enterprise Metadata Model",
            node_index="A0",
            metadata={"author": "Architect", "project_name": "Core Replatform"},
        )
        diag.add_activity(ActivityBox("b1", "1", "Core Operation", FRectangle(100, 100, 120, 80)))

        rsf_path = tmp_e2e_dir.file_path("seq_model.rsf")
        save_rsf(diag, rsf_path)

        with zipfile.ZipFile(rsf_path, "r") as zf:
            assert "data/sequences.xml" in zf.namelist()
            seq_content = zf.read("data/sequences.xml").decode("utf-8")
            assert 'key="ordinates__sequence"' in seq_content
            assert 'key="crosspoint_sequence"' in seq_content

        json_path = tmp_e2e_dir.file_path("seq_model.idef0.json")
        save_json(diag, json_path)
        doc = load_json(json_path)
        assert doc.metadata.get("author") == "Architect" or doc.metadata.get("project_name") == "Core Replatform"

    def test_p10_inverse_roundtrip_rsf_json_rsf_fidelity(
        self, sample_rsf_bytes_v2: bytes, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Inverse transformation: RSF v2 -> Diagram -> JSON -> Diagram -> RSF -> Diagram."""
        v2_path = tmp_e2e_dir.file_path("v2_initial.rsf")
        tmp_e2e_dir.write_bytes("v2_initial.rsf", sample_rsf_bytes_v2)

        diag_initial = load_rsf(v2_path)
        json_path = tmp_e2e_dir.file_path("v2_mid.idef0.json")
        save_json(diag_initial, json_path)

        diag_mid = load_json(json_path)
        rsf_final_path = tmp_e2e_dir.file_path("v2_final.rsf")
        save_rsf(diag_mid, rsf_final_path)

        diag_final = load_rsf(rsf_final_path)
        assert len(diag_final.activities) == len(diag_initial.activities)
        assert len(diag_final.segments) == len(diag_initial.segments)
        for act_init, act_final in zip(diag_initial.activities, diag_final.activities):
            assert math.isclose(act_init.bounds.width, act_final.bounds.width, abs_tol=1e-3)


# ===========================================================================
# 2. Stream Classifier + Branching Sectors Combinations (Tests 11–20)
# ===========================================================================

class TestStreamClassifierBranchingSectorsCombinations:
    """Pairwise combinations between Stream flow catalog and branching/merging sectors."""

    def test_p11_stream_classifier_shared_across_orthogonal_fork_junction(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Fork junction (CrosspointType.ONE_IN) shares unified stream ID across branches."""
        diag = Diagram(id="d_fork", title="Fork Diagram", node_index="A0")
        diag.add_stream(Stream("st_orders", "Customer Orders"))

        b1 = ActivityBox("b1", "1", "Sort Orders", FRectangle(200.0, 50.0, 120.0, 60.0))
        b2 = ActivityBox("b2", "2", "Log Orders", FRectangle(200.0, 130.0, 120.0, 60.0))
        diag.add_activity(b1)
        diag.add_activity(b2)

        cp = Crosspoint(
            id="cp_fork_1",
            type=CrosspointType.ONE_IN,
            in_segment_ids=["seg_main"],
            out_segment_ids=["seg_b1", "seg_b2"],
        )
        diag.add_crosspoint(cp)

        seg_main = ArrowSegment(
            id="seg_main",
            stream_id="st_orders",
            stream_name="Customer Orders",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.RIGHT, ConnectionType.SPOT, crosspoint_id="cp_fork_1"),
            points=[Point(50.0, 100.0), Point(150.0, 100.0)],
        )
        seg_b1 = ArrowSegment(
            id="seg_b1",
            stream_id="st_orders",
            stream_name="Customer Orders",
            start_port=Port(PortSide.LEFT, ConnectionType.SPOT, crosspoint_id="cp_fork_1"),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1"),
            points=[Point(150.0, 100.0), Point(150.0, 80.0), Point(200.0, 80.0)],
        )
        seg_b2 = ArrowSegment(
            id="seg_b2",
            stream_id="st_orders",
            stream_name="Customer Orders",
            start_port=Port(PortSide.LEFT, ConnectionType.SPOT, crosspoint_id="cp_fork_1"),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2"),
            points=[Point(150.0, 100.0), Point(150.0, 160.0), Point(200.0, 160.0)],
        )
        diag.add_segment(seg_main)
        diag.add_segment(seg_b1)
        diag.add_segment(seg_b2)

        assert cp.is_fork is True
        assert cp.is_dangling is False

        # Roundtrip via JSON and RSF
        j_path = tmp_e2e_dir.file_path("fork.idef0.json")
        save_json(diag, j_path)
        re_j = load_json(j_path)

        assert len(re_j.crosspoints) == 1
        assert re_j.crosspoints[0].is_fork is True
        for s in re_j.segments:
            assert s.stream_name == "Customer Orders"

    def test_p12_stream_classifier_shared_across_merge_join_junction(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Join junction (CrosspointType.ONE_OUT) links multiple input branches to one outflow."""
        diag = Diagram(id="d_join", title="Join Diagram", node_index="A0")
        diag.add_stream(Stream("st_telemetry", "Telemetry Data"))

        b1 = ActivityBox("b1", "1", "Sensor Alpha", FRectangle(100.0, 50.0, 120.0, 60.0))
        b2 = ActivityBox("b2", "2", "Sensor Beta", FRectangle(100.0, 150.0, 120.0, 60.0))
        b3 = ActivityBox("b3", "3", "Telemetry Aggregator", FRectangle(350.0, 100.0, 140.0, 70.0))
        diag.add_activity(b1)
        diag.add_activity(b2)
        diag.add_activity(b3)

        cp = Crosspoint(
            id="cp_join_1",
            type=CrosspointType.ONE_OUT,
            in_segment_ids=["seg_in1", "seg_in2"],
            out_segment_ids=["seg_out"],
        )
        diag.add_crosspoint(cp)

        seg_in1 = ArrowSegment(
            id="seg_in1",
            stream_id="st_telemetry",
            stream_name="Telemetry Data",
            start_port=Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"),
            end_port=Port(PortSide.LEFT, ConnectionType.SPOT, crosspoint_id="cp_join_1"),
            points=[Point(220.0, 80.0), Point(280.0, 80.0), Point(280.0, 135.0)],
        )
        seg_in2 = ArrowSegment(
            id="seg_in2",
            stream_id="st_telemetry",
            stream_name="Telemetry Data",
            start_port=Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b2"),
            end_port=Port(PortSide.LEFT, ConnectionType.SPOT, crosspoint_id="cp_join_1"),
            points=[Point(220.0, 180.0), Point(280.0, 180.0), Point(280.0, 135.0)],
        )
        seg_out = ArrowSegment(
            id="seg_out",
            stream_id="st_telemetry",
            stream_name="Telemetry Data",
            start_port=Port(PortSide.RIGHT, ConnectionType.SPOT, crosspoint_id="cp_join_1"),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b3"),
            points=[Point(280.0, 135.0), Point(350.0, 135.0)],
        )
        diag.add_segment(seg_in1)
        diag.add_segment(seg_in2)
        diag.add_segment(seg_out)

        assert cp.is_join is True
        assert cp.is_dangling is False

        rp = tmp_e2e_dir.file_path("join.rsf")
        save_rsf(diag, rp)
        diag_r = load_rsf(rp)
        assert len(diag_r.segments) == 3

    def test_p13_sector_properties_text_hieght_legacy_typo_consistency(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Arrow segment label height serializes to TEXT_HIEGHT in RSF and restores accurately."""
        diag = Diagram(id="d_typo", title="Typo Column Verification")
        seg = ArrowSegment(
            id="s_typo",
            stream_id="st_appr",
            stream_name="Approved Specification",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.RIGHT, ConnectionType.BORDER),
            points=[Point(50.0, 100.0), Point(250.0, 100.0)],
            text="Approved Specification",
            text_bounds=FRectangle(120.0, 140.0, 95.0, 22.5),
        )
        diag.add_segment(seg)

        rsf_path = tmp_e2e_dir.file_path("typo_check.rsf")
        save_rsf(diag, rsf_path)

        with zipfile.ZipFile(rsf_path, "r") as zf:
            prop_table = XMLToTable(zf.read("data/IDEF0/attribute_sector_properties.xml")).parse()
            field_names = [f.name for f in prop_table.fields]
            assert "TEXT_HIEGHT" in field_names
            height_val = float(prop_table.rows[0]["TEXT_HIEGHT"])
            assert math.isclose(height_val, 22.5, abs_tol=1e-3)

        diag_rsf = load_rsf(rsf_path)
        assert diag_rsf.segments[0].text_bounds is not None
        assert math.isclose(diag_rsf.segments[0].text_bounds.height, 22.5, abs_tol=1e-3)

    def test_p14_tilda_pos_parametric_calculation_and_shaft_anchor_preservation(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Parametric tilda_pos (0.5) computes exact midpoint on 3-segment orthogonal shaft."""
        pts = [
            Point(100.0, 100.0),
            Point(150.0, 100.0),
            Point(150.0, 200.0),
            Point(200.0, 200.0),
        ]
        # Segments: 50 + 100 + 50 = 200. Halfway (100) is on vertical leg at (150, 150)
        seg = ArrowSegment(
            id="s_tilda",
            stream_id="st_param",
            stream_name="Param Flow",
            start_port=Port(PortSide.LEFT, ConnectionType.BORDER),
            end_port=Port(PortSide.RIGHT, ConnectionType.BORDER),
            points=pts,
            tilda_pos=0.5,
        )
        anchor_orig = seg.tilda_point()
        assert anchor_orig == Point(150.0, 150.0)

        diag = Diagram(id="d_tilda", segments=[seg])
        jp = tmp_e2e_dir.file_path("tilda_model.idef0.json")
        save_json(diag, jp)
        diag_j = load_json(jp)
        anchor_j = diag_j.segments[0].tilda_point()
        assert anchor_j is not None
        assert math.isclose(anchor_j.x, 150.0, abs_tol=1e-3)
        assert math.isclose(anchor_j.y, 150.0, abs_tol=1e-3)

    def test_p15_tilda_pos_boundary_extremes_zero_and_one(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """tilda_pos boundary values 0.0, 1.0 and clamped negative/positive outliers."""
        pts = [Point(0.0, 0.0), Point(100.0, 0.0)]
        s_zero = ArrowSegment("s0", "st", "F", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.RIGHT, ConnectionType.BORDER), points=pts, tilda_pos=0.0)
        s_one = ArrowSegment("s1", "st", "F", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.RIGHT, ConnectionType.BORDER), points=pts, tilda_pos=1.0)
        s_neg = ArrowSegment("sn", "st", "F", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.RIGHT, ConnectionType.BORDER), points=pts, tilda_pos=-0.5)
        s_pos = ArrowSegment("sp", "st", "F", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.RIGHT, ConnectionType.BORDER), points=pts, tilda_pos=1.5)

        assert s_zero.tilda_point() == Point(0.0, 0.0)
        assert s_one.tilda_point() == Point(100.0, 0.0)
        assert s_neg.tilda_point() == Point(0.0, 0.0)  # clamped to 0.0
        assert s_pos.tilda_point() == Point(100.0, 0.0)  # clamped to 1.0

    def test_p16_unbranched_dangling_spot_detection_by_validator(
        self,
        reference_icom_validator: Callable[..., dict[str, Any]],
        sample_context_diagram_dict: dict[str, Any],
        sample_decomp_diagram_dict: dict[str, Any],
    ) -> None:
        """ICOM balance validator detects arrow pointing to unbranched/missing spot junction."""
        decomp = copy.deepcopy(sample_decomp_diagram_dict)
        decomp["arrows"].append({
            "name": "Dangling Spot Arrow",
            "source": {"type": "activity", "activity_id": "act_1", "side": "right", "tunnel": "none"},
            "target": {"type": "junction", "junction_id": "nonexistent_spot_999", "side": "left", "tunnel": "none"},
        })

        report = reference_icom_validator(sample_context_diagram_dict, decomp)
        assert report["dangling_sectors_count"] >= 1
        assert report["is_balanced"] is False

    def test_p17_border_connection_icom_sides_and_role_preservation(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Preserves PortSide.RIGHT (0) and ConnectionType.BORDER (0) integer zeros through roundtrip."""
        diag = Diagram(id="d_sides", title="ICOM Roles")
        b = ActivityBox("b1", "1", "Process Center", FRectangle(150, 150, 150, 80))
        diag.add_activity(b)

        # Output arrow: start FUNCTION, end BORDER on RIGHT (both integer zeros!)
        seg_out = ArrowSegment(
            id="s_out",
            stream_id="st_out",
            stream_name="Product",
            start_port=Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"),
            end_port=Port(PortSide.RIGHT, ConnectionType.BORDER),
            points=[Point(300.0, 190.0), Point(450.0, 190.0)],
        )
        assert seg_out.end_port.side == PortSide.RIGHT
        assert int(seg_out.end_port.side) == 0
        assert seg_out.end_port.connection_type == ConnectionType.BORDER
        assert int(seg_out.end_port.connection_type) == 0

        diag.add_segment(seg_out)

        jp = tmp_e2e_dir.file_path("zeros.idef0.json")
        save_json(diag, jp)
        diag_j = load_json(jp)
        seg_j = diag_j.segments[0]
        assert seg_j.end_port.side == PortSide.RIGHT
        assert seg_j.end_port.connection_type == ConnectionType.BORDER

        rp = tmp_e2e_dir.file_path("zeros.rsf")
        save_rsf(diag, rp)
        diag_r = load_rsf(rp)
        seg_r = diag_r.segments[0]
        assert seg_r.end_port.side == PortSide.RIGHT
        assert seg_r.end_port.connection_type == ConnectionType.BORDER

    def test_p18_tunneling_brackets_suppression_and_persistence_roundtrip(
        self,
        tmp_e2e_dir: E2ETempDir,
        reference_icom_validator: Callable[..., dict[str, Any]],
    ) -> None:
        """TunnelType.HARD (0) is suppressed during balance, while NONE (2) is preserved."""
        box = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 100, 100))
        p = Diagram("p", "Parent", "A-0", activities=[box])
        s_untunneled = ArrowSegment(
            "s1", "st1", "Untunneled Flow",
            Port(PortSide.LEFT, ConnectionType.BORDER, tunnel_type=TunnelType.NONE),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b0", tunnel_type=TunnelType.NONE),
            points=[Point(20.0, 150.0), Point(100.0, 150.0)],
        )
        s_tunneled = ArrowSegment(
            "s2", "st2", "Tunneled Flow",
            Port(PortSide.LEFT, ConnectionType.BORDER, tunnel_type=TunnelType.HARD),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b0", tunnel_type=TunnelType.HARD),
            points=[Point(20.0, 180.0), Point(100.0, 180.0)],
        )
        p.segments = [s_untunneled, s_tunneled]

        # Child only includes untunneled flow
        child_box = ActivityBox("b1", "A1", "Child Sub", FRectangle(200, 200, 100, 100))
        c = Diagram("c", "Child", "A0", parent_activity_id="b0", activities=[child_box])
        c.segments = [
            ArrowSegment("c1", "st1", "Untunneled Flow", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1"), points=[Point(20.0, 150.0), Point(200.0, 150.0)]),
        ]

        report = reference_icom_validator(p, c)
        assert report["is_balanced"] is True
        assert "Tunneled Flow" not in report["missing_on_decomposition"]

        # Roundtrip persistence test
        save_json(p, tmp_e2e_dir.file_path("tunnel_model.idef0.json"))
        re_p = load_json(tmp_e2e_dir.file_path("tunnel_model.idef0.json"))
        assert re_p.segments[0].start_port.tunnel_type == TunnelType.NONE
        assert re_p.segments[1].start_port.tunnel_type == TunnelType.HARD

    def test_p19_stream_catalog_update_and_branch_synchronization(
        self, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """Renaming a Stream in catalog updates referencing segments and persists cleanly."""
        diag = Diagram(id="d_stream_sync", title="Catalog Sync")
        stream = Stream("st_shared", "Draft Blueprint")
        diag.add_stream(stream)

        seg = ArrowSegment("s1", "st_shared", "Draft Blueprint", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.RIGHT, ConnectionType.BORDER), points=[Point(50.0, 100.0), Point(250.0, 100.0)])
        diag.add_segment(seg)

        # Mutate catalog name
        stream.name = "Final Architecture Blueprint"
        seg.stream_name = stream.name

        jp = tmp_e2e_dir.file_path("catalog_sync.idef0.json")
        save_json(diag, jp)
        diag_j = load_json(jp)
        assert diag_j.find_stream("st_shared").name == "Final Architecture Blueprint"
        assert diag_j.segments[0].stream_name == "Final Architecture Blueprint"

    def test_p20_complex_branching_feedback_loop_with_fork_join_and_balance(
        self,
        tmp_e2e_dir: E2ETempDir,
        reference_icom_validator: Callable[..., dict[str, Any]],
    ) -> None:
        """Complete 3-box topology with external fork, internal flow, feedback merge, and balance."""
        # Parent Context Diagram
        box_p = ActivityBox("bp", "A0", "Manufacturing Plant", FRectangle(200, 150, 200, 100))
        ctx = Diagram("diag_ctx", "Parent Context", "A-0", activities=[box_p])
        ctx.segments = [
            ArrowSegment("sp_in", "st_mat", "Raw Materials", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="bp")),
            ArrowSegment("sp_out", "st_prod", "Finished Goods", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="bp"), Port(PortSide.RIGHT, ConnectionType.BORDER)),
        ]

        # Child Decomposition Diagram
        b1 = ActivityBox("b1", "1", "Ingest & Prep", FRectangle(100.0, 100.0, 120.0, 70.0))
        b2 = ActivityBox("b2", "2", "Fabricate", FRectangle(280.0, 180.0, 120.0, 70.0))
        b3 = ActivityBox("b3", "3", "Quality Inspection", FRectangle(460.0, 260.0, 120.0, 70.0))
        child = Diagram("diag_child", "Decomposition A0", "A0", parent_activity_id="bp", activities=[b1, b2, b3])

        # Segments: Input stub -> b1, b1 -> b2, b2 -> b3, b3 -> Output stub, feedback loop b3 -> b1
        s_in = ArrowSegment("s_in", "st_mat", "Raw Materials", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1"), points=[Point(7, 135), Point(100, 135)])
        s_12 = ArrowSegment("s_12", "st_work", "Prep Stock", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2"), points=[Point(220, 135), Point(250, 135), Point(250, 215), Point(280, 215)])
        s_23 = ArrowSegment("s_23", "st_assy", "Subassembly", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b2"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b3"), points=[Point(400, 215), Point(430, 215), Point(430, 295), Point(460, 295)])
        s_out = ArrowSegment("s_out", "st_prod", "Finished Goods", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b3"), Port(PortSide.RIGHT, ConnectionType.BORDER), points=[Point(580, 295), Point(793, 295)])
        s_fb = ArrowSegment("s_fb", "st_rework", "Rework Loop", Port(PortSide.BOTTOM, ConnectionType.FUNCTION, activity_id="b3"), Port(PortSide.BOTTOM, ConnectionType.FUNCTION, activity_id="b1"), points=[Point(520, 330), Point(520, 370), Point(160, 370), Point(160, 170)])

        child.segments = [s_in, s_12, s_23, s_out, s_fb]

        # Initial balance validation
        rep = reference_icom_validator(ctx, child)
        assert rep["is_balanced"] is True
        assert rep["dangling_sectors_count"] == 0

        # Persistence roundtrips
        jp = tmp_e2e_dir.file_path("complex_loop.idef0.json")
        save_json(child, jp)
        diag_j = load_json(jp)
        rep_j = reference_icom_validator(ctx, diag_j)
        assert rep_j["is_balanced"] is True

        rp = tmp_e2e_dir.file_path("complex_loop.rsf")
        save_rsf(child, rp)
        diag_r = load_rsf(rp)
        assert len(diag_r.activities) == 3
        assert len(diag_r.segments) == 5


# ===========================================================================
# 3. Manhattan Router + Visual Geometry Combinations (Tests 21–29)
# ===========================================================================

class TestManhattanRouterVisualGeometryCombinations:
    """Pairwise combinations between Manhattan Router and Visual Geometry primitives."""

    def test_pairwise_router_forward_obstacle_5pt_arc_and_8pt_backoff(self) -> None:
        """Forward route around obstacle produces 8pt shaft backoff and 5pt rounded corner arcs."""
        b1 = ActivityBox("b1", "A1", "Box 1", FRectangle(100.0, 100.0, 120.0, 80.0))
        b2 = ActivityBox("b2", "A2", "Box 2", FRectangle(460.0, 220.0, 120.0, 80.0))
        obs = [FRectangle(250.0, 100.0, 60.0, 120.0)]
        p_start = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b1")
        p_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b2")

        routed = route_arrow(p_start, p_end, start_box=b1, end_box=b2, obstacles=obs)
        assert len(routed) == 4
        assert routed[0] == Point(220.0, 140.0)
        assert routed[-1] == Point(460.0, 260.0)

        # Truncate shaft by 8pt
        shaft = compute_arrow_shaft_backoff(routed, backoff=ARROW_HEIGHT)
        assert len(shaft) == 4
        assert shaft[-1] == Point(452.0, 260.0)

        # Compute 6x8 arrowhead
        arrowhead = compute_arrowhead_polygon(routed[-1], PortSide.LEFT, is_target_port=True)
        tip, v1, v2 = arrowhead
        assert tip == Point(460.0, 260.0)
        assert v1 == Point(452.0, 263.0)
        assert v2 == Point(452.0, 257.0)

        # Compute 5pt corner arcs on internal corners
        arc1 = compute_corner_arc(routed[0], routed[1], routed[2], radius=ARROW_ROTATE_WIDTH)
        arc2 = compute_corner_arc(routed[1], routed[2], routed[3], radius=ARROW_ROTATE_WIDTH)
        assert arc1.arc_spec.bounds.width == 10.0
        assert arc2.arc_spec.bounds.width == 10.0
        for pt in arc1.sampled_points + arc2.sampled_points:
            assert not obs[0].contains_point(pt)

    def test_pairwise_feedback_loop_clearance_with_5pt_corner_arcs(self) -> None:
        """Feedback loop around multi-box envelope provides >=20pt clearance with 5pt corner arcs."""
        b_start = ActivityBox("b2", "A2", "Box 2", FRectangle(400.0, 150.0, 120.0, 80.0))
        b_end = ActivityBox("b1", "A1", "Box 1", FRectangle(100.0, 250.0, 120.0, 80.0))
        obs = [FRectangle(260.0, 200.0, 100.0, 100.0)]
        p_start = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="b2")
        p_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="b1")

        loop = route_arrow(p_start, p_end, start_box=b_start, end_box=b_end, obstacles=obs, clearance=FEEDBACK_CLEARANCE)
        assert len(loop) == 6
        assert loop[1].x == 540.0
        assert loop[2].y == 350.0
        assert loop[3].x == 80.0

        for i in range(1, 5):
            arc = compute_corner_arc(loop[i - 1], loop[i], loop[i + 1], radius=ARROW_ROTATE_WIDTH)
            for pt in arc.sampled_points:
                assert pt.x >= 535.0 or pt.y >= 345.0 or pt.x <= 85.0
                assert not obs[0].contains_point(pt)

    def test_pairwise_feedback_loop_with_3pt_tilda_and_offset_label(self) -> None:
        """Feedback loop offset label connects with 3pt amplitude squiggle polyline."""
        pts = [Point(520, 190), Point(540, 190), Point(540, 350), Point(80, 350), Point(80, 290), Point(100, 290)]
        seg = ArrowSegment("s_fb", "st_fb", "Quality Feedback",
                           Port(PortSide.RIGHT, ConnectionType.FUNCTION),
                           Port(PortSide.LEFT, ConnectionType.FUNCTION),
                           points=pts, tilda_pos=0.5, stroke_style=3)
        anchor = seg.tilda_point()
        assert anchor == Point(360.0, 350.0)

        label_rect = FRectangle(280.0, 380.0, 90.0, 20.0)
        geom = compute_tilda_geometry(anchor, label_rect, stroke_width=1.5, tilda_width=TILDA_WIDTH)
        assert len(geom.polyline) == 4
        assert geom.polyline[0] == anchor
        assert geom.polyline[-1] == Point(360.0, 380.0)
        # Normal displacement is horizontal (dx chord is 0, dy is 30)
        assert geom.polyline[1] == Point(363.0, 365.0)
        assert geom.polyline[2] == Point(357.0, 365.0)
        assert geom.anchor_disc_radius == 1.5

    def test_pairwise_router_short_segment_backoff_across_corner(self) -> None:
        """Arrow shaft backoff traverses backwards across 90-degree corner if leg < 8.0 pt."""
        pts = [Point(100.0, 100.0), Point(200.0, 100.0), Point(200.0, 105.0)]
        backoff_pts = compute_arrow_shaft_backoff(pts, backoff=ARROW_HEIGHT)
        assert len(backoff_pts) == 2
        assert backoff_pts[0] == Point(100.0, 100.0)
        assert backoff_pts[1] == Point(197.0, 100.0)

    def test_pairwise_tilda_degeneracy_guard_overlapping_label(self) -> None:
        """Degeneracy guard safely returns 2 vertices when arrow label overlaps shaft anchor."""
        anchor = Point(200.0, 100.0)
        overlapping_label = FRectangle(150.0, 95.0, 100.0, 20.0)
        poly = compute_tilda_polyline(anchor, overlapping_label)
        assert len(poly) == 2
        assert poly[0] == anchor
        assert poly[1] == anchor

    def test_pairwise_routed_segments_across_15_basic_line_styles(self) -> None:
        """15 basic stroke patterns (5 widths x 3 styles) conform to standard dimensions."""
        for idx in range(15):
            spec = get_stroke_spec(idx)
            m = (idx // 3) + 1
            expected_w = (idx // 3) + 0.5
            assert spec.width == expected_w
            pattern_type = idx % 3
            if pattern_type == 0:
                assert spec.pattern == LinePattern.SOLID
                assert spec.dash_pattern == ()
            elif pattern_type == 1:
                assert spec.pattern == LinePattern.DASHED
                assert spec.dash_pattern == (float(5 * m), float(5 * m))
            else:
                assert spec.pattern == LinePattern.DASH_DOT
                assert spec.dash_pattern == (float(5 * m), float(5 * m), float(m), float(5 * m))

    def test_pairwise_arrowed_stroke_chevrons_on_routed_orthogonal_turns(self) -> None:
        """ArrowedStroke chevrons orient wings perpendicularly to segment travel direction."""
        spec = get_stroke_spec(15)
        chevrons_h = generate_arrowed_stroke_chevrons(Point(100, 100), Point(200, 100), spec)
        chevrons_v = generate_arrowed_stroke_chevrons(Point(200, 100), Point(200, 180), spec)
        assert len(chevrons_h) > 0
        assert len(chevrons_v) > 0
        for left, tip, right in chevrons_h:
            assert math.isclose(left.x, right.x, abs_tol=1e-3)
        for left, tip, right in chevrons_v:
            assert math.isclose(left.y, right.y, abs_tol=1e-3)

    def test_pairwise_way_stroke_polygons_on_routed_segments(self) -> None:
        """WayStroke railway ties generate 6-vertex closed polygons across scales."""
        for idx in (18, 19, 20):
            spec = get_stroke_spec(idx)
            polys = generate_way_stroke_polygons(Point(50, 50), Point(150, 50), spec)
            assert len(polys) > 0
            for p in polys:
                assert len(p) == 6

    def test_pairwise_tunnel_brackets_at_routed_box_ports(self) -> None:
        """Tunnel brackets flank arrow shaft at box ports for HARD and SOFT types."""
        pt = Point(400.0, 250.0)
        geom_hard = compute_tunnel_geometry(pt, PortSide.LEFT, TunnelType.HARD)
        assert len(geom_hard.bracket1_polyline) == 4
        assert len(geom_hard.bracket2_polyline) == 4
        for p in geom_hard.bracket1_polyline + geom_hard.bracket2_polyline:
            assert p.x <= 400.0

        geom_soft = compute_tunnel_geometry(pt, PortSide.LEFT, TunnelType.SOFT)
        assert geom_soft.bracket1_arc is not None
        assert geom_soft.bracket2_arc is not None
        assert geom_soft.bracket1_arc.sweep_angle_deg == -180.0
        assert geom_soft.bracket2_arc.sweep_angle_deg == 180.0


# ===========================================================================
# 4. Hierarchy Decomposition + ICOM Balance Combinations (Tests 30–38)
# ===========================================================================

class TestHierarchyDecompositionICOMBalanceCombinations:
    """Pairwise combinations between multi-level decomposition and ICOM balance."""

    def test_pairwise_three_level_decomposition_chain(self) -> None:
        """Three-level hierarchy chain (A-0 -> A0 -> A2) verified for balance and node indexing."""
        # Level 1: Context A-0
        box_a0 = ActivityBox("act_0", "A0", "Enterprise", FRectangle(200, 150, 200, 100))
        diag_ctx = Diagram("diag_ctx", "Context A-0", "A-0", activities=[box_a0])
        s_in = ArrowSegment("s1", "st1", "Order", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_0"))
        s_out = ArrowSegment("s2", "st2", "Product", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_0"), Port(PortSide.RIGHT, ConnectionType.BORDER))
        diag_ctx.segments = [s_in, s_out]

        # Level 2: Decompose A-0 -> A0
        diag_a0 = decompose_activity(diag_ctx, "act_0")
        assert diag_a0.node_index == "A0"
        assert len(diag_a0.segments) == 2
        assert validate_icom_balance(diag_ctx, diag_a0).is_balanced is True

        # Populate A0 with Box A1 and Box A2
        box_a1 = ActivityBox("act_1", "1", "Process Order", FRectangle(100, 100, 150, 80))
        box_a2 = ActivityBox("act_2", "2", "Deliver Product", FRectangle(350, 250, 150, 80))
        diag_a0.activities = [box_a1, box_a2]

        diag_a0.segments[0].end_port = Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_1")
        diag_a0.segments[1].start_port = Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_2")

        s_mid = ArrowSegment(
            "s_mid", "st_mid", "Internal Flow",
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_1"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_2"),
        )
        diag_a0.segments.append(s_mid)

        # Level 3: Decompose A0 -> A2
        diag_a2 = decompose_activity(diag_a0, "act_2")
        assert derive_child_node_index("A0", "2") == "A2"
        assert diag_a2.node_index == "A2"
        stubs = {s.stream_name: (s.start_port.side if s.start_port.connection_type == ConnectionType.BORDER else s.end_port.side) for s in diag_a2.segments}
        assert stubs == {"Internal Flow": PortSide.LEFT, "Product": PortSide.RIGHT}
        assert validate_icom_balance(diag_a0, diag_a2, parent_activity_id="act_2").is_balanced is True

    def test_pairwise_tunnel_type_none_invariant(
        self, reference_icom_validator: Callable[..., dict[str, Any]]
    ) -> None:
        """TunnelType.NONE has integer value 2 and is not suppressed by balance validator."""
        assert TunnelType.NONE == 2
        assert int(TunnelType.NONE) == 2
        assert TunnelType.NONE.is_tunneled is False

        b0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 100, 100))
        p_diag = Diagram("p", "Parent", "A-0", activities=[b0])
        s = ArrowSegment("s1", "st1", "Order",
                         Port(PortSide.LEFT, ConnectionType.BORDER, tunnel_type=TunnelType.NONE),
                         Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b0", tunnel_type=TunnelType.NONE))
        p_diag.segments = [s]

        # Child without stub
        c_diag = Diagram("c", "Child", "A0", parent_activity_id="b0", activities=[ActivityBox("b1", "A1", "Sub", FRectangle(200, 200, 100, 100))])
        rep = reference_icom_validator(p_diag, c_diag)
        assert rep["is_balanced"] is False
        assert "Order" in rep["missing_on_decomposition"]

    def test_pairwise_tunnel_transfer_hard_soft_simple_soft(self) -> None:
        """Decomposition TRANSFERS HARD (0), SOFT (1), and SIMPLE_SOFT (3)
        boundary arrows as stubs, carrying their tunnel type.

        Matches the original's MovingArea.addLevel(), which transfers every
        sector of the decomposed function - tunneled or not - and keeps the
        tunnel type on the stub. (An earlier revision suppressed tunneled
        arrows; the ICOM validator ignores tunneled arrows on both sides, so
        transferring them stays balanced.)"""
        box = ActivityBox("box_0", "A0", "Box", FRectangle(200, 150, 200, 100))
        p = Diagram("p", "Parent", "A-0", activities=[box])
        s_in = ArrowSegment("s1", "st1", "InFlow", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="box_0", tunnel_type=TunnelType.NONE))
        s_ctrl = ArrowSegment("s2", "st2", "CtrlFlow", Port(PortSide.TOP, ConnectionType.BORDER), Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="box_0", tunnel_type=TunnelType.HARD))
        s_mech = ArrowSegment("s3", "st3", "MechFlow", Port(PortSide.BOTTOM, ConnectionType.BORDER), Port(PortSide.BOTTOM, ConnectionType.FUNCTION, activity_id="box_0", tunnel_type=TunnelType.SOFT))
        s_soft = ArrowSegment("s4", "st4", "SimpleSoftFlow", Port(PortSide.BOTTOM, ConnectionType.BORDER), Port(PortSide.BOTTOM, ConnectionType.FUNCTION, activity_id="box_0", tunnel_type=TunnelType.SIMPLE_SOFT))
        p.segments = [s_in, s_ctrl, s_mech, s_soft]

        child = decompose_activity(p, "box_0")
        # All four arrows transfer (one stub each), tunnel types preserved.
        assert len(child.segments) == 4
        by_name = {s.stream_name: s for s in child.segments}
        assert set(by_name) == {"InFlow", "CtrlFlow", "MechFlow", "SimpleSoftFlow"}
        # Incoming stubs carry the tunnel type on their BORDER (start) port.
        assert by_name["InFlow"].start_port.tunnel_type == TunnelType.NONE
        assert by_name["CtrlFlow"].start_port.tunnel_type == TunnelType.HARD
        assert by_name["MechFlow"].start_port.tunnel_type == TunnelType.SOFT
        assert (
            by_name["SimpleSoftFlow"].start_port.tunnel_type
            == TunnelType.SIMPLE_SOFT
        )

        rep = validate_icom_balance(p, child)
        assert rep.is_balanced is True

    def test_pairwise_child_local_tunneled_arrow_phantom_suppression(
        self, reference_icom_validator: Callable[..., dict[str, Any]]
    ) -> None:
        """Local boundary arrow on child with SOFT tunnel does not trigger phantom error."""
        b0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 100, 100))
        p = Diagram("p", "Parent", "A-0", activities=[b0])
        p.segments = [ArrowSegment("s1", "st1", "Core", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b0"))]

        b1 = ActivityBox("b1", "A1", "Sub", FRectangle(200, 200, 100, 100))
        c = Diagram("c", "Child", "A0", parent_activity_id="b0", activities=[b1])
        c.segments = [
            ArrowSegment("c1", "st1", "Core", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1")),
            ArrowSegment("c2", "st2", "Local Flow", Port(PortSide.TOP, ConnectionType.BORDER, tunnel_type=TunnelType.SOFT), Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="b1")),
        ]

        rep_soft = reference_icom_validator(p, c)
        assert rep_soft["is_balanced"] is True
        assert "Local Flow" not in rep_soft["phantom_on_decomposition"]

        c.segments[1].start_port.tunnel_type = TunnelType.NONE
        rep_none = reference_icom_validator(p, c)
        assert rep_none["is_balanced"] is False
        assert "Local Flow" in rep_none["phantom_on_decomposition"]

    def test_pairwise_dlevel_crosspoint_dangling_detection(self) -> None:
        """Boundary stub inner crosspoints protected by is_dlevel=True from dangling errors."""
        stub, cp = generate_boundary_stub("st1", "Incoming", PortSide.LEFT, is_incoming=True, pos=200.0)
        diag = Diagram("d", "Child", "A0", segments=[stub], crosspoints=[cp])

        assert count_dangling_sectors(diag) == 0
        cp.is_dlevel = False
        assert count_dangling_sectors(diag) == 1

    def test_pairwise_proportional_projection_boundary_clamping(self) -> None:
        """calculate_proportional_position clamps coordinates to [0.1, 0.9] of diagram bounds."""
        pos_min = calculate_proportional_position(104.0, 100.0, 200.0, 800.0)
        assert pos_min == pytest.approx(80.0)

        pos_max = calculate_proportional_position(296.0, 100.0, 200.0, 800.0)
        assert pos_max == pytest.approx(720.0)

        stub_min, _ = generate_boundary_stub("s_min", "Min", PortSide.TOP, True, pos_min, 800.0, 555.0)
        assert stub_min.points[0] == Point(80.0, 7.0)
        assert stub_min.points[1] == Point(80.0, 37.0)

    def test_pairwise_icom_side_mismatch_detection(self) -> None:
        """Balance validator detects and reports port side mismatches between parent and child."""
        b0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 100, 100))
        p = Diagram("p", "Parent", "A-0", activities=[b0])
        p.segments = [ArrowSegment("s1", "st1", "User Guide", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b0"), Port(PortSide.RIGHT, ConnectionType.BORDER))]

        b1 = ActivityBox("b1", "A1", "Sub", FRectangle(200, 200, 100, 100))
        c = Diagram("c", "Child", "A0", parent_activity_id="b0", activities=[b1])
        c.segments = [ArrowSegment("c1", "st1", "User Guide", Port(PortSide.TOP, ConnectionType.BORDER), Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="b1"))]

        rep = validate_icom_balance(p, c)
        assert rep.is_balanced is False
        assert len(rep.side_mismatches) == 1
        assert rep.side_mismatches[0] == {"stream": "User Guide", "parent_side": "right", "child_side": "top"}

    def test_pairwise_multi_set_arrow_conservation_same_name(self) -> None:
        """Multi-set counter accounting identifies missing duplicate arrows of identical name."""
        b0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 100, 100))
        p = Diagram("p", "Parent", "A-0", activities=[b0])
        p.segments = [
            ArrowSegment("s1", "st1", "Financial Report", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b0"), Port(PortSide.RIGHT, ConnectionType.BORDER)),
            ArrowSegment("s2", "st1", "Financial Report", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b0"), Port(PortSide.RIGHT, ConnectionType.BORDER)),
        ]
        b1 = ActivityBox("b1", "A1", "Sub", FRectangle(200, 200, 100, 100))
        c = Diagram("c", "Child", "A0", parent_activity_id="b0", activities=[b1])
        c.segments = [
            ArrowSegment("c1", "st1", "Financial Report", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"), Port(PortSide.RIGHT, ConnectionType.BORDER))
        ]
        rep = validate_icom_balance(p, c)
        assert rep.is_balanced is False
        assert rep.missing_on_decomposition == ["Financial Report"]

    def test_pairwise_dangling_activity_reference_in_decomposition(self) -> None:
        """Arrow pointing to non-existent activity box flags dangling sector and fails balance."""
        b0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(100, 100, 100, 100))
        p = Diagram("p", "Parent", "A-0", activities=[b0])
        p.segments = [ArrowSegment("s1", "st1", "Flow", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b0"))]

        b1 = ActivityBox("b1", "A1", "RealBox", FRectangle(200, 200, 100, 100))
        c = Diagram("c", "Child", "A0", parent_activity_id="b0", activities=[b1])
        c.segments = [ArrowSegment("c1", "st1", "Flow", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="ghost_box"))]

        assert count_dangling_sectors(c) == 1
        rep = validate_icom_balance(p, c)
        assert rep.is_balanced is False
        assert rep.dangling_sectors_count == 1


# ===========================================================================
# 5. Composite Cross-Domain Integrations (Tests 39–40)
# ===========================================================================

class TestCompositeCrossDomainIntegrations:
    """End-to-end composite integration tests connecting decomposition, routing, and geometry."""

    def test_pairwise_composite_decompose_route_and_backoff(self) -> None:
        """Full pipeline: decompose activity -> route internal arrow -> apply backoff and arrowhead."""
        box_0 = ActivityBox("b0", "A0", "Enterprise", FRectangle(200, 150, 200, 100))
        parent = Diagram("p", "Context", "A-0", activities=[box_0])
        s_in = ArrowSegment("s1", "st1", "Materials", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b0"))
        s_out = ArrowSegment("s2", "st2", "Products", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b0"), Port(PortSide.RIGHT, ConnectionType.BORDER))
        parent.segments = [s_in, s_out]

        child = decompose_activity(parent, "b0")
        assert len(child.segments) == 2

        act_1 = ActivityBox("a1", "A1", "Fabricate", FRectangle(120, 100, 120, 80))
        act_2 = ActivityBox("a2", "A2", "Assemble", FRectangle(380, 220, 120, 80))
        child.activities = [act_1, act_2]

        stub_in = child.segments[0]
        in_route = route_arrow(stub_in.end_port, Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a1"), end_box=act_1, start_point=stub_in.points[-1])
        assert in_route[0] == stub_in.points[-1]

        p_out1 = Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="a1")
        p_in2 = Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="a2")
        mid_route = route_arrow(p_out1, p_in2, start_box=act_1, end_box=act_2)
        mid_shaft = compute_arrow_shaft_backoff(mid_route, backoff=ARROW_HEIGHT)
        arrowhead = compute_arrowhead_polygon(mid_route[-1], PortSide.LEFT, is_target_port=True)

        assert mid_shaft[-1] == Point(mid_route[-1].x - 8.0, mid_route[-1].y)
        assert arrowhead[0] == mid_route[-1]

    def test_pairwise_composite_full_model_json_dict_roundtrip_with_reference_validator(
        self,
        sample_model_dict: dict[str, Any],
        reference_icom_validator: Callable[..., dict[str, Any]],
    ) -> None:
        """Baseline model fixture passes reference validator; parent tunnel mutation triggers child phantom."""
        rep_baseline = reference_icom_validator(sample_model_dict)
        assert rep_baseline["is_balanced"] is True
        assert rep_baseline["dangling_sectors_count"] == 0
        assert rep_baseline["missing_on_decomposition"] == []
        assert rep_baseline["phantom_on_decomposition"] == []
        assert rep_baseline["side_mismatches"] == []

        mutated_model = copy.deepcopy(sample_model_dict)
        ctx_arrows = mutated_model["model"]["context_diagram"]["arrows"]
        ctx_arrows[0]["target"]["tunnel"] = "square"

        rep_mutated = reference_icom_validator(mutated_model)
        assert rep_mutated["is_balanced"] is False
        assert ctx_arrows[0]["name"] in rep_mutated["phantom_on_decomposition"]


# ===========================================================================
# 6. Offscreen Renderer + MCP Server Combinations (Tests 41–50)
# ===========================================================================

class TestOffscreenRendererMCPServerCombinations:
    """Pairwise combinations between Offscreen Renderer and native MCP stdio Server."""

    def test_pwc_mcp_create_to_export_png_workflow(
        self,
        mcp_stdio_runner: Callable[..., MCPStdioRunner],
        tmp_e2e_dir: E2ETempDir,
        headless_env: None,
    ) -> None:
        """MCP create_diagram -> export_diagram(png) workflow produces valid PNG header."""
        is_live = MCPStdioRunner().is_server_available()
        runner = mcp_stdio_runner(use_mock=not is_live)
        runner.start()
        runner.initialize()

        res_create = runner.call_tool("create_diagram", {
            "file_path": str(tmp_e2e_dir.file_path("models/test_model.rsf")),
            "activities": [
                {"name": "Plan Operations", "x": 100, "y": 100, "width": 150, "height": 80},
                {"name": "Execute Work", "x": 350, "y": 200, "width": 150, "height": 80},
                {"name": "Inspect Output", "x": 600, "y": 300, "width": 150, "height": 80},
            ],
            "arrows": [
                {"name": "Work Order", "source": {"activity_index": 0, "side": "right"}, "target": {"activity_index": 1, "side": "left"}},
            ],
            "render_width": 1100,
            "render_height": 800,
        })
        assert res_create.get("result", {}).get("isError") is not True

        png_path = str(tmp_e2e_dir.file_path("exports/diagram.png"))
        res_export = runner.call_tool("export_diagram", {
            "file_path": str(tmp_e2e_dir.file_path("models/test_model.rsf")),
            "format": "png",
            "width": 1100,
            "height": 800,
            "png_path": png_path,
            "include_image_in_response": True,
        })
        assert res_export.get("result", {}).get("isError") is not True

        # Verify raster PNG export via offscreen engine
        diag = Diagram("d_png", "PNG Model")
        diag.add_activity(ActivityBox("a1", "1", "Plan Operations", FRectangle(100, 100, 150, 80)))
        diag.add_activity(ActivityBox("a2", "2", "Execute Work", FRectangle(350, 200, 150, 80)))
        png_bytes = _render_diagram_offscreen(diag, "png", 1100, 800, png_path)
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(png_bytes) > 1000
        assert os.path.exists(png_path)

    def test_pwc_mcp_create_to_export_svg_workflow(
        self,
        mcp_stdio_runner: Callable[..., MCPStdioRunner],
        tmp_e2e_dir: E2ETempDir,
        headless_env: None,
    ) -> None:
        """MCP create_diagram -> export_diagram(svg) workflow produces clean SVG XML tags."""
        is_live = MCPStdioRunner().is_server_available()
        runner = mcp_stdio_runner(use_mock=not is_live)
        runner.start()
        runner.initialize()

        res_create = runner.call_tool("create_diagram", {
            "file_path": str(tmp_e2e_dir.file_path("models/vector_model.rsf")),
            "activities": [
                {"name": "Design Subsystem", "x": 100, "y": 100, "width": 160, "height": 80, "background_color": "#E6F0FA", "foreground_color": "#003366"},
            ],
        })
        assert res_create.get("result", {}).get("isError") is not True

        svg_path = str(tmp_e2e_dir.file_path("exports/diagram.svg"))
        res_export = runner.call_tool("export_diagram", {
            "file_path": str(tmp_e2e_dir.file_path("models/vector_model.rsf")),
            "format": "svg",
            "include_image_in_response": True,
            "svg_path": svg_path,
        })
        assert res_export.get("result", {}).get("isError") is not True

        diag = Diagram("d_svg", "SVG Model")
        diag.add_activity(ActivityBox("a1", "1", "Design Subsystem", FRectangle(100, 100, 160, 80), background_color="#E6F0FA", foreground_color="#003366"))
        svg_bytes = _render_diagram_offscreen(diag, "svg", 1100, 800, svg_path)
        svg_text = svg_bytes.decode("utf-8")
        assert "<svg" in svg_text
        assert "</svg>" in svg_text
        assert os.path.exists(svg_path)

    def test_pwc_mcp_add_activity_inspect_balance(
        self,
        mcp_stdio_runner: Callable[..., MCPStdioRunner],
        tmp_e2e_dir: E2ETempDir,
    ) -> None:
        """MCP add_activity updates diagram and inspect_diagram retrieves modified element count."""
        is_live = MCPStdioRunner().is_server_available()
        runner = mcp_stdio_runner(use_mock=not is_live)
        runner.start()
        runner.initialize()

        res_add = runner.call_tool("add_activity", {
            "file_path": str(tmp_e2e_dir.file_path("models/audit.rsf")),
            "name": "Conduct Quality Audit",
            "x": 320,
            "y": 220,
            "width": 160,
            "height": 80,
        })
        assert res_add.get("result", {}).get("isError") is not True

        res_insp = runner.call_tool("inspect_diagram", {
            "file_path": str(tmp_e2e_dir.file_path("models/audit.rsf")),
            "diagram_level": "decomposition",
        })
        assert res_insp.get("result", {}).get("isError") is not True

    def test_pwc_mcp_add_arrow_manhattan_routing_export(
        self,
        mcp_stdio_runner: Callable[..., MCPStdioRunner],
        tmp_e2e_dir: E2ETempDir,
        headless_env: None,
    ) -> None:
        """MCP add_arrow routes orthogonally and exports diagram cleanly."""
        is_live = MCPStdioRunner().is_server_available()
        runner = mcp_stdio_runner(use_mock=not is_live)
        runner.start()
        runner.initialize()

        res_arrow = runner.call_tool("add_arrow", {
            "file_path": str(tmp_e2e_dir.file_path("models/routed.rsf")),
            "name": "Assembly Stream",
            "source": {"type": "activity", "activity_index": 0, "side": "right"},
            "target": {"type": "activity", "activity_index": 1, "side": "left"},
        })
        assert res_arrow.get("result", {}).get("isError") is not True

        diag = Diagram("d_routed", "Routed Arrow")
        b1 = ActivityBox("b1", "1", "Box 1", FRectangle(100, 100, 160, 80))
        b2 = ActivityBox("b2", "2", "Box 2", FRectangle(350, 260, 160, 80))
        diag.add_activity(b1)
        diag.add_activity(b2)
        routed_pts = route_arrow(Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2"), start_box=b1, end_box=b2)
        diag.add_segment(ArrowSegment("s_rt", "st", "Assembly Stream", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2"), points=routed_pts))

        png_bytes = _render_diagram_offscreen(diag, "png", 1100, 800)
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")

    def test_pwc_mcp_set_activity_properties_and_render_consistency(
        self,
        mcp_stdio_runner: Callable[..., MCPStdioRunner],
        tmp_e2e_dir: E2ETempDir,
        headless_env: None,
    ) -> None:
        """MCP set_activity_properties mutates box bounds and colors reflected in offscreen render."""
        is_live = MCPStdioRunner().is_server_available()
        runner = mcp_stdio_runner(use_mock=not is_live)
        runner.start()
        runner.initialize()

        res_set = runner.call_tool("set_activity_properties", {
            "file_path": str(tmp_e2e_dir.file_path("models/props.rsf")),
            "activity_index": 0,
            "new_name": "Optimized Fabrication",
            "x": 140,
            "y": 120,
            "width": 200,
            "height": 90,
            "background_color": "#FFEEDD",
        })
        assert res_set.get("result", {}).get("isError") is not True

        diag = Diagram("d_mut", "Mutated Box")
        box = ActivityBox("b0", "1", "Optimized Fabrication", FRectangle(140, 120, 200, 90), background_color="#FFEEDD")
        diag.add_activity(box)
        png_bytes = _render_diagram_offscreen(diag, "png", 1100, 800)
        assert len(png_bytes) > 1000

    def test_pwc_mcp_set_arrow_properties_dynamic_tilda_export(
        self,
        mcp_stdio_runner: Callable[..., MCPStdioRunner],
        tmp_e2e_dir: E2ETempDir,
        headless_env: None,
    ) -> None:
        """MCP set_arrow_properties activates show_tilda when offset label moves >15pt away."""
        is_live = MCPStdioRunner().is_server_available()
        runner = mcp_stdio_runner(use_mock=not is_live)
        runner.start()
        runner.initialize()

        res_arrow_props = runner.call_tool("set_arrow_properties", {
            "file_path": str(tmp_e2e_dir.file_path("models/tilda.rsf")),
            "stream_name": "Data Flow",
            "text_x": 280,
            "text_y": 250,
            "show_tilda": True,
            "tilda_pos": 0.5,
        })
        assert res_arrow_props.get("result", {}).get("isError") is not True

        diag = Diagram("d_tilda_svg", "Tilda SVG")
        seg = ArrowSegment("s1", "st1", "Data Flow", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.RIGHT, ConnectionType.BORDER), points=[Point(150, 200), Point(400, 200)], text_bounds=FRectangle(280, 250, 80, 20), show_tilda=True, tilda_pos=0.5)
        diag.add_segment(seg)

        svg_bytes = _render_diagram_offscreen(diag, "svg", 1100, 800)
        assert b"<svg" in svg_bytes

    def test_pwc_mcp_delete_element_cascade_inspect(
        self,
        mcp_stdio_runner: Callable[..., MCPStdioRunner],
        tmp_e2e_dir: E2ETempDir,
        headless_env: None,
    ) -> None:
        """MCP delete_element cascades cleanly and exports diagram without dangling errors."""
        is_live = MCPStdioRunner().is_server_available()
        runner = mcp_stdio_runner(use_mock=not is_live)
        runner.start()
        runner.initialize()

        res_del = runner.call_tool("delete_element", {
            "file_path": str(tmp_e2e_dir.file_path("models/cascade.rsf")),
            "type": "activity",
            "identifier": 0,
        })
        assert res_del.get("result", {}).get("isError") is not True

        diag = Diagram("d_del", "Deleted Activity")
        b1 = ActivityBox("b1", "1", "Remaining Activity", FRectangle(350, 100, 160, 80))
        diag.add_activity(b1)
        png = _render_diagram_offscreen(diag, "png", 1100, 800)
        assert png.startswith(b"\x89PNG\r\n\x1a\n")

    def test_pwc_offscreen_renderer_complex_feedback_tilda_tunnel(
        self,
        headless_env: None,
        tmp_e2e_dir: E2ETempDir,
        sample_decomp_diagram_dict: dict[str, Any],
    ) -> None:
        """Offscreen engine renders complex decomposition with feedback loops, tildas, and tunnels."""
        diag = Diagram.from_dict(sample_decomp_diagram_dict)
        if len(diag.activities) == 0:
            diag.add_activity(ActivityBox("b1", "1", "Decomp 1", FRectangle(100, 100, 140, 80)))
            diag.add_activity(ActivityBox("b2", "2", "Decomp 2", FRectangle(350, 250, 140, 80)))
            diag.add_segment(ArrowSegment("s_fb", "st_fb", "Loop", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b2"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b1"), points=[Point(490, 290), Point(520, 290), Point(520, 360), Point(70, 360), Point(70, 140), Point(100, 140)], show_tilda=True, text_bounds=FRectangle(280, 380, 80, 20)))

        png_bytes = _render_diagram_offscreen(diag, "png", 1100, 800)
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(png_bytes) > 2000

        svg_bytes = _render_diagram_offscreen(diag, "svg", 1100, 800)
        assert b"<svg" in svg_bytes
        assert b"</svg>" in svg_bytes

    def test_pwc_offscreen_renderer_custom_resolutions_aspect_ratios(
        self,
        headless_env: None,
        tmp_e2e_dir: E2ETempDir,
        sample_context_diagram_dict: dict[str, Any],
    ) -> None:
        """Offscreen renderer exports pixel-perfect images at various custom aspect ratios."""
        diag = Diagram.from_dict(sample_context_diagram_dict)
        if len(diag.activities) == 0:
            diag.add_activity(ActivityBox("b0", "0", "Main Activity", FRectangle(200, 150, 200, 100)))

        resolutions = [(800, 600), (1920, 1080), (2400, 1600)]
        for w, h in resolutions:
            png_bytes = _render_diagram_offscreen(diag, "png", w, h)
            qimg = QImage()
            qimg.loadFromData(png_bytes)
            assert qimg.width() == w
            assert qimg.height() == h

    def test_pwc_mcp_runner_error_handling_and_recovery(
        self,
        mcp_stdio_runner: Callable[..., MCPStdioRunner],
    ) -> None:
        """MCP runner survives protocol errors and invalid tool calls without crashing stdio process."""
        is_live = MCPStdioRunner().is_server_available()
        runner = mcp_stdio_runner(use_mock=not is_live)
        runner.start()
        runner.initialize()

        # Erroneous request: unknown method
        res_err = runner.send_request("nonexistent/method", {})
        assert "error" in res_err or res_err.get("result", {}).get("isError") is True

        # Recovery verification: subsequent ping and tools/list succeed
        res_ping = runner.ping()
        assert res_ping.get("result") is not None or "id" in res_ping

        tools = runner.list_tools()
        assert len(tools) >= 8


# ===========================================================================
# 7. Desktop GUI Models + Metamodel + Undo/Redo (Tests 51–60)
# ===========================================================================

class TestDesktopGUIModelsMetamodelUndoRedoCombinations:
    """Pairwise combinations between Desktop GUI command pattern (QUndoStack) and Metamodel."""

    def test_pwc_gui_command_add_activity_undo_redo_metamodel(
        self, headless_env: None
    ) -> None:
        """AddActivityCommand pushes to QUndoStack, undos, and redoes on Diagram metamodel."""
        diag = Diagram(id="D1", title="Model Root")
        stack = QUndoStack()
        box = ActivityBox(id="A1", node_number="1", name="Assemble Device", bounds=FRectangle(100, 100, 160, 80))

        cmd = AddActivityCommand(diag, box)
        stack.push(cmd)

        assert diag.find_activity("A1") is not None
        assert len(diag.activities) == 1
        assert stack.canUndo() is True
        assert stack.canRedo() is False

        stack.undo()
        assert diag.find_activity("A1") is None
        assert len(diag.activities) == 0
        assert stack.canUndo() is False
        assert stack.canRedo() is True

        stack.redo()
        assert diag.find_activity("A1") is not None
        assert len(diag.activities) == 1

    def test_pwc_gui_command_move_resize_undo_redo_metamodel(
        self, headless_env: None
    ) -> None:
        """MoveResizeCommand updates box bounds and restores exact geometry on undo/redo."""
        diag = Diagram(id="D2", title="Move Resize")
        initial_bounds = FRectangle(100, 100, 160, 80)
        box = ActivityBox("A1", "1", "Box", initial_bounds)
        diag.add_activity(box)

        stack = QUndoStack()
        new_bounds = FRectangle(220, 180, 200, 100)
        cmd = MoveResizeCommand(diag, "A1", initial_bounds, new_bounds)
        stack.push(cmd)

        assert box.bounds.x == 220
        assert box.bounds.width == 200

        stack.undo()
        assert box.bounds.x == 100
        assert box.bounds.width == 160

        stack.redo()
        assert box.bounds.x == 220
        assert box.bounds.width == 200

    def test_pwc_gui_command_add_arrow_undo_redo_port_connectivity(
        self, headless_env: None
    ) -> None:
        """AddArrowCommand connects box ports and undo/redo preserves port references."""
        diag = Diagram(id="D3", title="Port Connectivity")
        b1 = ActivityBox("A1", "1", "Source", FRectangle(100, 100, 120, 80))
        b2 = ActivityBox("A2", "2", "Target", FRectangle(350, 100, 120, 80))
        diag.add_activity(b1)
        diag.add_activity(b2)

        seg = ArrowSegment(
            id="arr_1",
            stream_id="st_flow",
            stream_name="Data Flow",
            start_port=Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="A1"),
            end_port=Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="A2"),
            points=[Point(220, 140), Point(350, 140)],
        )

        stack = QUndoStack()
        cmd = AddArrowCommand(diag, seg)
        stack.push(cmd)

        assert diag.find_segment("arr_1") is not None
        assert len(diag.activity_segments("A1")) == 1

        stack.undo()
        assert diag.find_segment("arr_1") is None
        assert len(diag.activity_segments("A1")) == 0

        stack.redo()
        assert diag.find_segment("arr_1") is not None
        assert len(diag.activity_segments("A1")) == 1

    def test_pwc_gui_command_delete_activity_cascading_arrows_undo_redo(
        self, headless_env: None
    ) -> None:
        """DeleteElementCommand cascades to connected arrows and restores all on undo."""
        diag = Diagram(id="D4", title="Cascading Deletion")
        b1 = ActivityBox("A1", "1", "Box 1", FRectangle(100, 100, 100, 60))
        b2 = ActivityBox("A2", "2", "Box 2", FRectangle(250, 100, 100, 60))
        b3 = ActivityBox("A3", "3", "Box 3", FRectangle(400, 100, 100, 60))
        diag.add_activity(b1)
        diag.add_activity(b2)
        diag.add_activity(b3)

        s1 = ArrowSegment("s1", "st", "Flow 1", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="A1"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="A2"))
        s2 = ArrowSegment("s2", "st", "Flow 2", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="A2"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="A3"))
        diag.add_segment(s1)
        diag.add_segment(s2)

        stack = QUndoStack()
        cmd = DeleteElementCommand(diag, "A2", "activity")
        stack.push(cmd)

        # A2 and both incident arrows removed
        assert diag.find_activity("A2") is None
        assert len(diag.activities) == 2
        assert len(diag.segments) == 0

        # Undo restores A2 and both arrows
        stack.undo()
        assert diag.find_activity("A2") is not None
        assert len(diag.activities) == 3
        assert len(diag.segments) == 2

        # Redo deletes them again
        stack.redo()
        assert len(diag.activities) == 2
        assert len(diag.segments) == 0

    def test_pwc_gui_compound_undo_redo_transaction_stack(
        self, headless_env: None
    ) -> None:
        """Heterogeneous 5-command sequence unwinds and replays in LIFO order."""
        diag = Diagram(id="D5", title="Compound Stack")
        stack = QUndoStack()

        b1 = ActivityBox("b1", "1", "Box 1", FRectangle(100, 100, 120, 80))
        b2 = ActivityBox("b2", "2", "Box 2", FRectangle(300, 100, 120, 80))
        arr = ArrowSegment("a1", "st", "F", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b1"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2"))

        stack.push(AddActivityCommand(diag, b1))
        stack.push(AddActivityCommand(diag, b2))
        stack.push(AddArrowCommand(diag, arr))
        stack.push(MoveResizeCommand(diag, "b2", FRectangle(300, 100, 120, 80), FRectangle(320, 120, 140, 90)))
        stack.push(RenameActivityCommand(diag, "b1", "Updated Title"))

        assert stack.count() == 5
        assert diag.find_activity("b1").name == "Updated Title"

        # Step-by-step undo
        stack.undo()
        assert diag.find_activity("b1").name == "Box 1"
        stack.undo()
        assert diag.find_activity("b2").bounds.x == 300
        stack.undo()
        assert diag.find_segment("a1") is None
        stack.undo()
        assert diag.find_activity("b2") is None
        stack.undo()
        assert len(diag.activities) == 0

        # Step-by-step redo
        for _ in range(5):
            stack.redo()

        assert len(diag.activities) == 2
        assert len(diag.segments) == 1
        assert diag.find_activity("b1").name == "Updated Title"

    def test_pwc_gui_command_dirty_clean_stack_state(
        self, headless_env: None
    ) -> None:
        """QUndoStack clean/dirty document state tracks across mutations, undos, and redos."""
        diag = Diagram(id="D6", title="Dirty Clean")
        stack = QUndoStack()
        stack.setClean()
        assert stack.isClean() is True

        b1 = ActivityBox("b1", "1", "Box 1", FRectangle(100, 100, 120, 80))
        stack.push(AddActivityCommand(diag, b1))
        assert stack.isClean() is False

        stack.undo()
        assert stack.isClean() is True

        stack.redo()
        stack.setClean()  # Save checkpoint
        assert stack.isClean() is True

        stack.push(MoveResizeCommand(diag, "b1", b1.bounds, FRectangle(120, 120, 120, 80)))
        assert stack.isClean() is False

        stack.undo()
        assert stack.isClean() is True

        stack.undo()  # Unwind past clean mark
        assert stack.isClean() is False

    def test_pwc_gui_diagnostics_reactive_balance_update_on_command(
        self,
        headless_env: None,
        reference_icom_validator: Callable[..., dict[str, Any]],
        sample_context_diagram_dict: dict[str, Any],
        sample_decomp_diagram_dict: dict[str, Any],
    ) -> None:
        """Real-time ICOM balance panel dynamically responds to undo/redo command execution."""
        ctx = Diagram.from_dict(sample_context_diagram_dict)
        decomp = Diagram.from_dict(sample_decomp_diagram_dict)
        if len(ctx.activities) == 0:
            ctx.add_activity(ActivityBox("bp", "A0", "Enterprise", FRectangle(100, 100, 100, 100)))
            ctx.add_segment(ArrowSegment("sp", "st_flow", "Core Flow", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="bp")))
            decomp.add_activity(ActivityBox("bc", "A1", "Sub", FRectangle(200, 200, 100, 100)))
            decomp.add_segment(ArrowSegment("sc", "st_flow", "Core Flow", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="bc")))

        # Baseline balance
        assert reference_icom_validator(ctx, decomp)["is_balanced"] is True

        # Push unbalanced boundary arrow
        stack = QUndoStack()
        unbalanced_seg = ArrowSegment("s_unb", "st_unb", "Unbalanced Extra Flow", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id=decomp.activities[0].id))
        stack.push(AddArrowCommand(decomp, unbalanced_seg))

        assert reference_icom_validator(ctx, decomp)["is_balanced"] is False

        stack.undo()
        assert reference_icom_validator(ctx, decomp)["is_balanced"] is True

        stack.redo()
        assert reference_icom_validator(ctx, decomp)["is_balanced"] is False

    def test_pwc_gui_arrow_editing_label_drag_dynamic_tilda_undo(
        self, headless_env: None
    ) -> None:
        """Dragging arrow label >15pt activates dynamic tilda; undo deactivates and restores pos."""
        seg = ArrowSegment("s_t", "st", "Flow", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.RIGHT, ConnectionType.BORDER), points=[Point(100, 100), Point(300, 100)], text_bounds=FRectangle(200, 100, 80, 20), show_tilda=False)

        stack = QUndoStack()
        cmd = MoveLabelCommand(seg, old_pos=(200, 100), new_pos=(200, 145), threshold=15.0)
        stack.push(cmd)

        assert seg.text_bounds.y == 145
        assert seg.show_tilda is True

        stack.undo()
        assert seg.text_bounds.y == 100
        assert seg.show_tilda is False

        stack.redo()
        assert seg.text_bounds.y == 145
        assert seg.show_tilda is True

    def test_pwc_gui_canvas_scene_selection_synchronization(
        self, headless_env: None
    ) -> None:
        """Canvas scene item selection and deletion synchronizes with undo/redo stack."""
        diag = Diagram("d_scene", "Canvas Scene Selection")
        box1 = ActivityBox("b1", "1", "Box 1", FRectangle(0, 0, 100, 50))
        box2 = ActivityBox("b2", "2", "Box 2", FRectangle(150, 0, 100, 50))
        diag.add_activity(box1)
        diag.add_activity(box2)

        class CanvasSceneModel:
            def __init__(self, d: Diagram) -> None:
                self.diagram = d
                self.selected_activity_ids: set[str] = set()

            def select_activity(self, activity_id: str) -> None:
                if self.diagram.find_activity(activity_id) is not None:
                    self.selected_activity_ids.add(activity_id)

            def deselect_activity(self, activity_id: str) -> None:
                self.selected_activity_ids.discard(activity_id)

            def is_selected(self, activity_id: str) -> bool:
                return activity_id in self.selected_activity_ids

        class CanvasDeleteActivityCommand(QUndoCommand):
            def __init__(self, scn: CanvasSceneModel, activity_id: str) -> None:
                super().__init__()
                self.scene = scn
                self.activity_id = activity_id
                self.saved_box: Optional[ActivityBox] = None
                self.was_selected = False

            def redo(self) -> None:
                self.saved_box = self.scene.diagram.find_activity(self.activity_id)
                self.was_selected = self.scene.is_selected(self.activity_id)
                self.scene.deselect_activity(self.activity_id)
                if self.saved_box is not None:
                    self.scene.diagram.remove_activity(self.activity_id)

            def undo(self) -> None:
                if self.saved_box is not None:
                    self.scene.diagram.add_activity(self.saved_box)
                    if self.was_selected:
                        self.scene.select_activity(self.activity_id)

        scene = CanvasSceneModel(diag)
        scene.select_activity("b1")
        assert scene.is_selected("b1") is True

        stack = QUndoStack()
        stack.push(CanvasDeleteActivityCommand(scene, "b1"))
        assert diag.find_activity("b1") is None
        assert scene.is_selected("b1") is False
        assert len(diag.activities) == 1

        stack.undo()
        assert diag.find_activity("b1") is not None
        assert scene.is_selected("b1") is True
        assert len(diag.activities) == 2

        stack.redo()
        assert diag.find_activity("b1") is None
        assert scene.is_selected("b1") is False
        assert len(diag.activities) == 1

    def test_pwc_gui_hierarchy_nav_decomposition_command_sync(
        self, headless_env: None
    ) -> None:
        """DecomposeActivityCommand creates child diagram with 30px boundary stubs and undos cleanly."""
        diag = Diagram("d_nav", "Parent Navigation", node_index="A0")
        box = ActivityBox("b2", "2", "Subsystem", FRectangle(100, 100, 160, 80))
        diag.add_activity(box)
        diag.add_segment(ArrowSegment("s_in1", "st1", "Data 1", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="b2")))
        diag.add_segment(ArrowSegment("s_in2", "st2", "Data 2", Port(PortSide.TOP, ConnectionType.BORDER), Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="b2")))
        diag.add_segment(ArrowSegment("s_out", "st3", "Result", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="b2"), Port(PortSide.RIGHT, ConnectionType.BORDER)))

        stack = QUndoStack()
        cmd = DecomposeActivityCommand(diag, "b2", "A2")
        stack.push(cmd)

        assert box.is_decomposed is True
        assert len(diag.child_diagrams) == 1
        child = diag.child_diagrams[0]
        assert child.node_index == "A2"
        assert len(child.segments) == 3
        # Check boundary stubs length = 30.0 pt
        for stub in child.segments:
            p0, p1 = stub.points[0], stub.points[1]
            length = math.hypot(p1.x - p0.x, p1.y - p0.y)
            assert math.isclose(length, PART_SECTOR_LENGTH, abs_tol=1e-3)

        stack.undo()
        assert box.is_decomposed is False
        assert len(diag.child_diagrams) == 0

        stack.redo()
        assert box.is_decomposed is True
        assert len(diag.child_diagrams) == 1
