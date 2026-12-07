#!/bin/bash
# Quits the running port (system AC-S04, theme AC-T18). While a port runs, n64mini-launch.sh
# makes this hotkeygen's `exit` action, so the pad's exit hotkey and the Reset button
# (`hotkeygen --send exit`) both end here. Batocera's own exit can't do it: it looks for an
# emulatorlauncher process (batocera-es-swissknife emu_kill), which a port launch doesn't have.
#
# The HarbourMasters ports don't quit on SIGTERM. They do quit on SIGINT: Ship of Harkinian on
# the first, 2 Ship 2 Harkinian only on a second (both seen on the VM, 2026-12-07). So the game
# gets SIGINT once a second, and SIGKILL only if it's still running after the grace.
set -euo pipefail
pid_file="${N64MINI_PORT_PID:-/var/run/n64mini-port.pid}"
grace="${N64MINI_PORT_GRACE:-10}"
[ -s "$pid_file" ] || exit 0  # no port running: nothing to quit
game="$(cat "$pid_file")"
[[ "$game" =~ ^[0-9]+$ ]] || { echo "n64mini-port-exit: bad pid in $pid_file" >&2; exit 1; }
# hotkeygen runs this with os.system and reads no keys until it returns: wait in a detached copy.
if [ "${N64MINI_PORT_EXIT_DETACHED:-}" != 1 ]; then
    N64MINI_PORT_EXIT_DETACHED=1 setsid -f "$(readlink -f "$0")" </dev/null >/dev/null 2>&1
    exit 0
fi
for tick in $(seq 0 $(( grace * 10 - 1 ))); do
    if [ $(( tick % 10 )) = 0 ]; then
        kill -INT "$game" 2>/dev/null || exit 0
    fi
    sleep 0.1
    kill -0 "$game" 2>/dev/null || exit 0
done
kill -KILL "$game" 2>/dev/null || true
