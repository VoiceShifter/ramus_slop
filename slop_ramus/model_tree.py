"""The whole model hierarchy in one panel.

The canvas navigates one level at a time (breadcrumbs, drill-down), which is
fine until a model grows a few levels deep. The original Ramus shows a tree;
here a click opens that level, and the row for the level on screen is
selected.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

from slop_ramus.core.metamodel import Diagram


class ModelTree(QTreeWidget):
    """One row per diagram, nested by decomposition."""

    diagramActivated = Signal(str)  # diagram id

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._win = window
        self.setHeaderHidden(True)
        self.setUniformRowHeights(True)
        self.setEditTriggers(QTreeWidget.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.setToolTip("Model hierarchy - click a level to open it")
        self.itemClicked.connect(self._activate_item)
        self.itemActivated.connect(self._activate_item)

    # -- contents --------------------------------------------------------

    def rebuild(self) -> None:
        """Re-create the rows, keeping whatever the user had expanded."""
        expanded = {
            item.data(0, Qt.ItemDataRole.UserRole)
            for item in self.iter_items()
            if item.isExpanded()
        }
        self.blockSignals(True)
        self.clear()
        self._add(self._win.root_diagram(), None)
        self.blockSignals(False)
        for item in self.iter_items():
            item.setExpanded(
                item.data(0, Qt.ItemDataRole.UserRole) in expanded
                or item.parent() is None
            )
        self.sync_active()

    def _add(
        self, diagram: Diagram, parent: QTreeWidgetItem | None
    ) -> QTreeWidgetItem:
        item = QTreeWidgetItem([self._label(diagram)])
        item.setData(0, Qt.ItemDataRole.UserRole, diagram.id)
        item.setToolTip(0, self._tooltip(diagram))
        if parent is None:
            self.addTopLevelItem(item)
        else:
            parent.addChild(item)
        for child in sorted(diagram.child_diagrams, key=lambda d: d.node_index):
            self._add(child, item)
        return item

    @staticmethod
    def _label(diagram: Diagram) -> str:
        index = (diagram.node_index or diagram.id).strip()
        title = (diagram.title or "").strip()
        return f"{index}   {title}" if title else index

    @staticmethod
    def _tooltip(diagram: Diagram) -> str:
        return (
            f"{diagram.title}\n"
            f"{len(diagram.activities)} boxes, {len(diagram.segments)} arrows"
        )

    def iter_items(self) -> Iterator[QTreeWidgetItem]:
        stack = [
            item
            for item in (
                self.topLevelItem(i) for i in range(self.topLevelItemCount())
            )
            if item is not None
        ]
        while stack:
            item = stack.pop()
            yield item
            stack.extend(
                child
                for child in (item.child(i) for i in range(item.childCount()))
                if child is not None
            )

    # -- navigation ------------------------------------------------------

    def sync_active(self) -> None:
        """Select the row of the level the canvas is showing."""
        active = self._win.active_diagram()
        for item in self.iter_items():
            if item.data(0, Qt.ItemDataRole.UserRole) == active.id:
                self.blockSignals(True)
                parent = item.parent()
                while parent is not None:
                    parent.setExpanded(True)
                    parent = parent.parent()
                # Also open the current level: its decompositions are what the
                # next click is usually for.
                item.setExpanded(True)
                self.setCurrentItem(item)
                self.scrollToItem(item)
                self.blockSignals(False)
                return

    def _activate_item(
        self, item: QTreeWidgetItem, _column: int = 0
    ) -> None:
        diagram_id = item.data(0, Qt.ItemDataRole.UserRole)
        if diagram_id:
            self.diagramActivated.emit(str(diagram_id))
