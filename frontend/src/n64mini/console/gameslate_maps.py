"""GameSlate's maps, built on the console from the owner's own games (system AC-S12).

GameSlate's plugins draw their maps from the player's files: an N64 game's from its ROM, the Zelda
ports' from the ``.o2r`` each port made from its ROM at setup. GameSlate builds them only when
asked (its web panel's Plugins section, or ``gameslate extract-assets``), so a fresh console would
have none. This builds them at boot instead, in the background, at the lowest CPU priority.

Each game is built once for what it was built from: a stamp holds the plugin's version and the
input files' names, sizes and times. A game that changed (a ROM added, a new GameSlate) is built
again; GameSlate itself skips the maps already up to date. A game with no ROM on the console has
nothing to build and is stamped too, until the ROMs change. A failure isn't stamped, so the next
boot tries again.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from n64mini.console import gameslate as gs
from n64mini.console.setup import PORTS_DIR, ROMS

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator

NODE: Final = Path("system/n64mini/tools/node/bin/node")
PLUGINS: Final = gs.DAEMON.parent / "plugins"
HOME: Final = Path("system")  # GameSlate's home, as the service gives it (gameslate-service.sh)
STAMPS: Final = Path("system/n64mini/gameslate-maps.json")
LOCK: Final = Path("system/n64mini/gameslate-maps.lock")
# The Zelda ports' plugin takes the .o2r the port runs on; setup leaves it in the port's folder.
PORT_INPUTS: Final = {
    "ship-of-harkinian": f"{PORTS_DIR}/soh/oot.o2r",
    "2ship2harkinian": f"{PORTS_DIR}/2s2h/mm.o2r",
}
NOTHING_TO_BUILD: Final = "0 assets to build"  # GameSlate's line when it finds no input of the game


@dataclass(frozen=True, slots=True)
class Job:
    """One game's maps: the plugin that draws them and what they're drawn from."""

    game: str
    plugin: str
    version: str
    args: tuple[str, ...]
    inputs: tuple[Path, ...]

    def key(self) -> str:
        """What the maps were built from: rebuilt when this changes."""
        files = [[p.name, *_size_and_time(p)] for p in self.inputs]
        text = json.dumps([self.plugin, self.version, self.args, files])
        return hashlib.sha256(text.encode()).hexdigest()


def _size_and_time(path: Path) -> tuple[int, int]:
    try:
        stat = path.stat()
    except OSError:
        return (-1, -1)
    return (stat.st_size, stat.st_mtime_ns)


def _mapping(value: object) -> dict[str, object]:
    """A JSON object as a dict, or empty for anything else."""
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def _items(value: object) -> list[object]:
    """A JSON array as a list, or empty for anything else."""
    return cast("list[object]", value) if isinstance(value, list) else []


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _plugin_games(manifest: Path) -> Iterator[tuple[str, str, dict[str, object]]]:
    data = _mapping(_read_json(manifest))
    plugin, version = data.get("id"), data.get("version")
    if not isinstance(plugin, str) or not isinstance(version, str):
        return
    for game in map(_mapping, _items(data.get("games"))):
        if isinstance(game.get("id"), str):
            yield plugin, version, game


def _reads_rom_folder(game: dict[str, object]) -> bool:
    """Whether a game's input is an N64 ROM: its plugin looks in a ``roms/n64`` folder for it.

    The manifest lists the folders a PC keeps ROMs in (``~/roms/n64`` among them); on Batocera
    they're in ``/userdata/roms/n64``, which the extraction is given.
    """
    return any(
        isinstance(folder, str) and folder.rstrip("/").endswith(ROMS)
        for item in _items(game.get("inputs"))
        for folder in _items(_mapping(item).get("folders"))
    )


def jobs(userdata: Path) -> list[Job]:
    """The games whose maps this console can build, from the plugins GameSlate has installed."""
    roms = userdata / ROMS
    rom_files = tuple(sorted(p for p in roms.iterdir() if p.is_file())) if roms.is_dir() else ()
    found: list[Job] = []
    for manifest in sorted((userdata / PLUGINS).glob("*/manifest.json")):
        for plugin, version, game in _plugin_games(manifest):
            game_id = str(game["id"])
            if game_id in PORT_INPUTS:
                o2r = userdata / PORT_INPUTS[game_id]
                if o2r.is_file():
                    found.append(Job(game_id, plugin, version, ("--input", str(o2r)), (o2r,)))
            elif rom_files and _reads_rom_folder(game):
                args = ("--input-dir", str(roms))
                found.append(Job(game_id, plugin, version, args, rom_files))
    return found


def load_stamps(userdata: Path) -> dict[str, str]:
    """Each game's key when its maps were last built; empty if none were."""
    data = _mapping(_read_json(userdata / STAMPS))
    return {k: v for k, v in data.items() if isinstance(v, str)}


def _save_stamps(userdata: Path, stamps: dict[str, str]) -> None:
    path = userdata / STAMPS
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(stamps, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def command(job: Job, userdata: Path) -> list[str]:
    """GameSlate's own extraction for one game, at the lowest CPU priority."""
    daemon = userdata / gs.DAEMON
    return [
        "nice",
        "-n",
        "19",
        str(userdata / NODE),
        str(daemon),
        "extract-assets",
        job.game,
        *job.args,
    ]


type Runner = Callable[..., subprocess.CompletedProcess[str]]


def build(userdata: Path, run: Runner = subprocess.run, log: Callable[[str], None] = print) -> int:
    """Build every game's maps that aren't built for what's on the console now; 1 if any failed."""
    stamps = load_stamps(userdata)
    failed = 0
    for job in jobs(userdata):
        key = job.key()
        if stamps.get(job.game) == key:
            continue
        log(f"gameslate-maps: building {job.game}")
        env = {"HOME": str(userdata / HOME), "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}
        done = run(command(job, userdata), env=env, capture_output=True, text=True, check=False)
        for line in (done.stdout + done.stderr).splitlines():
            if not line.startswith("["):  # each map's own progress line is noise in the log
                log(f"  {line}")
        if done.returncode == 0 or NOTHING_TO_BUILD in done.stdout:
            stamps[job.game] = key
            _save_stamps(userdata, stamps)  # after each game, so a reboot mid-way keeps what's done
        else:
            failed += 1
            log(f"gameslate-maps: {job.game} failed ({done.returncode}); the next boot tries again")
    return 1 if failed else 0


@contextlib.contextmanager
def _only_one(userdata: Path) -> Generator[bool]:
    path = userdata / LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def main(argv: list[str] | None = None) -> int:
    """CLI entry point (the boot service runs it detached): 0 built or nothing to do, 1 failed."""
    parser = argparse.ArgumentParser(
        description="Build GameSlate's maps from this console's games."
    )
    parser.add_argument("--userdata", type=Path, default=Path("/userdata"))
    args = parser.parse_args(argv)
    if not (args.userdata / gs.DAEMON).is_file() or not (args.userdata / NODE).is_file():
        print("gameslate-maps: GameSlate isn't installed; nothing to build")
        return 0
    with _only_one(args.userdata) as mine:
        if not mine:
            print("gameslate-maps: already building")
            return 0
        return build(args.userdata)


if __name__ == "__main__":
    raise SystemExit(main())
