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

from uuid import uuid4

from sqlalchemy import Column, DateTime, ForeignKey, Numeric, String, UUID

from data_layer.model.crud_model import CRUD, Model
from data_layer.model.mixins import AuditMixin, SoftDeleteMixin


class CashMovement(Model, CRUD, AuditMixin, SoftDeleteMixin):
    """Cash put into (IN) or taken out of (OUT) the drawer without a sale."""

    TYPE_IN = "IN"
    TYPE_OUT = "OUT"

    __tablename__ = "cash_movement"

    id = Column(UUID, primary_key=True, default=uuid4)
    fk_closure_id = Column(UUID, ForeignKey("closure.id"), nullable=False, index=True)
    fk_cashier_id = Column(UUID, ForeignKey("cashier.id"), nullable=False)
    movement_type = Column(String(3), nullable=False)
    amount = Column(Numeric(15, 4), nullable=False)
    movement_time = Column(DateTime, nullable=False)

    def __repr__(self):
        return f"<CashMovement(type='{self.movement_type}', amount='{self.amount}')>"
