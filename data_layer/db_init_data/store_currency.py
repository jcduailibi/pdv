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

import re

from core.logger import get_logger
from data_layer.model import Closure, Currency, FormControl, LabelValue, PosSettings, TransactionHead, TransactionHeadTemp

logger = get_logger(__name__)

_CASH_PRESET_NAME = re.compile(r"CASH\d+")


def ensure_store_currency(session, sign: str) -> bool:
    """
    Idempotent: make *sign* (ISO 4217, settings.toml [app].currency) the store currency.

    Amounts are never converted. The change waits while the open closure or an open
    receipt has sales in the previous currency, so two currencies are never added up.

    Returns:
        bool: True when the store currency is *sign* on return.
    """
    if not sign:
        return False
    settings = session.query(PosSettings).filter(PosSettings.is_deleted.is_(False)).first()
    currency = session.query(Currency).filter(
        Currency.sign == sign, Currency.is_deleted.is_(False)
    ).first()
    if not settings or not currency:
        logger.error("Store currency '%s' not applied: currency or POS settings not found", sign)
        return False
    if settings.fk_current_currency_id == currency.id and settings.fk_working_currency_id == currency.id:
        return True

    open_closures = session.query(Closure).filter(
        Closure.closure_end_time.is_(None), Closure.is_deleted.is_(False)
    ).all()
    numbers = [closure.closure_number for closure in open_closures]
    has_sales = session.query(TransactionHead.id).filter(
        TransactionHead.closure_number.in_(numbers)
    ).first()
    has_open_receipt = session.query(TransactionHeadTemp.id).filter(
        TransactionHeadTemp.is_closed.is_(False),
        TransactionHeadTemp.is_cancel.is_(False),
        TransactionHeadTemp.is_deleted.is_(False),
        TransactionHeadTemp.total_amount > 0,
    ).first()
    if has_sales or has_open_receipt:
        logger.warning(
            "Store currency not changed to '%s' yet: finish the open receipts and the "
            "end-of-day closure, then restart", sign
        )
        return False

    settings.fk_current_currency_id = currency.id
    settings.fk_working_currency_id = currency.id
    for closure in open_closures:
        closure.fk_base_currency_id = currency.id

    symbol = currency.currency_symbol or sign
    for control in session.query(FormControl).filter(FormControl.name.like("CASH%")):
        amount = re.search(r"\d+", control.caption1 or "")
        if _CASH_PRESET_NAME.fullmatch(control.name) and amount:
            control.caption1 = f"{symbol} {amount.group()}"
    for label in session.query(LabelValue).filter(LabelValue.key == "CurrencySymbol"):
        label.value = symbol
    logger.info("Store currency changed to '%s'", sign)
    return True
