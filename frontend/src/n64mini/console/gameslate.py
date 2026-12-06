"""GameSlate on the console (theme AC-T22, system AC-S10): its switch, its state and its address.

GameSlate, the owner's second-screen companion, runs as the Batocera user service ``gameslate``
(``bundle/console/gameslate-service.sh``). Whether it's on is Batocera's own service switch, not a
setting of ours: ``batocera-services enable`` puts its name on the ``system.services`` line of
``batocera.conf``, which Batocera reads at every boot (``S99userservices``) and which its own
Services menu shows. So the choice is remembered without anything of ours storing it.

The panel that shows this is drawn by ``gameslate_panel``; this module is standard library only, so
the top-bar art (``strip``) and setup can read the state without the QR code library.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import re
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from n64mini.console import batocera_conf

if TYPE_CHECKING:
    from collections.abc import Callable

SERVICE: Final = "gameslate"
PORT: Final = 4310  # GameSlate's fixed port (its daemon never moves off it)
CONF: Final = Path(batocera_conf.PATH)  # under the userdata folder
DAEMON: Final = Path("system/n64mini/tools/gameslate/gameslate.mjs")
SERVICE_FILE: Final = Path("system/services") / SERVICE
SERVICES_KEY: Final = "system.services"
# GameSlate's own settings (its ~/.config/gameslate; root's home on Batocera is /userdata/system).
# The daemon writes its pairing token there the first time it starts.
DAEMON_CONFIG: Final = Path("system/.config/gameslate/config.json")
_TOKEN_RE: Final = re.compile(r"[0-9a-fA-F]+")  # what GameSlate's page takes from #token=
# Interfaces GameSlate's own address finder skips (its getPrimaryLanIp), plus the loopback.
VIRTUAL_INTERFACES: Final = ("lo", "docker", "podman", "tailscale")
_ADDR_RE: Final = re.compile(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/")


class GameSlateError(RuntimeError):
    """GameSlate can't be switched: it isn't installed, or Batocera's service command failed."""


def enabled_services(conf_text: str) -> list[str]:
    """The services ``batocera.conf`` enables, read as ``batocera-services`` reads them.

    That's through ``batocera-settings-get`` (``batocera_conf`` has its rules), split on whitespace.
    """
    return (batocera_conf.get(conf_text, SERVICES_KEY) or "").split()


def lan_address(ip_output: str) -> str | None:
    """The first IPv4 address of a real interface in ``ip -4 -o addr show scope global``."""
    for line in ip_output.splitlines():
        match = _ADDR_RE.match(line)
        if match and not match[1].startswith(VIRTUAL_INTERFACES):
            return match[2]
    return None


def pairing_token(config_text: str) -> str | None:
    """The pairing token in GameSlate's ``config.json``, or None without one its page would take.

    The page reads ``#token=`` only when it's hex; anything else would be dropped there anyway.
    """
    try:
        config = json.loads(config_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(config, dict):
        return None
    token = cast("dict[str, object]", config).get("pairingToken")
    if isinstance(token, str) and _TOKEN_RE.fullmatch(token.strip()):
        return token.strip()
    return None


@dataclass(frozen=True, slots=True)
class Urls:
    """Where a phone reaches GameSlate: the LAN address (the QR code) and the console's name.

    Both carry ``#token=`` once GameSlate has made its pairing token, so a phone that opens one
    is paired: it can change things (build maps, pins, plugins), not just look (owner, 2026-12-06).
    """

    lan: str | None
    mdns: str


def urls(ip: str | None, hostname: str, token: str | None = None) -> Urls:
    """GameSlate's addresses for an IP (None: no network), the hostname and the pairing token."""
    name = hostname.split(".", 1)[0].lower()
    pairing = f"#token={token}" if token else ""
    return Urls(
        lan=f"http://{ip}:{PORT}/{pairing}" if ip else None,
        mdns=f"http://{name}.local:{PORT}/{pairing}",
    )


def without_token(url: str) -> str:
    """The address as a person reads it: without the ``#token=`` a phone gets from the QR code."""
    return url.split("#", 1)[0]


def answering(host: str = "127.0.0.1", port: int = PORT, timeout: float = 0.5) -> bool:
    """Whether GameSlate's daemon serves its web app's page."""
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", "/")
        return conn.getresponse().status == http.client.OK
    except OSError:
        return False
    finally:
        conn.close()


@dataclass(frozen=True, slots=True)
class State:
    """What the panel shows."""

    installed: bool
    on: bool
    answering: bool
    urls: Urls


@dataclass(frozen=True, slots=True)
class GameSlate:
    """GameSlate on a console whose userdata folder is ``userdata``; tests swap the commands."""

    userdata: Path
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    probe: Callable[[], bool] = answering
    hostname: Callable[[], str] = socket.gethostname

    def _command(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return self.run(args, capture_output=True, text=True, timeout=15, check=False)

    def installed(self) -> bool:
        """Whether the daemon and its service script are on the console."""
        return (self.userdata / DAEMON).is_file() and (self.userdata / SERVICE_FILE).is_file()

    def on(self) -> bool:
        """Whether Batocera has the service enabled."""
        conf = self.userdata / CONF
        text = ""
        with contextlib.suppress(FileNotFoundError):  # a fresh console: nothing enabled yet
            text = conf.read_text(encoding="utf-8")
        return SERVICE in enabled_services(text)

    def answering(self) -> bool:
        """Whether the daemon serves its page now."""
        return self.probe()

    def address(self) -> str | None:
        """The console's LAN address, or None with no network."""
        try:
            out = self._command(["ip", "-4", "-o", "addr", "show", "scope", "global"])
        except (OSError, subprocess.SubprocessError):
            return None
        return lan_address(out.stdout) if out.returncode == 0 else None

    def token(self) -> str | None:
        """GameSlate's pairing token, or None before its first start made one."""
        try:
            text = (self.userdata / DAEMON_CONFIG).read_text(encoding="utf-8")
        except OSError:  # not started yet (no file), or unreadable: the page still views
            return None
        return pairing_token(text)

    def state(self) -> State:
        """Everything the panel needs, read now."""
        on = self.on()
        return State(
            installed=self.installed(),
            on=on,
            answering=on and self.probe(),
            urls=urls(self.address(), self.hostname(), self.token()),
        )

    def set_on(self, *, on: bool) -> None:
        """Turn GameSlate on (enable, then start) or off (stop, then disable).

        Raises:
            GameSlateError: it isn't installed, or a ``batocera-services`` command failed.
        """
        if not self.installed():
            raise GameSlateError(f"GameSlate isn't installed ({self.userdata / DAEMON})")
        steps = ("enable", "start") if on else ("stop", "disable")
        for step in steps:
            args = ["batocera-services", step, SERVICE]
            try:
                done = self._command(args)
            except (OSError, subprocess.SubprocessError) as exc:
                raise GameSlateError(f"{' '.join(args)}: {exc}") from exc
            if done.returncode != 0:
                detail = (done.stderr or done.stdout).strip()
                raise GameSlateError(f"{' '.join(args)} failed ({done.returncode}): {detail}")
