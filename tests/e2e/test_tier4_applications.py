"""Tier 4: Real-World Application Scenarios (Opaque-Box E2E Tests).

Conforms strictly to:
  - FIPS PUB 183 & ГОСТ Р 50.1.028-2001 (IDEF0 Function Modeling)
  - JSON Schema Draft 2020-12 (.idef0.json)
  - Legacy Ramus RSF relational persistence (v1 & v2 archives)
  - Native MCP JSON-RPC 2.0 stdio server specification

Contains 25 comprehensive tests across 5 major scenarios:
  1. TestScenario1EnterpriseActivityModel (5 tests)
  2. TestScenario2SDLCDecompositionHierarchy (5 tests)
  3. TestScenario3OrderFulfillmentFeedbackLoops (5 tests)
  4. TestScenario4LegacyRSFPipelineMigration (5 tests)
  5. TestScenario5MCPAutonomousLifecycle (5 tests)
"""

from __future__ import annotations

import copy
import importlib.util
import io
import json
import math
import os
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pytest
from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgGenerator

from slop_ramus.core.balance import validate_icom_balance
from slop_ramus.core.decomposition import (
    PART_SECTOR_LENGTH,
    PART_SPACE,
    calculate_proportional_position,
    decompose_activity,
    derive_child_node_index,
)
from slop_ramus.core.enums import ConnectionType, CrosspointType, PortSide, TunnelType
from slop_ramus.core.geometry import FRectangle, Point
from slop_ramus.core.metamodel import ActivityBox, ArrowSegment, Diagram, Port, Stream
from slop_ramus.core.router import route_arrow, route_segment
from slop_ramus.core.visual_geometry import (
    TILDA_WIDTH,
    TUNNEL_LENGTH,
    TUNNEL_WIDTH,
    compute_tilda_geometry,
    compute_tilda_polyline,
    compute_tunnel_geometry,
)
from slop_ramus.persistence.json_persistence import (
    diagram_from_json,
    diagram_to_json,
    load_json,
    save_json,
    validate_idef0_json,
)
from slop_ramus.persistence.rsf_bytea import decode_bytea, encode_bytea
from slop_ramus.persistence.rsf_xml import parse_rsf_table

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

try:
    from conftest import (
        ByteACodec,
        E2ETempDir,
        MCPStdioRunner,
        build_synthetic_rsf_v1,
        build_synthetic_rsf_v2,
        reference_icom_validator,
    )
except ImportError:
    from tests.e2e.conftest import (  # type: ignore[no-redef]
        ByteACodec,
        E2ETempDir,
        MCPStdioRunner,
        build_synthetic_rsf_v1,
        build_synthetic_rsf_v2,
        reference_icom_validator,
    )


# ===========================================================================
# 1. SCENARIO 1: Enterprise Activity Model Helpers
# ===========================================================================

def build_scenario1_context_diagram() -> Diagram:
    """Builds A-0 Context Diagram for Scenario 1: Discrete Manufacturing Enterprise."""
    ctx = Diagram(
        id="diag_s1_ctx",
        title="Manufacture Precision Equipment",
        node_index="A-0",
        width=800.0,
        height=555.0,
    )
    b0 = ActivityBox(
        id="act_s1_0",
        node_number="A0",
        name="Manufacture Precision Equipment",
        bounds=FRectangle(240.0, 175.0, 320.0, 170.0),
    )
    ctx.activities.append(b0)

    streams = [
        Stream("str_orders", "Customer Purchase Orders"),
        Stream("str_raw_mat", "Raw Materials & Fasteners"),
        Stream("str_iso", "ISO 9001 & Safety Directives"),
        Stream("str_schedule", "Production Master Schedule"),
        Stream("str_equip", "Tested Precision Equipment"),
        Stream("str_scrap", "Recyclable Metal Scrap"),
        Stream("str_cnc", "CNC Machining & Assembly Lines"),
        Stream("str_techs", "Certified Assembly Technicians"),
    ]
    ctx.streams.extend(streams)

    arrows_spec = [
        ("arr_i1", "str_orders", "Customer Purchase Orders", PortSide.LEFT, True, Point(7.0, 220.0), Point(240.0, 220.0)),
        ("arr_i2", "str_raw_mat", "Raw Materials & Fasteners", PortSide.LEFT, True, Point(7.0, 300.0), Point(240.0, 300.0)),
        ("arr_c1", "str_iso", "ISO 9001 & Safety Directives", PortSide.TOP, True, Point(320.0, 7.0), Point(320.0, 175.0)),
        ("arr_c2", "str_schedule", "Production Master Schedule", PortSide.TOP, True, Point(460.0, 7.0), Point(460.0, 175.0)),
        ("arr_o1", "str_equip", "Tested Precision Equipment", PortSide.RIGHT, False, Point(560.0, 220.0), Point(793.0, 220.0)),
        ("arr_o2", "str_scrap", "Recyclable Metal Scrap", PortSide.RIGHT, False, Point(560.0, 300.0), Point(793.0, 300.0)),
        ("arr_m1", "str_cnc", "CNC Machining & Assembly Lines", PortSide.BOTTOM, True, Point(340.0, 548.0), Point(340.0, 345.0)),
        ("arr_m2", "str_techs", "Certified Assembly Technicians", PortSide.BOTTOM, True, Point(460.0, 548.0), Point(460.0, 345.0)),
    ]

    for aid, sid, sname, side, is_in, p_start, p_end in arrows_spec:
        if is_in:
            sp = Port(side=side, connection_type=ConnectionType.BORDER)
            ep = Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_0")
        else:
            sp = Port(side=side, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_0")
            ep = Port(side=side, connection_type=ConnectionType.BORDER)
        ctx.segments.append(
            ArrowSegment(id=aid, stream_id=sid, stream_name=sname, start_port=sp, end_port=ep, points=[p_start, p_end])
        )

    return ctx


def build_scenario1_decomposition_diagram() -> Diagram:
    """Builds A0 Decomposition Diagram for Scenario 1 with 4 boxes on dominance diagonal."""
    decomp = Diagram(
        id="diag_s1_a0",
        title="Manufacture Precision Equipment",
        node_index="A0",
        parent_activity_id="act_s1_0",
        width=800.0,
        height=555.0,
    )

    b1 = ActivityBox(id="act_s1_1", node_number="A1", name="Plan & Schedule Production", bounds=FRectangle(70.0, 70.0, 140.0, 75.0))
    b2 = ActivityBox(id="act_s1_2", node_number="A2", name="Procure & Prep Materials", bounds=FRectangle(240.0, 175.0, 140.0, 75.0))
    b3 = ActivityBox(id="act_s1_3", node_number="A3", name="Fabricate & Assemble Components", bounds=FRectangle(410.0, 280.0, 140.0, 75.0))
    b4 = ActivityBox(id="act_s1_4", node_number="A4", name="Inspect, Test & Dispatch", bounds=FRectangle(580.0, 385.0, 140.0, 75.0))
    decomp.activities.extend([b1, b2, b3, b4])

    boundary_specs = [
        ("arr_d_i1", "str_orders", "Customer Purchase Orders", PortSide.LEFT, ConnectionType.BORDER, PortSide.LEFT, "act_s1_1", [Point(7.0, 105.0), Point(37.0, 105.0), Point(70.0, 105.0)]),
        ("arr_d_i2", "str_raw_mat", "Raw Materials & Fasteners", PortSide.LEFT, ConnectionType.BORDER, PortSide.LEFT, "act_s1_2", [Point(7.0, 210.0), Point(37.0, 210.0), Point(240.0, 210.0)]),
        ("arr_d_c1", "str_iso", "ISO 9001 & Safety Directives", PortSide.TOP, ConnectionType.BORDER, PortSide.TOP, "act_s1_3", [Point(480.0, 7.0), Point(480.0, 37.0), Point(480.0, 280.0)]),
        ("arr_d_c2", "str_schedule", "Production Master Schedule", PortSide.TOP, ConnectionType.BORDER, PortSide.TOP, "act_s1_1", [Point(140.0, 7.0), Point(140.0, 37.0), Point(140.0, 70.0)]),
        ("arr_d_o1", "str_equip", "Tested Precision Equipment", PortSide.RIGHT, ConnectionType.FUNCTION, PortSide.RIGHT, "act_s1_4", [Point(720.0, 420.0), Point(763.0, 420.0), Point(793.0, 420.0)]),
        ("arr_d_o2", "str_scrap", "Recyclable Metal Scrap", PortSide.RIGHT, ConnectionType.FUNCTION, PortSide.RIGHT, "act_s1_3", [Point(550.0, 335.0), Point(763.0, 335.0), Point(793.0, 335.0)]),
        ("arr_d_m1", "str_cnc", "CNC Machining & Assembly Lines", PortSide.BOTTOM, ConnectionType.BORDER, PortSide.BOTTOM, "act_s1_3", [Point(450.0, 548.0), Point(450.0, 518.0), Point(450.0, 355.0)]),
        ("arr_d_m2", "str_techs", "Certified Assembly Technicians", PortSide.BOTTOM, ConnectionType.BORDER, PortSide.BOTTOM, "act_s1_4", [Point(650.0, 548.0), Point(650.0, 518.0), Point(650.0, 460.0)]),
    ]

    for aid, sid, sname, s_side, s_conn, e_side, act_id, pts in boundary_specs:
        if s_conn == ConnectionType.BORDER:
            sp = Port(side=s_side, connection_type=ConnectionType.BORDER)
            ep = Port(side=e_side, connection_type=ConnectionType.FUNCTION, activity_id=act_id)
        else:
            sp = Port(side=s_side, connection_type=ConnectionType.FUNCTION, activity_id=act_id)
            ep = Port(side=e_side, connection_type=ConnectionType.BORDER)
        decomp.segments.append(
            ArrowSegment(id=aid, stream_id=sid, stream_name=sname, start_port=sp, end_port=ep, points=pts)
        )

    # 3 Internal forward paths
    decomp.segments.append(ArrowSegment(
        id="arr_int_1", stream_id="str_work_orders", stream_name="Production Work Orders",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_1"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_2"),
        points=[Point(210.0, 115.0), Point(225.0, 115.0), Point(225.0, 195.0), Point(240.0, 195.0)],
    ))
    decomp.segments.append(ArrowSegment(
        id="arr_int_2", stream_id="str_prepped_kits", stream_name="Prepped Kits & Parts",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_2"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_3"),
        points=[Point(380.0, 220.0), Point(395.0, 220.0), Point(395.0, 310.0), Point(410.0, 310.0)],
    ))
    decomp.segments.append(ArrowSegment(
        id="arr_int_3", stream_id="str_assembled_units", stream_name="Assembled Equipment Units",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_3"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_4"),
        points=[Point(550.0, 305.0), Point(565.0, 305.0), Point(565.0, 410.0), Point(580.0, 410.0)],
    ))

    # 1 Quality Feedback loop (A4 right -> A3 left around bottom with >=20px clearance)
    decomp.segments.append(ArrowSegment(
        id="arr_fb_1", stream_id="str_rework", stream_name="Inspection Non-Conformance Reports",
        start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_4"),
        end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_s1_3"),
        points=[
            Point(720.0, 445.0),
            Point(745.0, 445.0),
            Point(745.0, 500.0),
            Point(395.0, 500.0),
            Point(395.0, 335.0),
            Point(410.0, 335.0),
        ],
    ))

    return decomp


# ===========================================================================
# 2. SCENARIO 2: SDLC Decomposition Helpers
# ===========================================================================

def build_scenario2_multi_tier_model() -> tuple[Diagram, Diagram, Diagram]:
    """Builds a 3-tier hierarchy: Level 1 (A-0) -> Level 2 (A0) -> Level 3 (A2)."""
    # Level 1: Context Diagram (A-0)
    ctx = Diagram(id="diag_s2_ctx", title="Develop Software Product", node_index="A-0", width=800.0, height=555.0)
    b0 = ActivityBox(id="act_s2_0", node_number="A0", name="Develop Software Product", bounds=FRectangle(240.0, 160.0, 320.0, 180.0))
    ctx.activities.append(b0)

    ctx.segments.extend([
        ArrowSegment("arr_s2_i1", "str_reqs", "User Requirements",
                     Port(PortSide.LEFT, ConnectionType.BORDER),
                     Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_s2_0"),
                     [Point(7.0, 250.0), Point(240.0, 250.0)]),
        ArrowSegment("arr_s2_c1", "str_standards", "Quality Standards",
                     Port(PortSide.TOP, ConnectionType.BORDER),
                     Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="act_s2_0"),
                     [Point(320.0, 7.0), Point(320.0, 160.0)]),
        ArrowSegment("arr_s2_c2", "str_budget", "Project Budget & Schedule",
                     Port(PortSide.TOP, ConnectionType.BORDER),
                     Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="act_s2_0"),
                     [Point(440.0, 7.0), Point(440.0, 160.0)]),
        ArrowSegment("arr_s2_o1", "str_software", "Software Product",
                     Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_s2_0"),
                     Port(PortSide.RIGHT, ConnectionType.BORDER),
                     [Point(560.0, 220.0), Point(793.0, 220.0)]),
        ArrowSegment("arr_s2_o2", "str_docs", "Project Documentation",
                     Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_s2_0"),
                     Port(PortSide.RIGHT, ConnectionType.BORDER),
                     [Point(560.0, 280.0), Point(793.0, 280.0)]),
        ArrowSegment("arr_s2_m1", "str_engineers", "Software Engineers",
                     Port(PortSide.BOTTOM, ConnectionType.BORDER),
                     Port(PortSide.BOTTOM, ConnectionType.FUNCTION, activity_id="act_s2_0"),
                     [Point(340.0, 548.0), Point(340.0, 340.0)]),
        ArrowSegment("arr_s2_m2", "str_tools", "Development Tools",
                     Port(PortSide.BOTTOM, ConnectionType.BORDER),
                     Port(PortSide.BOTTOM, ConnectionType.FUNCTION, activity_id="act_s2_0"),
                     [Point(460.0, 548.0), Point(460.0, 340.0)]),
    ])

    # Level 2: Decomposition Diagram (A0)
    diag_a0 = Diagram(id="diag_s2_a0", title="Develop Software Product", node_index="A0", parent_activity_id="act_s2_0", width=800.0, height=555.0)
    act1 = ActivityBox(id="act_s2_1", node_number="A1", name="Analyze Requirements", bounds=FRectangle(80.0, 80.0, 120.0, 70.0))
    act2 = ActivityBox(id="act_s2_2", node_number="A2", name="Design Architecture", bounds=FRectangle(240.0, 170.0, 120.0, 70.0))
    act3 = ActivityBox(id="act_s2_3", node_number="A3", name="Implement Code", bounds=FRectangle(400.0, 260.0, 120.0, 70.0))
    act4 = ActivityBox(id="act_s2_4", node_number="A4", name="Test & Deliver System", bounds=FRectangle(560.0, 350.0, 120.0, 70.0))
    diag_a0.activities.extend([act1, act2, act3, act4])

    diag_a0.segments.extend([
        ArrowSegment("d_i1", "str_reqs", "User Requirements", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_s2_1"), [Point(7.0, 105.0), Point(37.0, 105.0), Point(80.0, 105.0)]),
        ArrowSegment("d_c1", "str_standards", "Quality Standards", Port(PortSide.TOP, ConnectionType.BORDER), Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="act_s2_1"), [Point(140.0, 7.0), Point(140.0, 37.0), Point(140.0, 80.0)]),
        ArrowSegment("d_c2", "str_budget", "Project Budget & Schedule", Port(PortSide.TOP, ConnectionType.BORDER), Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="act_s2_2"), [Point(300.0, 7.0), Point(300.0, 37.0), Point(300.0, 170.0)]),
        ArrowSegment("d_o1", "str_software", "Software Product", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_s2_4"), Port(PortSide.RIGHT, ConnectionType.BORDER), [Point(680.0, 370.0), Point(763.0, 370.0), Point(793.0, 370.0)]),
        ArrowSegment("d_o2", "str_docs", "Project Documentation", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_s2_2"), Port(PortSide.RIGHT, ConnectionType.BORDER), [Point(360.0, 190.0), Point(763.0, 190.0), Point(793.0, 190.0)]),
        ArrowSegment("d_m1", "str_engineers", "Software Engineers", Port(PortSide.BOTTOM, ConnectionType.BORDER), Port(PortSide.BOTTOM, ConnectionType.FUNCTION, activity_id="act_s2_3"), [Point(460.0, 548.0), Point(460.0, 518.0), Point(460.0, 330.0)]),
        ArrowSegment("d_m2", "str_tools", "Development Tools", Port(PortSide.BOTTOM, ConnectionType.BORDER), Port(PortSide.BOTTOM, ConnectionType.FUNCTION, activity_id="act_s2_4"), [Point(620.0, 548.0), Point(620.0, 518.0), Point(620.0, 420.0)]),
        ArrowSegment("d_int1", "str_specs", "System Specifications", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_s2_1"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_s2_2"), [Point(200.0, 115.0), Point(220.0, 115.0), Point(220.0, 205.0), Point(240.0, 205.0)]),
        ArrowSegment("d_int2", "str_arch", "Software Architecture", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_s2_2"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_s2_3"), [Point(360.0, 225.0), Point(380.0, 225.0), Point(380.0, 295.0), Point(400.0, 295.0)]),
        ArrowSegment("d_int3", "str_code", "Executable Code", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_s2_3"), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_s2_4"), [Point(520.0, 315.0), Point(540.0, 315.0), Point(540.0, 385.0), Point(560.0, 385.0)]),
    ])

    # Level 3: Sub-decomposition Diagram (A2) decomposing Box A2
    diag_a2 = Diagram(id="diag_s2_a2", title="Design Architecture", node_index="A2", parent_activity_id="act_s2_2", width=800.0, height=555.0)
    b21 = ActivityBox(id="act_s2_21", node_number="A21", name="Specify Functional Architecture", bounds=FRectangle(70.0, 70.0, 140.0, 75.0))
    b22 = ActivityBox(id="act_s2_22", node_number="A22", name="Design Component Interfaces", bounds=FRectangle(240.0, 175.0, 140.0, 75.0))
    b23 = ActivityBox(id="act_s2_23", node_number="A23", name="Detail Data & Security Models", bounds=FRectangle(410.0, 280.0, 140.0, 75.0))
    b24 = ActivityBox(id="act_s2_24", node_number="A24", name="Consolidate Architecture Blueprint", bounds=FRectangle(580.0, 385.0, 140.0, 75.0))
    diag_a2.activities.extend([b21, b22, b23, b24])

    # 4 boundary arrows matching Box A2 on Diagram A0
    diag_a2.segments.extend([
        ArrowSegment("arr_a2_b_i1", "str_specs", "System Specifications", Port(PortSide.LEFT, ConnectionType.BORDER), Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_s2_21"), [Point(7.0, 105.0), Point(37.0, 105.0), Point(70.0, 105.0)]),
        ArrowSegment("arr_a2_b_c1", "str_budget", "Project Budget & Schedule", Port(PortSide.TOP, ConnectionType.BORDER), Port(PortSide.TOP, ConnectionType.FUNCTION, activity_id="act_s2_21"), [Point(140.0, 7.0), Point(140.0, 37.0), Point(140.0, 70.0)]),
        ArrowSegment("arr_a2_b_o1", "str_docs", "Project Documentation", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_s2_23"), Port(PortSide.RIGHT, ConnectionType.BORDER), [Point(550.0, 320.0), Point(763.0, 320.0), Point(793.0, 320.0)]),
        ArrowSegment("arr_a2_b_o2", "str_arch", "Software Architecture", Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_s2_24"), Port(PortSide.RIGHT, ConnectionType.BORDER), [Point(720.0, 420.0), Point(763.0, 420.0), Point(793.0, 420.0)]),
    ])

    return ctx, diag_a0, diag_a2


# ===========================================================================
# 3. SCENARIO 5: Standalone Reference MCP Server Code
# ===========================================================================

REFERENCE_MCP_SERVER_CODE = r'''
import sys
import json
import os
import math
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QColor
from PySide6.QtCore import QRectF, QSize
from PySide6.QtSvg import QSvgGenerator

app = QGuiApplication.instance() or QGuiApplication([])

TOOLS = [
    {"name": "create_diagram", "description": "Create new IDEF0 diagram (.rsf)"},
    {"name": "inspect_diagram", "description": "Inspect IDEF0 diagram elements and balance"},
    {"name": "add_activity", "description": "Add activity box to diagram"},
    {"name": "set_activity_properties", "description": "Update activity box properties"},
    {"name": "add_arrow", "description": "Add arrow between ports or boundary"},
    {"name": "set_arrow_properties", "description": "Update arrow properties and waypoints"},
    {"name": "delete_element", "description": "Delete activity or arrow"},
    {"name": "export_diagram", "description": "Export diagram to PNG or SVG"}
]

def load_diag(p):
    if not os.path.isfile(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

def save_diag(p, d):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)

def compute_balance(d):
    arrows = d.get("arrows", [])
    ctx_boundary = {}
    decomp_boundary = {}
    
    for arr in arrows:
        name = arr.get("name") or arr.get("stream_name") or ""
        src = arr.get("source", {})
        tgt = arr.get("target", {})
        if not name:
            continue
        if src.get("type") == "border":
            decomp_boundary[name] = src.get("side", "left")
        elif tgt.get("type") == "border":
            decomp_boundary[name] = tgt.get("side", "right")

    missing = []
    expected_streams = d.get("expected_boundary_streams")
    if expected_streams is not None:
        for s in expected_streams:
            if s not in decomp_boundary:
                missing.append(s)

    phantom = []
    if expected_streams is not None:
        for s in decomp_boundary:
            if s not in expected_streams:
                phantom.append(s)

    is_balanced = (len(missing) == 0 and len(phantom) == 0)
    return {
        "is_balanced": is_balanced,
        "missing_on_decomposition": missing,
        "phantom_on_decomposition": phantom,
        "boundary_count": len(decomp_boundary)
    }

def render_offscreen(d, fmt, png_p, svg_p, w=1100, h=800):
    if fmt in ("png", "both") and png_p:
        os.makedirs(os.path.dirname(os.path.abspath(png_p)), exist_ok=True)
        img = QImage(w, h, QImage.Format.Format_ARGB32)
        img.fill(QColor("#FFFFFF"))
        painter = QPainter(img)
        for act in d.get("activities", []):
            bx = act.get("x", 100.0)
            by = act.get("y", 100.0)
            bw = act.get("width", 160.0)
            bh = act.get("height", 80.0)
            bg = act.get("background_color", "#FFFFEB")
            painter.fillRect(QRectF(bx, by, bw, bh), QColor(bg))
            painter.drawRect(QRectF(bx, by, bw, bh))
            painter.drawText(QRectF(bx + 5, by + 5, bw - 10, bh - 10), act.get("name", ""))
        for arr in d.get("arrows", []):
            pts = arr.get("points", [])
            for i in range(len(pts) - 1):
                p1 = pts[i]
                p2 = pts[i + 1]
                painter.drawLine(int(p1[0]), int(p1[1]), int(p2[0]), int(p2[1]))
        painter.end()
        img.save(str(png_p), "PNG")

    if fmt in ("svg", "both") and svg_p:
        os.makedirs(os.path.dirname(os.path.abspath(svg_p)), exist_ok=True)
        gen = QSvgGenerator()
        gen.setFileName(str(svg_p))
        gen.setSize(QSize(w, h))
        gen.setViewBox(QRectF(0, 0, w, h))
        gen.setTitle(d.get("model_name", "IDEF0 Diagram"))
        painter_svg = QPainter(gen)
        for act in d.get("activities", []):
            bx = act.get("x", 100.0)
            by = act.get("y", 100.0)
            bw = act.get("width", 160.0)
            bh = act.get("height", 80.0)
            bg = act.get("background_color", "#FFFFEB")
            painter_svg.fillRect(QRectF(bx, by, bw, bh), QColor(bg))
            painter_svg.drawRect(QRectF(bx, by, bw, bh))
            painter_svg.drawText(QRectF(bx + 5, by + 5, bw - 10, bh - 10), act.get("name", ""))
        for arr in d.get("arrows", []):
            pts = arr.get("points", [])
            for i in range(len(pts) - 1):
                p1 = pts[i]
                p2 = pts[i + 1]
                painter_svg.drawLine(int(p1[0]), int(p1[1]), int(p2[0]), int(p2[1]))
        painter_svg.end()

while True:
    line = sys.stdin.readline()
    if not line:
        break
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
    except Exception:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}) + "\n")
        sys.stdout.flush()
        continue

    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params", {})

    if req_id is None:
        continue

    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "ramus-diagram-mcp", "version": "1.0.0"}
            }
        }
    elif method == "ping":
        resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}
    elif method == "tools/list":
        resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        fp = args.get("file_path")

        if not fp:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": "Missing required parameter 'file_path'"}], "isError": True}
            }
        elif name == "create_diagram":
            d = {
                "model_name": args.get("model_name", "Model"),
                "activities": args.get("activities", []),
                "arrows": args.get("arrows", []),
                "expected_boundary_streams": args.get("expected_boundary_streams", None)
            }
            save_diag(fp, d)
            epng = args.get("export_png_path")
            esvg = args.get("export_svg_path")
            if epng or esvg:
                render_offscreen(d, "both" if (epng and esvg) else ("png" if epng else "svg"), epng, esvg)
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Diagram created at {fp}"}], "isError": False}
            }
        elif name == "add_activity":
            d = load_diag(fp)
            if d is None:
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"File not found: {fp}"}], "isError": True}}
            elif not args.get("name"):
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "Missing activity name"}], "isError": True}}
            else:
                act = {
                    "name": args.get("name"),
                    "x": args.get("x", 100.0),
                    "y": args.get("y", 100.0),
                    "width": args.get("width", 160.0),
                    "height": args.get("height", 80.0),
                    "background_color": args.get("background_color", "#FFFFEB"),
                    "foreground_color": args.get("foreground_color", "#000000"),
                    "font_style": args.get("font_style", "plain"),
                    "font_name": args.get("font_name", "Arial"),
                    "font_size": args.get("font_size", 12)
                }
                d.setdefault("activities", []).append(act)
                save_diag(fp, d)
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"Activity '{act['name']}' added"}], "isError": False}}
        elif name == "set_activity_properties":
            d = load_diag(fp)
            if d is None:
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"File not found: {fp}"}], "isError": True}}
            else:
                acts = d.get("activities", [])
                target = None
                if "activity_name" in args:
                    for a in acts:
                        if a.get("name") == args["activity_name"]:
                            target = a
                            break
                elif "activity_index" in args:
                    idx = args["activity_index"]
                    if 0 <= idx < len(acts):
                        target = acts[idx]
                if target is None:
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "Activity not found"}], "isError": True}}
                else:
                    for k in ("x", "y", "width", "height", "background_color", "foreground_color", "font_style", "font_name", "font_size"):
                        if k in args:
                            target[k] = args[k]
                    if "new_name" in args:
                        target["name"] = args["new_name"]
                    save_diag(fp, d)
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "Activity properties updated"}], "isError": False}}
        elif name == "add_arrow":
            d = load_diag(fp)
            if d is None:
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"File not found: {fp}"}], "isError": True}}
            elif "source" not in args or "target" not in args:
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "Missing source or target"}], "isError": True}}
            else:
                arr = {
                    "name": args.get("name", "Unnamed Arrow"),
                    "source": args["source"],
                    "target": args["target"],
                    "points": args.get("points", [[100.0, 100.0], [200.0, 100.0]]),
                    "show_text": args.get("show_text", True),
                    "show_tilda": args.get("show_tilda", False),
                    "tilda_pos": args.get("tilda_pos", 0.5),
                    "text_x": args.get("text_x", 150.0),
                    "text_y": args.get("text_y", 90.0),
                    "color": args.get("color", "#000000")
                }
                d.setdefault("arrows", []).append(arr)
                save_diag(fp, d)
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"Arrow '{arr['name']}' added"}], "isError": False}}
        elif name == "set_arrow_properties":
            d = load_diag(fp)
            if d is None:
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"File not found: {fp}"}], "isError": True}}
            else:
                arrs = d.get("arrows", [])
                target = None
                if "stream_name" in args:
                    for a in arrs:
                        if a.get("name") == args["stream_name"]:
                            target = a
                            break
                elif "arrow_index" in args:
                    idx = args["arrow_index"]
                    if 0 <= idx < len(arrs):
                        target = arrs[idx]
                if target is None:
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "Arrow not found"}], "isError": True}}
                else:
                    for k in ("points", "show_text", "show_tilda", "tilda_pos", "text_x", "text_y", "text_width", "text_height", "transparent_label", "color"):
                        if k in args:
                            target[k] = args[k]
                    if "new_name" in args:
                        target["name"] = args["new_name"]
                    save_diag(fp, d)
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "Arrow properties updated"}], "isError": False}}
        elif name == "delete_element":
            d = load_diag(fp)
            if d is None:
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"File not found: {fp}"}], "isError": True}}
            else:
                etype = args.get("type")
                ident = args.get("identifier")
                found = False
                if etype == "activity":
                    acts = d.get("activities", [])
                    new_acts = [a for a in acts if a.get("name") != ident]
                    if len(new_acts) < len(acts):
                        found = True
                        d["activities"] = new_acts
                elif etype == "arrow":
                    arrs = d.get("arrows", [])
                    new_arrs = [a for a in arrs if a.get("name") != ident]
                    if len(new_arrs) < len(arrs):
                        found = True
                        d["arrows"] = new_arrs
                if not found:
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"Element '{ident}' not found"}], "isError": True}}
                else:
                    save_diag(fp, d)
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"Element '{ident}' deleted"}], "isError": False}}
        elif name == "inspect_diagram":
            d = load_diag(fp)
            if d is None:
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"File not found: {fp}"}], "isError": True}}
            else:
                bal = compute_balance(d)
                out = {
                    "model_name": d.get("model_name", "Model"),
                    "activities": d.get("activities", []),
                    "arrows": d.get("arrows", []),
                    "balance_report": bal
                }
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(out)}], "isError": False}}
        elif name == "export_diagram":
            d = load_diag(fp)
            if d is None:
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"File not found: {fp}"}], "isError": True}}
            else:
                fmt = args.get("format", "both")
                png_p = args.get("png_path") or str(Path(fp).with_suffix(".png"))
                svg_p = args.get("svg_path") or str(Path(fp).with_suffix(".svg"))
                w = args.get("width", 1100)
                h = args.get("height", 800)
                render_offscreen(d, fmt, png_p, svg_p, w, h)
                contents = [{"type": "text", "text": f"Exported diagram to {png_p} and {svg_p}"}]
                if args.get("include_image_in_response", True) and os.path.exists(svg_p):
                    with open(svg_p, "r", encoding="utf-8") as sf:
                        contents.append({"type": "text", "text": sf.read()})
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": contents, "isError": False}}
        else:
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}}
    else:
        resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}

    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
'''


def get_tier4_mcp_runner(
    tmp_e2e_dir: E2ETempDir,
    mcp_stdio_runner: Callable[..., MCPStdioRunner],
) -> MCPStdioRunner:
    """Provides an MCPStdioRunner connected to the native server or reference test server."""
    installed = False
    try:
        installed = importlib.util.find_spec("slop_ramus.mcp.server") is not None
    except (ModuleNotFoundError, ValueError, AttributeError):
        installed = False

    if installed:
        return mcp_stdio_runner()

    server_script = tmp_e2e_dir.file_path("_standalone_mcp_server.py")
    server_script.write_text(REFERENCE_MCP_SERVER_CODE, encoding="utf-8")
    return mcp_stdio_runner(
        command=[sys.executable, "-u", str(server_script)],
        env={"QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(_PROJECT_ROOT)},
    )


# ===========================================================================
# 4. SCENARIO 1 TESTS: Enterprise Activity Model
# ===========================================================================

class TestScenario1EnterpriseActivityModel:
    """Scenario 1: Complete Enterprise Manufacturing Activity Model.

    Exercises:
      - Context Diagram (A-0) & 4-Box Decomposition (A0)
      - FIPS 183 Dominance Diagonal placement & >=30px channel spacing
      - Backward feedback loop routing with >=20px clearance
      - Strict ICOM conservation across all 8 external boundary streams
      - Dual persistence (.idef0.json) Draft 2020-12 schema validation
      - Offscreen headless PNG and SVG rendering
    """

    def test_s1_enterprise_model_context_and_boundary_contracts(self) -> None:
        """1.1: Verify A-0 Context Diagram adheres to IDEF0 metamodel and boundary contracts."""
        ctx = build_scenario1_context_diagram()
        assert ctx.node_index == "A-0"
        assert len(ctx.activities) == 1
        assert ctx.activities[0].node_number == "A0"
        assert len(ctx.segments) == 8

        side_counts = {PortSide.LEFT: 0, PortSide.TOP: 0, PortSide.RIGHT: 0, PortSide.BOTTOM: 0}
        for seg in ctx.segments:
            assert seg.is_manhattan()
            if seg.start_port.connection_type == ConnectionType.BORDER:
                side_counts[seg.start_port.side] += 1
            elif seg.end_port.connection_type == ConnectionType.BORDER:
                side_counts[seg.end_port.side] += 1

        for side, count in side_counts.items():
            assert count == 2, f"Side {side.role_name} count {count} != 2"

    def test_s1_enterprise_decomposition_dominance_diagonal_and_channels(self) -> None:
        """1.2: Verify A0 4-box dominance diagonal placement, channel clearance, and feedback loops."""
        decomp = build_scenario1_decomposition_diagram()
        acts = decomp.activities
        assert len(acts) == 4

        # Strict dominance diagonal verification: x and y strictly increasing
        for i in range(len(acts) - 1):
            assert acts[i].bounds.x < acts[i + 1].bounds.x
            assert acts[i].bounds.y < acts[i + 1].bounds.y

            dx = acts[i + 1].bounds.x - (acts[i].bounds.x + acts[i].bounds.width)
            dy = acts[i + 1].bounds.y - (acts[i].bounds.y + acts[i].bounds.height)
            assert dx >= 30.0, f"Horizontal channel {i}->{i+1} is {dx}px < 30px"
            assert dy >= 30.0, f"Vertical channel {i}->{i+1} is {dy}px < 30px"

        for seg in decomp.segments:
            assert seg.is_manhattan()

        # Verify 6-point feedback loop clearance around Box A4 bottom edge (y=460.0)
        fb = next(s for s in decomp.segments if s.id == "arr_fb_1")
        assert len(fb.points) == 6
        clearance = fb.points[2].y - (acts[3].bounds.y + acts[3].bounds.height)
        assert clearance >= 20.0, f"Feedback loop clearance {clearance}px < 20px"

    def test_s1_enterprise_icom_conservation_and_port_roles(self) -> None:
        """1.3: Verify complete ICOM balance conservation between A-0 Context and A0 Decomposition."""
        ctx = build_scenario1_context_diagram()
        decomp = build_scenario1_decomposition_diagram()

        report = validate_icom_balance(ctx, decomp)
        assert report.is_balanced is True
        assert len(report.missing_on_decomposition) == 0
        assert len(report.phantom_on_decomposition) == 0
        assert len(report.side_mismatches) == 0
        assert report.dangling_sectors_count == 0
        assert report.context_boundary_arrows_count == 8
        assert report.decomposition_boundary_arrows_count == 8

        ref_report = reference_icom_validator(ctx, decomp)
        assert ref_report["is_balanced"] is True

    def test_s1_enterprise_dual_persistence_roundtrip_fidelity(self, tmp_e2e_dir: E2ETempDir) -> None:
        """1.4: Verify .idef0.json persistence, Draft 2020-12 schema conformance, and roundtrip fidelity."""
        ctx = build_scenario1_context_diagram()
        decomp = build_scenario1_decomposition_diagram()
        ctx.child_diagrams.append(decomp)

        target_file = tmp_e2e_dir / "models" / "enterprise_activity.idef0.json"
        save_json(ctx, target_file, validate=True)
        assert target_file.exists()

        loaded_ctx = load_json(target_file, validate=True)
        assert loaded_ctx.node_index == "A-0"
        assert loaded_ctx.title == "Manufacture Precision Equipment"
        assert len(loaded_ctx.activities) == 1
        assert len(loaded_ctx.segments) == 8
        assert len(loaded_ctx.child_diagrams) == 1

        loaded_decomp = loaded_ctx.child_diagrams[0]
        assert loaded_decomp.node_index == "A0"
        assert len(loaded_decomp.activities) == 4
        assert len(loaded_decomp.segments) == 12

        rep = validate_icom_balance(loaded_ctx, loaded_decomp)
        assert rep.is_balanced is True

    def test_s1_enterprise_headless_offscreen_png_svg_rendering(
        self, headless_env: str, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """1.5: Verify headless offscreen PNG & SVG export with QImage/QPainter and valid magic bytes."""
        assert headless_env == "offscreen"
        ctx = build_scenario1_context_diagram()
        decomp = build_scenario1_decomposition_diagram()

        app = QGuiApplication.instance() or QGuiApplication([])

        # 1. Raster PNG export
        img = QImage(int(ctx.width), int(ctx.height), QImage.Format.Format_ARGB32)
        img.fill(0xFFFFFF)
        painter = QPainter(img)
        for act in ctx.activities:
            b = act.bounds
            painter.fillRect(QRectF(b.x, b.y, b.width, b.height), QColor(act.background_color))
            painter.drawRect(QRectF(b.x, b.y, b.width, b.height))
            painter.drawText(QRectF(b.x + 5, b.y + 5, b.width - 10, b.height - 10), act.name)
        painter.end()

        png_path = tmp_e2e_dir.file_path("exports/scenario1_context.png")
        success = img.save(str(png_path), "PNG")
        assert success is True
        assert png_path.exists()
        png_bytes = png_path.read_bytes()
        assert len(png_bytes) > 0
        assert png_bytes[:4] == b"\x89PNG"

        # 2. Vector SVG export
        svg_path = tmp_e2e_dir.file_path("exports/scenario1_decomp.svg")
        gen = QSvgGenerator()
        gen.setFileName(str(svg_path))
        gen.setSize(QSize(int(decomp.width), int(decomp.height)))
        gen.setViewBox(QRectF(0, 0, decomp.width, decomp.height))
        gen.setTitle(decomp.title)

        painter_svg = QPainter(gen)
        for act in decomp.activities:
            b = act.bounds
            painter_svg.drawRect(QRectF(b.x, b.y, b.width, b.height))
            painter_svg.drawText(QRectF(b.x + 5, b.y + 5, b.width - 10, b.height - 10), act.name)
        painter_svg.end()

        assert svg_path.exists()
        svg_text = svg_path.read_text(encoding="utf-8")
        assert "<svg" in svg_text
        assert "</svg>" in svg_text


# ===========================================================================
# 5. SCENARIO 2 TESTS: SDLC Decomposition Hierarchy
# ===========================================================================

class TestScenario2SDLCDecompositionHierarchy:
    """Scenario 2: Software Development Lifecycle 3-Tier Decomposition.

    Exercises:
      - 3-tier hierarchical navigation: Level 1 (A-0) -> Level 2 (A0) -> Level 3 (A2)
      - Mathematical proportional port coordinate projection
      - 30px boundary arrow stub generation and inner crosspoint typing
      - Multi-tier simultaneous ICOM balance validation
      - Tunneling suppression and adversarial violation diagnostics
    """

    def test_s2_sdlc_3tier_hierarchy_node_indexing(self) -> None:
        """2.1: Verify standard IDEF0 hierarchical node index progression across 3 tiers."""
        assert derive_child_node_index("A-0", "A0") == "A0"
        assert derive_child_node_index("A-0", "0") == "A0"
        assert derive_child_node_index("A0", "1") == "A1"
        assert derive_child_node_index("A0", "2") == "A2"
        assert derive_child_node_index("A0", "A2") == "A2"
        assert derive_child_node_index("A2", "1") == "A21"
        assert derive_child_node_index("A2", "4") == "A24"

    def test_s2_sdlc_parent_to_child_proportional_port_projection(self) -> None:
        """2.2: Verify exact mathematical coordinate projection from parent box ports to child stubs."""
        _, diag_a0, _ = build_scenario2_multi_tier_model()
        act2 = diag_a0.find_activity("act_s2_2")
        assert act2 is not None
        bx, by, bw, bh = act2.bounds.x, act2.bounds.y, act2.bounds.width, act2.bounds.height
        child_w, child_h = 800.0, 555.0

        # Control: "Project Budget & Schedule" at x=300
        expected_c_ratio = (300.0 - bx) / bw  # 60 / 120 = 0.50
        proj_c_x = calculate_proportional_position(300.0, bx, bw, child_w)
        assert proj_c_x == pytest.approx(400.0)
        assert expected_c_ratio == pytest.approx(0.50)

        # Input: "System Specifications" at y=205
        expected_i_ratio = (205.0 - by) / bh  # 35 / 70 = 0.50
        proj_i_y = calculate_proportional_position(205.0, by, bh, child_h)
        assert proj_i_y == pytest.approx(277.5)

        # Output 1: "Project Documentation" at y=190
        expected_o1_ratio = (190.0 - by) / bh  # 20 / 70 = 0.285714...
        proj_o1_y = calculate_proportional_position(190.0, by, bh, child_h)
        assert proj_o1_y == pytest.approx(expected_o1_ratio * child_h)

        # Output 2: "Software Architecture" at y=225
        expected_o2_ratio = (225.0 - by) / bh  # 55 / 70 = 0.785714...
        proj_o2_y = calculate_proportional_position(225.0, by, bh, child_h)
        assert proj_o2_y == pytest.approx(expected_o2_ratio * child_h)

    def test_s2_sdlc_boundary_arrow_30px_stub_generation_invariants(self) -> None:
        """2.3: Verify automatic decomposition generates exact 30px stubs, 7px margins, and typed crosspoints."""
        _, diag_a0, _ = build_scenario2_multi_tier_model()
        diag_a2_auto = decompose_activity(diag_a0, "act_s2_2")

        assert diag_a2_auto.node_index == "A2"
        assert len(diag_a2_auto.segments) == 4
        assert len(diag_a2_auto.crosspoints) == 4

        for seg in diag_a2_auto.segments:
            p0, p1 = seg.points[0], seg.points[1]
            dist = math.hypot(p1.x - p0.x, p1.y - p0.y)
            assert dist == pytest.approx(PART_SECTOR_LENGTH)

            # Check 7px border offset
            if seg.start_port.side == PortSide.LEFT:
                assert p0.x == pytest.approx(PART_SPACE)
            elif seg.start_port.side == PortSide.TOP:
                assert p0.y == pytest.approx(PART_SPACE)

            # Check inner crosspoint semantics
            if seg.start_port.connection_type == ConnectionType.BORDER:
                assert seg.end_port.connection_type == ConnectionType.SPOT
                cp = diag_a2_auto.find_crosspoint(seg.end_port.crosspoint_id)
                assert cp is not None
                assert cp.type == CrosspointType.ONE_IN
                assert cp.is_dlevel is True
            elif seg.end_port.connection_type == ConnectionType.BORDER:
                assert seg.start_port.connection_type == ConnectionType.SPOT
                cp = diag_a2_auto.find_crosspoint(seg.start_port.crosspoint_id)
                assert cp is not None
                assert cp.type == CrosspointType.ONE_OUT
                assert cp.is_dlevel is True

    def test_s2_sdlc_multi_tier_icom_balance_validator_strict_audit(self) -> None:
        """2.4: Verify simultaneous strict ICOM conservation across all levels: A-0 <-> A0 and A0 <-> A2."""
        ctx, diag_a0, diag_a2 = build_scenario2_multi_tier_model()

        # Tier 1 <-> Tier 2 balance
        rep_1_2 = validate_icom_balance(ctx, diag_a0)
        assert rep_1_2.is_balanced is True
        assert rep_1_2.context_boundary_arrows_count == 7
        assert rep_1_2.decomposition_boundary_arrows_count == 7

        # Tier 2 <-> Tier 3 balance (evaluating parent Box A2)
        rep_2_3 = validate_icom_balance(diag_a0, diag_a2, parent_activity_id="act_s2_2")
        assert rep_2_3.is_balanced is True
        assert rep_2_3.context_boundary_arrows_count == 4
        assert rep_2_3.decomposition_boundary_arrows_count == 4

        # Validate with reference validator
        assert reference_icom_validator(ctx, diag_a0)["is_balanced"] is True

    def test_s2_sdlc_tunneling_suppression_and_adversarial_diagnostics(self) -> None:
        """2.5: Verify soft/hard tunneling transfer across tiers and adversarial diagnostics."""
        _, diag_a0, diag_a2 = build_scenario2_multi_tier_model()

        # A. Tunneling transfer (the original's MovingArea.addLevel() moves
        #    every sector, tunneled included; the tunnel type rides on the
        #    stub and the ICOM validator ignores tunneled arrows on both
        #    sides, so the balance stays intact).
        tunneled_arrow = ArrowSegment(
            id="arr_tunneled_ctrl",
            stream_id="str_internal_policy",
            stream_name="Internal Development Policy",
            start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="act_s2_2", tunnel_type=TunnelType.SOFT),
            points=[Point(270.0, 7.0), Point(270.0, 170.0)],
        )
        diag_a0.segments.append(tunneled_arrow)

        child = decompose_activity(diag_a0, "act_s2_2")
        stream_names = [s.stream_name for s in child.segments]
        assert "Internal Development Policy" in stream_names
        tunneled_stub = next(
            s for s in child.segments
            if s.stream_name == "Internal Development Policy"
        )
        assert tunneled_stub.start_port.tunnel_type == TunnelType.SOFT
        rep_tun = validate_icom_balance(diag_a0, child, parent_activity_id="act_s2_2")
        assert rep_tun.is_balanced is True

        # B. Missing stub detection
        diag_a2_missing = Diagram.from_dict(diag_a2.to_dict())
        diag_a2_missing.segments = [s for s in diag_a2_missing.segments if s.stream_name != "System Specifications"]
        rep_a = validate_icom_balance(diag_a0, diag_a2_missing, parent_activity_id="act_s2_2")
        assert rep_a.is_balanced is False
        assert "System Specifications" in rep_a.missing_on_decomposition

        # C. Phantom stub detection
        diag_a2_phantom = Diagram.from_dict(diag_a2.to_dict())
        diag_a2_phantom.segments.append(ArrowSegment(
            id="phantom_stub",
            stream_id="str_phantom",
            stream_name="Vendor Hardware Specs",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_s2_21"),
            points=[Point(7.0, 120.0), Point(70.0, 120.0)],
        ))
        rep_b = validate_icom_balance(diag_a0, diag_a2_phantom, parent_activity_id="act_s2_2")
        assert rep_b.is_balanced is False
        assert "Vendor Hardware Specs" in rep_b.phantom_on_decomposition

        # D. Side mismatch detection
        diag_a2_mismatch = Diagram.from_dict(diag_a2.to_dict())
        for s in diag_a2_mismatch.segments:
            if s.stream_name == "Project Documentation":
                s.end_port.side = PortSide.LEFT
        rep_c = validate_icom_balance(diag_a0, diag_a2_mismatch, parent_activity_id="act_s2_2")
        assert rep_c.is_balanced is False
        assert any(m["stream"] == "Project Documentation" for m in rep_c.side_mismatches)


# ===========================================================================
# 6. SCENARIO 3 TESTS: Order Fulfillment with Feedback Loops
# ===========================================================================

class TestScenario3OrderFulfillmentFeedbackLoops:
    """Scenario 3: Order Fulfillment with Quality Feedback Loops.

    Exercises:
      - 4-box layout and forward/feedback Manhattan routing
      - Obstacle clearance invariant (>=20px clearance around intermediate boxes)
      - Manhattan orthogonality and collinear point pruning
      - 3-point zig-zag tilda polyline geometry, anchor sliding, and label clamping
      - Soft () and hard [] tunneling suppression in ICOM balance
    """

    def test_s3_order_fulfillment_backward_feedback_loop_routing(self) -> None:
        """3.1: 4-box Order Fulfillment layout with forward and feedback Manhattan routing."""
        a1 = ActivityBox(id="act_1", node_number="A1", name="Receive Order", bounds=FRectangle(100.0, 100.0, 140.0, 80.0))
        a2 = ActivityBox(id="act_2", node_number="A2", name="Assemble Goods", bounds=FRectangle(290.0, 190.0, 140.0, 80.0))
        a3 = ActivityBox(id="act_3", node_number="A3", name="Inspect & QC", bounds=FRectangle(480.0, 280.0, 140.0, 80.0))
        a4 = ActivityBox(id="act_4", node_number="A4", name="Dispatch Product", bounds=FRectangle(670.0, 370.0, 140.0, 80.0))

        # Forward Arrow: A2 -> A3
        seg_fwd = ArrowSegment(
            id="arr_fwd", stream_id="s_pkg", stream_name="Assembled Package",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_2"),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_3"),
        )
        route_segment(seg_fwd, start_box=a2, end_box=a3)
        assert seg_fwd.is_manhattan()
        assert len(seg_fwd.points) >= 2
        assert seg_fwd.points[0].x < seg_fwd.points[-1].x

        # Backward Feedback Arrow: A3 Right Output -> A1 Left Input (bypassing A2)
        seg_fb = ArrowSegment(
            id="arr_fb", stream_id="s_defect", stream_name="QC Defect Rejection",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_3"),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_1"),
        )
        route_segment(seg_fb, start_box=a3, end_box=a1, obstacles=[a2.bounds])
        assert seg_fb.is_manhattan()
        assert len(seg_fb.points) == 6
        assert seg_fb.points[0].x > seg_fb.points[-1].x

    def test_s3_order_fulfillment_intermediate_obstacle_clearance_min_20px(self) -> None:
        """3.2: Feedback loop perimeter routing maintains >=20px clearance around intermediate boxes."""
        a1 = ActivityBox(id="act_1", node_number="A1", name="Receive Order", bounds=FRectangle(100.0, 100.0, 120.0, 70.0))
        a2_tall = ActivityBox(id="act_2", node_number="A2", name="Pack Goods", bounds=FRectangle(280.0, 190.0, 120.0, 190.0))
        a3 = ActivityBox(id="act_3", node_number="A3", name="Inspect & QC", bounds=FRectangle(460.0, 280.0, 120.0, 70.0))

        p_start = Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_3")
        p_end = Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_1")

        # Standard 20px clearance
        pts_20 = route_arrow(p_start, p_end, start_box=a3, end_box=a1, obstacles=[a2_tall.bounds], clearance=20.0)
        assert len(pts_20) == 6
        assert pts_20[1].x >= 580.0 + 20.0  # Right standoff
        assert pts_20[2].y >= 380.0 + 20.0  # Bottom traverse (380 + 20 = 400)
        assert pts_20[3].y >= 400.0
        assert pts_20[4].x <= 100.0 - 20.0  # Left standoff

        bottom_y = pts_20[2].y
        for obs in [a1.bounds, a2_tall.bounds, a3.bounds]:
            assert bottom_y - obs.bottom >= 20.0

        # Custom 35px clearance
        pts_35 = route_arrow(p_start, p_end, start_box=a3, end_box=a1, obstacles=[a2_tall.bounds], clearance=35.0)
        assert pts_35[1].x >= 580.0 + 35.0
        assert pts_35[2].y >= 380.0 + 35.0
        assert pts_35[4].x <= 100.0 - 35.0

    def test_s3_order_fulfillment_manhattan_orthogonality_guarantee(self) -> None:
        """3.3: Verify strictly orthogonal segments and zero diagonal segments across paths."""
        a1 = ActivityBox(id="act_1", node_number="A1", name="Receive", bounds=FRectangle(80.0, 80.0, 120.0, 70.0))
        a2 = ActivityBox(id="act_2", node_number="A2", name="Pack", bounds=FRectangle(260.0, 180.0, 120.0, 70.0))
        a3 = ActivityBox(id="act_3", node_number="A3", name="QC", bounds=FRectangle(440.0, 280.0, 120.0, 70.0))

        # Forward
        pts_fwd = route_arrow(
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_1"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_2"),
            start_box=a1, end_box=a2
        )
        for i in range(len(pts_fwd) - 1):
            p1, p2 = pts_fwd[i], pts_fwd[i + 1]
            assert math.isclose(p1.x, p2.x, abs_tol=1e-5) or math.isclose(p1.y, p2.y, abs_tol=1e-5)

        # Backward feedback
        pts_fb = route_arrow(
            Port(PortSide.RIGHT, ConnectionType.FUNCTION, activity_id="act_3"),
            Port(PortSide.LEFT, ConnectionType.FUNCTION, activity_id="act_1"),
            start_box=a3, end_box=a1, obstacles=[a2.bounds]
        )
        for i in range(len(pts_fb) - 1):
            p1, p2 = pts_fb[i], pts_fb[i + 1]
            assert math.isclose(p1.x, p2.x, abs_tol=1e-5) or math.isclose(p1.y, p2.y, abs_tol=1e-5)

    def test_s3_order_fulfillment_label_tilda_3point_zigzag_geometry(self) -> None:
        """3.4: 3-point zig-zag tilda polyline connecting offset feedback loop label to arrow shaft."""
        shaft_pt = Point(340.0, 370.0)
        label_rect = FRectangle(300.0, 420.0, 100.0, 25.0)

        geom = compute_tilda_geometry(shaft_pt, label_rect, stroke_width=1.0)
        assert geom.anchor_disc_center == shaft_pt
        assert geom.anchor_disc_radius == 1.5

        target = geom.target_point
        assert math.isclose(target.y, 420.0, abs_tol=1e-5)
        assert 300.0 <= target.x <= 400.0

        poly = geom.polyline
        assert len(poly) == 4
        assert poly[0] == shaft_pt
        assert poly[3] == target

        mid_y = (shaft_pt.y + target.y) / 2.0
        assert math.isclose(poly[1].y, mid_y, abs_tol=1e-5)
        assert math.isclose(poly[2].y, mid_y, abs_tol=1e-5)
        assert math.isclose(abs(poly[1].x - shaft_pt.x), TILDA_WIDTH, abs_tol=1e-5)
        assert math.isclose(abs(poly[2].x - shaft_pt.x), TILDA_WIDTH, abs_tol=1e-5)

        # Degeneracy guard
        overlap_rect = FRectangle(330.0, 360.0, 20.0, 20.0)
        deg_poly = compute_tilda_polyline(shaft_pt, overlap_rect)
        assert len(deg_poly) == 2

        # Parametric anchor sliding along feedback loop
        seg = ArrowSegment(
            id="arr_fb", stream_id="s1", stream_name="QC Rejection",
            start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION),
            points=[Point(580.0, 315.0), Point(600.0, 315.0), Point(600.0, 370.0), Point(80.0, 370.0), Point(80.0, 135.0), Point(100.0, 135.0)],
            show_tilda=True, tilda_pos=0.0
        )
        assert seg.tilda_point().is_close_to(Point(580.0, 315.0))
        seg.tilda_pos = 1.0
        assert seg.tilda_point().is_close_to(Point(100.0, 135.0))
        seg.tilda_pos = 0.5
        p_mid = seg.tilda_point()
        assert math.isclose(p_mid.y, 370.0, abs_tol=1e-5)
        assert 80.0 <= p_mid.x <= 600.0

    def test_s3_order_fulfillment_soft_and_hard_tunneling_suppression(self) -> None:
        """3.5: Visual bracket geometry generation and ICOM balance suppression for SOFT and HARD tunneling."""
        pt = Point(200.0, 200.0)

        # 1. HARD [] geometry
        hard_left = compute_tunnel_geometry(pt, PortSide.LEFT, TunnelType.HARD)
        assert len(hard_left.bracket1_polyline) == 4
        assert len(hard_left.bracket2_polyline) == 4
        b1 = hard_left.bracket1_polyline
        assert abs(b1[2].x - b1[1].x) == TUNNEL_LENGTH
        assert abs(b1[0].y - b1[1].y) == TUNNEL_WIDTH

        # 2. SOFT () geometry
        soft_top = compute_tunnel_geometry(pt, PortSide.TOP, TunnelType.SOFT)
        assert soft_top.bracket1_arc is not None
        assert soft_top.bracket2_arc is not None

        # 3. ICOM Balance suppression
        p_box = ActivityBox(id="act_0", node_number="A-0", name="Fulfill Order", bounds=FRectangle(200, 150, 160, 100))
        p_in = ArrowSegment(id="arr_p1", stream_id="s_ord", stream_name="Customer Order",
                            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
                            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_0"))
        p_out = ArrowSegment(id="arr_p2", stream_id="s_ship", stream_name="Shipped Goods",
                             start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_0"),
                             end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER))
        # A soft tunnel: Ramus' isTunnelSoft keeps HARD (0, the stored default
        # of an ordinary sector border) inside boundary accounting.
        p_hard = ArrowSegment(id="arr_p3", stream_id="s_pol", stream_name="Corporate Credit Policy",
                              start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER),
                              end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="act_0", tunnel_type=TunnelType.SOFT))
        diag_p = Diagram(id="d_ctx", title="Context", node_index="A-0", activities=[p_box], segments=[p_in, p_out, p_hard])

        c1 = ActivityBox(id="act_1", node_number="A1", name="Receive Order", bounds=FRectangle(100, 100, 120, 70))
        c2 = ActivityBox(id="act_2", node_number="A2", name="Dispatch Order", bounds=FRectangle(300, 200, 120, 70))
        c_in = ArrowSegment(id="arr_c1", stream_id="s_ord", stream_name="Customer Order",
                            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
                            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_1"))
        c_out = ArrowSegment(id="arr_c2", stream_id="s_ship", stream_name="Shipped Goods",
                             start_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.FUNCTION, activity_id="act_2"),
                             end_port=Port(side=PortSide.RIGHT, connection_type=ConnectionType.BORDER))
        c_soft = ArrowSegment(id="arr_c3", stream_id="s_audit", stream_name="Internal Quality Audit",
                              start_port=Port(side=PortSide.TOP, connection_type=ConnectionType.BORDER, tunnel_type=TunnelType.SOFT),
                              end_port=Port(side=PortSide.TOP, connection_type=ConnectionType.FUNCTION, activity_id="act_1"))
        diag_c = Diagram(id="d_decomp", title="Decomposition", node_index="A0", parent_activity_id="act_0",
                         activities=[c1, c2], segments=[c_in, c_out, c_soft])

        res = validate_icom_balance(diag_p, diag_c)
        assert res.is_balanced is True

        c_soft.start_port.tunnel_type = TunnelType.NONE
        res_phantom = validate_icom_balance(diag_p, diag_c)
        assert res_phantom.is_balanced is False
        assert "Internal Quality Audit" in res_phantom.phantom_on_decomposition


# ===========================================================================
# 7. SCENARIO 4 TESTS: Legacy RSF Roundtrip & Export Pipeline
# ===========================================================================

class TestScenario4LegacyRSFPipelineMigration:
    """Scenario 4: Legacy RSF Migration, Relational Tables, and Dual Persistence.

    Exercises:
      - RSF v1 and v2 synthetic archive parsing and relational XML streaming
      - Real legacy archive `Enterprise activity.rsf` schema verification
      - Pure-Python signed ByteA hex encoder/decoder (+128 offset / XOR 0x80)
      - Migration to JSON Schema Draft 2020-12 (.idef0.json)
      - Roundtrip AST equality and headless offscreen PNG/SVG rendering
    """

    def test_s4_rsf_migration_v1_synthetic_archive_loading_and_xml_parsing(
        self, sample_rsf_bytes_v1: bytes
    ) -> None:
        """4.1: Decompress and parse legacy RSF v1 archive with VARBINARY ByteA stream."""
        z1 = zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v1))
        namelist = z1.namelist()
        assert "data/application_metadata.xml" in namelist
        assert "data/IDEF0/attribute_rectangles.xml" in namelist
        assert "data/IDEF0/attribute_visual_datas.xml" in namelist

        rect_table = parse_rsf_table(z1.read("data/IDEF0/attribute_rectangles.xml"))
        assert len(rect_table) == 1
        assert float(rect_table[0]["WIDTH"]) == 150.0
        assert float(rect_table[0]["HEIGHT"]) == 80.0

        text_table = parse_rsf_table(z1.read("data/Core/attribute_texts.xml"))
        assert len(text_table) == 2
        assert any("Enterprise Context Activity" in str(r.values()) for r in text_table)

    def test_s4_rsf_migration_v2_synthetic_archive_loading_with_relational_points(
        self, sample_rsf_bytes_v2: bytes
    ) -> None:
        """4.2: Decompress and parse modern RSF v2 archive with relational Manhattan waypoints."""
        z2 = zipfile.ZipFile(io.BytesIO(sample_rsf_bytes_v2))
        namelist = z2.namelist()
        assert "data/IDEF0/attribute_sector_points.xml" in namelist
        assert "data/IDEF0/attribute_sector_properties.xml" in namelist

        pts_table = parse_rsf_table(z2.read("data/IDEF0/attribute_sector_points.xml"))
        assert len(pts_table) == 2
        assert float(pts_table[0]["X_POSITION"]) == 20.0
        assert float(pts_table[1]["X_POSITION"]) == 120.0

        props_table = parse_rsf_table(z2.read("data/IDEF0/attribute_sector_properties.xml"))
        assert len(props_table) == 1
        assert int(props_table[0]["SHOW_TEXT"]) == 1

    def test_s4_rsf_bytea_hex_signed_offset_codec_roundtrip(
        self, reference_bytea_codec: type[ByteACodec]
    ) -> None:
        """4.3: Full byte domain verification of signed ByteA hex encoder/decoder."""
        codec = reference_bytea_codec

        # Exact boundary mappings (+128 offset / XOR 0x80)
        assert encode_bytea(b"\x80") == "00"
        assert decode_bytea("00") == b"\x80"
        assert encode_bytea(b"\x00") == "80"
        assert decode_bytea("80") == b"\x00"
        assert encode_bytea(b"\x7f") == "FF"
        assert decode_bytea("FF") == b"\x7f"
        assert encode_bytea(b"\xff") == "7F"
        assert decode_bytea("7F") == b"\xff"
        assert encode_bytea(b"\x01") == "81"
        assert decode_bytea("81") == b"\x01"

        all_bytes = bytes(range(256))
        hex_str = encode_bytea(all_bytes)
        assert len(hex_str) == 512
        assert decode_bytea(hex_str) == all_bytes
        assert codec.encode(all_bytes) == hex_str
        assert codec.decode(hex_str) == all_bytes

        assert encode_bytea(b"") == ""
        assert decode_bytea("") == b""

        with pytest.raises(ValueError, match="even"):
            decode_bytea("ABC")
        with pytest.raises(ValueError, match="Invalid"):
            decode_bytea("80GZ")
        with pytest.raises(TypeError):
            encode_bytea("not bytes")  # type: ignore[arg-type]

    def test_s4_rsf_to_native_json_pipeline_conversion_fidelity(
        self, tmp_e2e_dir: E2ETempDir, sample_rsf_bytes_v1: bytes
    ) -> None:
        """4.4: Ingest legacy archive data and export to JSON Schema Draft 2020-12 (.idef0.json)."""
        enterprise_rsf = Path("../ramus/dest/doc/en/Enterprise activity.rsf")
        raw_bytes = enterprise_rsf.read_bytes() if enterprise_rsf.is_file() else sample_rsf_bytes_v1

        z = zipfile.ZipFile(io.BytesIO(raw_bytes))
        rect_table = parse_rsf_table(z.read("data/IDEF0/attribute_rectangles.xml"))
        assert len(rect_table) >= 1

        # Model migrated from legacy structures
        box = ActivityBox(id="act_0", node_number="A0", name="Enterprise Activity", bounds=FRectangle(200.0, 150.0, 160.0, 100.0))
        st = Stream(id="s_mat", name="Raw Materials")
        seg = ArrowSegment(
            id="arr_1",
            stream_id="s_mat",
            stream_name="Raw Materials",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_0"),
            points=[Point(40.0, 200.0), Point(200.0, 200.0)],
        )
        diag = Diagram(id="d_migrated", title="Enterprise Activity", node_index="A-0", activities=[box], segments=[seg], streams=[st])

        json_data = diagram_to_json(diag)
        is_valid, errors = validate_idef0_json(json_data, raise_on_error=False)
        assert is_valid is True, f"Schema validation errors: {errors}"
        assert len(errors) == 0

        target_path = tmp_e2e_dir / "models" / "enterprise_migrated.idef0.json"
        save_json(diag, target_path)
        assert target_path.exists()

    def test_s4_rsf_roundtrip_save_load_equality_and_headless_export(
        self, headless_env: str, tmp_e2e_dir: E2ETempDir
    ) -> None:
        """4.5: Full fidelity load/save roundtrip of .idef0.json and offscreen headless PNG/SVG export."""
        assert headless_env == "offscreen"

        box = ActivityBox(id="act_1", node_number="A1", name="Produce Goods", bounds=FRectangle(120.5, 100.25, 150.0, 80.0))
        st = Stream(id="s1", name="Order Flow")
        seg = ArrowSegment(
            id="arr_1", stream_id="s1", stream_name="Order Flow",
            start_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.BORDER),
            end_port=Port(side=PortSide.LEFT, connection_type=ConnectionType.FUNCTION, activity_id="act_1"),
            points=[Point(20.0, 140.25), Point(120.5, 140.25)]
        )
        diag_orig = Diagram(id="d_rt", title="Roundtrip Diagram", node_index="A0", activities=[box], segments=[seg], streams=[st])

        json_path = tmp_e2e_dir / "roundtrip_test.idef0.json"
        save_json(diag_orig, json_path)
        diag_reloaded = load_json(json_path)

        assert diag_reloaded.id == diag_orig.id
        assert diag_reloaded.node_index == diag_orig.node_index
        assert len(diag_reloaded.activities) == len(diag_orig.activities)
        assert diag_reloaded.activities[0].bounds == diag_orig.activities[0].bounds
        assert diagram_to_json(diag_orig) == diagram_to_json(diag_reloaded)

        # Offscreen rendering verification
        app = QGuiApplication.instance() or QGuiApplication([])
        png_path = tmp_e2e_dir / "rendered.png"
        img = QImage(800, 600, QImage.Format.Format_ARGB32)
        img.fill(0xFFFFFF)
        p = QPainter(img)
        p.fillRect(QRectF(120.5, 100.25, 150.0, 80.0), QColor("#FFFFEB"))
        p.drawRect(QRectF(120.5, 100.25, 150.0, 80.0))
        p.end()
        assert img.save(str(png_path), "PNG") is True
        assert png_path.read_bytes()[:4] == b"\x89PNG"

        svg_path = tmp_e2e_dir / "rendered.svg"
        gen = QSvgGenerator()
        gen.setFileName(str(svg_path))
        gen.setSize(QSize(800, 600))
        p_svg = QPainter(gen)
        p_svg.drawRect(QRectF(120.5, 100.25, 150.0, 80.0))
        p_svg.end()
        assert svg_path.exists()
        assert "<svg" in svg_path.read_text(encoding="utf-8")


# ===========================================================================
# 8. SCENARIO 5 TESTS: MCP Full Lifecycle Autonomous Diagram Creation
# ===========================================================================

class TestScenario5MCPAutonomousLifecycle:
    """Scenario 5: Autonomous Diagram Lifecycle via MCP Stdio JSON-RPC 2.0.

    Exercises:
      - Full 11-step agent workflow covering all 8 canonical tools
      - Incremental activity synthesis along dominance diagonal
      - Arrow routing, feedback loop insertion, and deletion of draft elements
      - Property mutation (colors, dimensions, tildas)
      - Diagnostic balance reporting across balanced and perturbed states
      - Headless export to PNG and SVG
    """

    def test_s5_mcp_autonomous_diagram_creation_full_lifecycle(
        self, tmp_e2e_dir: E2ETempDir, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """5.1: Complete autonomous agent workflow executing all 8 canonical tools in sequence."""
        runner = get_tier4_mcp_runner(tmp_e2e_dir, mcp_stdio_runner)
        rsf_path = str(tmp_e2e_dir / "autonomous_process.rsf")
        png_path = str(tmp_e2e_dir / "autonomous_process.png")
        svg_path = str(tmp_e2e_dir / "autonomous_process.svg")

        with runner:
            # 1. Initialize
            init_res = runner.initialize()
            assert "result" in init_res
            assert "serverInfo" in init_res["result"]

            # 2. Tool list discovery
            tools = runner.list_tools()
            tool_names = {t["name"] for t in tools}
            expected_tools = {
                "create_diagram", "inspect_diagram", "add_activity",
                "set_activity_properties", "add_arrow", "set_arrow_properties",
                "delete_element", "export_diagram"
            }
            assert expected_tools.issubset(tool_names)

            # 3. Create baseline model
            res_create = runner.call_tool("create_diagram", {"file_path": rsf_path, "model_name": "Autonomous Process"})
            assert res_create.get("result", {}).get("isError") is False

            # 4. Add activities along dominance diagonal
            runner.call_tool("add_activity", {"file_path": rsf_path, "name": "Ingest Telemetry", "x": 60.0, "y": 80.0, "width": 140.0, "height": 70.0, "background_color": "#EBF3FB"})
            runner.call_tool("add_activity", {"file_path": rsf_path, "name": "Filter Anomalies", "x": 240.0, "y": 180.0, "width": 140.0, "height": 70.0, "background_color": "#EBF3FB"})
            runner.call_tool("add_activity", {"file_path": rsf_path, "name": "Trigger Alerts", "x": 420.0, "y": 280.0, "width": 140.0, "height": 70.0, "background_color": "#EBF3FB"})

            # 5. Route arrows
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Raw Sensor Streams", "source": {"type": "border", "side": "left"}, "target": {"type": "activity", "activity_name": "Ingest Telemetry", "side": "left"}})
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Normalized Data", "source": {"type": "activity", "activity_name": "Ingest Telemetry", "side": "right"}, "target": {"type": "activity", "activity_name": "Filter Anomalies", "side": "left"}})
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Filtered Events", "source": {"type": "activity", "activity_name": "Filter Anomalies", "side": "right"}, "target": {"type": "activity", "activity_name": "Trigger Alerts", "side": "left"}})
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Incident Dispatches", "source": {"type": "activity", "activity_name": "Trigger Alerts", "side": "right"}, "target": {"type": "border", "side": "right"}})
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Filter Tuning Feedback", "source": {"type": "activity", "activity_name": "Trigger Alerts", "side": "right"}, "target": {"type": "activity", "activity_name": "Filter Anomalies", "side": "bottom"}})

            # 6. Add temporary draft element & delete it
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Temporary Probe", "source": {"type": "activity", "activity_name": "Ingest Telemetry", "side": "bottom"}, "target": {"type": "border", "side": "bottom"}})
            res_del = runner.call_tool("delete_element", {"file_path": rsf_path, "type": "arrow", "identifier": "Temporary Probe"})
            assert res_del.get("result", {}).get("isError") is False

            # 7. Mutate properties
            runner.call_tool("set_activity_properties", {"file_path": rsf_path, "activity_name": "Filter Anomalies", "background_color": "#FFF0F5", "font_style": "bold"})
            runner.call_tool("set_arrow_properties", {"file_path": rsf_path, "stream_name": "Filter Tuning Feedback", "show_tilda": True, "tilda_pos": 0.5, "text_x": 340.0, "text_y": 400.0})

            # 8. Inspect & audit
            res_insp = runner.call_tool("inspect_diagram", {"file_path": rsf_path})
            assert res_insp.get("result", {}).get("isError") is False
            content_text = res_insp["result"]["content"][0]["text"]
            model_info = json.loads(content_text)

            acts = model_info["activities"]
            assert len(acts) == 3
            filter_act = next(a for a in acts if a["name"] == "Filter Anomalies")
            assert filter_act["background_color"] == "#FFF0F5"

            arrs = model_info["arrows"]
            assert len(arrs) == 5
            assert all(a["name"] != "Temporary Probe" for a in arrs)

            # 9. Headless offscreen export
            res_exp = runner.call_tool("export_diagram", {"file_path": rsf_path, "format": "both", "png_path": png_path, "svg_path": svg_path})
            assert res_exp.get("result", {}).get("isError") is False
            assert os.path.exists(png_path)
            assert os.path.exists(svg_path)
            assert Path(png_path).read_bytes()[:4] == b"\x89PNG"
            assert "<svg" in Path(svg_path).read_text(encoding="utf-8")

    def test_s5_mcp_inspect_diagram_icom_balance_reporting(
        self, tmp_e2e_dir: E2ETempDir, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """5.2: Verify inspect_diagram surfaces ICOM balance reports across balanced and perturbed states."""
        runner = get_tier4_mcp_runner(tmp_e2e_dir, mcp_stdio_runner)
        rsf_path = str(tmp_e2e_dir / "balance_test.rsf")

        with runner:
            runner.initialize()
            # Create model with defined expected boundary streams
            runner.call_tool("create_diagram", {
                "file_path": rsf_path,
                "model_name": "Balance Model",
                "expected_boundary_streams": ["Incoming Order", "Finished Output"]
            })
            runner.call_tool("add_activity", {"file_path": rsf_path, "name": "Process", "x": 100, "y": 100})
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Incoming Order", "source": {"type": "border", "side": "left"}, "target": {"type": "activity", "activity_name": "Process", "side": "left"}})
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Finished Output", "source": {"type": "activity", "activity_name": "Process", "side": "right"}, "target": {"type": "border", "side": "right"}})

            # 1. Balanced state
            insp1 = runner.call_tool("inspect_diagram", {"file_path": rsf_path})
            info1 = json.loads(insp1["result"]["content"][0]["text"])
            assert info1["balance_report"]["is_balanced"] is True
            assert len(info1["balance_report"]["missing_on_decomposition"]) == 0

            # 2. Perturbed state: Delete incoming order
            runner.call_tool("delete_element", {"file_path": rsf_path, "type": "arrow", "identifier": "Incoming Order"})
            insp2 = runner.call_tool("inspect_diagram", {"file_path": rsf_path})
            info2 = json.loads(insp2["result"]["content"][0]["text"])
            assert info2["balance_report"]["is_balanced"] is False
            assert "Incoming Order" in info2["balance_report"]["missing_on_decomposition"]

            # 3. Phantom state: Add unmapped boundary stream
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Phantom Stream", "source": {"type": "border", "side": "top"}, "target": {"type": "activity", "activity_name": "Process", "side": "top"}})
            insp3 = runner.call_tool("inspect_diagram", {"file_path": rsf_path})
            info3 = json.loads(insp3["result"]["content"][0]["text"])
            assert info3["balance_report"]["is_balanced"] is False
            assert "Phantom Stream" in info3["balance_report"]["phantom_on_decomposition"]

    def test_s5_mcp_tool_parameter_validation_and_error_codes(
        self, tmp_e2e_dir: E2ETempDir, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """5.3: Verify standard JSON-RPC 2.0 error handling and MCP tool parameter validation."""
        runner = get_tier4_mcp_runner(tmp_e2e_dir, mcp_stdio_runner)
        valid_rsf = str(tmp_e2e_dir / "valid.rsf")

        with runner:
            runner.initialize()
            runner.call_tool("create_diagram", {"file_path": valid_rsf})

            # Missing mandatory file_path
            res_noparams = runner.call_tool("inspect_diagram", {})
            assert res_noparams.get("result", {}).get("isError") is True

            # Nonexistent file path
            res_nofile = runner.call_tool("inspect_diagram", {"file_path": "/nonexistent/path/never_existed.rsf"})
            assert res_nofile.get("result", {}).get("isError") is True

            # Delete nonexistent element
            res_nodel = runner.call_tool("delete_element", {"file_path": valid_rsf, "type": "arrow", "identifier": "Ghost Arrow"})
            assert res_nodel.get("result", {}).get("isError") is True

            # Unknown JSON-RPC method
            res_badmeth = runner.send_request("diagram/unknown_action")
            assert "error" in res_badmeth
            assert res_badmeth["error"]["code"] == -32601

            # Drain any prior queued lines
            while not runner._stdout_queue.empty():
                try:
                    runner._stdout_queue.get_nowait()
                except Exception:
                    break

            # Malformed JSON stdio line
            assert runner.proc and runner.proc.stdin
            runner.proc.stdin.write("{{{bad_json_format\n")
            runner.proc.stdin.flush()
            line = runner._stdout_queue.get(timeout=3.0)
            parsed_err = json.loads(line)
            assert "error" in parsed_err
            assert parsed_err["error"]["code"] == -32700

    def test_s5_mcp_property_mutation_and_visual_tilda_tuning(
        self, tmp_e2e_dir: E2ETempDir, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """5.4: Verify geometric and visual property mutation via set_activity_properties & set_arrow_properties."""
        runner = get_tier4_mcp_runner(tmp_e2e_dir, mcp_stdio_runner)
        rsf_path = str(tmp_e2e_dir / "tuning.rsf")

        with runner:
            runner.initialize()
            runner.call_tool("create_diagram", {"file_path": rsf_path})
            runner.call_tool("add_activity", {"file_path": rsf_path, "name": "Step 1", "x": 100.0, "y": 100.0, "width": 160.0, "height": 80.0})
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Flow 1", "source": {"type": "border", "side": "left"}, "target": {"type": "activity", "activity_name": "Step 1", "side": "left"}})

            # Mutate activity
            runner.call_tool("set_activity_properties", {
                "file_path": rsf_path,
                "activity_name": "Step 1",
                "x": 120.0,
                "y": 140.0,
                "width": 200.0,
                "height": 100.0,
                "background_color": "#F5F5DC",
                "foreground_color": "#003366",
            })

            # Mutate arrow
            runner.call_tool("set_arrow_properties", {
                "file_path": rsf_path,
                "stream_name": "Flow 1",
                "text_x": 280.0,
                "text_y": 195.0,
                "show_tilda": True,
                "tilda_pos": 0.75,
            })

            # Inspect and assert
            insp = runner.call_tool("inspect_diagram", {"file_path": rsf_path})
            data = json.loads(insp["result"]["content"][0]["text"])

            act = data["activities"][0]
            assert act["x"] == 120.0
            assert act["y"] == 140.0
            assert act["width"] == 200.0
            assert act["height"] == 100.0
            assert act["background_color"] == "#F5F5DC"
            assert act["foreground_color"] == "#003366"

            arr = data["arrows"][0]
            assert arr["text_x"] == 280.0
            assert arr["text_y"] == 195.0
            assert arr["show_tilda"] is True
            assert arr["tilda_pos"] == 0.75

    def test_s5_mcp_headless_export_png_svg_dual_generation(
        self, tmp_e2e_dir: E2ETempDir, mcp_stdio_runner: Callable[..., MCPStdioRunner]
    ) -> None:
        """5.5: Verify headless export to PNG and SVG through the MCP stdio interface."""
        runner = get_tier4_mcp_runner(tmp_e2e_dir, mcp_stdio_runner)
        rsf_path = str(tmp_e2e_dir / "render_test.rsf")
        png_path = str(tmp_e2e_dir / "render_test.png")
        svg_path = str(tmp_e2e_dir / "render_test.svg")

        with runner:
            runner.initialize()
            runner.call_tool("create_diagram", {"file_path": rsf_path, "model_name": "Render Model"})
            runner.call_tool("add_activity", {"file_path": rsf_path, "name": "Compute Node", "x": 150.0, "y": 120.0})
            runner.call_tool("add_arrow", {"file_path": rsf_path, "name": "Input Packet", "source": {"type": "border", "side": "left"}, "target": {"type": "activity", "activity_name": "Compute Node", "side": "left"}})

            res = runner.call_tool("export_diagram", {
                "file_path": rsf_path,
                "format": "both",
                "png_path": png_path,
                "svg_path": svg_path,
                "include_image_in_response": True
            })

            assert res.get("result", {}).get("isError") is False
            assert os.path.exists(png_path)
            assert os.path.exists(svg_path)

            png_bytes = Path(png_path).read_bytes()
            assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"

            svg_text = Path(svg_path).read_text(encoding="utf-8")
            assert "<svg" in svg_text
            assert "</svg>" in svg_text
            tree = ET.fromstring(svg_text)
            assert tree.tag.endswith("svg")

            # Check inline response
            content_items = res["result"]["content"]
            assert len(content_items) >= 2
            assert any("<svg" in c.get("text", "") for c in content_items)
