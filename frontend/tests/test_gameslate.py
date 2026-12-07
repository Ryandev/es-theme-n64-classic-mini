"""GameSlate on the console (theme AC-T22, system AC-S10): switch, address, panel and service."""

from __future__ import annotations

import functools
import http.server
import json
import os
import signal
import socket
import subprocess
import threading
import time
from typing import TYPE_CHECKING

import pytest
import zxingcpp

from n64mini.console import gameslate as gs
from n64mini.console import gameslate_panel as panel
from n64mini.console.gameslate import GameSlate, GameSlateError, State, Urls
from n64mini.paths import REPO_ROOT

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from PIL import Image

FONTS = REPO_ROOT / "themes/n64-classic-mini/fonts"
SERVICE = REPO_ROOT / "bundle/console/gameslate-service.sh"
LAN = "http://192.168.1.42:4310/"
PAIRING_HEX = "ab" * 16  # the shape GameSlate makes: 16 bytes in hex
PAIRED = f"{LAN}#token={PAIRING_HEX}"
# `ip -4 -o addr show scope global` on a console with Docker, Tailscale and Wi-Fi.
_TAIL = "\\       valid_lft forever\n"
IP_OUTPUT = (
    f"3: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0{_TAIL}"
    f"4: tailscale0    inet 100.64.0.7/32 scope global tailscale0{_TAIL}"
    f"2: wlan0    inet 192.168.1.42/24 brd 192.168.1.255 scope global dynamic wlan0{_TAIL}"
    f"5: eth1    inet 10.0.0.9/24 brd 10.0.0.255 scope global eth1{_TAIL}"
)


# ------------------------------------------------------------------ batocera.conf


@pytest.mark.parametrize(
    ("conf", "services"),
    [
        ("", []),
        ("system.services=n64mini gameslate\n", ["n64mini", "gameslate"]),
        ("system.services=gameslate\nsystem.services=n64mini\n", ["gameslate"]),  # the first counts
        ("   system.services   =   gameslate  \n", ["gameslate"]),  # spaces before and around =
        ("#system.services=gameslate\n", []),
        (";system.services=gameslate\n", []),
        ("  # system.services=gameslate\nsystem.services=n64mini\n", ["n64mini"]),
        ("system.servicesX=gameslate\n", []),  # a longer key is another key
        ("xsystem.services=gameslate\n", []),
        ('system.services="gameslate"\n', ['"gameslate"']),  # quotes are kept
        ("system.services=gameslate\r\n", ["gameslate"]),  # a CR is dropped
        ("system.services=\nsystem.services=gameslate\n", []),  # an empty first line still counts
        ("system.services\n", []),  # no = at all: not a setting
        ("system.services=a\tb  c\n", ["a", "b", "c"]),
    ],
)
def test_services_line_is_read_like_batocera_settings_get(conf: str, services: list[str]) -> None:
    assert gs.enabled_services(conf) == services


# ------------------------------------------------------------------ the switch


def _installed(userdata: Path) -> None:
    for path in (gs.DAEMON, gs.SERVICE_FILE):
        (userdata / path).parent.mkdir(parents=True, exist_ok=True)
        (userdata / path).write_text("", encoding="utf-8")


def _runner(
    calls: list[list[str]], results: dict[str, tuple[int, str, str]] | None = None
) -> Callable[..., subprocess.CompletedProcess[str]]:
    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert kwargs == {"capture_output": True, "text": True, "timeout": 15, "check": False}
        calls.append(args)
        rc, out, err = (results or {}).get(" ".join(args[:2]), (0, "", ""))
        return subprocess.CompletedProcess(args, rc, out, err)

    return run


def test_turning_on_enables_then_starts_and_off_stops_then_disables(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    slate = GameSlate(tmp_path, run=_runner(calls))
    with pytest.raises(GameSlateError, match="isn't installed"):
        slate.set_on(on=True)
    assert calls == []
    (tmp_path / gs.DAEMON).parent.mkdir(parents=True)
    (tmp_path / gs.DAEMON).write_text("")
    assert not slate.installed()  # the daemon without its service script isn't enough
    _installed(tmp_path)
    slate.set_on(on=True)
    slate.set_on(on=False)
    assert calls == [
        ["batocera-services", "enable", "gameslate"],
        ["batocera-services", "start", "gameslate"],
        ["batocera-services", "stop", "gameslate"],
        ["batocera-services", "disable", "gameslate"],
    ]

    calls.clear()
    failing = GameSlate(
        tmp_path, run=_runner(calls, {"batocera-services enable": (1, "", "  read-only fs\n")})
    )
    with pytest.raises(GameSlateError, match=r"enable gameslate failed \(1\): read-only fs$"):
        failing.set_on(on=True)
    assert calls == [["batocera-services", "enable", "gameslate"]]  # never started
    quiet = GameSlate(tmp_path, run=_runner(calls, {"batocera-services stop": (2, "busy", "")}))
    with pytest.raises(GameSlateError, match=r"stop gameslate failed \(2\): busy"):
        quiet.set_on(on=False)

    def missing(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(args[0])

    with pytest.raises(GameSlateError, match="batocera-services enable gameslate: batocera"):
        GameSlate(tmp_path, run=missing).set_on(on=True)

    # On is what Batocera has enabled: the same line its own Services menu reads.
    assert not slate.on()  # no batocera.conf yet
    conf = tmp_path / gs.CONF
    conf.write_text("system.services=n64mini gameslate\n")
    assert slate.on()
    conf.write_text("system.services=n64mini\n")
    assert not slate.on()


def test_urls_use_the_lan_address_and_the_hostname(tmp_path: Path) -> None:
    assert gs.urls("192.168.1.42", "BATOCERA") == Urls(LAN, "http://batocera.local:4310/")
    assert gs.urls("10.0.0.9", "Mini.home.lan").mdns == "http://mini.local:4310/"
    assert gs.urls(None, "BATOCERA").lan is None  # no network: no QR code
    # Once GameSlate has its token, both addresses carry it, so a phone that opens one is paired.
    assert gs.urls("192.168.1.42", "BATOCERA", PAIRING_HEX) == Urls(
        PAIRED, f"http://batocera.local:4310/#token={PAIRING_HEX}"
    )
    assert gs.without_token(PAIRED) == LAN
    assert gs.without_token(LAN) == LAN
    calls: list[list[str]] = []
    asked: list[str] = []

    def probe() -> bool:
        asked.append("answering?")
        return True

    _installed(tmp_path)
    (tmp_path / gs.CONF).write_text("system.services=gameslate\n")
    slate = GameSlate(
        tmp_path,
        run=_runner(calls, {"ip -4": (0, IP_OUTPUT, "")}),
        probe=probe,
        hostname=lambda: "BATOCERA",
    )
    assert slate.state() == State(
        installed=True, on=True, answering=True, urls=Urls(LAN, "http://batocera.local:4310/")
    )  # GameSlate hasn't started yet, so there's no token to carry
    assert calls == [["ip", "-4", "-o", "addr", "show", "scope", "global"]]
    config = tmp_path / gs.DAEMON_CONFIG
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"pairingToken": PAIRING_HEX, "lastKnownIp": "192.168.1.42"}))
    assert slate.state().urls.lan == PAIRED
    config.unlink()
    assert slate.answering()
    (tmp_path / gs.CONF).write_text("")
    asked.clear()
    assert not slate.state().answering  # off: the daemon isn't even asked
    assert asked == []


@pytest.mark.parametrize(
    ("config", "token"),
    [
        (f'{{"pairingToken": "{PAIRING_HEX}"}}', PAIRING_HEX),
        (f'{{"pairingToken": "  {PAIRING_HEX}\\n"}}', PAIRING_HEX),  # GameSlate trims it too
        ('{"pairingToken": "not-hex!"}', None),  # the page would drop it
        ('{"pairingToken": ""}', None),
        ('{"pairingToken": 42}', None),
        ('{"lastKnownIp": "192.168.1.42"}', None),
        ("[]", None),
        ("{not json", None),
        ("", None),
    ],
)
def test_the_pairing_token_is_read_as_the_page_takes_it(config: str, token: str | None) -> None:
    assert gs.pairing_token(config) == token


def test_an_unreadable_config_means_no_token(tmp_path: Path) -> None:
    (tmp_path / gs.DAEMON_CONFIG).mkdir(parents=True)  # a folder where the file goes
    assert GameSlate(tmp_path).token() is None


def test_the_lan_address_skips_virtual_interfaces(tmp_path: Path) -> None:
    assert gs.lan_address(IP_OUTPUT) == "192.168.1.42"
    only_virtual = "\n".join(IP_OUTPUT.splitlines()[:2])
    assert gs.lan_address(only_virtual) is None
    assert gs.lan_address("") is None
    assert gs.lan_address("1: lo    inet 127.0.0.1/8 scope host lo\n") is None
    assert gs.lan_address("2: eth0    inet6 fe80::1/64 scope link\n") is None

    def broken(*_a: object, **_k: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired("ip", 15)

    assert GameSlate(tmp_path, run=broken).address() is None
    failed = GameSlate(tmp_path, run=_runner([], {"ip -4": (1, IP_OUTPUT, "")}))
    assert failed.address() is None


# ------------------------------------------------------------------ the panel


def _state(
    *, installed: bool = True, on: bool = True, up: bool = True, lan: str | None = LAN
) -> State:
    return State(installed, on, up, Urls(lan, "http://batocera.local:4310/"))


def _decoded(img: Image.Image) -> list[str]:
    return [r.text for r in zxingcpp.read_barcodes(img.convert("RGB"))]


@pytest.mark.parametrize("size", [(480, 496), (720, 744), (240, 248)])
def test_the_qr_code_decodes_to_the_lan_url(size: tuple[int, int]) -> None:
    img = panel.render(_state(), size, FONTS)
    assert img.size == size
    assert _decoded(img) == [LAN]  # read back by an independent decoder (zxing-cpp)
    # With the pairing token: the longer address still reads back whole at every size.
    assert _decoded(panel.render(_state(lan=PAIRED), size, FONTS)) == [PAIRED]
    long_url = "http://192.168.100.200:4310/"
    assert _decoded(panel.render(_state(lan=long_url), size, FONTS)) == [long_url]
    rows = panel.qr_modules(LAN)
    assert len(rows) == len(rows[0])
    assert not any(rows[0])  # the quiet zone is light
    assert not any(r[0] for r in rows)


@pytest.mark.parametrize(
    ("state", "status", "prompt", "qr"),
    [
        (_state(), "On", "(A) Turn off    (B) Close", True),
        (_state(up=False), "On - starting...", "(A) Turn off    (B) Close", True),
        (_state(on=False, up=False), "Off", "(A) Turn on    (B) Close", False),
        (
            _state(installed=False, on=False, up=False),
            "Not installed on this console",
            "(B) Close",
            False,
        ),
        (_state(lan=None), "On", "(A) Turn off    (B) Close", False),
    ],
)
def test_the_panel_says_what_state_gameslate_is_in(
    state: State, status: str, prompt: str, *, qr: bool
) -> None:
    assert panel.status_text(state, None)[0] == status
    assert panel.status_text(state, "Turning on...")[0] == "Turning on..."  # a switch in progress
    assert panel.prompt_text(state) == prompt
    assert bool(panel.body_lines(state)) is not qr
    if state.urls.lan is None:
        assert panel.body_lines(state)[0] == "No network."
    img = panel.render(state, (480, 496), FONTS)
    assert bool(_decoded(img)) is qr
    no_fonts = panel.render(state, (480, 496), FONTS / "missing")  # Pillow's own font
    assert bool(_decoded(no_fonts)) is qr


def test_the_panel_prints_the_addresses_without_the_token() -> None:
    state = State(
        installed=True,
        on=True,
        answering=True,
        urls=gs.urls("192.168.1.42", "BATOCERA", PAIRING_HEX),
    )
    assert panel.qr_url(state) == PAIRED  # the phone gets the token from the QR code
    assert panel.address_lines(PAIRED, state)[:2] == [LAN, "http://batocera.local:4310/"]


def test_the_panel_suggests_reserving_the_address() -> None:
    """A phone's bookmark and saved settings follow the address: a DHCP reservation keeps it."""
    state = _state()
    assert panel.address_lines(LAN, state) == [
        LAN,
        "http://batocera.local:4310/",
        "Tip: reserve this address on your router",
    ]
    with_tip = panel.render(state, (480, 496), FONTS)
    assert _decoded(with_tip) == [LAN]  # the tip doesn't crowd the code
    tip_row = round(panel.QR_TOP + panel.QR_SIDE + 54) + 6
    row = with_tip.convert("L").crop((60, tip_row, 420, tip_row + 1)).tobytes()
    assert max(row) > 100  # lit text where the tip goes


# ------------------------------------------------------------------ is it up?


@pytest.fixture
def serve(tmp_path: Path) -> Iterator[Callable[..., int]]:
    """Serves a folder on a free port: with an index page (200 at /), or none there (404)."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<!doctype html>")
    servers: list[http.server.HTTPServer] = []

    def start(*, page: bool) -> int:
        folder = site if page else tmp_path / "nothing"
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
        server = http.server.HTTPServer(("127.0.0.1", 0), handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server.server_address[1]

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_answering_means_the_daemon_serves_its_page(serve: Callable[..., int]) -> None:
    assert gs.answering("127.0.0.1", serve(page=True))
    assert not gs.answering("127.0.0.1", serve(page=False))  # something else on the port: a 404
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    assert not gs.answering("127.0.0.1", free)  # nothing listening
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen()  # accepts, never answers
    try:
        started = time.monotonic()
        assert not gs.answering("127.0.0.1", silent.getsockname()[1], timeout=0.2)
        assert time.monotonic() - started < 2
    finally:
        silent.close()


# ------------------------------------------------------------------ the service (AC-S10)


def _service(env: dict[str, str], verb: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SERVICE), verb],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=env,
    )


def _wait(done: Callable[[], bool], seconds: float = 10) -> None:
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)


def test_the_service_and_the_panel_agree_on_gameslates_config() -> None:
    """The daemon writes its token where the panel's QR code reads it, by default."""
    script = SERVICE.read_text(encoding="utf-8")
    assert "home=${GAMESLATE_HOME:-/userdata/system}\n" in script
    assert f"/userdata/{gs.DAEMON_CONFIG}" == "/userdata/system/.config/gameslate/config.json"


def test_the_service_starts_stops_and_reports_the_daemon(tmp_path: Path) -> None:
    tools, run = tmp_path / "tools", tmp_path / "run"
    env = {
        "PATH": os.environ["PATH"],
        "N64MINI_TOOLS": str(tools),
        "N64MINI_RUN": str(run),
        "GAMESLATE_LOG": str(tmp_path / "logs/gameslate.log"),
        "GAMESLATE_HOME": str(tmp_path / "home"),
        "HOME": "/",  # as Batocera starts services at boot
    }
    assert _service(env, "bogus").returncode == 0  # Batocera may pass anything: nothing happens
    missing = _service(env, "start")
    assert missing.returncode == 1
    assert "gameslate: not installed" in missing.stderr
    node = tools / "node/bin/node"
    node.parent.mkdir(parents=True)
    (tools / "gameslate").mkdir()
    (tools / "gameslate/gameslate.mjs").write_text("")
    started = tmp_path / "started"
    # A stand-in node: notes how it was run; dies the first time, then stays up like the daemon.
    node.write_text(
        "#!/bin/bash\n"
        f'echo "$$ $HOME $GAMESLATE_PORT $GAMESLATE_WEB_DIR $*" >> {started}\n'
        f'[ "$(wc -l < {started})" -gt 1 ] || exit 7\n'
        "exec sleep 300\n"
    )
    node.chmod(0o755)
    stopped = _service(env, "status")
    assert (stopped.returncode, stopped.stdout) == (3, "gameslate: stopped\n")

    assert _service(env, "start").returncode == 0  # returns at once, the daemon left running
    _wait(lambda: started.is_file() and len(started.read_text().splitlines()) == 2)
    first, second = (line.split() for line in started.read_text().splitlines())
    assert first[1:] == [
        str(tmp_path / "home"),  # GameSlate's settings outlive a reboot, where the panel reads them
        "4310",
        str(tools / "gameslate/web"),
        str(tools / "gameslate/gameslate.mjs"),
        "daemon",
    ]
    assert second[1:] == first[1:]  # restarted after it died
    log = (tmp_path / "logs/gameslate.log").read_text()
    assert "the daemon exited (7); restarting in 2 s" in log
    status = _service(env, "status")
    supervisor = int((run / "gameslate.pid").read_text())
    assert (status.returncode, status.stdout) == (0, f"gameslate: running (pid {supervisor})\n")
    assert os.getpgid(supervisor) == supervisor  # its own session: stop ends all of it
    assert _service(env, "start").returncode == 0  # already running: no second one
    assert int((run / "gameslate.pid").read_text()) == supervisor

    assert _service(env, "stop").returncode == 0
    with pytest.raises(ProcessLookupError):
        os.killpg(supervisor, 0)
    with pytest.raises(ProcessLookupError):
        os.kill(int(second[0]), 0)  # the daemon went with it
    assert not (run / "gameslate.pid").exists()
    assert _service(env, "status").returncode == 3
    assert _service(env, "stop").returncode == 0  # stopping a stopped service is fine

    (run / "gameslate.pid").write_text("999999\n")  # stale: from before a power cut
    assert _service(env, "status").returncode == 3
    assert _service(env, "start").returncode == 0
    supervisor = int((run / "gameslate.pid").read_text())
    assert supervisor != 999_999
    _wait(lambda: len(started.read_text().splitlines()) == 3)  # its session exists by now
    os.killpg(supervisor, signal.SIGKILL)
