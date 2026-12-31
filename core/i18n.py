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
from functools import lru_cache

from settings.settings import Settings

# Placeholders accepted in the catalogs. In the source text "{}" matches any value;
# in the translation "{0}" puts it back as is, "{0:tr}" translated
# and "{0:n}" with its decimal numbers in the local format.
_SOURCE_SLOT = re.compile(r"\{\}")
_TARGET_SLOT = re.compile(r"\{(\d+)(:tr|:n)?\}")


@lru_cache(maxsize=1)
def _catalog():
    """Return (texts, values, patterns) for the configured language, or None for English."""
    if Settings().language.lower().replace("_", "-") != "pt-br":
        return None
    from core.translations_pt_br import PATTERNS, TEXTS, VALUES

    patterns = [
        (re.compile("(.*?)".join(re.escape(p) for p in _SOURCE_SLOT.split(source)), re.DOTALL), target)
        for source, target in PATTERNS.items()
    ]
    return TEXTS, VALUES, patterns


def tr(text):
    """
    Translate a screen text to the language set in settings.toml ([app].language).

    Only what is shown changes: call it where the text is displayed, never on text
    that is stored or compared. Unknown texts are returned unchanged.
    """
    catalog = _catalog()
    if catalog is None or not isinstance(text, str) or not text:
        return text
    return _translate(text, catalog)


def _translate(text, catalog):
    texts, _values, patterns = catalog
    if text in texts:
        return texts[text]
    if "\n" in text:
        return "\n".join(_translate(line, catalog) for line in text.split("\n"))
    for regex, target in patterns:
        match = regex.fullmatch(text)
        if match:
            return _TARGET_SLOT.sub(lambda slot: _fill_slot(slot, match, catalog), target)
    return text


def _fill_slot(slot, match, catalog):
    value = match.group(int(slot[1]) + 1)
    if slot[2] == ":tr":
        return _translate(value, catalog)
    if slot[2] == ":n":
        from core.locale_format import local_numbers_in
        return local_numbers_in(value)
    return value


def is_pt_br() -> bool:
    """Return True when the screens are in Brazilian Portuguese."""
    return _catalog() is not None


def tr_value(value):
    """Translate a stored code (status, document type, payment type...) for display."""
    catalog = _catalog()
    if catalog is None or not isinstance(value, str):
        return value
    return catalog[1].get(value, value)
