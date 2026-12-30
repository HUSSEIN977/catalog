"""A plain read-only table for long lists."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QTableView

from ui import theme


class Rows(QAbstractTableModel):
    def __init__(self, headers: tuple[str, ...], cells: Callable, color: Callable):
        super().__init__()
        self.headers, self.cells, self.color, self.items = headers, cells, color, []

    def show(self, items: list) -> None:
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.headers[section]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.cells(self.items[index.row()])[index.column()]
        if role == Qt.ItemDataRole.ForegroundRole:
            color = self.color(self.items[index.row()], index.column())
            return QColor(color) if color else None
        return None


class RowTable(QTableView):
    def __init__(self, columns: tuple[tuple[str, int], ...], cells: Callable, color: Callable):
        super().__init__()
        self.rows = Rows(tuple(name for name, _ in columns), cells, color)
        self.setModel(self.rows)
        for index, (_, width) in enumerate(columns):
            self.setColumnWidth(index, width)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        theme.rows(self, 32)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def chosen(self) -> list:
        return [self.rows.items[i.row()] for i in self.selectionModel().selectedRows()]
