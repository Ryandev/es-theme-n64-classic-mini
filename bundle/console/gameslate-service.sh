#!/bin/bash
# Batocera user service `gameslate` (system AC-S10, theme AC-T22): GameSlate's daemon on port 4310.
# Setup installs it but never enables it. The top bar's GameSlate button turns it on with
# `batocera-services enable gameslate` then `start`, and off with `stop` then `disable`.
# S99userservices then starts it at every boot while it's enabled, and stops it at shutdown.
#
# `start` returns at once and leaves a supervisor running in its own session: the supervisor
# restarts the daemon if it dies (this script's `supervise`). `stop` ends that whole session.
# `status` says whether it's up.
# The N64MINI_TOOLS, N64MINI_RUN, GAMESLATE_LOG and GAMESLATE_HOME variables exist for the tests.
#
# GameSlate keeps its settings (its pairing token, plugin settings, last session) in
# $HOME/.config/gameslate. Started at boot, a Batocera service has HOME=/, whose files don't
# survive a reboot: a new pairing token each boot, and not the one the panel's QR code reads from
# /userdata/system/.config/gameslate. So the daemon always gets root's home on /userdata.
tools=${N64MINI_TOOLS:-/userdata/system/n64mini/tools}
run=${N64MINI_RUN:-/var/run}
log=${GAMESLATE_LOG:-/userdata/system/logs/gameslate.log}
home=${GAMESLATE_HOME:-/userdata/system}
pidfile=$run/gameslate.pid
node=$tools/node/bin/node
app=$tools/gameslate

running() {
    local pid
    pid=$(cat "$pidfile" 2>/dev/null) || return 1
    [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

case "${1:-}" in
start)
    if running; then
        exit 0
    fi
    if [ ! -x "$node" ] || [ ! -f "$app/gameslate.mjs" ]; then
        echo "gameslate: not installed (no $node or $app/gameslate.mjs)" >&2
        exit 1
    fi
    mkdir -p "$(dirname "$log")" "$run"
    export HOME=$home GAMESLATE_PORT=4310
    export GAMESLATE_WEB_DIR="$app/web"
    setsid bash "$0" supervise >>"$log" 2>&1 </dev/null &
    echo "$!" >"$pidfile"
    ;;
stop)
    if running; then
        pid=$(cat "$pidfile")
        # Its session, or the supervisor alone if stopped before setsid has made the session.
        kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
        for _ in 1 2 3 4 5 6 7 8 9 10; do
            kill -0 "$pid" 2>/dev/null || break
            sleep 0.5
        done
        kill -KILL -- "-$pid" 2>/dev/null
    fi
    rm -f "$pidfile"
    ;;
supervise)
    while :; do
        echo "$(date) gameslate: starting the daemon"
        "$node" "$app/gameslate.mjs" daemon
        rc=$?
        echo "$(date) gameslate: the daemon exited ($rc); restarting in 2 s"
        sleep 2
    done
    ;;
status)
    if running; then
        echo "gameslate: running (pid $(cat "$pidfile"))"
    else
        echo "gameslate: stopped"
        exit 3
    fi
    ;;
*) ;;
esac
