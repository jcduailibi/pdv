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
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from core.i18n import tr
from core.passwords import password_problem


class PasswordDialog(QDialog):
    """
    Modal password entry, by physical keyboard or by the digits on the dialog.

    Either asks for one password (authorization) or for a new one, typed twice.
    """

    def __init__(self, parent, title: str, message: str, new_for: str | None = None) -> None:
        super().__init__(parent)
        self._new_for = new_for
        self._password: str | None = None
        self.setModal(True)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setFixedWidth(440)
        self.setStyleSheet(
            "QDialog { background-color: #37474F; } QLabel { color: #FFFFFF; }"
            "QLineEdit { background-color: #FFFFFF; color: #000000; border-radius: 4px; padding: 6px; }"
            "QPushButton { background-color: #546E7A; color: #FFFFFF; border-radius: 6px; }"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(self._label(title, 14, bold=True))
        layout.addWidget(self._label(message, 11))

        self._edits = [self._add_field(layout, "New password" if new_for is not None else "Password")]
        if new_for is not None:
            self._edits.append(self._add_field(layout, "Repeat the password"))

        self._error = self._label("", 11)
        self._error.setStyleSheet("color: #FFD54F;")
        self._error.setMinimumHeight(40)
        layout.addWidget(self._error)

        grid = QGridLayout()
        for i, key in enumerate(("7", "8", "9", "4", "5", "6", "1", "2", "3", "0")):
            grid.addWidget(self._button(key, lambda _=False, k=key: self._type(k)), i // 3, i % 3)
        grid.addWidget(self._button("⌫", lambda: self._type(None)), 3, 1, 1, 2)
        layout.addLayout(grid)

        row = QHBoxLayout()
        cancel = self._button(tr("CANCEL"), self.reject)
        cancel.setStyleSheet("background-color: #C62828;")
        confirm = self._button(tr("CONFIRM"), self._confirm)
        confirm.setStyleSheet("background-color: #2E7D32;")
        row.addWidget(cancel)
        row.addWidget(confirm)
        layout.addLayout(row)

        self._edits[0].setFocus()
        self.adjustSize()
        screen = QGuiApplication.primaryScreen()
        if screen:
            self.move(screen.availableGeometry().center() - self.rect().center())

    @staticmethod
    def _label(text: str, size: int, bold: bool = False) -> QLabel:
        label = QLabel(tr(text))
        label.setFont(QFont("Tahoma", size, QFont.Weight.Bold if bold else QFont.Weight.Normal))
        label.setAlignment(Qt.AlignCenter)
        label.setWordWrap(True)
        return label

    def _add_field(self, layout: QVBoxLayout, placeholder: str) -> QLineEdit:
        edit = QLineEdit(self)
        edit.setEchoMode(QLineEdit.EchoMode.Password)
        edit.setMaxLength(100)
        edit.setFont(QFont("Tahoma", 14))
        edit.setPlaceholderText(tr(placeholder))
        edit.returnPressed.connect(self._confirm)
        layout.addWidget(edit)
        return edit

    def _button(self, text: str, on_click) -> QPushButton:
        button = QPushButton(text, self)
        button.setFont(QFont("Tahoma", 14))
        button.setMinimumHeight(48)
        button.setAutoDefault(False)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # digits go to the field in use
        button.clicked.connect(on_click)
        return button

    def _type(self, digit: str | None) -> None:
        edit = next((e for e in self._edits if e.hasFocus()), self._edits[0])
        if digit is None:
            edit.backspace()
        else:
            edit.insert(digit)

    def _confirm(self) -> None:
        password = self._edits[0].text()
        if self._new_for is None:
            if not password:
                return
        else:
            if self._edits[0].hasFocus() and not self._edits[1].text():
                self._edits[1].setFocus()
                return
            problem = password_problem(password, self._new_for)
            if not problem and password != self._edits[1].text():
                problem = "The two passwords are different."
            if problem:
                self._error.setText(tr(problem))
                for edit in self._edits:
                    edit.clear()
                self._edits[0].setFocus()
                return
        self._password = password
        self.accept()

    @classmethod
    def _ask(cls, *args, **kwargs) -> str | None:
        dialog = cls(*args, **kwargs)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        return dialog._password if accepted else None

    @classmethod
    def ask_authorization(cls, parent) -> str | None:
        """Return the typed password, or None if cancelled."""
        return cls._ask(parent, "MANAGER AUTHORIZATION", "Ask a manager to type their password.")

    @classmethod
    def ask_new_password(cls, parent, user_name: str) -> str | None:
        """Return a new valid password, or None if cancelled."""
        return cls._ask(
            parent, "CREATE YOUR PASSWORD", "Use at least 6 characters and do not share it.", new_for=user_name
        )
