"""
SaleFlex.PyPOS - Database Initial Data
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

from sqlalchemy import text

from core.passwords import hash_password, is_hashed
from data_layer.model import Cashier


from core.logger import get_logger

logger = get_logger(__name__)

def _insert_admin_cashier(session) -> Cashier:
    """
    Insert the first administrator if not exists.

    It has no password: whoever logs in first creates it. Other users are added
    in the cashier management screen.
    """
    admin_cashier = session.query(Cashier).filter_by(user_name="admin").first()
    if not admin_cashier:
        admin_cashier = Cashier(
            no=1,
            user_name="admin",
            name="Admin",
            last_name="",
            password="",
            identity_number="",
            description="System administrator",
            is_administrator=True,
            is_active=True
        )
        session.add(admin_cashier)
        session.flush()  # To get the ID
        logger.info("✓ Administrator 'admin' added (password is created at the first login)")
    return admin_cashier


def ensure_password_hashes(session) -> None:
    """Idempotent: replace passwords stored as plain text (old databases, OFFICE) by their hash."""
    plain = [c for c in session.query(Cashier).all() if c.password and not is_hashed(c.password)]
    if not plain:
        return
    if session.get_bind().dialect.name == "sqlite":
        session.execute(text("PRAGMA secure_delete = ON"))  # do not leave the old text in the file
    for cashier in plain:
        cashier.password = hash_password(cashier.password)
    session.commit()
    logger.info("✓ %s password(s) are now stored as hashes", len(plain))
