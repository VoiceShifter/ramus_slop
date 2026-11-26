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
