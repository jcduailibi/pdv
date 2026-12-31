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
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog

from core.i18n import tr
from core.logger import get_logger

logger = get_logger(__name__)


class ProductImportEvent:
    """Import of products from a spreadsheet, and the empty spreadsheet to fill in."""

    def _product_import_event(self) -> bool:
        from data_layer.engine import Engine
        from pos.service import backup_service
        from pos.service.product_import_service import make_plan, run_import, sample_products
        from pos.service.product_sheet import SheetError, read_sheet
        from user_interface.form.message_form import MessageForm
        from user_interface.form.product_import_dialog import ProductImportDialog

        if not self.login_succeed:
            self._logout_event()
            return False
        window = self.interface.window
        path, _ = QFileDialog.getOpenFileName(
            window, tr("Choose the product spreadsheet"), "", tr("Spreadsheets") + " (*.xlsx *.xlsm *.csv *.txt)"
        )
        if not path:
            return False
        try:
            rows, problems = self._waiting(read_sheet, path)
        except SheetError as e:
            logger.warning("[PRODUCT_IMPORT] %s: %s (%r)", path, e, e.__cause__)
            MessageForm.show_error(window, "The spreadsheet was not imported", str(e))
            return False

        with Engine().get_session() as session:
            dialog = ProductImportDialog(
                window, Path(path).name, problems, len(sample_products(session)),
                lambda remove_samples: make_plan(session, rows, remove_samples),
            )
            confirmed = dialog.confirmed()
            remove_samples, update_stock = dialog.remove_samples(), dialog.update_stock()
            dialog.deleteLater()
        if not confirmed:
            return False

        if backup_service.is_supported():
            try:
                self._waiting(backup_service.copy_beside_database, self.pos_settings.pos_no_in_store)
            except (OSError, sqlite3.Error) as e:
                logger.error("[PRODUCT_IMPORT] Backup failed: %s", e)
                MessageForm.show_error(
                    window, "The spreadsheet was not imported", "The backup before the import failed. Check the free space."
                )
                return False

        def save():
            # Any error leaves the database as it was
            with Engine().get_session() as session:
                plan = run_import(session, rows, remove_samples, update_stock, self.cashier_data.id)
                return plan.new, plan.updated

        try:
            new, updated = self._waiting(save)
        except Exception as e:
            logger.exception("[PRODUCT_IMPORT] Nothing was saved: %s", e)
            MessageForm.show_error(
                window, "The spreadsheet was not imported", "Nothing was changed. See the log file."
            )
            return False
        self._waiting(self.populate_product_data)
        MessageForm.show_info(window, "Products imported", f"New: {new}. Updated: {updated}.")
        self._product_search_event()
        return True

    def _product_template_event(self) -> bool:
        from pos.service.product_sheet import write_template
        from user_interface.form.message_form import MessageForm

        if not self.login_succeed:
            self._logout_event()
            return False
        window = self.interface.window
        path, _ = QFileDialog.getSaveFileName(
            window, tr("Save the spreadsheet template"), tr("products.xlsx"), "Excel (*.xlsx)"
        )
        if not path:
            return False
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            write_template(path)
        except OSError as e:
            logger.error("[PRODUCT_TEMPLATE] %s", e)
            MessageForm.show_error(
                window, "The template was not saved", "Choose another folder, or close the file if it is open in Excel."
            )
            return False
        MessageForm.show_info(window, "Template saved", "Fill it in, save it and tap IMPORT SPREADSHEET.")
        return True

    @staticmethod
    def _waiting(function, *args):
        """Run something that takes a few seconds with the wait cursor."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return function(*args)
        finally:
            QApplication.restoreOverrideCursor()
