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

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal

from core.logger import get_logger
from pos.service import backup_service

logger = get_logger(__name__)


class _BackupWorker(QObject):
    """Copies in a background thread, so a slow or missing folder never blocks the sale."""

    failed = Signal(str)

    def __init__(self, on_failure) -> None:
        super().__init__()
        self._on_failure = on_failure
        # Python waits for the copy in progress before exiting
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Backup")
        self.failed.connect(self._show, Qt.ConnectionType.QueuedConnection)

    def _show(self, problem: str) -> None:
        self._on_failure(problem)

    def start(self, folder: str, pos_no: int) -> None:
        self._pool.submit(self._run, folder, pos_no)

    def _run(self, folder: str, pos_no: int) -> None:
        try:
            problem = backup_service.backup(folder, pos_no)
        except Exception as e:
            logger.exception("[BACKUP] Unexpected error: %s", e)
            problem = "No copy was saved. See the log file."
        if problem:
            try:
                self.failed.emit(problem)
            except RuntimeError:
                logger.debug("[BACKUP] Window already closed; failure not shown")


class BackupEvent:
    """Backup of the database: automatic at the closure and by button in the POS settings."""

    _backup_worker = None

    def _start_backup(self) -> None:
        """Copy the database in the background; the user is told only if it fails."""
        if not backup_service.is_supported():
            return
        try:
            if self._backup_worker is None:
                self._backup_worker = _BackupWorker(
                    lambda problem: self._warn_not_saved("The backup was not completed", problem)
                )
            settings = self.pos_settings
            self._backup_worker.start(settings.backup_folder or "", settings.pos_no_in_store)
        except Exception as e:
            logger.error("[BACKUP] Could not start: %s", e)

    def _backup_event(self) -> bool:
        """Choose the backup folder, make a copy there now and remember it for the closures."""
        from PySide6.QtWidgets import QFileDialog

        from core.i18n import tr
        from user_interface.form.message_form import MessageForm

        if not self.login_succeed:
            self._logout_event()
            return False
        window = self.interface.window
        if not backup_service.is_supported():
            MessageForm.show_error(window, "The backup was not completed", "Use the backup of the database server.")
            return False

        settings = self.pos_settings
        folder = settings.backup_folder
        if not folder or MessageForm.show_question(
            window, "Change the backup folder?", f"Current folder: {folder}"
        ) == "YES":
            folder = QFileDialog.getExistingDirectory(window, tr("Choose the backup folder"), folder or "")
            if not folder:
                return False
        try:
            backup_service.copy_to(Path(folder), settings.pos_no_in_store)
        except (OSError, sqlite3.Error) as e:
            logger.error("[BACKUP] Copy to '%s' failed: %s", folder, e)
            MessageForm.show_error(window, "The backup was not completed", f"No copy was saved. Check the folder {folder}")
            return False

        if folder != settings.backup_folder:
            try:
                settings.backup_folder = folder
                settings.save()
            except Exception as e:
                logger.error("[BACKUP] Could not save the folder: %s", e)
                self._warn_not_saved(
                    "Some changes were not saved",
                    "Check the data and try again. If it happens again, see the log file.",
                )
                return False
        MessageForm.show_info(window, "Backup saved", f"It will be repeated at every closure, in {folder}")
        return True
