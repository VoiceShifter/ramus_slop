"""Logging setup shared by the editor, viewer and MCP entry points.

Nothing here is imported by the core modules: each of those simply calls
``logging.getLogger(__name__)``, so importing ``slop_ramus.core.*`` stays
free of side effects and the library never configures the root logger
behind an application's back.

Set ``SLOP_RAMUS_LOG`` to a level name (``DEBUG``, ``INFO``, ``WARNING``,
...) to see diagnostics on stderr; unset means ``WARNING``, which keeps the
GUI quiet but still records anything that goes wrong.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import TextIO

ENV_VAR = "SLOP_RAMUS_LOG"
DEFAULT_LEVEL = "WARNING"
_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"


def configure(level: str | None = None, *, stream: TextIO | None = None) -> int:
    """Configure the root logger once and return the numeric level used.

    Args:
        level: Level name; defaults to ``$SLOP_RAMUS_LOG`` then ``WARNING``.
        stream: Output stream; defaults to stderr.

    Returns:
        The numeric logging level that is now active.
    """
    name = (level or os.environ.get(ENV_VAR) or DEFAULT_LEVEL).strip().upper()
    numeric = getattr(logging, name, None)
    if not isinstance(numeric, int):
        numeric = logging.WARNING
        name = DEFAULT_LEVEL

    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(stream or sys.stderr)
        handler.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(handler)
    root.setLevel(numeric)
    logging.getLogger(__name__).debug("logging configured at %s", name)
    return numeric
