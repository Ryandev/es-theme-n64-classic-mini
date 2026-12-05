"""``batocera.conf`` read as Batocera reads it, and one setting changed in place.

``batocera-settings-get`` is a binary, so its rules were taken from the real one (the 43.1 VM,
``-f`` on test files, 2026-12-04; theme AC-T22): the **first** line with the key counts; spaces
before the key and around ``=`` are allowed; lines starting ``#`` or ``;`` don't count; a longer
key (``system.servicesX``) is another key; quotes are kept; a CR is dropped.

Standard library only: setup, the top-bar art and the GameSlate switch all read it.
"""

from __future__ import annotations

from typing import Final

PATH: Final = "system/batocera.conf"  # under the userdata folder


def find(text: str, key: str) -> tuple[int, str] | None:
    """The line ``batocera-settings-get`` reads for ``key`` (its index) and its value, if any."""
    for index, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if line.startswith(("#", ";")):
            continue
        name, sep, value = line.partition("=")
        if sep and name.strip() == key:
            return index, value.strip()
    return None


def get(text: str, key: str) -> str | None:
    """``key``'s value, or None when no line sets it."""
    found = find(text, key)
    return None if found is None else found[1]


def put(text: str, key: str, value: str) -> str:
    """``text`` with ``key`` set to ``value``: on the line that counts, else on a new last line."""
    lines = text.splitlines()
    found = find(text, key)
    if found is None:
        lines.append(f"{key}={value}")
    else:
        lines[found[0]] = f"{key}={value}"
    return "\n".join([*lines, ""])
