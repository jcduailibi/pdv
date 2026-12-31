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

import inspect

from core.logger import get_logger
from core.passwords import verify_password
from data_layer.enums import EventName

logger = get_logger(__name__)

# Looking is free; these change money, prices or stock, or show the results of the day.
# A cashier needs the password of a manager or administrator each time.
MANAGER_EVENTS = frozenset(event.name for event in (
    EventName.CANCEL_DEPARTMENT, EventName.CANCEL_PLU, EventName.CANCEL_LAST_SALE,
    EventName.CANCEL_SALE, EventName.CANCEL_DOCUMENT, EventName.DELETE_SUSPENDED_SALE,
    EventName.REFUND, EventName.INPUT_PRICE,
    EventName.DISCOUNT_BY_AMOUNT, EventName.DISCOUNT_BY_PERCENT,
    EventName.MARKUP_BY_AMOUNT, EventName.MARKUP_BY_PERCENT,
    EventName.OPEN_CASH_DRAWER, EventName.CASH_IN, EventName.CASH_OUT,
    EventName.CLOSURE, EventName.CLOSURE_DETAIL_FORM, EventName.CLOSURE_RECEIPTS_FORM,
    EventName.PRODUCT_DETAIL_SAVE, EventName.PRODUCT_IMPORT, EventName.STOCK_IN_CONFIRM, EventName.STOCK_ADJUSTMENT_CONFIRM,
))

# Only an administrator who is logged in.
ADMIN_EVENTS = frozenset(event.name for event in (
    EventName.CONFIG, EventName.SETTING_FORM, EventName.POS_SETTINGS_FORM,
    EventName.STORE_SETTINGS_FORM, EventName.LOYALTY_SETTINGS_FORM, EventName.TEST_PRINTER, EventName.BACKUP,
    EventName.CAMPAIGN_LIST_FORM, EventName.CAMPAIGN_DETAIL, EventName.CAMPAIGN_DETAIL_SAVE,
    EventName.ADD_NEW_CASHIER,
)) | frozenset(event.name for event in EventName if event.name.startswith(("SET_", "SERVICE_")))


class PermissionEvent:
    """Access rules: administrator > manager > cashier."""

    def _with_permission(self, event_name, handler):
        """Return the handler of an event, checking first whether the user may run it."""
        if event_name in ADMIN_EVENTS:
            allowed = self._require_administrator
        elif event_name in MANAGER_EVENTS:
            def allowed():
                return self._require_manager(event_name)
        else:
            return handler

        # Qt passes "checked" only to handlers that take arguments: keep the signature.
        if inspect.signature(handler).parameters:
            def guarded(*args):
                return handler(*args) if allowed() else False
        else:
            def guarded():
                return handler() if allowed() else False
        return guarded

    def _is_administrator(self) -> bool:
        return bool(self.cashier_data and self.cashier_data.is_administrator)

    def _is_manager(self) -> bool:
        return bool(self.cashier_data and self.cashier_data.is_manager) or self._is_administrator()

    def _require_administrator(self) -> bool:
        # Without a login the handlers themselves go back to the login screen.
        if not self.login_succeed or self._is_administrator():
            return True
        logger.warning("[PERMISSION] Administrator area refused to '%s'", self.cashier_data.user_name)
        self._warn_not_saved("Access denied", "Only administrators can use this function.")
        return False

    def _require_manager(self, action: str) -> bool:
        """Allow managers; anyone else needs a manager to type their password."""
        if not self.login_succeed or self._is_manager():
            return True

        from data_layer.model import Cashier
        from pos.service import password_lock_service
        from user_interface.form.password_dialog import PasswordDialog

        cashier_id = self.cashier_data.id
        if self._warn_if_locked("Not authorized", cashier_id, password_lock_service.AUTHORIZE):
            return False
        password = PasswordDialog.ask_authorization(self._dialog_parent())
        if password is None:
            return False
        for user in Cashier.get_all(is_deleted=False):
            if user.is_active and (user.is_manager or user.is_administrator) and verify_password(
                password, user.password
            ):
                logger.info(
                    "[PERMISSION] %s by '%s' authorized by '%s'", action, self.cashier_data.user_name, user.user_name
                )
                password_lock_service.clear(cashier_id, password_lock_service.AUTHORIZE)
                return True
        logger.warning("[PERMISSION] %s by '%s': wrong authorization password", action, self.cashier_data.user_name)
        self._warn_wrong_password(
            "Not authorized", "Wrong manager password.", cashier_id, password_lock_service.AUTHORIZE
        )
        return False

    def _warn_if_locked(self, title: str, cashier_id, purpose: str) -> bool:
        """Tell the user when new passwords are not accepted for now."""
        from pos.service import password_lock_service

        minutes = password_lock_service.minutes_left(cashier_id, purpose)
        if minutes:
            self._warn_not_saved(title, f"Too many wrong passwords. Wait {minutes} min and try again.")
        return minutes > 0

    def _warn_wrong_password(self, title: str, message: str, cashier_id, purpose: str) -> None:
        """Count a wrong password and tell the user how many attempts are left."""
        from pos.service import password_lock_service

        left = password_lock_service.register_failure(cashier_id, purpose)
        if left:
            self._warn_not_saved(title, f"{message}\nAttempts left: {left}")
        else:
            logger.warning("[PERMISSION] Too many wrong passwords (%s): locked", purpose)
            self._warn_if_locked(title, cashier_id, purpose)

    def _dialog_parent(self):
        dialogs = getattr(self.interface, "active_dialogs", None)
        return dialogs[-1] if dialogs else self.interface.window
