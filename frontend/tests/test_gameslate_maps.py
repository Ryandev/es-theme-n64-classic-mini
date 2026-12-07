"""GameSlate's maps built at boot from the console's own games (system AC-S12)."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from n64mini.console import gameslate as gs
from n64mini.console import gameslate_maps as gm
from n64mini.console.setup import PORTS_DIR, ROMS
from n64mini.paths import REPO_ROOT

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

VENDORED = Path(__file__).resolve().parents[1] / "vendor/gameslate-2.3.0"
SERVICE = REPO_ROOT / "bundle/console/n64mini-service.sh"
MANIFEST = REPO_ROOT / "bundle/n64mini.json"
# The n64 plugin's games that take a ROM (its manifest's `inputs`); the rest draw from nothing.
ROM_GAMES = {
    "mario-kart-64",
    "star-fox-64",
    "paper-mario-64",
    "smash-bros-64",
    "harvest-moon-64",
    "kirby-64",
    "quest-64",
    "mario-party-3",
    "f-zero-x",
    "wave-race-64",
    "goldeneye-007",
    "yoshis-story",
    "bomberman-hero",
    "doom-64",
    "space-station-silicon-valley",
    "mario-golf",
    "body-harvest",
}


def _console(tmp_path: Path, *, roms: tuple[str, ...] = ("Star Fox 64 (U) [!].z64",)) -> Path:
    """A console's userdata with GameSlate v2.3.0's real plugin manifests installed."""
    userdata = tmp_path / "userdata"
    shutil.copytree(VENDORED / "plugins", userdata / gm.PLUGINS)
    (userdata / gs.DAEMON).write_text("")
    (userdata / gm.NODE).parent.mkdir(parents=True)
    (userdata / gm.NODE).write_text("")
    (userdata / ROMS).mkdir(parents=True)
    for name in roms:
        (userdata / ROMS / name).write_bytes(b"rom")
    return userdata


def _o2r(userdata: Path, game: str) -> Path:
    path = userdata / gm.PORT_INPUTS[game]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"o2r")
    return path


def test_every_rom_game_of_the_plugins_is_built_from_the_rom_folder(tmp_path: Path) -> None:
    userdata = _console(tmp_path)
    o2r = _o2r(userdata, "2ship2harkinian")
    found = {job.game: job for job in gm.jobs(userdata)}
    # The Zelda ports' plugin takes each port's own .o2r, and only a port that's set up.
    assert set(found) == ROM_GAMES | {"2ship2harkinian"}
    assert found["2ship2harkinian"].args == ("--input", str(o2r))
    assert (found["2ship2harkinian"].plugin, found["2ship2harkinian"].version) == (
        "shipofharkinian",
        "0.1.0",
    )
    rom_job = found["star-fox-64"]
    assert rom_job.args == ("--input-dir", str(userdata / ROMS))
    assert (rom_job.plugin, rom_job.version) == ("n64", "0.44.0")
    assert rom_job.inputs == (userdata / ROMS / "Star Fox 64 (U) [!].z64",)


def test_a_console_without_roms_or_gameslate_has_nothing_to_build(tmp_path: Path) -> None:
    assert gm.jobs(_console(tmp_path, roms=())) == []
    assert gm.jobs(tmp_path / "bare") == []


def test_a_broken_plugin_manifest_is_skipped(tmp_path: Path) -> None:
    userdata = _console(tmp_path)
    plugins = userdata / gm.PLUGINS
    (plugins / "n64/manifest.json").write_text("{not json")
    (plugins / "odd").mkdir()
    (plugins / "odd/manifest.json").write_text(json.dumps({"id": "odd", "games": []}))
    (plugins / "list").mkdir()
    (plugins / "list/manifest.json").write_text("[]")
    weird = {"id": "w", "version": "1", "games": [7, {"id": 3}, {"id": "w", "inputs": [5]}]}
    (plugins / "weird").mkdir()
    (plugins / "weird/manifest.json").write_text(json.dumps(weird))
    assert gm.jobs(userdata) == []  # shipofharkinian's games have no .o2r here


def test_the_port_inputs_are_the_o2r_files_setup_leaves_in_each_port() -> None:
    ports = {c["name"]: c for c in json.loads(MANIFEST.read_text())["components"]}
    for game, port, o2r in (
        ("ship-of-harkinian", "soh", "oot.o2r"),
        ("2ship2harkinian", "2s2h", "mm.o2r"),
    ):
        assert o2r in ports[f"port:{port}"]["links"]  # the recipe ends with it in the port's folder
        assert gm.PORT_INPUTS[game] == f"{PORTS_DIR}/{port}/{o2r}"
    plugin = json.loads((VENDORED / "plugins/shipofharkinian/manifest.json").read_text())
    assert {g["id"] for g in plugin["games"]} == set(gm.PORT_INPUTS)


def test_the_extraction_runs_gameslates_own_command_at_the_lowest_priority(tmp_path: Path) -> None:
    userdata = _console(tmp_path)
    job = next(j for j in gm.jobs(userdata) if j.game == "star-fox-64")
    assert gm.command(job, userdata) == [
        "nice",
        "-n",
        "19",
        str(userdata / gm.NODE),
        str(userdata / gs.DAEMON),
        "extract-assets",
        "star-fox-64",
        "--input-dir",
        str(userdata / ROMS),
    ]


def _runner(
    outcomes: dict[str, tuple[int, str]], calls: list[tuple[str, dict[str, str]]]
) -> Callable[..., subprocess.CompletedProcess[str]]:
    """A stand-in for GameSlate: each game ends as `outcomes` says (else built), noting the call."""

    def run(
        argv: list[str], *, env: dict[str, str], **_: object
    ) -> subprocess.CompletedProcess[str]:
        game = argv[argv.index("extract-assets") + 1]
        calls.append((game, env))
        code, out = outcomes.get(game, (0, "19 assets to build\n[1/19] Corneria map\n19 built"))
        return subprocess.CompletedProcess(argv, code, out, "")

    return run


def test_a_game_is_built_once_for_what_is_on_the_console(tmp_path: Path) -> None:
    userdata = _console(tmp_path)
    no_rom = (1, "0 assets to build\n  note: No Doom 64 ROM found\n0 built")
    outcomes = {"doom-64": no_rom, "kirby-64": (1, "[3/29] Map FAILED: worker died\n")}
    calls: list[tuple[str, dict[str, str]]] = []
    lines: list[str] = []
    assert gm.build(userdata, _runner(outcomes, calls), lines.append) == 1  # kirby-64 failed
    assert {game for game, _ in calls} == ROM_GAMES
    assert all(
        env["HOME"] == str(userdata / "system") for _, env in calls
    )  # where the service looks
    stamps = gm.load_stamps(userdata)
    assert set(stamps) == ROM_GAMES - {"kirby-64"}  # no ROM is stamped too: nothing to build
    assert "  19 built" in lines
    assert "  [1/19] Corneria map" not in lines  # each map's progress stays out of the log
    assert "gameslate-maps: kirby-64 failed (1); the next boot tries again" in lines

    calls.clear()  # the next boot: only the failure is tried again
    assert gm.build(userdata, _runner({}, calls), lines.append) == 0
    assert [game for game, _ in calls] == ["kirby-64"]

    calls.clear()  # nothing changed: nothing runs
    assert gm.build(userdata, _runner({}, calls), lines.append) == 0
    assert calls == []

    (userdata / ROMS / "Doom 64 (U) [!].z64").write_bytes(b"rom")  # a ROM added: built again
    assert gm.build(userdata, _runner({}, calls), lines.append) == 0
    assert {game for game, _ in calls} == ROM_GAMES


def test_a_new_plugin_version_builds_the_maps_again(tmp_path: Path) -> None:
    userdata = _console(tmp_path)
    calls: list[tuple[str, dict[str, str]]] = []
    gm.build(userdata, _runner({}, calls), lambda _line: None)
    manifest = userdata / gm.PLUGINS / "n64/manifest.json"
    manifest.write_text(manifest.read_text().replace('"0.44.0"', '"0.45.0"', 1))
    calls.clear()
    gm.build(userdata, _runner({}, calls), lambda _line: None)
    assert {game for game, _ in calls} == ROM_GAMES


def test_unreadable_stamps_mean_nothing_was_built(tmp_path: Path) -> None:
    stamps = tmp_path / gm.STAMPS
    stamps.parent.mkdir(parents=True)
    stamps.write_text("[1, 2]")
    assert gm.load_stamps(tmp_path) == {}
    stamps.write_text('{"star-fox-64": "abc", "odd": 3}')
    assert gm.load_stamps(tmp_path) == {"star-fox-64": "abc"}


def test_a_vanished_input_still_has_a_key(tmp_path: Path) -> None:
    job = gm.Job("g", "p", "1", (), (tmp_path / "gone.z64",))
    assert job.key() != gm.Job("g", "p", "1", (), ()).key()


def test_main_does_nothing_without_gameslate_or_while_another_run_builds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert gm.main(["--userdata", str(tmp_path / "bare")]) == 0
    assert "GameSlate isn't installed" in capsys.readouterr().out
    userdata = _console(tmp_path, roms=())
    lock = userdata / gm.LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert gm.main(["--userdata", str(userdata)]) == 0
    assert capsys.readouterr().out == "gameslate-maps: already building\n"

    def failed_build(at: Path) -> int:
        return 1 if at == userdata else 0

    monkeypatch.setattr(gm, "build", failed_build)
    assert gm.main(["--userdata", str(userdata)]) == 1


def test_every_boot_starts_the_maps_detached_after_the_top_bar() -> None:
    text = SERVICE.read_text()
    start = text.index("n64mini.sh gameslate_maps")
    assert text.index("n64mini-topbar.sh") < start  # the console comes up first
    line = text[text.rindex("\n", 0, start) : text.index("\n", text.index("\n", start) + 1)]
    assert "setsid -f " in line  # the boot service doesn't wait for it
    assert "</dev/null >>/userdata/system/logs/gameslate-maps.log 2>&1" in line


def test_the_module_runs_through_the_console_dispatcher(tmp_path: Path) -> None:
    # n64mini.sh gameslate_maps: python3 -m n64mini.console.gameslate_maps, as the service runs it.
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "frontend/src")}
    done = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "frontend/src/n64mini/console/data/n64mini.sh"),
            "gameslate_maps",
            "--userdata",
            str(tmp_path),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stdout) == (
        0,
        "gameslate-maps: GameSlate isn't installed; nothing to build\n",
    )
