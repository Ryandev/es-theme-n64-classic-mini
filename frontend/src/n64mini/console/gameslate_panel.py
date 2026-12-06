"""The GameSlate panel the top bar's fourth button opens (theme AC-T22): its state and QR code.

Drawn with Pillow at the size it shows on screen (its design box is 480x496 on the 1280x720
layout), so the QR code's modules stay sharp. The QR code is ``segno``'s, which the bundle ships
beside the console package because Batocera has no QR library (system AC-S10).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import segno
from PIL import Image, ImageDraw, ImageFont

from n64mini.console.gameslate import without_token

if TYPE_CHECKING:
    from pathlib import Path

    from n64mini.console.gameslate import State

DESIGN_SIZE: Final = (480, 496)
FONTS: Final = ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")  # in the theme's fonts folder
PANEL_RGB: Final = (26, 30, 38)
EDGE_RGB: Final = (70, 78, 92)
TEXT_RGB: Final = (236, 238, 242)
DIM_RGB: Final = (150, 158, 170)
ON_RGB: Final = (46, 204, 96)  # the LED green of the top-bar icons
OFF_RGB: Final = (150, 158, 170)
QR_SIDE: Final = 272  # design pixels, quiet zone included
QR_TOP: Final = 92

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont


def qr_modules(url: str) -> list[list[bool]]:
    """The QR code of ``url`` as rows of dark (True) and light modules, quiet zone included."""
    code = segno.make(url, error="m", micro=False)
    return [[bool(m) for m in row] for row in code.matrix_iter(border=4)]


def status_text(state: State, note: str | None) -> tuple[str, tuple[int, int, int]]:
    """The panel's status line and its colour; ``note`` (a toggle in progress or failed) wins."""
    if note is not None:
        return note, TEXT_RGB
    if not state.installed:
        return "Not installed on this console", OFF_RGB
    if not state.on:
        return "Off", OFF_RGB
    if not state.answering:
        return "On - starting...", ON_RGB
    return "On", ON_RGB


def qr_url(state: State) -> str | None:
    """The address the panel's QR code holds: the LAN URL, while GameSlate is on and reachable."""
    return state.urls.lan if state.installed and state.on else None


def body_lines(state: State) -> list[str]:
    """What the panel says where the QR code goes when there's no QR code to show."""
    if not state.installed:
        return ["GameSlate isn't on this console.", "Reinstall the n64mini bundle."]
    if not state.on:
        return ["Turn GameSlate on, then scan", "the code with your phone."]
    if state.urls.lan is None:
        return ["No network.", "Connect the console to your", "Wi-Fi or Ethernet."]
    return []


RESERVE_TIP: Final = "Tip: reserve this address on your router"


def address_lines(url: str, state: State) -> list[str]:
    """The text under the QR code: its address, the console's name, and the router tip.

    The addresses are printed without the pairing token, which only the QR code carries: nobody
    types 32 hex digits, and the line would no longer fit. The tip is there because a phone's
    bookmark and GameSlate's saved settings follow the address, and a DHCP reservation keeps the
    address the same (AC-T22).
    """
    return [without_token(url), without_token(state.urls.mdns), RESERVE_TIP]


def prompt_text(state: State) -> str:
    """The button legend at the foot of the panel."""
    if not state.installed:
        return "(B) Close"
    return "(A) Turn off    (B) Close" if state.on else "(A) Turn on    (B) Close"


def _font(fonts: Path, name: str, size: int) -> Font:
    path = fonts / name
    if path.is_file():
        return ImageFont.truetype(path, max(8, size))
    return ImageFont.load_default(max(8, size))


@dataclass(frozen=True, slots=True)
class _Lines:
    """Writes lines of text centred across the panel."""

    draw: ImageDraw.ImageDraw
    width: int

    def centred(self, y: float, text: str, font: Font, fill: tuple[int, ...]) -> None:
        left, _, right, _ = self.draw.textbbox((0, 0), text, font=font)
        self.draw.text(((self.width - (right - left)) / 2, y), text, font=font, fill=fill)


def render(
    state: State, size: tuple[int, int], fonts: Path, note: str | None = None
) -> Image.Image:
    """The panel, ``size`` pixels (its design box scaled to the screen), as RGBA."""
    k = size[1] / DESIGN_SIZE[1]

    def s(v: float) -> int:
        return round(v * k)

    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        (0, 0, size[0] - 1, size[1] - 1),
        radius=s(22),
        fill=(*PANEL_RGB, 255),
        outline=(*EDGE_RGB, 255),
        width=max(1, s(3)),
    )
    lines = _Lines(draw, size[0])
    bold = _font(fonts, FONTS[1], s(30))
    regular = _font(fonts, FONTS[0], s(18))
    small = _font(fonts, FONTS[0], s(16))
    tiny = _font(fonts, FONTS[0], s(14))
    lines.centred(s(20), "GameSlate", bold, TEXT_RGB)
    status, colour = status_text(state, note)
    lines.centred(s(60), status, regular, colour)

    url = qr_url(state)
    if url is None:
        for i, line in enumerate(body_lines(state)):
            lines.centred(s(180 + 30 * i), line, regular, DIM_RGB)
    else:
        modules = qr_modules(url)
        side = s(QR_SIDE)
        cell = side // len(modules)  # whole pixels per module: every module the same size
        qr_px = cell * len(modules)
        x0, y0 = (size[0] - qr_px) // 2, s(QR_TOP) + (side - qr_px) // 2
        draw.rectangle((x0, y0, x0 + qr_px - 1, y0 + qr_px - 1), fill=(255, 255, 255, 255))
        for r, row in enumerate(modules):
            for c, dark in enumerate(row):
                if dark:
                    x, y = x0 + c * cell, y0 + r * cell
                    draw.rectangle((x, y, x + cell - 1, y + cell - 1), fill=(0, 0, 0, 255))
        lan, mdns, tip = address_lines(url, state)
        lines.centred(s(QR_TOP + QR_SIDE + 8), lan, regular, TEXT_RGB)
        lines.centred(s(QR_TOP + QR_SIDE + 32), mdns, small, DIM_RGB)
        lines.centred(s(QR_TOP + QR_SIDE + 54), tip, tiny, DIM_RGB)

    lines.centred(s(DESIGN_SIZE[1] - 44), prompt_text(state), regular, TEXT_RGB)
    return img
