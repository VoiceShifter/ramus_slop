"""slop_ramus.core: Pure Python 3.12+ IDEF0 domain metamodel and geometry engine.

Zero external GUI dependencies. Runs in any headless or server environment.
"""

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

# Grouped by section (Enums / Geometry / Metamodel) to mirror the
# import order above, so this is deliberately not alphabetical.
__all__ = [  # noqa: RUF022
    # Enums
    "PortSide",
    "ConnectionType",
    "CrosspointType",
    "TunnelType",
    # Geometry
    "OrdinateType",
    "Ordinate",
    "Point",
    "FRectangle",
    # Metamodel
    "Port",
    "Stream",
    "ArrowSegment",
    "Crosspoint",
    "ActivityBox",
    "Diagram",
    # Balance
    "port_side_to_str",
    "ICOMBalanceReport",
    "count_dangling_sectors",
    "validate_icom_balance",
    # Decomposition
    "PART_SECTOR_LENGTH",
    "PART_SPACE",
    "DEFAULT_DIAGRAM_WIDTH",
    "DEFAULT_DIAGRAM_HEIGHT",
    "calculate_proportional_position",
    "generate_boundary_stub",
    "derive_child_node_index",
    "decompose_activity",
]
