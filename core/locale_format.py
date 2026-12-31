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

"""
Numbers and dates in the screen format of the configured language.

Everything inside the program stays canonical ("1234.50", "2026-12-31 10:30"). The
local_* functions produce the text shown; canonical_* convert typed text back before it
is calculated with or saved. In English both directions return the text unchanged.
"""

import re
from datetime import date
from decimal import Decimal

from core.i18n import is_pt_br

_NUMBER = re.compile(r"-?\d+\.\d+")
_NUMBER_IN_TEXT = re.compile(r"(?<![\d.])\d+\.\d+(?![\d.])")
_ISO_DATE = re.compile(r"(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d:\d\d(?::\d\d)?)(?:\.\d+)?)?")
_LOCAL_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?:\s+(\d{1,2}:\d\d(?::\d\d)?))?")
_THOUSANDS = re.compile(r"-?[1-9]\d{0,2}(?:\.\d{3})+")


def decimal_separator() -> str:
    return "," if is_pt_br() else "."


def _local_number(text: str, grouping: bool = True) -> str:
    whole, fraction = text.split(".")
    fraction = fraction[:2] + fraction[2:].rstrip("0")  # 110.0000 -> 110.00, 0.335 stays
    if grouping:
        sign = "-" if whole.startswith("-") else ""
        whole = sign + f"{int(whole.lstrip('-')):,}".replace(",", ".")
    return f"{whole},{fraction}"


def local_text(text: str) -> str:
    """Format a text that is entirely a decimal number or an ISO date; others unchanged."""
    if not is_pt_br():
        return text
    if _NUMBER.fullmatch(text):
        return _local_number(text)
    match = _ISO_DATE.fullmatch(text)
    if match:
        year, month, day, time = match.groups()
        return f"{day}/{month}/{year}" + (f" {time}" if time else "")
    return text


def local_numbers_in(text: str) -> str:
    """Format every decimal number found inside a message."""
    if not is_pt_br():
        return text
    return _NUMBER_IN_TEXT.sub(lambda match: _local_number(match.group()), text)


def local_amount(value) -> str:
    """Format an amount with two decimals."""
    return local_text(f"{value:.2f}")


def local_quantity(text: str) -> str:
    """Format a quantity without useless zeros: "2.0" -> "2", "0.500" -> "0,5"."""
    if not is_pt_br() or not _NUMBER.fullmatch(text):
        return local_numbers_in(text)
    return text.rstrip("0").rstrip(".").replace(".", ",")


def field_kind(model_instance, field_name: str) -> str:
    """Return "number", "date" or "" for the database column behind an input field."""
    try:
        python_type = type(model_instance).__table__.columns[field_name].type.python_type
    except (AttributeError, KeyError, NotImplementedError):
        return ""
    if python_type is int or issubclass(python_type, (Decimal, float)):
        return "number"
    return "date" if issubclass(python_type, date) else ""


def local_field(value, kind: str) -> str:
    """Return the text of a database value for an input field of the given kind."""
    text = str(value)
    if kind == "number" and is_pt_br() and _NUMBER.fullmatch(text):
        return _local_number(text, grouping=False)
    return local_text(text) if kind == "date" else text


def canonical_number(text: str) -> str:
    """Convert a typed number to canonical form: "1.234,50" -> "1234.50"."""
    if not is_pt_br():
        return text
    text = text.strip()
    if "," in text or _THOUSANDS.fullmatch(text):
        return text.replace(".", "").replace(",", ".")
    return text


def canonical_field(text: str, kind: str) -> str:
    """Convert the text of an input field back to canonical form before saving."""
    if kind == "number":
        return canonical_number(text)
    match = _LOCAL_DATE.fullmatch(text.strip()) if kind == "date" and is_pt_br() else None
    if not match:
        return text
    day, month, year, time = match.groups()
    year = year if len(year) == 4 else f"20{year}"
    return f"{year}-{int(month):02d}-{int(day):02d}" + (f" {time}" if time else "")
