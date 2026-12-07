"""The console bundle (bundle/): its files agree with the manifest, the package and the engine.

Each console file names paths on the console. These tests tie every such path to where the
manifest installs things, and the launch override to Batocera's own N64 command, so a rename on
one side can't leave the console calling a file that isn't there.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest
from lxml import etree

from n64mini.console import gameslate as gs
from n64mini.console import setup as st
from n64mini.console.showcase import CARD

REPO = Path(__file__).resolve().parents[2]
BUNDLE = REPO / "bundle"
VENDOR = REPO / "frontend" / "vendor"
PACKAGE = REPO / "frontend" / "src" / "n64mini"
USERDATA = PurePosixPath("/userdata")
# Where `frontend/run bundle` takes each bundled source from (its `cp` lines).
SOURCES = {
    "python/n64mini": PACKAGE,
    "theme": REPO / "themes" / "n64-classic-mini",
    "tools/torch": None,  # built at the pinned commit, not in the repo
    "tools/sdl-answer": None,  # compiled from bundle/sdl-answer (AC-S04)
    "tools/node": None,  # downloaded and checked against the manifest (AC-S10)
    "tools/gameslate": None,  # built at the pinned commit (AC-S10)
    "python/segno": None,  # copied from the frontend's environment (AC-S10)
}
# The `frontend/run bundle` lines that put each of those in the bundle, with its licence.
BUILT = {
    "tools/torch": (
        'cp "$torch" "$out/tools/torch/torch"',
        'cp "$BUILD_DIR/torch-src/LICENSE" "$out/tools/torch/LICENSE"',  # MIT: its notice
    ),
    "tools/sdl-answer": (
        '-o "$out/tools/sdl-answer/sdl_answer.so"',
        '"$REPO_ROOT/bundle/sdl-answer/sdl_answer.c"',
    ),
    "tools/node": ('cp -r "$node" "$out/tools/node"', '"$top/bin/node" "$top/LICENSE"'),
    "tools/gameslate": (
        'cp -r "$gameslate" "$out/tools/gameslate"',
        'cp "$src/LICENSE" "$out.tmp/LICENSE"',
        'cp -r "$src/packages/web/dist" "$out.tmp/web"',
    ),
    "python/segno": ('cp -r "$segno" "$out/python/segno"', '"$out/python/segno/LICENSE"'),
}


def _components() -> dict[str, st.Component]:
    return {c.name: c for c in st.load_manifest(BUNDLE)}


def _source(comp: st.Component) -> Path | None:
    if comp.source in SOURCES:
        return SOURCES[comp.source]
    return BUNDLE / comp.source


def _installed(name: str, relative: str = "") -> PurePosixPath:
    target = USERDATA / _components()[name].target
    return target / relative if relative else target


def test_every_bundled_source_exists_and_run_bundle_copies_it() -> None:
    run = (REPO / "frontend" / "run").read_text()
    for comp in _components().values():
        if comp.kind == "port":
            continue
        source = _source(comp)
        if source is None:
            for line in BUILT[comp.source]:
                assert line in run, (comp.name, line)
            continue
        assert source.exists(), comp.name
        if comp.source.startswith("console/"):
            assert '"$REPO_ROOT/bundle/update.sh" "$REPO_ROOT/bundle/console" "$out/"' in run


def test_the_answering_library_is_versioned_by_its_source() -> None:
    # An edit must reach consoles: setup reinstalls a component when its version moves.
    source = (BUNDLE / "sdl-answer" / "sdl_answer.c").read_bytes()
    assert _components()["tool:sdl-answer"].version == hashlib.sha256(source).hexdigest()


def test_every_executable_glob_matches_a_file_in_its_source() -> None:
    for comp in _components().values():
        source = _source(comp)
        if comp.kind != "files" or source is None:
            continue
        for pattern in comp.executable:
            assert [p for p in source.glob(pattern) if p.is_file()], (comp.name, pattern)


def test_the_scripts_the_console_runs_are_declared_executable() -> None:
    comps = _components()
    assert comps["service"].executable == ("*",)
    assert comps["game-selected"].executable == ("*",)
    for script in ("n64mini.sh", "n64mini-launch.sh"):
        assert any(
            PurePosixPath(f"console/data/{script}").match(g) for g in comps["python"].executable
        ), script


def test_the_launch_override_runs_the_installed_wrapper_with_batoceras_own_arguments() -> None:
    """Engine fact 13; SystemData::loadAdditionnalConfig: our <command> replaces the stock one."""
    stock = etree.parse(VENDOR / "batocera-43.1" / "es_systems_n64.xml").getroot()
    ours = etree.parse(BUNDLE / "console" / "es_systems_n64.cfg").getroot().find("system")
    assert ours is not None
    assert ours.findtext("name") == stock.findtext("name") == "n64"
    tags = [child.tag for child in ours if isinstance(child.tag, str)]  # not the comment
    assert tags == ["name", "extension", "command"]  # nothing else overridden
    stock_command = (stock.findtext("command") or "").split()
    command = (ours.findtext("command") or "").split()
    assert stock_command[0] == "emulatorlauncher"
    assert command[0] == str(_installed("python", "console/data/n64mini-launch.sh"))
    assert command[1:] == stock_command[1:]


def test_the_override_lands_where_the_engine_reads_extra_systems() -> None:
    """``es_systems_*.cfg`` in the user ES folder (SystemData::loadAdditionnalConfig)."""
    source = (VENDOR / "batocera-emulationstation" / "SystemData.cpp").read_text()
    assert 'startsWith(Utils::FileSystem::getFileName(customPath), "es_systems_")' in source
    target = _installed("es-systems-n64")
    assert target.parent == USERDATA / "system/configs/emulationstation"
    assert target.name.startswith("es_systems_")
    assert target.suffix == ".cfg"


def test_the_game_selected_script_lands_in_the_engines_event_folder() -> None:
    """``<user ES path>/scripts/<event>/`` (Scripting.cpp fireEvent)."""
    source = (VENDOR / "batocera-emulationstation" / "Scripting.cpp").read_text()
    assert 'Paths::getUserEmulationStationPath() + "/scripts/" + eventName' in source
    assert '"game-selected"' in source
    target = _installed("game-selected")
    assert target.parent == USERDATA / "system/configs/emulationstation/scripts/game-selected"


def _paths_in(text: str) -> list[PurePosixPath]:
    return [PurePosixPath(p) for p in re.findall(r"/userdata/[\w./-]+", text)]


@pytest.mark.parametrize(
    "console_file",
    ["game-selected.sh", "hotkeygen-common_context.conf", "es_systems_n64.cfg"],
)
def test_every_installed_path_a_console_file_names_is_one_the_manifest_installs(
    console_file: str,
) -> None:
    text = (BUNDLE / "console" / console_file).read_text()
    python = _installed("python")
    paths = _paths_in(text)
    assert paths, console_file
    for path in paths:
        assert path.is_relative_to(python), path
        assert (PACKAGE / path.relative_to(python)).is_file(), path


def test_the_flip_hotkey_runs_the_flip_command() -> None:
    keys = json.loads((BUNDLE / "console" / "hotkeygen-common_context.conf").read_text())
    command = keys["n64mini-flip"].split()
    assert command[1:] == ["flip", "flip"]
    assert not command[0].startswith("KEY_")  # hotkeygen: a KEY_ value sends keys, not a command


def test_the_reset_hotkey_maps_f13_to_the_reset_script() -> None:
    """AC-T18: the RP2040 Reset button sends KEY_F13 -> n64mini-reset -> n64mini-reset.sh."""
    mapping = json.loads((BUNDLE / "console" / "hotkeygen-default_mapping.conf").read_text())
    assert mapping["KEY_F2"] == "n64mini-flip"
    assert mapping["KEY_F3"] == "n64mini-library"
    assert mapping["KEY_F13"] == "n64mini-reset"
    keys = json.loads((BUNDLE / "console" / "hotkeygen-common_context.conf").read_text())
    assert keys["n64mini-library"].split()[1:] == ["library", "toggle", "--reload"]
    assert keys["n64mini-reset"] == str(_installed("python", "console/data/n64mini-reset.sh"))


def test_the_service_has_a_name_batocera_accepts_and_finds_the_stick() -> None:
    target = _installed("service")
    assert target.parent == USERDATA / "system/services"
    assert re.fullmatch(r"[_A-Za-z][_A-Za-z0-9]*", target.name)  # batocera-services' own rule
    text = (BUNDLE / "console" / "n64mini-service.sh").read_text()
    assert "for bundle in /media/*/n64mini-bundle; do" in text  # storage manager: /media/<label>
    assert 'bash "$bundle/update.sh"' in text
    # AC-T20: every boot draws the strip, after any update, with or without a stick.
    loop_end = text.index("done")
    strip = text.index("n64mini.sh strip")
    assert loop_end < strip
    assert "exit" not in text[text.index("for bundle") : loop_end]  # an update doesn't skip it


def _function(script: str, name: str) -> str:
    """The body of shell function ``name`` in ``script`` (up to its closing brace at column 0)."""
    start = script.index(f"\n{name}() {{")
    return script[start : script.index("\n}\n", start)]


def test_gameslate_ships_pinned_and_off() -> None:
    """System AC-S10: GameSlate comes on the stick at pinned versions, and nothing turns it on."""
    comps = _components()
    raw = {c["name"]: c for c in json.loads((BUNDLE / "n64mini.json").read_text())["components"]}
    gameslate = raw["tool:gameslate"]
    if "fetch" in gameslate:  # a published release, checked like Node
        assert gameslate["fetch"]["url"].startswith("https://")
        assert gameslate["fetch"]["url"].endswith(".tar.gz")
        assert re.fullmatch(r"[0-9a-f]{64}", gameslate["fetch"]["sha256"])
    else:  # no release yet: only an explicit GAMESLATE_GIT build, at a whole commit
        assert re.fullmatch(r"[0-9a-f]{40}", comps["tool:gameslate"].version)
    node = raw["tool:node"]
    assert node["fetch"]["url"] == (
        f"https://nodejs.org/dist/{node['version']}/node-{node['version']}-linux-x64.tar.xz"
    )
    assert re.fullmatch(r"[0-9a-f]{64}", node["fetch"]["sha256"])
    assert comps["tool:node"].executable == ("bin/node",)
    run = (REPO / "frontend" / "run").read_text()
    assert "sha256sum -c" in run  # Node is refused unless it matches
    # GameSlate's release is refused unless it matches, and unless it holds what the console runs.
    fetch = _function(run, "gameslate_fetch")
    assert "sha256sum -c" in fetch
    assert "gameslate_check" in fetch
    check = _function(run, "gameslate_check")
    for needed in ("gameslate.mjs", "web/index.html", "LICENSE"):
        assert needed in check, needed
    # Building from source is only ever asked for (GAMESLATE_GIT), never a default: the repo is
    # private. It builds a fresh checkout and is checked the same way.
    assert not re.search(r"GAMESLATE_GIT:-[^}]", run)  # no default repo to fall back to
    build = _function(run, "gameslate_build")
    assert "corepack yarn install --immutable && corepack yarn build" in build
    assert 'git -C "$src" clean -qfdx' in build
    assert "gameslate_check" in build
    choose = _function(run, "gameslate_get")
    assert choose.index("GAMESLATE_GIT") < choose.index("gameslate_fetch")  # the override wins
    assert "abort" in choose  # neither a release nor a clone: stop and say so
    workflow = (REPO / ".github" / "workflows" / "ci.yml").read_text()
    assert "GAMESLATE_TOKEN" not in workflow  # CI reads only the public release

    # Where the console code and the service script look is where setup puts things.
    tools = PurePosixPath("/userdata/system/n64mini/tools")
    for name in ("tool:node", "tool:gameslate"):
        assert _installed(name).parent == tools, name
    assert _installed("tool:gameslate", "gameslate.mjs") == USERDATA / gs.DAEMON
    assert _installed("service:gameslate") == USERDATA / gs.SERVICE_FILE
    assert _installed("service:gameslate").name == gs.SERVICE
    assert comps["service:gameslate"].executable == ("*",)
    script = (BUNDLE / "console" / "gameslate-service.sh").read_text()
    assert f"tools=${{N64MINI_TOOLS:-{tools}}}" in script
    assert "node=$tools/node/bin/node" in script
    assert "app=$tools/gameslate\n" in script
    # GameSlate brings its own game data (its plugins); the console bundle adds none.
    assert "GAMESLATE_REGISTRY_DIR" not in script
    assert "tool:gameslate-registry" not in comps
    assert f"GAMESLATE_PORT={gs.PORT}" in script
    # segno sits beside the console package, so the top bar imports it; it's installed first.
    assert _installed("python-segno").parent == _installed("python").parent
    names = list(comps)
    assert names.index("python-segno") < names.index("python")

    # Off until the owner turns it on: nothing enables it.
    for text in (
        (BUNDLE / "install.sh").read_text(),
        (BUNDLE / "update.sh").read_text(),
        (BUNDLE / "console" / "n64mini-service.sh").read_text(),
        (PACKAGE / "console" / "setup.py").read_text(),
    ):
        enabled = re.findall(r"batocera-services\s+enable\s+(\w+)", text)
        assert set(enabled) <= {"n64mini"}, enabled


def test_the_hostname_component_names_the_console_n64mini() -> None:
    """System AC-S11: the console is n64mini.local, set in the file Batocera reads it from."""
    comp = _components()["hostname"]
    assert (comp.kind, comp.hostname, comp.version) == ("hostname", "N64MINI", "content")
    assert _installed("hostname") == USERDATA / "system/batocera.conf"
    # Batocera sets the hostname from that setting at boot, before setup runs (vendored scripts).
    for script in ("S08connman", "S26system"):
        assert "system.hostname" in (VENDOR / "batocera-43.1" / script).read_text()
    assert gs.urls("10.0.0.9", comp.hostname).mdns == "http://n64mini.local:4310/"


def test_install_enables_the_service_the_manifest_installs() -> None:
    text = (BUNDLE / "install.sh").read_text()
    target = _installed("service")
    assert f"/userdata/system/services/{target.name}" in text
    assert f"batocera-services enable {target.name}" in text


# ---------------------------------------------------------------- DEC-6: the engine's settings
def test_every_setting_is_one_the_engine_has_with_the_type_it_stores() -> None:
    """Names and types from the defaults in Settings.cpp; an unknown name would do nothing."""
    source = (VENDOR / "batocera-emulationstation" / "Settings.cpp").read_text()
    maps = {bool: "mBoolMap", int: "mIntMap", str: "mStringMap"}
    settings = _components()["settings"]
    assert settings.settings
    for name, value in settings.settings:
        assert f'{maps[type(value)]}["{name}"] =' in source, name


def test_the_settings_pick_our_theme_and_our_one_system() -> None:
    comps = _components()
    settings = dict(comps["settings"].settings)
    assert settings["ThemeSet"] == PurePosixPath(comps["theme"].target).name
    assert comps["theme"].target.startswith("themes/")
    system = (
        etree.parse(BUNDLE / "console" / "es_systems_n64.cfg").getroot().findtext("system/name")
    )
    assert comps["settings"].only_system == system == settings["StartupSystem"]
    assert settings["StartupOnGameList"] is True
    assert settings["CollectionSystemsAuto"] == ""  # DEC-6: no built-in collections
    assert settings["GameTransitionStyle"] == "instant"  # hand off immediately to launch flip/fade
    assert settings["kodi.enabled"] is False
    assert settings["kodi.atstartup"] is False
    defaults = (VENDOR / "batocera-43.1" / "configgen-defaults-n64.yml").read_text()
    assert "bezel:              consoles" in defaults  # overridden by n64.bezel=none


def test_what_the_engine_reads_only_at_start_up_restarts_it() -> None:
    comps = _components()
    for name in ("settings", "theme", "es-systems-n64", "es-resources"):
        assert comps[name].restart_engine, name
    assert not comps["python"].restart_engine
    savestate_cpp = (VENDOR / "batocera-emulationstation" / "GuiSaveState.cpp").read_text()
    assert '":/freeslot.svg"' in savestate_cpp
    res_dir = BUNDLE / "console" / "resources"
    for svg_name in ("freeslot.svg", "cartridge.svg"):
        assert (res_dir / svg_name).is_file(), svg_name
    assert _installed("es-resources") == USERDATA / "system/configs/emulationstation/resources"


def test_start_up_settings_are_set_while_the_engine_is_suspended() -> None:
    """The engine writes its whole settings back as it quits, so they're set while it's down.

    Grounded in the vendored sources: the exit path saves (main.cpp -> ViewController::saveState
    -> Settings::saveFile), and Batocera's own suspend quits the engine and holds its launch loop
    until resume.
    """
    es_main = (VENDOR / "batocera-emulationstation" / "main.cpp").read_text()
    assert "ViewController::saveState();" in es_main
    view = (VENDOR / "batocera-emulationstation" / "ViewController.cpp").read_text()
    save_state = view[view.index("void ViewController::saveState()") :]
    assert "Settings::getInstance()->saveFile();" in save_state[: save_state.index("\n}\n")]
    init = (VENDOR / "batocera-43.1" / "S31emulationstation").read_text()
    assert 'curl -s --connect-timeout 2 "http://localhost:1234/quit"' in init  # suspend
    assert 'echo "resume" > "${FIFO_PATH}"' in init  # resume
    loop = (VENDOR / "batocera-43.1" / "emulationstation-standalone").read_text()
    assert 'read < "/tmp/es-resume.fifo"' in loop

    update = (BUNDLE / "update.sh").read_text()
    order = [
        "setup --phase live --engine",
        'pending="$(setup --phase stopped --pending)"',
        '"$engine" suspend',
        "setup --phase stopped || status=1",
        'timeout 10 "$engine" resume',
    ]
    positions = [update.index(step) for step in order]
    assert positions == sorted(positions)
    assert "engine=/etc/init.d/S31emulationstation" in update
    assert "/quit" not in update
    assert "/restart" not in update  # it reboots the console (HttpServerThread.cpp)


def test_the_override_adds_only_the_card_to_batoceras_extensions() -> None:
    """AC-T14: the N64 list shows the Showcase/Full card; every stock extension still works."""
    stock = etree.parse(VENDOR / "batocera-43.1" / "es_systems_n64.xml").getroot()
    ours = etree.parse(BUNDLE / "console" / "es_systems_n64.cfg").getroot()
    stock_ext = (stock.findtext("extension") or "").split()
    our_ext = (ours.findtext("system/extension") or "").split()
    assert our_ext == [*stock_ext, PurePosixPath(CARD).suffix]


def test_the_card_is_installed_under_the_name_the_console_code_expects() -> None:
    assert "library-card" not in _components()
    assert f'rm -f "/userdata/roms/n64/{CARD}"' in (BUNDLE / "update.sh").read_text()


def test_boot_splash_replaces_batoceras_video_and_drops_batocera_boot_branding() -> None:
    """AC-S09: S28splash plays /userdata/splash/*.mp4 when present; S00bootcustom runs
    /boot/boot-custom.sh before S03system-splash draws boot-logo.png; emulationstation-standalone
    passes es.customsargs (--no-splash) to emulationstation."""
    s00 = (VENDOR / "batocera-43.1" / "S00bootcustom").read_text()
    assert "bash /boot/boot-custom.sh $1" in s00
    s03 = (VENDOR / "batocera-43.1" / "S03system-splash").read_text()
    assert 'image="/usr/share/batocera/splash/boot-logo.png"' in s03
    assert 'alt_image="/usr/share/batocera/splash/boot-logo-4x3.png"' in s03
    s28 = (VENDOR / "batocera-43.1" / "S28splash").read_text()
    assert "SPLASH_DIR=/userdata/splash" in s28
    assert 'FM_VIDEO=".*\\.\\(mp4\\)"' in s28
    assert "video_subtitle=$(batocera-settings-get splash.screen.subtitle)" in s28
    assert "--no-sub-auto" in s28
    s30 = (VENDOR / "batocera-43.1" / "S30splashscreencontrol").read_text()
    assert "splash_autoplay" in s30
    standalone = (VENDOR / "batocera-43.1" / "emulationstation-standalone").read_text()
    assert 'CUSTOMESOPTIONS="$(/usr/bin/batocera-settings-get es.customsargs)"' in standalone
    es_main = (VENDOR / "batocera-emulationstation" / "main.cpp").read_text()
    assert 'strcmp(argv[i], "--no-splash") == 0' in es_main

    splash = _components()["splash"]
    assert splash.kind == "file"
    assert _installed("splash") == USERDATA / "splash/splash.mp4"
    run = (REPO / "frontend" / "run").read_text()
    assert 'cp "$REPO_ROOT/local/splash.mp4" "$out/console/splash.mp4"' in run
    assert 'cp "$REPO_ROOT/local/theme.wav" "$out/theme/music/theme.wav"' in run
    update = (BUNDLE / "update.sh").read_text()
    assert 'bash "$bundle/console/boot-custom.sh" install' in update
    boot_custom = (BUNDLE / "console" / "boot-custom.sh").read_text()
    assert "/usr/share/batocera/splash/boot-logo.png" in boot_custom
    assert "/usr/share/batocera/splash/splash.srt" in boot_custom
    assert "/echo Booting Batocera/d" in boot_custom
    assert "/SAY Booting Batocera/d" in boot_custom


def test_booting_deletes_no_save_files(tmp_path: Path) -> None:
    # B2: the service removed every unfiled `.pending` Reset suspend point (and `.tmp` files that
    # can be real slots mid-renumber) at boot. Run the real script with `rm` recorded, not run.
    log = tmp_path / "rm.log"
    shim = tmp_path / "bin"
    shim.mkdir()
    fake_rm = shim / "rm"
    fake_rm.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{log}"\n')
    fake_rm.chmod(0o755)
    env = {**os.environ, "PATH": f"{shim}:{os.environ['PATH']}"}
    script = BUNDLE / "console" / "n64mini-service.sh"
    subprocess.run(["bash", str(script), "start"], env=env, check=False, capture_output=True)
    removed = log.read_text().split() if log.exists() else []
    assert removed[0] == "-f"  # the shim ran, so the script reached its clean-up
    assert [p for p in removed[1:] if p.startswith("/userdata/")] == []


@pytest.mark.parametrize("pending", ["", "theme"], ids=["live-only", "with-engine-stopped"])
def test_an_update_restarts_the_top_bar_to_run_the_new_package(
    tmp_path: Path, pending: str
) -> None:
    # Seen on the VM (2026-12-06): a package-only update left the daemon running the old code until
    # a reboot, because only the engine-stopped path restarted it. Run the real script, with the
    # engine and setup stood in for.
    bundle = tmp_path / "bundle"
    (bundle / "console").mkdir(parents=True)
    (bundle / "update.sh").write_text((BUNDLE / "update.sh").read_text())
    (bundle / "console" / "boot-custom.sh").write_text("exit 0\n")
    calls = tmp_path / "calls.log"
    shim = tmp_path / "bin"
    shim.mkdir()
    stopped = tmp_path / "stopped"  # the engine is up until suspended
    pending_out = f'case "$*" in *--pending*) echo "{pending}" ;; esac'
    stand_ins = {
        "pidof": f'echo pidof >> "{calls}"; [ ! -f "{stopped}" ]',
        "python3": f'echo "setup $*" >> "{calls}"; {pending_out}; true',
        "engine": f'echo "engine $1" >> "{calls}"; [ "$1" != suspend ] || touch "{stopped}"',
        "timeout": 'shift; "$@"',
        "topbar": f'echo topbar >> "{calls}"',
    }
    for name, body in stand_ins.items():
        tool = shim / name
        tool.write_text(f"#!/bin/bash\n{body}\n")
        tool.chmod(0o755)
    script = (
        (bundle / "update.sh")
        .read_text()
        .replace("engine=/etc/init.d/S31emulationstation", f"engine={shim / 'engine'}")
    )
    (bundle / "update.sh").write_text(script)
    env = {
        **os.environ,
        "PATH": f"{shim}:{os.environ['PATH']}",
        "N64MINI_TOPBAR": str(shim / "topbar"),
    }
    result = subprocess.run(
        ["bash", str(bundle / "update.sh")], env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    ran = calls.read_text().splitlines()
    assert ran[-1] == "topbar"
    assert ran.count("topbar") == 1
    assert ("engine suspend" in ran) == bool(pending)
