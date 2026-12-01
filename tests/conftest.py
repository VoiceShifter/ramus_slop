"""Shared pytest configuration for the whole test suite.

One QApplication for the entire session.

Qt permits exactly one QApplication per process, but several test modules used
to create one inline (``if QApplication.instance() is None: QApplication([])``).
When such a module-scoped fixture goes out of scope, Python collects the
wrapper, which destroys the underlying C++ object. ``instance()`` then still
returns a dangling object, so the next widget construction aborts the
interpreter with SIGABRT - the suite passed module-by-module but died when run
whole.

A session-scoped fixture keeps it alive for the run and makes those inline
creations unnecessary.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# Must be set before PySide6 is imported anywhere; the GUI suites run headless
# in CI and in this sandbox (no display server).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session", autouse=True)
def qapp_session():
    """Create the single QApplication and hold it for the session."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    yield app if app is not None else QApplication([])


def ramus_sample_rsf() -> Path:
    """A ``.rsf`` archive written by the original Ramus, or skip.

    A handful of compatibility tests pin the load/merge-save behaviour against a
    file the original application produced - its qualifiers, attributes,
    qualifiers_attributes, plugins and attached files are exactly what a
    synthetic archive cannot reproduce. No such sample is distributed, so:

      * point ``RAMUS_SAMPLE_RSF`` at a real archive, or
      * drop ``as_is.rsf`` next to ``pyproject.toml``.

    Without either, those tests skip with a message saying so instead of failing
    or silently vanishing from the coverage report.
    """
    explicit = os.environ.get("RAMUS_SAMPLE_RSF")
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_file():
            return path
        pytest.skip(f"RAMUS_SAMPLE_RSF is not a file: {path}")
    default = Path(__file__).resolve().parents[1] / "as_is.rsf"
    if default.is_file():
        return default
    pytest.skip(
        "no original-Ramus sample: set RAMUS_SAMPLE_RSF=/path/to/model.rsf "
        "or put as_is.rsf beside pyproject.toml"
    )
