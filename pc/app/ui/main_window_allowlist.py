"""Allow-list editor dialog (run commands the phone may trigger)."""
from __future__ import annotations

from typing import Any, Dict, List

from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)


def _cmd_str(command: Any) -> str:
    if isinstance(command, list):
        return " ".join(str(c) for c in command)
    return str(command or "")


class AllowlistDialog(QDialog):
    def __init__(self, entries: List[Dict[str, Any]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Run allow-list")
        self.setModal(True)
        self.resize(560, 320)
        root = QVBoxLayout(self)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["id", "label", "command"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table)
        for e in entries:
            self._add_row(e.get("id", ""), e.get("label", ""), _cmd_str(e.get("command")))
        row = QHBoxLayout()
        add = QPushButton("+ Add")
        add.clicked.connect(lambda: self._add_row("", "", ""))
        rem = QPushButton("- Remove")
        rem.clicked.connect(self._remove_row)
        row.addWidget(add)
        row.addWidget(rem)
        row.addStretch(1)
        ok = QPushButton("Save")
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        root.addLayout(row)

    def _add_row(self, eid: str, label: str, command: str) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(eid))
        self.table.setItem(r, 1, QTableWidgetItem(label))
        self.table.setItem(r, 2, QTableWidgetItem(command))

    def _remove_row(self) -> None:
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def entries(self) -> List[Dict[str, Any]]:
        out = []
        for r in range(self.table.rowCount()):
            eid = self.table.item(r, 0).text().strip()
            label = self.table.item(r, 1).text().strip()
            command = self.table.item(r, 2).text().strip()
            if eid and command:
                out.append({"id": eid, "label": label or eid, "command": command})
        return out