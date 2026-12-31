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
Copies of the SQLite database, made at every end-of-day closure.

One copy always goes to the "backups" folder beside the database; another goes to the
folder chosen in the POS settings (USB drive, OneDrive...), if there is one.
"""

import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from core.logger import get_logger
from settings import env_data

logger = get_logger(__name__)

KEEP = 30


def _database_path() -> Path:
    return Path(env_data.db_name).resolve()


def is_supported() -> bool:
    return env_data.db_engine == "sqlite"


def copy_to(folder: Path, pos_no: int) -> Path:
    """
    Copy the database to a folder and remove copies older than the last ones of this POS.

    The copy is checked before it gets its final name, so a file with that name is good.

    Raises:
        OSError, sqlite3.Error: If the copy could not be made.
    """
    prefix = f"saleflex_pos{pos_no}_"
    target = folder / f"{prefix}{datetime.now():%Y-%m-%d_%H%M%S}.sqlite3"
    partial = target.with_suffix(".partial")
    try:
        # Opened read-only: a missing database is an error, not a new empty file
        with closing(sqlite3.connect(f"{_database_path().as_uri()}?mode=ro", uri=True, timeout=30)) as source:
            with closing(sqlite3.connect(partial)) as copy:
                source.backup(copy)
                result = copy.execute("PRAGMA quick_check").fetchone()[0]
        if result != "ok":
            raise sqlite3.DatabaseError(f"The copy is damaged: {result}")
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    logger.info("[BACKUP] Saved %s", target)

    # The names sort by date
    for old in sorted(folder.glob(f"{prefix}*.sqlite3"))[:-KEEP]:
        try:
            old.unlink()
        except OSError as e:
            logger.warning("[BACKUP] Could not remove the old copy %s: %s", old, e)
    return target


def copy_beside_database(pos_no: int) -> Path:
    """Copy to the "backups" folder of this computer; raises like copy_to."""
    folder = _database_path().parent / "backups"
    folder.mkdir(exist_ok=True)
    return copy_to(folder, pos_no)


def backup(chosen_folder: str, pos_no: int) -> str:
    """Make both copies; return the problem to show to the user, or ""."""
    local_saved = True
    try:
        copy_beside_database(pos_no)
    except (OSError, sqlite3.Error) as e:
        logger.error("[BACKUP] Local copy failed: %s", e)
        local_saved = False

    if not chosen_folder:
        return "" if local_saved else "Check the free space on this computer."
    try:
        copy_to(Path(chosen_folder), pos_no)
        return ""
    except (OSError, sqlite3.Error) as e:
        logger.error("[BACKUP] Copy to '%s' failed: %s", chosen_folder, e)
    if local_saved:
        return f"The copy is only on this computer. Check the folder {chosen_folder}"
    return f"No copy was saved. Check the folder {chosen_folder}"
