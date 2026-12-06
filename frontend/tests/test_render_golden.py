"""Golden-image regression for the Tier-1 renderer and the diff report.

This proves the render is *unchanged*, not that it is *right*: ``assets/golden_reference.png`` is
a snapshot of the theme's own output (rebuilt from it in aa92d75), so comparing against it can't
catch a design mistake. How close the theme is to the owner's design is ``./run design-check``,
which scores the render against the private mock-up (D1, 2026-11-13).

Pixels are compared by SHA-256 of the raw RGB bytes, so any change to layout,
z-order, fonts, colours or wireframe labels fails. After an *intentional*
change, review the new PNGs and refresh the hashes with:

    UPDATE_GOLDEN=1 uv run pytest tests/test_render_golden.py
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from PIL import Image

from n64mini.console import gameslate_panel
from n64mini.console.gameslate import State, Urls
from n64mini.harness.compare import run
from n64mini.harness.render import render_view
from n64mini.paths import GOLDEN_REFERENCE, REPO_ROOT
from tests.conftest import N64_THEME

GOLDEN = Path(__file__).with_name("golden") / "render_hashes.json"
PANEL_FONTS = REPO_ROOT / "themes/n64-classic-mini/fonts"


def _digest(image: Image.Image) -> str:
    return hashlib.sha256(image.convert("RGB").tobytes()).hexdigest()


def test_game_list_render_matches_golden(tmp_path: Path) -> None:
    rendered = render_view(N64_THEME)
    run(reference=GOLDEN_REFERENCE, out_dir=tmp_path, theme_dir=N64_THEME.parent)
    with Image.open(tmp_path / "visual_diff_report.png") as report:
        actual = {
            "game_list_clean": _digest(rendered.clean),
            "game_list_wireframe": _digest(rendered.wireframe),
            "diff_report": _digest(report),
        }
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN.write_text(json.dumps(actual, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    expected: dict[str, str] = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert actual == expected, "render changed; see module docstring to refresh"


# ------------------------------------------------------------------ the GameSlate panel

PANEL_GOLDEN = Path(__file__).with_name("golden") / "gameslate_panel_hashes.json"
_LAN = f"http://192.168.1.42:4310/#token={'ab' * 16}"  # as a console has it


def _panel_state(
    *, installed: bool = True, on: bool = True, up: bool = True, lan: str | None = _LAN
) -> State:
    return State(installed, on, up, Urls(lan, "http://batocera.local:4310/"))


# Every look the panel has on the console: the QR code once it serves, and each message without.
PANEL_LOOKS: dict[str, tuple[State, str | None]] = {
    "on_with_qr": (_panel_state(), None),
    "starting": (_panel_state(up=False), None),
    "turning_on": (_panel_state(on=False, up=False), "Turning on..."),
    "off": (_panel_state(on=False, up=False), None),
    "not_installed": (_panel_state(installed=False, on=False, up=False), None),
    "no_network": (_panel_state(lan=None), None),
}


def test_the_gameslate_panel_renders_as_golden() -> None:
    """Pins how each panel state looks (theme AC-T22); ``test_gameslate`` checks what it says.

    After an intentional change, review it and refresh the hashes with ``UPDATE_GOLDEN=1``.
    """
    actual: dict[str, str] = {}
    for name, (state, note) in PANEL_LOOKS.items():
        actual[name] = _digest(gameslate_panel.render(state, (480, 496), PANEL_FONTS, note))
    if os.environ.get("UPDATE_GOLDEN") == "1":
        PANEL_GOLDEN.write_text(json.dumps(actual, indent=2, sort_keys=True) + "\n", "utf-8")
    expected: dict[str, str] = json.loads(PANEL_GOLDEN.read_text(encoding="utf-8"))
    assert actual == expected, "panel changed; see this test's docstring to refresh"
