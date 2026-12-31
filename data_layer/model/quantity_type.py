"""
SaleFlex.PyPOS - Column type for stock quantities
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

from sqlalchemy import Numeric
from sqlalchemy.types import TypeDecorator

from core.decimals import to_quantity


class Quantity(TypeDecorator):
    """
    Stock quantity that may be fractional (e.g. 0.5 kg), stored as NUMERIC(15, 4).

    SQLite databases created when these columns were INTEGER need no migration:
    SQLite keeps fractional values in such columns unchanged.
    """

    impl = Numeric(precision=15, scale=4)
    cache_ok = True

    @property
    def python_type(self):
        return Decimal

    def process_bind_param(self, value, dialect):
        return None if value is None else to_quantity(value)

    def process_result_value(self, value, dialect):
        return None if value is None else to_quantity(value)
