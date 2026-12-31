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
Temporary lock after several wrong passwords.

It is kept in the database, so restarting the program does not give new attempts.
"""

import math
from datetime import datetime, timedelta

from data_layer.model.definition.password_lock import PasswordLock

MAX_FAILURES = 5
LOCK_TIME = timedelta(minutes=5)

LOGIN = "LOGIN"  # counted for the user who is logging in
AUTHORIZE = "AUTHORIZE"  # counted for the cashier who asked, so managers are never locked by it


def _find(cashier_id, purpose):
    return PasswordLock.find_first(fk_cashier_id=cashier_id, purpose=purpose)


def minutes_left(cashier_id, purpose: str) -> int:
    """Return the minutes until new attempts are accepted; 0 when not locked."""
    lock = _find(cashier_id, purpose)
    if lock is None or lock.locked_until is None:
        return 0
    # Never longer than LOCK_TIME, even if the clock of the computer was set back
    left = min(lock.locked_until - datetime.now(), LOCK_TIME)
    return max(0, math.ceil(left.total_seconds() / 60))


def register_failure(cashier_id, purpose: str) -> int:
    """Count a wrong password; return how many attempts are left (0 = now locked)."""
    lock = _find(cashier_id, purpose) or PasswordLock(fk_cashier_id=cashier_id, purpose=purpose, failures=0)
    if lock.locked_until is not None:  # an earlier lock is over: start again
        lock.failures, lock.locked_until = 0, None
    lock.failures += 1
    if lock.failures >= MAX_FAILURES:
        lock.locked_until = datetime.now() + LOCK_TIME
    lock.save()
    return MAX_FAILURES - lock.failures


def clear(cashier_id, purpose: str) -> None:
    """Forget the wrong passwords, after a right one or a password change."""
    lock = _find(cashier_id, purpose)
    if lock is not None and lock.failures:
        lock.failures, lock.locked_until = 0, None
        lock.save()
