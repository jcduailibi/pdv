"""
SaleFlex.PyPOS - Point of Sale Application
Copyright (C) 2025-2026 Mousavi.Tech

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU Affero General Public License for more details.

You should have received a copy of the GNU Affero General Public License
along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from core.i18n import tr


class ProductImportDialog(QDialog):
    """
    Shows what a product import will do before anything is saved.

    ``plan_for(remove_samples)`` returns the ImportPlan of the rows that were read.
    """

    def __init__(self, parent, file_name: str, read_problems: list, samples: int, plan_for) -> None:
        super().__init__(parent)
        self._read_problems = read_problems
        self._plan_for = plan_for
        self.setModal(True)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setFixedSize(760, 620)
        self.setStyleSheet(
            "QDialog { background-color: #37474F; } QLabel, QCheckBox { color: #FFFFFF; }"
            "QCheckBox::indicator { width: 26px; height: 26px; }"
            "QPlainTextEdit { background-color: #FFFFFF; color: #000000; }"
            "QPushButton { color: #FFFFFF; border-radius: 6px; } QPushButton:disabled { background-color: #78909C; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)

        title = QLabel(tr("IMPORT PRODUCTS"))
        title.setFont(QFont("Tahoma", 16, QFont.Weight.Bold))
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        name = QLabel(file_name)
        name.setFont(QFont("Tahoma", 11))
        name.setAlignment(Qt.AlignCenter)
        name.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(name)

        self._summary = QLabel()
        self._summary.setFont(QFont("Tahoma", 14))
        layout.addWidget(self._summary)

        self._samples = self._check(tr(f"Remove the {samples} sample products"), samples > 0)
        self._stock = self._check(tr("Replace the stock of products already registered"), False)
        self._samples.setVisible(samples > 0)
        self._samples.toggled.connect(self._refresh)
        layout.addWidget(self._samples)
        layout.addWidget(self._stock)

        self._list = QPlainTextEdit()
        self._list.setReadOnly(True)
        self._list.setFont(QFont("Tahoma", 11))
        layout.addWidget(self._list, 1)

        row = QHBoxLayout()
        cancel = self._button(tr("CANCEL"), "#C62828", self.reject)
        self._import = self._button("", "#2E7D32", self.accept)
        row.addWidget(cancel)
        row.addWidget(self._import)
        layout.addLayout(row)

        self._refresh()
        screen = QGuiApplication.primaryScreen()
        if screen:
            self.move(screen.availableGeometry().center() - self.rect().center())

    @staticmethod
    def _check(text: str, checked: bool) -> QCheckBox:
        box = QCheckBox(text)
        box.setFont(QFont("Tahoma", 12))
        box.setChecked(checked)
        return box

    def _button(self, text: str, color: str, on_click) -> QPushButton:
        button = QPushButton(text)
        button.setFont(QFont("Tahoma", 14))
        button.setMinimumHeight(56)
        button.setAutoDefault(False)
        button.setStyleSheet(f"QPushButton:enabled {{ background-color: {color}; }}")
        button.clicked.connect(on_click)
        return button

    def _refresh(self) -> None:
        plan = self._plan_for(self.remove_samples())
        problems = sorted(self._read_problems + plan.problems, key=lambda p: p.line)
        lines = [tr(f"New products: {plan.new}"), tr(f"Products to update: {plan.updated}")]
        if problems:
            lines.append(tr(f"Lines with a problem, left out: {len(problems)}"))
        self._summary.setText("\n".join(lines))
        self._stock.setVisible(plan.changes_stock)
        self._list.setPlainText("\n".join(str(p) for p in problems) or tr("No problems found in the spreadsheet."))
        self._import.setText(tr(f"IMPORT {len(plan.matches)}"))
        self._import.setEnabled(bool(plan.matches))

    def remove_samples(self) -> bool:
        return self._samples.isChecked()

    def update_stock(self) -> bool:
        return self._stock.isVisibleTo(self) and self._stock.isChecked()

    def confirmed(self) -> bool:
        return self.exec() == QDialog.DialogCode.Accepted
