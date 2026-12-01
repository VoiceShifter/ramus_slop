"""Core IDEF0 and Ramus Enumerations.

Zero GUI dependencies. Pure Python 3.12+ standard library.
"""

from enum import IntEnum


class PortSide(IntEnum):
    """IDEF0 ICOM port sides matching legacy Ramus MovingPanel:

    - RIGHT = 0: Output (O)
    - BOTTOM = 1: Mechanism (M)
    - LEFT = 2: Input (I)
    - TOP = 3: Control (C)
    """

    RIGHT = 0
    BOTTOM = 1
    LEFT = 2
    TOP = 3

    @property
    def icom_letter(self) -> str:
        """Single-letter IDEF0 ICOM abbreviation: 'O', 'M', 'I', 'C'."""
        mapping = {
            PortSide.RIGHT: "O",
            PortSide.BOTTOM: "M",
            PortSide.LEFT: "I",
            PortSide.TOP: "C",
        }
        return mapping[self]

    @property
    def role_name(self) -> str:
        """Full semantic role name: 'output', 'mechanism', 'input', 'control'."""
        mapping = {
            PortSide.RIGHT: "output",
            PortSide.BOTTOM: "mechanism",
            PortSide.LEFT: "input",
            PortSide.TOP: "control",
        }
        return mapping[self]

    @property
    def opposite(self) -> "PortSide":
        """Opposite port side: RIGHT <-> LEFT, BOTTOM <-> TOP."""
        return PortSide((self.value + 2) % 4)

    @property
    def is_horizontal(self) -> bool:
        """True if LEFT or RIGHT."""
        return self in (PortSide.LEFT, PortSide.RIGHT)

    @property
    def is_vertical(self) -> bool:
        """True if TOP or BOTTOM."""
        return self in (PortSide.TOP, PortSide.BOTTOM)

    @classmethod
    def from_str(cls, value: str) -> "PortSide":
        """Parse from name, letter, or string integer (case-insensitive)."""
        v = value.strip().upper()
        name_map = {
            "RIGHT": cls.RIGHT,
            "O": cls.RIGHT,
            "OUTPUT": cls.RIGHT,
            "0": cls.RIGHT,
            "BOTTOM": cls.BOTTOM,
            "M": cls.BOTTOM,
            "MECHANISM": cls.BOTTOM,
            "1": cls.BOTTOM,
            "LEFT": cls.LEFT,
            "I": cls.LEFT,
            "INPUT": cls.LEFT,
            "2": cls.LEFT,
            "TOP": cls.TOP,
            "C": cls.TOP,
            "CONTROL": cls.TOP,
            "3": cls.TOP,
        }
        if v in name_map:
            return name_map[v]
        raise ValueError(f"Unknown PortSide representation: {value!r}")


class ConnectionType(IntEnum):
    """SectorBorder connection types matching legacy Ramus SectorBorder:

    - BORDER = 0: Attached to diagram boundary (external stub)
    - FUNCTION = 1: Attached to activity box port
    - SPOT = 2: Attached to junction crosspoint
    """

    BORDER = 0
    FUNCTION = 1
    SPOT = 2

    @property
    def is_border(self) -> bool:
        return self == ConnectionType.BORDER

    @property
    def is_function(self) -> bool:
        return self == ConnectionType.FUNCTION

    @property
    def is_spot(self) -> bool:
        return self == ConnectionType.SPOT

    @classmethod
    def from_str(cls, value: str) -> "ConnectionType":
        """Parse from name or string integer (case-insensitive)."""
        v = value.strip().upper()
        mapping = {
            "BORDER": cls.BORDER,
            "BOUNDARY": cls.BORDER,
            "0": cls.BORDER,
            "FUNCTION": cls.FUNCTION,
            "ACTIVITY": cls.FUNCTION,
            "BOX": cls.FUNCTION,
            "1": cls.FUNCTION,
            "SPOT": cls.SPOT,
            "JUNCTION": cls.SPOT,
            "CROSSPOINT": cls.SPOT,
            "2": cls.SPOT,
        }
        if v in mapping:
            return mapping[v]
        raise ValueError(f"Unknown ConnectionType representation: {value!r}")


class CrosspointType(IntEnum):
    """Crosspoint branching semantics matching legacy Ramus Crosspoint:

    - ONE_IN = 0: Fork / Branch (1 incoming sector, multiple outgoing sectors)
    - ONE_OUT = 1: Join / Merge (multiple incoming sectors, 1 outgoing sector)
    """

    ONE_IN = 0
    ONE_OUT = 1

    @property
    def is_fork(self) -> bool:
        return self == CrosspointType.ONE_IN

    @property
    def is_join(self) -> bool:
        return self == CrosspointType.ONE_OUT

    @classmethod
    def from_str(cls, value: str) -> "CrosspointType":
        """Parse from name or string integer (case-insensitive)."""
        v = value.strip().upper()
        mapping = {
            "ONE_IN": cls.ONE_IN,
            "FORK": cls.ONE_IN,
            "BRANCH": cls.ONE_IN,
            "SPLIT": cls.ONE_IN,
            "0": cls.ONE_IN,
            "ONE_OUT": cls.ONE_OUT,
            "JOIN": cls.ONE_OUT,
            "MERGE": cls.ONE_OUT,
            "1": cls.ONE_OUT,
        }
        if v in mapping:
            return mapping[v]
        raise ValueError(f"Unknown CrosspointType representation: {value!r}")


class TunnelType(IntEnum):
    """Tunnel bracket types matching legacy Ramus Crosspoint:

    - HARD = 0: Square brackets [] (untracked external boundary arrow)
    - SOFT = 1: Round parentheses () (arrow local to decomposition / not on parent)
    - NONE = 2: No tunneling brackets
    - SIMPLE_SOFT = 3: Soft tunnel variant without propagating control attributes
    """

    HARD = 0
    SOFT = 1
    NONE = 2
    SIMPLE_SOFT = 3

    @property
    def is_tunneled(self) -> bool:
        return self != TunnelType.NONE

    @property
    def bracket_str(self) -> str:
        if self == TunnelType.HARD:
            return "[]"
        if self in (TunnelType.SOFT, TunnelType.SIMPLE_SOFT):
            return "()"
        return ""

    @classmethod
    def from_str(cls, value: str) -> "TunnelType":
        """Parse from name, brackets, or string integer (case-insensitive)."""
        v = value.strip().upper()
        mapping = {
            "HARD": cls.HARD,
            "[]": cls.HARD,
            "SQUARE": cls.HARD,
            "0": cls.HARD,
            "SOFT": cls.SOFT,
            "()": cls.SOFT,
            "PARENTHESES": cls.SOFT,
            "1": cls.SOFT,
            "NONE": cls.NONE,
            "": cls.NONE,
            "2": cls.NONE,
            "SIMPLE_SOFT": cls.SIMPLE_SOFT,
            "SIMPLE": cls.SIMPLE_SOFT,
            "3": cls.SIMPLE_SOFT,
        }
        if v in mapping:
            return mapping[v]
        raise ValueError(f"Unknown TunnelType representation: {value!r}")


class FunctionType(IntEnum):
    """What an activity box represents (Ramus' ``Function.TYPE_*``).

    Values 0-4 are process classifications: Ramus draws them as ordinary
    IDEF0 boxes and they only differ in reports. From ``TYPE_EXTERNAL_REFERENCE``
    up the row is no longer a process: it cannot be decomposed, and it gets its
    own outline.

    The spellings are Ramus' own (``PROCESS_KOMPLEX``, not "complex") and are
    what the .rsf table and the MCP/JSON surfaces use, so they round-trip.
    """

    PROCESS_KOMPLEX = 0
    PROCESS = 1
    PROCESS_PART = 2
    OPERATION = 3
    ACTION = 4
    EXTERNAL_REFERENCE = 1001
    DATA_STORE = 1002
    DFDS_ROLE = 1003

    @property
    def is_process(self) -> bool:
        """True for the drawable process classifications (0-4)."""
        return self < FunctionType.EXTERNAL_REFERENCE

    @property
    def label(self) -> str:
        """Human-readable name for the properties dialog."""
        return {
            FunctionType.PROCESS_KOMPLEX: "Process (complex)",
            FunctionType.PROCESS: "Process",
            FunctionType.PROCESS_PART: "Process part",
            FunctionType.OPERATION: "Operation",
            FunctionType.ACTION: "Action",
            FunctionType.EXTERNAL_REFERENCE: "External reference",
            FunctionType.DATA_STORE: "Data store",
            FunctionType.DFDS_ROLE: "Role (DFDS)",
        }[self]

    @classmethod
    def from_str(cls, value: str | int) -> "FunctionType":
        """Parse a name ("process_part", "data-store") or an integer."""
        if isinstance(value, FunctionType):
            return value
        if isinstance(value, int):
            return cls(value)
        v = value.strip().upper().replace("-", "_").replace(" ", "_")
        try:
            return cls(int(v))
        except ValueError:
            pass
        if v in cls.__members__:
            return cls[v]
        raise ValueError(f"Unknown FunctionType representation: {value!r}")


class FunctionStatus(IntEnum):
    """Status of an activity (Ramus' ``Status.STATUS_NAMES``).

    Names are Ramus' own - including ``recomended`` - because they are what
    rounds through ``attribute_statuses``. The .rsf stores an integer.
    """

    WORKING = 0
    DRAFT = 1
    RECOMMENDED = 2
    PUBLICATION = 3
    OTHER = 4

    @property
    def ramus_name(self) -> str:
        return ("working", "draft", "recomended", "publication", "other")[int(self)]

    @property
    def label(self) -> str:
        return ("Working", "Draft", "Recommended", "Publication", "Other")[int(self)]

    @classmethod
    def from_str(cls, value: "str | int") -> "FunctionStatus":
        if isinstance(value, int):
            try:
                return cls(value)
            except ValueError:
                return cls.WORKING
        v = str(value).strip().lower()
        return {
            "working": cls.WORKING, "work": cls.WORKING, "0": cls.WORKING,
            "draft": cls.DRAFT, "1": cls.DRAFT,
            "recomended": cls.RECOMMENDED, "recommended": cls.RECOMMENDED,
            "2": cls.RECOMMENDED,
            "publication": cls.PUBLICATION, "published": cls.PUBLICATION,
            "3": cls.PUBLICATION,
            "other": cls.OTHER, "4": cls.OTHER, "": cls.WORKING,
        }.get(v, cls.WORKING)


class DiagramType(IntEnum):
    """Notation of a level (Ramus' ``MovingArea.DIAGRAM_TYPE_*``).

    The type belongs to the *function* being decomposed - it decides how that
    function's child level is drawn - so it is stored per activity and copied
    onto the child diagram when the level is created or loaded.
    """

    IDEF0 = 0
    DFD = 1
    DFDS = 2

    @property
    def label(self) -> str:
        return ("IDEF0", "DFD", "DFDS")[int(self)]

    @classmethod
    def from_str(cls, value: "str | int") -> "DiagramType":
        if isinstance(value, int):
            try:
                return cls(value)
            except ValueError:
                return cls.IDEF0
        v = str(value).strip().lower()
        return {
            "idef0": cls.IDEF0, "idef": cls.IDEF0, "0": cls.IDEF0, "": cls.IDEF0,
            "dfd": cls.DFD, "1": cls.DFD,
            "dfds": cls.DFDS, "role": cls.DFDS, "2": cls.DFDS,
        }.get(v, cls.IDEF0)
