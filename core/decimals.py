"""
SaleFlex.PyPOS - Decimal helpers for quantities and typed amounts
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

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

_QUANTITY_STEP = Decimal("0.0001")


def to_quantity(value) -> Decimal:
    """
    Convert *value* to an exact quantity with up to 4 decimal places.

    Trailing zeros are dropped, so ``str()`` gives "48" or "49.5", never "48.0000".
    ``None`` counts as zero.
    """
    quantity = Decimal(str(value if value is not None else 0)).quantize(
        _QUANTITY_STEP, rounding=ROUND_HALF_UP
    )
    if quantity == quantity.to_integral_value():
        return quantity.quantize(Decimal("1"))
    return quantity.normalize()


def _parse_decimal(text) -> Decimal:
    """Parse typed text, accepting "," or "." as decimal separator."""
    try:
        value = Decimal(str(text).strip().replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid number: {text!r}") from exc
    if not value.is_finite():
        raise ValueError(f"Invalid number: {text!r}")
    return value


def parse_quantity(text) -> Decimal:
    """Parse a typed quantity such as "3", "0.5" or "0,5"; ValueError if invalid."""
    return to_quantity(_parse_decimal(text))


def parse_numpad_amount(text, decimal_places: int) -> Decimal:
    """
    Convert numpad text to a money amount; ValueError if invalid.

    Digits only are minor units ("1050" -> 10.50); with a decimal point the text is
    already the amount ("10.50" -> 10.50).
    """
    value = _parse_decimal(text)
    step = Decimal(1).scaleb(-decimal_places)
    if "." not in str(text):
        value *= step
    return value.quantize(step, rounding=ROUND_HALF_UP)


def format_money(value, sign: str, decimal_places: int = 2) -> str:
    """Format an amount with its currency for messages: "R$ 10.50", "10.50 GBP"."""
    amount = f"{value:.{decimal_places}f}"
    return f"R$ {amount}" if sign == "BRL" else f"{amount} {sign}"
