"""
SaleFlex.PyPOS - POS receipt printer peripheral (application log and ESC/POS).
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

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List

from PySide6.QtCore import QObject, Qt, Signal

from core.logger import get_logger
from pos.peripherals import escpos
from pos.peripherals.document_adapter import (
    CLOSURE_WIDTH, RECEIPT_WIDTH,
    format_cash_movement_lines, format_closure_lines, format_receipt_lines, format_test_lines,
)
from pos.peripherals.opos_device import OposDevice

logger = get_logger(__name__)

_default_printer: "POSPrinter | None" = None


class _PrintFailureNotifier(QObject):
    """Brings a failure from the printing thread to the window, where it can be shown."""

    failed = Signal(object, str)

    def __init__(self, on_failure) -> None:
        super().__init__()
        self._on_failure = on_failure
        self.failed.connect(self._show, Qt.ConnectionType.QueuedConnection)

    def _show(self, document: tuple, message: str) -> None:
        self._on_failure(document, message)


class POSPrinter(OposDevice):
    """
    Receipt printer peripheral.

    Every document is written to the application log, one line at a time. When an
    ESC/POS printer is set in the POS settings (see ``escpos``) it is also printed, in a
    background thread so that a printer that is off never blocks a sale. If printing
    fails, the operator is told and can print the document again.
    """

    def __init__(self, logical_name: str = "") -> None:
        super().__init__(logical_name)
        # One worker keeps the documents in order; Python waits for it before exiting.
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="POSPrinter")
        self._notifier = _PrintFailureNotifier(self._ask_print_again)

    def print_sale_document(self, document_data: Dict[str, Any]) -> None:
        """Print the receipt of the completed ``document_data`` dict."""
        self._print("print_sale_document", format_receipt_lines(document_data, self._store()), RECEIPT_WIDTH)

    def print_closure_document(self, closure_data: Dict[str, Any]) -> None:
        """Print the end-of-day report; see ``format_closure_lines`` for the expected keys."""
        self._print("print_closure_document", format_closure_lines(closure_data), CLOSURE_WIDTH)

    def print_cash_movement_document(self, movement_data: Dict[str, Any]) -> None:
        """Print the slip of cash put in or taken out of the drawer."""
        self._print("print_cash_movement_document", format_cash_movement_lines(movement_data), RECEIPT_WIDTH)

    def print_test_page(self, printer_type: str, port: str) -> None:
        """
        Print a test page now, with settings that may not be saved yet.

        Raises:
            escpos.PrinterConfigError, OSError: If it could not be printed.
        """
        printer_type = escpos.normalize_printer_type(printer_type)
        if not printer_type:
            raise escpos.PrinterConfigError("The printer type must be ESCPOS80 or ESCPOS58.")
        escpos.send(port, escpos.build_document(format_test_lines(), CLOSURE_WIDTH, printer_type))

    def kick_drawer(self) -> None:
        """Open the cash drawer plugged into the printer, if there is a printer."""
        try:
            printer_type, port = self._printer_settings()
        except escpos.PrinterConfigError:
            return
        if printer_type:
            self._worker.submit(self._send_drawer_kick, port)

    # ------------------------------------------------------------------

    @staticmethod
    def _store() -> Any:
        """Return the store printed on the receipt; a failure never stops the receipt."""
        try:
            from data_layer.model import Store

            return Store.find_first(is_deleted=False)
        except Exception as e:
            logger.error("[POSPrinter] Store data not available: %s", e)
            return None

    @staticmethod
    def _printer_settings() -> tuple[str, str]:
        """Return (type, port) saved in the POS settings; type is "" without a printer."""
        from data_layer.model import PosSettings

        settings = PosSettings.find_first(is_deleted=False)
        if settings is None:
            return "", ""
        return escpos.normalize_printer_type(settings.receipt_printer_type), settings.receipt_printer_port or ""

    def _print(self, name: str, lines: List[str], width: int) -> None:
        logger.info("[POSPrinter] %s begin (%s)", name, self.logical_name)
        for line in lines:
            logger.info("[POSPrinter] | %s", line)
        logger.info("[POSPrinter] %s end", name)

        self._submit(lines, width)

    def _submit(self, lines: List[str], width: int) -> None:
        """Queue a document for the printer saved in the settings at this moment."""
        try:
            printer_type, port = self._printer_settings()
        except escpos.PrinterConfigError as e:
            self._notifier.failed.emit((lines, width), str(e))
            return
        if printer_type:
            self._worker.submit(self._send_document, printer_type, port, lines, width)

    def _send_document(self, printer_type: str, port: str, lines: List[str], width: int) -> None:
        """Runs in the printing thread."""
        try:
            escpos.send(port, escpos.build_document(lines, width, printer_type))
            logger.info("[POSPrinter] Document sent to the printer")
            return
        except escpos.PrinterConfigError as e:
            logger.error("[POSPrinter] Printer settings error: %s", e)
            message = str(e)
        except Exception as e:
            logger.error("[POSPrinter] Could not print: %s", e)
            message = "Check that the printer is on, connected and has paper."
        try:
            self._notifier.failed.emit((lines, width), message)
        except RuntimeError:
            logger.debug("[POSPrinter] Window already closed; failure not shown")

    def _send_drawer_kick(self, port: str) -> None:
        """Runs in the printing thread."""
        try:
            escpos.send(port, escpos.DRAWER_KICK)
        except Exception as e:
            logger.warning("[POSPrinter] Could not open the cash drawer: %s", e)

    def _ask_print_again(self, document: tuple, message: str) -> None:
        from PySide6.QtWidgets import QApplication
        from user_interface.form.message_form import MessageForm

        answer = MessageForm.show_question(
            QApplication.activeWindow(), "The document was not printed", f"{message}\nPrint again?"
        )
        if answer == "YES":
            self._submit(*document)


def get_default_pos_printer() -> POSPrinter:
    global _default_printer
    if _default_printer is None:
        _default_printer = POSPrinter("default")
    return _default_printer
