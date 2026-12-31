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

from decimal import Decimal
from datetime import date, datetime
from collections import defaultdict

from core.logger import get_logger
from data_layer.engine import Engine
from data_layer.enums import EventName
from pos.peripherals import get_default_cash_drawer, get_default_pos_printer

logger = get_logger(__name__)

from data_layer.model import (
    CashMovement,
    TransactionHead,
    TransactionHeadTemp,
    TransactionSequence,
    TransactionPayment,
    TransactionTax,
    TransactionDiscount,
    TransactionDepartment,
    TransactionTip,
    TransactionDocumentType,
    TransactionDiscountType,
    Closure,
    ClosureVATSummary,
    ClosureTipSummary,
    ClosureDiscountSummary,
    ClosurePaymentTypeSummary,
    ClosureDocumentTypeSummary,
    ClosureDepartmentSummary,
    ClosureCurrency,
    ClosureCashierSummary,
    PaymentType,
    Currency,
    Vat,
)
from data_layer.model.definition.transaction_status import (
    TransactionStatus,
    TransactionType,
)


class ClosureEvent:
    """
    Closure Event Handler for end-of-day operations.

    This class handles end-of-day closure operations including:
    - Daily sales closing
    - Cash drawer reconciliation
    - Financial reporting
    - Transaction finalization
    - Z-report generation

    All methods follow the pattern of returning True on success, False on failure,
    and handle authentication checks where appropriate.
    """

    # ==================== CLOSURE EVENTS ====================

    def _closure_event(self):
        """
        Handle end-of-day closure operation.

        When the CLOSURE button is pressed:
        1. Verifies the cashier is authorized (administrator) for closure.
        2. If not authorized, shows an error via MessageForm and stops.
        3. If authorized, reads the current ClosureNumber from transaction_sequence,
           aggregates all transactions with that closure_number from transaction_head
           and related tables (payments, taxes, discounts, departments, tips, etc.),
           creates a Closure record and all summary records (VAT, tip, discount,
           payment type, document type, department, currency, cashier).
           The cashier first enters the cash counted in the drawer; cancelling that
           step stops the closure before anything is stored.
        4. Increments transaction_sequence ClosureNumber by 1 and sets
           ReceiptNumber to 1.

        Returns:
            bool: True if closure completed successfully, False otherwise.
        """

        logger.debug("[CLOSURE] _closure_event method called!")

        try:
            if not self.login_succeed:
                self._show_closure_error("Not logged in", "Please log in to perform closure.")
                return False

            if not self.cashier_data:
                self._show_closure_error("No cashier", "No current cashier found.")
                return False

            # Only administrators are allowed to perform closure
            if not getattr(self.cashier_data, "is_administrator", False):
                self._show_closure_error(
                    "Not authorized",
                    "Only authorized cashiers (administrators) can perform closure.",
                )
                return False
            logger.debug("[CLOSURE] Login succeeded and cashier data is set.")
            # Get current closure number from transaction_sequence
            current_closure_number = self._get_sequence_value("ClosureNumber")
            if current_closure_number is None:
                self._show_closure_error("Configuration error", "ClosureNumber sequence not found.")
                return False

            # Load transaction_head rows for this closure; pending (suspended) permanent
            # heads are excluded from financial totals but counted separately.
            heads_all = TransactionHead.filter_by(
                closure_number=current_closure_number,
                is_deleted=False,
            )
            if heads_all is None:
                heads_all = []
            active_heads = [h for h in heads_all if not getattr(h, "is_pending", False)]
            pending_perm_heads = [h for h in heads_all if getattr(h, "is_pending", False)]

            with Engine().get_session() as session:
                temp_pending_heads = (
                    session.query(TransactionHeadTemp)
                    .filter(
                        TransactionHeadTemp.closure_number == current_closure_number,
                        TransactionHeadTemp.is_pending == True,
                        TransactionHeadTemp.is_deleted == False,
                        TransactionHeadTemp.is_closed == False,
                    )
                    .all()
                )

            suspended_transaction_count = len(pending_perm_heads) + len(temp_pending_heads)

            if not active_heads and suspended_transaction_count == 0:
                logger.debug("[CLOSURE] No transactions found for closure number %s", current_closure_number)
                self._show_closure_error(
                    "Closure not allowed",
                    f"No transactions found for closure number {current_closure_number}. Closure cannot be performed.",
                )
                return False

            heads = active_heads
            head_ids = [h.id for h in heads]

            # Resolve store, pos, base currency from first transaction or pos_data
            store_id, pos_id, base_currency_id = self._resolve_closure_context(heads if heads else heads_all)
            if not store_id or not pos_id or not base_currency_id:
                self._show_closure_error("Configuration error", "Store, POS or base currency not found.")
                return False

            # Period start/end from non-pending heads and suspended documents (temp + pending perm)
            dates = []
            for h in active_heads:
                if getattr(h, "transaction_date_time", None):
                    dates.append(h.transaction_date_time)
            for h in pending_perm_heads:
                if getattr(h, "transaction_date_time", None):
                    dates.append(h.transaction_date_time)
            for h in temp_pending_heads:
                if getattr(h, "transaction_date_time", None):
                    dates.append(h.transaction_date_time)

            closure_start_time = datetime.now()
            closure_end_time = datetime.now()
            if dates:
                closure_start_time = min(dates)
                closure_end_time = max(dates)

            # Aggregate totals from non-pending heads only
            totals = self._aggregate_closure_totals(head_ids, heads)
            totals["suspended_transaction_count"] = suspended_transaction_count
            self._add_cash_movements(current_closure_number, totals)

            # Compare the cash counted by the cashier with the expected amount
            if not self._count_drawer_cash(current_closure_number, totals):
                logger.info("[CLOSURE] Closure cancelled by the cashier at the cash count")
                return False

            # Create main Closure record
            closure = self._create_closure_record(
                closure_number=current_closure_number,
                store_id=store_id,
                pos_id=pos_id,
                base_currency_id=base_currency_id,
                closure_start_time=closure_start_time,
                closure_end_time=closure_end_time,
                totals=totals,
            )
            if not closure:
                self._show_closure_error("Error", "Failed to create closure record.")
                return False

            closure_id = closure.id

            # Create summary records
            self._create_closure_vat_summaries(closure_id, head_ids, totals)
            self._create_closure_tip_summaries(closure_id, head_ids, totals)
            self._create_closure_discount_summaries(closure_id, head_ids, totals)
            self._create_closure_payment_type_summaries(closure_id, head_ids, totals)
            self._create_closure_document_type_summaries(closure_id, heads, totals)
            self._create_closure_department_summaries(closure_id, head_ids, totals)
            self._create_closure_currency_summaries(closure_id, head_ids, totals, base_currency_id)
            self._create_closure_cashier_summary(closure_id, totals)

            # Update sequences: ClosureNumber += 1, ReceiptNumber = 1
            if not self._update_closure_sequences(current_closure_number):
                self._show_closure_error("Error", "Failed to update transaction sequences.")
                return False

            # Refresh pos_data cache so next document uses new sequences
            self.refresh_pos_data_model(TransactionSequence)

            # Update current_data: create new open closure and load it into self.closure
            self.create_empty_closure()

            # Discard any pre-created empty draft that was left over from the previous
            # closure period (payment.py creates one immediately after each completed
            # sale).  If we leave it in document_data the guard at the top of
            # create_empty_document() would return it on the next SALE navigation,
            # keeping the old receipt_number instead of starting from 1.
            self.abandon_empty_open_document_if_any()
            self.document_data = None

            logger.info("[CLOSURE] Closure completed successfully. Closure Number: %s", current_closure_number)

            # Queue the completed closure for OFFICE sync and wake the shared
            # background worker.  Network I/O stays outside the UI thread.
            try:
                from pos.integration.office.office_push_service import OfficePushService
                if OfficePushService.is_office_mode():
                    closure_unique_id = getattr(closure, "closure_unique_id", None) or ""
                    OfficePushService.enqueue_closure(
                        closure_id=closure.id,
                        closure_unique_id=closure_unique_id,
                    )
                    from pos.manager.office_push_worker import get_push_worker
                    worker = get_push_worker()
                    if worker is not None:
                        worker.wake()
                        logger.info("[CLOSURE] OfficePushWorker woken for closure flush")
                    else:
                        logger.warning(
                            "[CLOSURE] OfficePushWorker not running – closure will "
                            "be sent on next scheduled cycle"
                        )
            except Exception as push_err:
                logger.warning(
                    "[CLOSURE] OFFICE closure push trigger failed (non-fatal): %s",
                    push_err,
                )

            # Print closure Z-report
            self._print_closure_report(closure, totals, base_currency_id)

            self._show_closure_success(current_closure_number)
            return True

        except Exception as e:
            logger.exception("[CLOSURE] Error during closure: %s", e)
            self._show_closure_error("Closure error", str(e))
            return False

    def _show_closure_success(self, closure_number: int):
        """Show success info dialog after a completed closure."""
        try:
            from PySide6.QtWidgets import QApplication
            from user_interface.form.message_form import MessageForm
            from data_layer.model import LabelValue

            parent = QApplication.instance().activeWindow() if QApplication.instance() else None
            line1 = "End-of-Day Closure Complete"
            line2 = f"Closure #{closure_number:04d} has been completed successfully."
            try:
                label_values = LabelValue.filter_by(key="ClosureSuccess", culture_info="en-GB", is_deleted=False)
                if label_values:
                    line2 = label_values[0].value
            except Exception:
                pass
            MessageForm.show_info(parent, line1, line2)
        except Exception as e:
            logger.warning("[CLOSURE] Could not show closure success message: %s", e)

    def _show_closure_error(self, title: str, message: str):
        """Show error dialog using MessageForm and optional LabelValue text."""
        try:
            from PySide6.QtWidgets import QApplication
            from user_interface.form.message_form import MessageForm
            from data_layer.model import LabelValue

            parent = QApplication.instance().activeWindow() if QApplication.instance() else None
            line2 = message
            try:
                label_values = LabelValue.filter_by(key="ClosureNotAuthorized", culture_info="en-GB", is_deleted=False)
                if label_values:
                    line2 = label_values[0].value
            except Exception:
                pass
            MessageForm.show_error(parent, title, line2)
        except Exception as e:
            logger.warning("[CLOSURE] Could not show message form: %s", e)

    def _print_closure_report(self, closure, totals: dict, base_currency_id) -> None:
        """
        Build the closure_data dict and send the Z-report to the printer.

        Called after all closure DB records have been committed and sequences
        have been updated, so every field is final.
        """
        try:
            currency_code = self._currency_code(base_currency_id)

            cashier_name = ""
            if self.cashier_data:
                cashier_name = (
                    getattr(self.cashier_data, "name", None)
                    or getattr(self.cashier_data, "username", None)
                    or ""
                )

            pos_name = ""
            pos_serial = ""
            if self.pos_settings:
                pos_name = getattr(self.pos_settings, "name", None) or ""
                pos_serial = getattr(self.pos_settings, "device_serial_number", None) or ""

            closure_print_data = {
                "closure": closure,
                "totals": totals,
                "currency_code": currency_code,
                "cashier_name": cashier_name,
                "pos_name": pos_name,
                "pos_serial": pos_serial,
            }
            get_default_pos_printer().print_closure_document(closure_print_data)

        except Exception as e:
            logger.warning("[CLOSURE] Could not print closure report: %s", e)

    def _get_sequence_value(self, name: str) -> int | None:
        """Get value for a sequence by name from database."""
        try:
            seq = TransactionSequence.find_first(name=name)
            return seq.value if seq else None
        except Exception:
            return None

    def _resolve_closure_context(self, heads):
        """Resolve store_id, pos_id (UUID), base_currency_id from heads or pos_data."""
        store_id = None
        pos_id = None
        base_currency_id = None
        if heads:
            store_id = heads[0].fk_store_id
        if not store_id and self.pos_data:
            stores = self.pos_data.get("Store", [])
            if stores:
                store_id = stores[0].id
        if not self.pos_settings:
            return store_id, pos_id, base_currency_id
        pos_id = self.pos_settings.id
        base_currency_id = getattr(self.pos_settings, "fk_current_currency_id", None)
        if not base_currency_id and self.product_data:
            currencies = self.product_data.get("Currency", [])
            if currencies:
                base_currency_id = currencies[0].id
        return store_id, pos_id, base_currency_id

    def _aggregate_closure_totals(self, head_ids, heads):
        """
        Aggregate totals from transaction heads and related tables.

        Cancelled documents are only counted (and listed by document type); their
        amounts, payments, taxes and discounts are left out of every total.
        """
        from decimal import Decimal

        totals = {
            "total_document_count": len(heads),
            "gross_sales_amount": Decimal("0"),
            "net_sales_amount": Decimal("0"),
            "total_tax_amount": Decimal("0"),
            "total_discount_amount": Decimal("0"),
            "total_surcharge_amount": Decimal("0"),
            "total_tip_amount": Decimal("0"),
            "cash_sales_amount": Decimal("0"),
            "total_change_amount": Decimal("0"),
            "valid_transaction_count": 0,
            "canceled_transaction_count": 0,
            "return_transaction_count": 0,
            "opening_cash_amount": Decimal("0"),
            "closing_cash_amount": Decimal("0"),
            "expected_cash_amount": Decimal("0"),
            "cash_difference": Decimal("0"),
            "paid_in_count": 0,
            "paid_in_total": Decimal("0"),
            "paid_out_count": 0,
            "paid_out_total": Decimal("0"),
            "by_payment_type": defaultdict(lambda: {"count": 0, "amount": Decimal("0")}),
            "by_document_type": defaultdict(lambda: {"valid_count": 0, "valid_amount": Decimal("0"), "valid_tax": Decimal("0"), "canceled_count": 0, "canceled_amount": Decimal("0"), "canceled_tax": Decimal("0")}),
            "by_discount_type": defaultdict(lambda: {"count": 0, "amount": Decimal("0"), "affected_amount": Decimal("0")}),
            "by_department": defaultdict(lambda: {"transaction_count": 0, "gross_amount": Decimal("0"), "tax_amount": Decimal("0"), "net_amount": Decimal("0"), "discount_amount": Decimal("0")}),
            "by_tax": defaultdict(lambda: {"taxable_amount": Decimal("0"), "tax_amount": Decimal("0"), "transaction_count": 0, "exempt_amount": Decimal("0"), "exempt_count": 0}),
            "by_tip_payment_type": defaultdict(lambda: {"tip_count": 0, "total_tip_amount": Decimal("0")}),
            "by_currency": defaultdict(lambda: {"currency_amount": Decimal("0"), "base_currency_amount": Decimal("0"), "exchange_rate": Decimal("1")}),
        }

        for h in heads:
            if getattr(h, "is_cancel", False):
                totals["canceled_transaction_count"] += 1
            else:
                gross = h.total_amount or Decimal("0")
                discount = h.total_discount_amount or Decimal("0")
                surcharge = h.total_surcharge_amount or Decimal("0")
                totals["gross_sales_amount"] += gross
                totals["net_sales_amount"] += gross - discount + surcharge
                totals["total_tax_amount"] += (h.total_vat_amount or Decimal("0"))
                totals["total_discount_amount"] += discount
                totals["total_surcharge_amount"] += surcharge
                totals["total_tip_amount"] += (h.tip_amount or Decimal("0"))
                totals["total_change_amount"] += (h.total_change_amount or Decimal("0"))
                if getattr(h, "transaction_type", None) == TransactionType.RETURN.value:
                    totals["return_transaction_count"] += 1
                else:
                    totals["valid_transaction_count"] += 1

            doc_type = getattr(h, "document_type", None) or "FISCAL_RECEIPT"
            totals["by_document_type"][doc_type]["valid_count"] += 0 if getattr(h, "is_cancel", False) else 1
            totals["by_document_type"][doc_type]["valid_amount"] += Decimal("0") if getattr(h, "is_cancel", False) else (h.total_amount or Decimal("0"))
            totals["by_document_type"][doc_type]["valid_tax"] += Decimal("0") if getattr(h, "is_cancel", False) else (h.total_vat_amount or Decimal("0"))
            if getattr(h, "is_cancel", False):
                totals["by_document_type"][doc_type]["canceled_count"] += 1
                totals["by_document_type"][doc_type]["canceled_amount"] += (h.total_amount or Decimal("0"))
                totals["by_document_type"][doc_type]["canceled_tax"] += (h.total_vat_amount or Decimal("0"))

        head_ids = [h.id for h in heads if not getattr(h, "is_cancel", False)]
        if not head_ids:
            return totals

        # Payments by type and currency
        with Engine().get_session() as session:
            payments = session.query(TransactionPayment).filter(
                TransactionPayment.fk_transaction_head_id.in_(head_ids),
                TransactionPayment.is_cancel == False,
            ).all()

        for p in payments:
            pt = getattr(p, "payment_type", None) or "CASH"
            totals["by_payment_type"][pt]["count"] += 1
            totals["by_payment_type"][pt]["amount"] += (p.payment_total or Decimal("0"))
            if pt in ("CASH", EventName.CASH_PAYMENT.value):
                totals["cash_sales_amount"] += (p.payment_total or Decimal("0"))
            code = getattr(p, "currency_code", None) or "GBP"
            rate = p.currency_exchange_rate if hasattr(p, "currency_exchange_rate") and p.currency_exchange_rate else Decimal("1")
            totals["by_currency"][code]["currency_amount"] += (p.currency_total or Decimal("0"))
            totals["by_currency"][code]["base_currency_amount"] += (p.payment_total or Decimal("0"))
            totals["by_currency"][code]["exchange_rate"] = rate
            if getattr(p, "tip_amount", None):
                totals["by_tip_payment_type"][pt]["tip_count"] += 1
                totals["by_tip_payment_type"][pt]["total_tip_amount"] += (p.tip_amount or Decimal("0"))

        # Tax breakdown
        for hid in head_ids:
            taxes = TransactionTax.filter_by(fk_transaction_head_id=hid)
            for t in taxes:
                key = (t.tax_rate, t.tax_name or "", getattr(t, "jurisdiction_code", None) or "")
                totals["by_tax"][key]["taxable_amount"] += (t.taxable_amount or Decimal("0"))
                totals["by_tax"][key]["tax_amount"] += (t.tax_amount or Decimal("0"))
                totals["by_tax"][key]["transaction_count"] += 1
                if getattr(t, "is_exempt", False):
                    totals["by_tax"][key]["exempt_count"] += 1

        # Discount by type
        for hid in head_ids:
            disc = TransactionDiscount.filter_by(fk_transaction_head_id=hid, is_cancel=False)
            for d in disc:
                dt_id = str(d.fk_discount_type_id) if d.fk_discount_type_id else "default"
                totals["by_discount_type"][dt_id]["count"] += 1
                totals["by_discount_type"][dt_id]["amount"] += (d.discount_amount or Decimal("0"))

        # Department breakdown
        for hid in head_ids:
            depts = TransactionDepartment.filter_by(fk_transaction_head_id=hid)
            for d in depts:
                dept_id = d.fk_department_main_group_id
                totals["by_department"][dept_id]["transaction_count"] += 1
                totals["by_department"][dept_id]["gross_amount"] += (d.total_department or Decimal("0"))
                totals["by_department"][dept_id]["tax_amount"] += (d.total_department_vat or Decimal("0"))
                totals["by_department"][dept_id]["net_amount"] += (d.total_department or Decimal("0"))
                totals["by_department"][dept_id]["discount_amount"] += Decimal("0")

        return totals

    def _ask_opening_cash(self) -> None:
        """
        Ask for the opening cash of the day when the cashier enters the SALE form.

        It is asked once per closure and only while the closure has no sale
        and no cash put in or taken out (that cash is already registered). If the
        cashier cancels, the sale screen stays usable and the question comes back the
        next time the form is opened.
        """
        from user_interface.form.discount_input_dialog import DiscountInputDialog
        from user_interface.form.message_form import MessageForm

        closure = (self.closure or {}).get("closure")
        if closure is None or closure.closure_end_time or closure.total_document_count or closure.opening_cash_amount:
            return
        if closure.paid_in_count or closure.paid_out_count:
            return
        if getattr(self, "_opening_cash_closure_id", None) == closure.id:
            return

        while True:
            entered = DiscountInputDialog.show_opening_cash(self.interface.window)
            if entered is None:
                return
            answer = MessageForm.show_question(
                self.interface.window, f"Opening cash: {entered:.2f}", "Is this amount correct?"
            )
            if answer == "YES":
                break

        amount = Decimal(str(entered)).quantize(Decimal("0.01"))
        names = ("opening_cash_amount", "expected_cash_amount", "closing_cash_amount")
        try:
            for name in names:
                setattr(closure, name, amount)
            closure.save()
            self._opening_cash_closure_id = closure.id
            logger.info("[CLOSURE] Opening cash set for closure %s", closure.closure_number)
        except Exception as e:
            logger.error("[CLOSURE] Could not save the opening cash: %s", e)
            for name in names:
                setattr(closure, name, Decimal("0"))
            self._warn_not_saved(
                "The opening cash was not saved",
                "Check the data and try again. If it happens again, see the log file.",
            )

    def _cash_in_event(self) -> bool:
        """Register cash put into the drawer without a sale."""
        return self._register_cash_movement(CashMovement.TYPE_IN)

    def _cash_out_event(self) -> bool:
        """Register cash taken out of the drawer without a sale."""
        return self._register_cash_movement(CashMovement.TYPE_OUT)

    def _register_cash_movement(self, movement_type: str) -> bool:
        """
        Ask for the amount, store the movement in the open closure and print its slip.

        The movement and the closure totals are committed together.

        Returns:
            bool: True if the movement was stored.
        """
        from user_interface.form.discount_input_dialog import DiscountInputDialog
        from user_interface.form.message_form import MessageForm

        if not self.login_succeed or not self.cashier_data:
            self._show_closure_error("Not logged in", "Please log in first.")
            return False
        closure = (self.closure or {}).get("closure")
        if closure is None or closure.closure_end_time:
            self._warn_not_saved("Nothing was saved", "There is no open closure.")
            return False

        is_deposit = movement_type == CashMovement.TYPE_IN
        while True:
            entered = DiscountInputDialog.show_cash_movement(self.interface.window, is_deposit)
            if entered is None:
                return False
            title = f"Cash in: {entered:.2f}" if is_deposit else f"Cash out: {entered:.2f}"
            if MessageForm.show_question(self.interface.window, title, "Is this amount correct?") == "YES":
                break

        amount = Decimal(str(entered)).quantize(Decimal("0.01"))
        delta = amount if is_deposit else -amount
        prefix = "paid_in" if is_deposit else "paid_out"

        def money(name):
            return Decimal(str(getattr(closure, name) or 0))

        new_values = {
            f"{prefix}_count": (getattr(closure, f"{prefix}_count") or 0) + 1,
            f"{prefix}_total": money(f"{prefix}_total") + amount,
            "expected_cash_amount": money("expected_cash_amount") + delta,
            "closing_cash_amount": money("closing_cash_amount") + delta,
        }
        movement = CashMovement()
        movement.fk_closure_id = closure.id
        movement.fk_cashier_id = self.cashier_data.id
        movement.movement_type = movement_type
        movement.amount = amount
        movement.movement_time = datetime.now()
        try:
            with Engine().get_session() as session:
                session.add(movement)
                updated = session.query(Closure).filter(
                    Closure.id == closure.id, Closure.closure_end_time.is_(None)
                ).update(new_values, synchronize_session=False)
                if updated != 1:
                    raise RuntimeError("the open closure was not found")
                session.commit()
        except Exception as e:
            logger.error("[CASH_MOVEMENT] Could not save the movement: %s", e)
            self._warn_not_saved(
                "Nothing was saved",
                "Check the data and try again. If it happens again, see the log file.",
            )
            return False

        for name, value in new_values.items():
            setattr(closure, name, value)
        logger.info("[CASH_MOVEMENT] %s registered in closure %s", movement_type, closure.closure_number)
        try:
            get_default_cash_drawer().open_drawer(f"CASH_{movement_type}")
            get_default_pos_printer().print_cash_movement_document({
                "is_deposit": is_deposit,
                "amount": amount,
                "time": movement.movement_time,
                "closure_number": closure.closure_number,
                "currency_code": self._currency_code(closure.fk_base_currency_id),
                "cashier_name": getattr(self.cashier_data, "name", None) or "",
            })
        except Exception as e:
            logger.warning("[CASH_MOVEMENT] Could not open the drawer or print the slip: %s", e)
        return True

    def _add_cash_movements(self, closure_number, totals) -> None:
        """Add the cash put in and taken out during the open closure to *totals*."""
        open_closure = self._find_open_closure(closure_number)
        if open_closure is None:
            return
        for movement in CashMovement.filter_by(fk_closure_id=open_closure.id, is_deleted=False):
            prefix = "paid_in" if movement.movement_type == CashMovement.TYPE_IN else "paid_out"
            totals[f"{prefix}_count"] += 1
            totals[f"{prefix}_total"] += Decimal(str(movement.amount))

    def _currency_code(self, currency_id) -> str:
        """Return the ISO code of a currency from the product_data cache."""
        for currency in (self.product_data or {}).get("Currency", []):
            if currency.id == currency_id:
                return getattr(currency, "sign", None) or getattr(currency, "currency_code", None) or "GBP"
        return "GBP"

    @staticmethod
    def _find_open_closure(closure_number):
        """Return the open Closure record created at startup for this number, or None."""
        with Engine().get_session() as session:
            existing = session.query(Closure).filter(
                Closure.closure_number == closure_number,
                Closure.closure_end_time.is_(None),
                Closure.is_deleted == False,
            ).first()
            existing_id = existing.id if existing else None
        return Closure.get_by_id(existing_id) if existing_id else None

    def _count_drawer_cash(self, closure_number, totals) -> bool:
        """
        Ask the cashier for the cash in the drawer and store the result in *totals*.

        The expected amount is shown only after the count, and only if it differs; the
        cashier can then count again or close the day with the difference.

        Returns:
            bool: False if the cashier cancelled the closure.
        """
        from user_interface.form.discount_input_dialog import DiscountInputDialog
        from user_interface.form.message_form import MessageForm

        cent = Decimal("0.01")
        open_closure = self._find_open_closure(closure_number)
        opening = Decimal(str(open_closure.opening_cash_amount or 0)) if open_closure else Decimal("0")
        expected = (
            opening + totals["cash_sales_amount"] - totals["total_change_amount"]
            + totals["paid_in_total"] - totals["paid_out_total"]
        ).quantize(cent)

        while True:
            entered = DiscountInputDialog.show_cash_count(self.interface.window)
            if entered is None:
                return False
            counted = Decimal(str(entered)).quantize(cent)
            difference = counted - expected
            if not difference:
                break
            title = f"Cash over: {difference:.2f}" if difference > 0 else f"Cash short: {-difference:.2f}"
            answer = MessageForm.show_question(
                self.interface.window,
                title,
                f"Counted: {counted:.2f}\nExpected: {expected:.2f}\nClose the day with this difference?",
            )
            if answer == "YES":
                break

        totals["opening_cash_amount"] = opening
        totals["expected_cash_amount"] = expected
        totals["closing_cash_amount"] = counted
        totals["cash_difference"] = difference
        return True

    def _create_closure_record(self, closure_number, store_id, pos_id, base_currency_id,
                                closure_start_time, closure_end_time, totals):
        """Create or update the main Closure record.

        If an open (closure_end_time IS NULL) closure record already exists for
        this closure_number (created by create_empty_closure at startup), it is
        updated in-place instead of inserted, preventing a UNIQUE constraint
        violation on closure_unique_id.
        """
        try:
            today = date.today()
            closure_unique_id = f"{today.strftime('%Y%m%d')}-{closure_number:04d}"
            cashier_id = self.cashier_data.id

            # Reuse the open closure record created at startup if it exists
            c = self._find_open_closure(closure_number)

            if c is None:
                c = Closure()
                c.closure_unique_id = closure_unique_id
                c.closure_number = closure_number
                c.fk_store_id = store_id
                c.fk_pos_id = pos_id
                c.closure_date = today
                c.fk_cashier_opened_id = cashier_id
                c.fk_base_currency_id = base_currency_id

            c.closure_start_time = closure_start_time
            c.closure_end_time = closure_end_time
            c.fk_cashier_closed_id = cashier_id
            c.total_document_count = totals["total_document_count"]
            c.gross_sales_amount = totals["gross_sales_amount"]
            c.net_sales_amount = totals["net_sales_amount"]
            c.total_tax_amount = totals["total_tax_amount"]
            c.total_discount_amount = totals["total_discount_amount"]
            c.total_tip_amount = totals["total_tip_amount"]
            c.valid_transaction_count = totals["valid_transaction_count"]
            c.canceled_transaction_count = totals["canceled_transaction_count"]
            c.return_transaction_count = totals["return_transaction_count"]
            c.suspended_transaction_count = totals.get("suspended_transaction_count", 0)
            c.paid_in_count = totals["paid_in_count"]
            c.paid_in_total = totals["paid_in_total"]
            c.paid_out_count = totals["paid_out_count"]
            c.paid_out_total = totals["paid_out_total"]
            c.expected_cash_amount = totals["expected_cash_amount"]
            c.closing_cash_amount = totals["closing_cash_amount"]
            c.cash_difference = totals["cash_difference"]

            if c.id:
                c.save()
            else:
                c.create()
            return c
        except Exception as e:
            logger.error("[CLOSURE] Create closure record error: %s", e)
            return None

    def _create_closure_vat_summaries(self, closure_id, head_ids, totals):
        """Create ClosureVATSummary records from tax aggregation."""
        for key, data in totals["by_tax"].items():
            if isinstance(key, (tuple, list)) and len(key) >= 3:
                rate, name, juris = key[0], key[1], key[2]
            else:
                rate, name, juris = 0, "", ""
            vat_id = None
            if self.product_data and "Vat" in self.product_data:
                for v in self.product_data["Vat"]:
                    if v.rate == rate:
                        vat_id = v.id
                        break
            s = ClosureVATSummary()
            s.fk_closure_id = closure_id
            s.fk_tax_rate_id = vat_id
            s.tax_rate_percentage = rate
            s.tax_jurisdiction = juris or name
            s.taxable_amount = data["taxable_amount"]
            s.tax_amount = data["tax_amount"]
            s.transaction_count = data["transaction_count"]
            s.exempt_amount = data.get("exempt_amount", Decimal("0"))
            s.exempt_count = data.get("exempt_count", 0)
            s.create()

    def _create_closure_tip_summaries(self, closure_id, head_ids, totals):
        """Create ClosureTipSummary for each payment type that has tips."""
        payment_types = self.pos_data.get("PaymentType", []) if self.pos_data else []
        type_by_name = {pt.type_name: pt.id for pt in payment_types}
        for pt_name, data in totals["by_tip_payment_type"].items():
            if data["tip_count"] == 0 and data["total_tip_amount"] == 0:
                continue
            pt_id = type_by_name.get(pt_name)
            if not pt_id and payment_types:
                pt_id = payment_types[0].id
            if not pt_id:
                continue
            s = ClosureTipSummary()
            s.fk_closure_id = closure_id
            s.fk_payment_type_id = pt_id
            s.tip_count = data["tip_count"]
            s.total_tip_amount = data["total_tip_amount"]
            s.average_tip_amount = (data["total_tip_amount"] / data["tip_count"]) if data["tip_count"] else Decimal("0")
            s.average_tip_percentage = Decimal("0")
            s.create()

    def _create_closure_discount_summaries(self, closure_id, head_ids, totals):
        """Create ClosureDiscountSummary by discount type."""
        for dt_id, data in totals["by_discount_type"].items():
            if data["count"] == 0 and data["amount"] == 0:
                continue
            try:
                from uuid import UUID
                uid = UUID(dt_id) if dt_id != "default" and len(str(dt_id)) == 36 else None
            except Exception:
                uid = None
            if not uid and self.pos_data:
                dtypes = self.pos_data.get("TransactionDiscountType", [])
                if dtypes:
                    uid = dtypes[0].id
            if uid is None:
                continue
            s = ClosureDiscountSummary()
            s.fk_closure_id = closure_id
            s.fk_discount_type_id = uid
            s.discount_count = data["count"]
            s.total_discount_amount = data["amount"]
            s.affected_amount = data.get("affected_amount", Decimal("0"))
            s.create()

    def _create_closure_payment_type_summaries(self, closure_id, head_ids, totals):
        """Create ClosurePaymentTypeSummary for each payment type."""
        payment_types = self.pos_data.get("PaymentType", []) if self.pos_data else []
        type_by_name = {pt.type_name: pt.id for pt in payment_types}
        for pt_name, data in totals["by_payment_type"].items():
            pt_id = type_by_name.get(pt_name)
            if not pt_id and payment_types:
                pt_id = payment_types[0].id
            if not pt_id:
                continue
            s = ClosurePaymentTypeSummary()
            s.fk_closure_id = closure_id
            s.fk_payment_type_id = pt_id
            s.total_count = data["count"]
            s.total_amount = data["amount"]
            s.create()

    def _create_closure_document_type_summaries(self, closure_id, heads, totals):
        """Create ClosureDocumentTypeSummary by document type."""
        doc_types = self.pos_data.get("TransactionDocumentType", []) if self.pos_data else []
        type_by_name = {getattr(dt, "name", ""): dt.id for dt in doc_types}
        for doc_name, data in totals["by_document_type"].items():
            dt_id = type_by_name.get(doc_name)
            if not dt_id and doc_types:
                dt_id = doc_types[0].id
            if not dt_id:
                continue
            s = ClosureDocumentTypeSummary()
            s.fk_closure_id = closure_id
            s.fk_document_type_id = dt_id
            s.valid_count = data["valid_count"]
            s.valid_amount = data["valid_amount"]
            s.valid_tax_amount = data["valid_tax"]
            s.canceled_count = data["canceled_count"]
            s.canceled_amount = data["canceled_amount"]
            s.canceled_tax_amount = data["canceled_tax"]
            s.create()

    def _create_closure_department_summaries(self, closure_id, head_ids, totals):
        """Create ClosureDepartmentSummary by department."""
        for dept_id, data in totals["by_department"].items():
            s = ClosureDepartmentSummary()
            s.fk_closure_id = closure_id
            s.fk_department_main_group_id = dept_id
            s.transaction_count = data["transaction_count"]
            s.gross_amount = data["gross_amount"]
            s.tax_amount = data["tax_amount"]
            s.net_amount = data["net_amount"]
            s.discount_amount = data.get("discount_amount", Decimal("0"))
            s.create()

    def _create_closure_currency_summaries(self, closure_id, head_ids, totals, base_currency_id):
        """Create ClosureCurrency for each currency used."""
        currencies = self.product_data.get("Currency", []) if self.product_data else []
        currency_by_code = {getattr(c, "currency_code", None) or getattr(c, "sign", ""): c for c in currencies}
        for code, data in totals["by_currency"].items():
            if data["currency_amount"] == 0 and data["base_currency_amount"] == 0:
                continue
            cur = currency_by_code.get(code)
            if not cur:
                continue
            s = ClosureCurrency()
            s.fk_closure_id = closure_id
            s.fk_currency_id = cur.id
            s.currency_amount = data["currency_amount"]
            s.exchange_rate = data.get("exchange_rate", Decimal("1"))
            s.base_currency_amount = data["base_currency_amount"]
            s.create()

    def _create_closure_cashier_summary(self, closure_id, totals):
        """Create one ClosureCashierSummary for the closing cashier with period totals."""
        cashier_id = self.cashier_data.id
        valid = totals["valid_transaction_count"]
        total_sales = totals["gross_sales_amount"]
        s = ClosureCashierSummary()
        s.fk_closure_id = closure_id
        s.fk_cashier_id = cashier_id
        s.transaction_count = totals["total_document_count"]
        s.total_sales_amount = total_sales
        s.average_transaction_amount = (total_sales / valid) if valid else Decimal("0")
        s.void_count = totals.get("void_count", 0)
        s.void_amount = totals.get("void_amount", Decimal("0"))
        s.correction_count = totals.get("correction_count", 0)
        s.create()

    def _update_closure_sequences(self, current_closure_number):
        """Increment ClosureNumber by 1 and set ReceiptNumber to 1 in transaction_sequence."""
        try:
            with Engine().get_session() as session:
                closure_seq = session.query(TransactionSequence).filter(
                    TransactionSequence.name == "ClosureNumber",
                ).first()
                receipt_seq = session.query(TransactionSequence).filter(
                    TransactionSequence.name == "ReceiptNumber",
                ).first()
                if closure_seq:
                    closure_seq.value = (closure_seq.value or 0) + 1
                    session.merge(closure_seq)
                if receipt_seq:
                    receipt_seq.value = 1
                    session.merge(receipt_seq)
                session.commit()
            return True
        except Exception as e:
            logger.error("[CLOSURE] Update sequences error: %s", e)
            return False

    def _closure_form_event(self):
        """
        Navigate to the closure form.

        Opens the closure management form where users can:
        - View daily totals
        - Initiate closure process
        - View closure history
        - Print reports

        Returns:
            bool: True if form opened successfully, False otherwise
        """
        logger.debug("[CLOSURE_FORM] Navigating to closure form...")

        try:
            from data_layer.enums import FormName

            if not self.login_succeed:
                logger.warning("[CLOSURE_FORM] User not logged in")
                return False

            result = self.show_form(FormName.CLOSURE.name)

            if result:
                logger.info("[CLOSURE_FORM] Closure form opened successfully")
            else:
                logger.warning("[CLOSURE_FORM] Failed to open closure form")

            return result

        except Exception as e:
            logger.exception("[CLOSURE_FORM] Error opening closure form: %s", e)
            return False

    # ==================== CLOSURE DETAIL / RECEIPTS EVENTS ====================

    def _get_selected_closure_id(self) -> str | None:
        """
        Read the currently selected row from the CLOSURE datagrid on the main
        CLOSURE form and return the corresponding closure UUID string.

        The datagrid stores the ordered list of closure IDs as ``_closure_ids``
        (set by BaseWindow._create_datagrid when populating the CLOSURE grid).

        Returns:
            str | None: UUID string of the selected closure, or None if nothing
                        is selected or the window is not available.
        """
        try:
            from user_interface.control import DataGrid
            from data_layer.enums import ControlName
            window = self.interface.window
            if not window:
                return None
            for child in window.children():
                if isinstance(child, DataGrid):
                    name = getattr(child, "name", "")
                    if name == ControlName.CLOSURE.value:
                        idx = child.get_selected_row_index()
                        ids = getattr(child, "_closure_ids", [])
                        if 0 <= idx < len(ids):
                            return ids[idx]
            return None
        except Exception as exc:
            logger.error("[CLOSURE_DETAIL] Error reading selected closure: %s", exc)
            return None

    def _closure_detail_form_event(self) -> bool:
        """
        Navigate to the CLOSURE_DETAIL form showing key/value summary of the
        closure selected in the CLOSURE datagrid.

        Returns:
            bool: True on success, False if no row is selected or an error occurs.
        """
        if not self.login_succeed:
            return False

        try:
            from data_layer.enums import FormName

            closure_id = self._get_selected_closure_id()
            if not closure_id:
                logger.warning("[CLOSURE_DETAIL] No closure selected in datagrid")
                return False

            self.current_closure_id = closure_id
            self.current_form_type = FormName.CLOSURE_DETAIL
            self.interface.redraw(form_name=FormName.CLOSURE_DETAIL.name)
            logger.info("[CLOSURE_DETAIL] Opened detail for closure id: %s", closure_id)
            return True

        except Exception as exc:
            logger.exception("[CLOSURE_DETAIL] Error: %s", exc)
            return False

    def _closure_receipts_form_event(self) -> bool:
        """
        Navigate to the CLOSURE_RECEIPTS form showing the list of receipts
        (TransactionHead records) that belong to the selected closure.

        Returns:
            bool: True on success, False if no row is selected or an error occurs.
        """
        if not self.login_succeed:
            return False

        try:
            from data_layer.enums import FormName

            closure_id = self._get_selected_closure_id()
            if not closure_id:
                logger.warning("[CLOSURE_RECEIPTS] No closure selected in datagrid")
                return False

            self.current_closure_id = closure_id
            self.current_form_type = FormName.CLOSURE_RECEIPTS
            self.interface.redraw(form_name=FormName.CLOSURE_RECEIPTS.name)
            logger.info("[CLOSURE_RECEIPTS] Opened receipts for closure id: %s", closure_id)
            return True

        except Exception as exc:
            logger.exception("[CLOSURE_RECEIPTS] Error: %s", exc)
            return False

    def _closure_receipt_detail_form_event(self) -> bool:
        """
        Navigate to the CLOSURE_RECEIPT_DETAIL form showing key/value detail
        of the receipt selected in the CLOSURE_RECEIPTS datagrid.

        Returns:
            bool: True on success, False if no row is selected or an error occurs.
        """
        if not self.login_succeed:
            return False

        try:
            from user_interface.control import DataGrid
            from data_layer.enums import FormName, ControlName

            window = self.interface.window
            if not window:
                return False

            receipt_id = None
            for child in window.children():
                if isinstance(child, DataGrid):
                    name = getattr(child, "name", "")
                    if name == ControlName.CLOSURE_RECEIPTS_DATAGRID.value:
                        idx = child.get_selected_row_index()
                        ids = getattr(child, "_receipt_ids", [])
                        if 0 <= idx < len(ids):
                            receipt_id = ids[idx]
                        break

            if not receipt_id:
                logger.warning("[CLOSURE_RECEIPT_DETAIL] No receipt selected in datagrid")
                return False

            self.current_receipt_id = receipt_id
            self.current_form_type = FormName.CLOSURE_RECEIPT_DETAIL
            self.interface.redraw(form_name=FormName.CLOSURE_RECEIPT_DETAIL.name)
            logger.info("[CLOSURE_RECEIPT_DETAIL] Opened detail for receipt id: %s", receipt_id)
            return True

        except Exception as exc:
            logger.exception("[CLOSURE_RECEIPT_DETAIL] Error: %s", exc)
            return False
