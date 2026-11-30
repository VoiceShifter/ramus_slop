"""ICOM Balance Validator for IDEF0 Diagrams.

Enforces arrow conservation across decomposition levels in compliance with
FIPS PUB 183 (§3.3.2.1, §3.3.6.1) and GOST R 50.1.028-2001 (п. 4.3.2.1, п. 4.3.6.1).
Zero GUI dependencies. Pure Python 3.12+ standard library.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from slop_ramus.core.enums import ConnectionType, PortSide
from slop_ramus.core.metamodel import ActivityBox, Crosspoint, Diagram
from slop_ramus.core.tunnels import is_soft_tunnel


def port_side_to_str(side: PortSide | int | str) -> str:
    """Converts a PortSide or integer/string to a canonical lowercase string.

    0 -> 'right'  (Output)
    1 -> 'bottom' (Mechanism)
    2 -> 'left'   (Input)
    3 -> 'top'    (Control)
    """
    if isinstance(side, str):
        s = side.strip().lower()
        mapping = {
            "right": "right",
            "output": "right",
            "o": "right",
            "0": "right",
            "bottom": "bottom",
            "mechanism": "bottom",
            "m": "bottom",
            "1": "bottom",
            "left": "left",
            "input": "left",
            "i": "left",
            "2": "left",
            "top": "top",
            "control": "top",
            "c": "top",
            "3": "top",
        }
        return mapping.get(s, "unknown")
    if side == PortSide.RIGHT or side == 0:
        return "right"
    if side == PortSide.BOTTOM or side == 1:
        return "bottom"
    if side == PortSide.LEFT or side == 2:
        return "left"
    if side == PortSide.TOP or side == 3:
        return "top"
    return "unknown"


@dataclass
class ICOMBalanceReport:
    """Comprehensive report detailing arrow conservation between parent and child diagrams."""

    is_balanced: bool
    missing_on_decomposition: list[str] = field(default_factory=list)
    phantom_on_decomposition: list[str] = field(default_factory=list)
    side_mismatches: list[dict[str, str]] = field(default_factory=list)
    dangling_sectors_count: int = 0
    details: list[str] = field(default_factory=list)

    # Optional metadata counters matching legacy RamusBridge
    context_boundary_arrows_count: int = 0
    decomposition_boundary_arrows_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Serializes report to dictionary for MCP tools and JSON inspection."""
        return {
            "is_balanced": self.is_balanced,
            "missing_on_decomposition": list(self.missing_on_decomposition),
            "phantom_on_decomposition": list(self.phantom_on_decomposition),
            "side_mismatches": [dict(m) for m in self.side_mismatches],
            "dangling_sectors_count": self.dangling_sectors_count,
            "details": list(self.details),
            "context_boundary_arrows_count": self.context_boundary_arrows_count,
            "decomposition_boundary_arrows_count": self.decomposition_boundary_arrows_count,
        }


def count_dangling_sectors(diagram: Diagram | None) -> int:
    """Counts orphaned or incomplete arrow sectors on a diagram.

    A sector is dangling if:
    1. Either endpoint port is None.
    2. A port is marked FUNCTION but activity_id is None or not in diagram.activities.
    3. A port is marked SPOT and:
       - crosspoint_id is None or not found in diagram.crosspoints.
       - for boundary stubs (is_dlevel=True with opposite port marked BORDER):
         total connections < 1.
       - for all other sectors:
         crosspoint has < 2 total connections, OR
         segment starts at crosspoint but crosspoint has no incoming segments (len(in_segment_ids) == 0), OR
         segment ends at crosspoint but crosspoint has no outgoing segments (len(out_segment_ids) == 0).
    """
    if diagram is None or not hasattr(diagram, "segments"):
        return 0

    crosspoints_by_id: dict[str, Crosspoint] = {
        cp.id: cp for cp in getattr(diagram, "crosspoints", [])
    }
    activity_ids: set[str] = {
        box.id for box in getattr(diagram, "activities", [])
    }

    dangling_count = 0
    for s in diagram.segments:
        if s.start_port is None or s.end_port is None:
            dangling_count += 1
            continue

        is_dangling = False

        # Validate start port
        if s.start_port.connection_type == ConnectionType.FUNCTION:
            if (
                not s.start_port.activity_id
                or s.start_port.activity_id not in activity_ids
            ):
                is_dangling = True
        elif s.start_port.connection_type == ConnectionType.SPOT:
            cp_id = s.start_port.crosspoint_id
            if not cp_id or cp_id not in crosspoints_by_id:
                is_dangling = True
            else:
                cp = crosspoints_by_id[cp_id]
                total_conns = len(cp.in_segment_ids) + len(cp.out_segment_ids)
                if getattr(cp, "is_dlevel", False) and s.end_port.connection_type == ConnectionType.BORDER:
                    # Feature 15: Outgoing boundary stub awaiting internal connection
                    if total_conns < 1:
                        is_dangling = True
                else:
                    if total_conns < 2 or len(cp.in_segment_ids) == 0:
                        is_dangling = True

        # Validate end port
        if not is_dangling:
            if s.end_port.connection_type == ConnectionType.FUNCTION:
                if (
                    not s.end_port.activity_id
                    or s.end_port.activity_id not in activity_ids
                ):
                    is_dangling = True
            elif s.end_port.connection_type == ConnectionType.SPOT:
                cp_id = s.end_port.crosspoint_id
                if not cp_id or cp_id not in crosspoints_by_id:
                    is_dangling = True
                else:
                    cp = crosspoints_by_id[cp_id]
                    total_conns = len(cp.in_segment_ids) + len(cp.out_segment_ids)
                    if getattr(cp, "is_dlevel", False) and s.start_port.connection_type == ConnectionType.BORDER:
                        # Feature 15: Incoming boundary stub awaiting internal connection
                        if total_conns < 1:
                            is_dangling = True
                    else:
                        if total_conns < 2 or len(cp.out_segment_ids) == 0:
                            is_dangling = True

        if is_dangling:
            dangling_count += 1

    return dangling_count


def validate_icom_balance(
    parent_diagram: Diagram | None,
    child_diagram: Diagram | None,
    parent_activity_id: str | None = None,
) -> ICOMBalanceReport:
    """Validates arrow conservation between a parent diagram activity and child decomposition.

    Enforces multi-set conservation of (stream_name, side) tuples between parent
    activity box ports and child diagram boundary ports in compliance with
    FIPS PUB 183 (§3.3.2.1, §3.3.6.1) and GOST R 50.1.028-2001 (п. 4.3.2.1, п. 4.3.6.1).
    """
    details: list[str] = []

    if parent_diagram is None or child_diagram is None:
        details.append("Parent diagram or child diagram is None.")
        return ICOMBalanceReport(is_balanced=False, details=details)

    # 1. Resolve parent activity box
    target_box: ActivityBox | None = None
    if parent_activity_id:
        target_box = next(
            (b for b in parent_diagram.activities if b.id == parent_activity_id),
            None,
        )
    elif child_diagram.parent_activity_id:
        target_box = next(
            (
                b
                for b in parent_diagram.activities
                if b.id == child_diagram.parent_activity_id
            ),
            None,
        )
    elif len(parent_diagram.activities) == 1:
        # Context diagram (A-0) standard single box
        target_box = parent_diagram.activities[0]

    if target_box is None:
        details.append(
            f"Could not resolve parent activity box in parent diagram '{parent_diagram.title}'."
        )
        return ICOMBalanceReport(is_balanced=False, details=details)

    # 2. Collect parent boundary arrows connected to target_box
    parent_boundary_list: list[tuple[str, str]] = []
    for s in parent_diagram.segments:
        stream_name = (s.stream_name or "").strip()
        if not stream_name:
            continue

        # Check start connection to target box (Output / outgoing). A tunneled
        # end is not part of this level's boundary.
        if (
            s.start_port
            and s.start_port.activity_id == target_box.id
            and not is_soft_tunnel(parent_diagram, s, True)
        ):
            parent_boundary_list.append(
                (stream_name, port_side_to_str(s.start_port.side))
            )

        # Check end connection to target box (Input, Control, Mechanism / incoming)
        if (
            s.end_port
            and s.end_port.activity_id == target_box.id
            and not is_soft_tunnel(parent_diagram, s, False)
        ):
            parent_boundary_list.append(
                (stream_name, port_side_to_str(s.end_port.side))
            )

    # 3. Collect child boundary arrows and count dangling sectors
    child_boundary_list: list[tuple[str, str]] = []
    dangling_count = count_dangling_sectors(child_diagram)

    for s in child_diagram.segments:
        stream_name = (s.stream_name or "").strip()
        if not stream_name:
            continue

        start_is_border = False
        start_side_str = ""
        # Boundary start port (Input, Control, Mechanism entry stub or pass-through entry)
        if (
            s.start_port
            and s.start_port.connection_type == ConnectionType.BORDER
            and not is_soft_tunnel(child_diagram, s, True)
        ):
            start_is_border = True
            start_side_str = port_side_to_str(s.start_port.side)
            child_boundary_list.append((stream_name, start_side_str))

        # Boundary end port (Output exit stub or pass-through exit)
        if (
            s.end_port
            and s.end_port.connection_type == ConnectionType.BORDER
            and not is_soft_tunnel(child_diagram, s, False)
        ):
            end_side_str = port_side_to_str(s.end_port.side)
            # Avoid duplicate registration when start_port and end_port share
            # an identical border side (mock stubs).
            if not (start_is_border and start_side_str == end_side_str):
                child_boundary_list.append((stream_name, end_side_str))

    # 4. Reconcile exact matches and compute discrepancies via Multi-set / Counter
    remaining_parent = Counter(parent_boundary_list)
    remaining_child = Counter(child_boundary_list)

    # Reconcile exact matches (stream_name, side)
    for item, p_count in list(remaining_parent.items()):
        if item in remaining_child:
            matched = min(p_count, remaining_child[item])
            remaining_parent[item] -= matched
            remaining_child[item] -= matched
            if remaining_parent[item] == 0:
                del remaining_parent[item]
            if remaining_child[item] == 0:
                del remaining_child[item]

    # Group remaining items by stream name
    parent_by_stream: dict[str, list[str]] = {}
    for (name, side), count in remaining_parent.items():
        parent_by_stream.setdefault(name, []).extend([side] * count)

    child_by_stream: dict[str, list[str]] = {}
    for (name, side), count in remaining_child.items():
        child_by_stream.setdefault(name, []).extend([side] * count)

    all_stream_names = sorted(set(parent_by_stream.keys()) | set(child_by_stream.keys()))

    missing_on_decomp: list[str] = []
    phantom_on_decomp: list[str] = []
    side_mismatches: list[dict[str, str]] = []

    for name in all_stream_names:
        # Sort sides for deterministic, segment-order-independent matching
        p_sides = sorted(parent_by_stream.get(name, []))
        c_sides = sorted(child_by_stream.get(name, []))

        # Reconcile side mismatches where stream exists on both diagrams with differing sides
        pair_count = min(len(p_sides), len(c_sides))
        for i in range(pair_count):
            p_side = p_sides[i]
            c_side = c_sides[i]
            side_mismatches.append(
                {
                    "stream": name,
                    "parent_side": p_side,
                    "child_side": c_side,
                }
            )
            details.append(
                f"Stream '{name}' side mismatch: parent specifies '{p_side}', child specifies '{c_side}'."
            )

        # Remaining parent sides are missing from child
        for p_side in p_sides[pair_count:]:
            missing_on_decomp.append(name)
            details.append(
                f"Stream '{name}' (ICOM: {p_side}) is defined on parent activity '{target_box.name}' but missing from child boundary."
            )

        # Remaining child sides are phantom on child
        for c_side in c_sides[pair_count:]:
            phantom_on_decomp.append(name)
            details.append(
                f"Stream '{name}' (ICOM: {c_side}) is present on child boundary but missing from parent activity '{target_box.name}'."
            )

    if dangling_count > 0:
        details.append(
            f"Found {dangling_count} dangling/incomplete sector(s) on child diagram."
        )

    # 5. Evaluate strict balance invariant
    is_balanced = (
        len(missing_on_decomp) == 0
        and len(phantom_on_decomp) == 0
        and len(side_mismatches) == 0
        and dangling_count == 0
    )

    if is_balanced:
        details.append(
            "ICOM balance verified successfully: all streams and roles are conserved."
        )

    return ICOMBalanceReport(
        is_balanced=is_balanced,
        missing_on_decomposition=missing_on_decomp,
        phantom_on_decomposition=phantom_on_decomp,
        side_mismatches=side_mismatches,
        dangling_sectors_count=dangling_count,
        details=details,
        context_boundary_arrows_count=len(parent_boundary_list),
        decomposition_boundary_arrows_count=len(child_boundary_list),
    )
