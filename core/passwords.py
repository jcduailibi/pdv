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
User passwords: only a salted scrypt hash is stored, never the password itself.
"""

import hashlib
import hmac
import os
import re

MIN_LENGTH = 6

_COST = 2 ** 15
_HASH = re.compile(r"scrypt\$(\d+)\$([0-9a-f]{32})\$([0-9a-f]{64})")


def _derive(password: str, salt: bytes, cost: int) -> bytes:
    return hashlib.scrypt(
        password.strip().encode("utf-8"), salt=salt, n=cost, r=8, p=1, maxmem=256 * cost * 8, dklen=32
    )


def is_hashed(value: str) -> bool:
    return bool(_HASH.fullmatch(value or ""))


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    return f"scrypt${_COST}${salt.hex()}${_derive(password, salt, _COST).hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Check a typed password; an account without a password never matches."""
    match = _HASH.fullmatch(stored or "")
    if not match or not password:
        return False
    cost, salt, expected = match.groups()
    return hmac.compare_digest(_derive(password, bytes.fromhex(salt), int(cost)).hex(), expected)


def password_problem(password: str, user_name: str) -> str:
    """Return why a password cannot be used, or "" when it can."""
    password = password.strip()
    if len(password) < MIN_LENGTH:
        return "The password must have at least 6 characters."
    if password.casefold() == (user_name or "").strip().casefold():
        return "The password cannot be the same as the username."
    # 111111, 123456, 987654, abcdef...
    steps = {ord(b) - ord(a) for a, b in zip(password, password[1:])}
    if steps in ({0}, {1}, {-1}):
        return "The password cannot be a sequence or a repeated character."
    return ""
