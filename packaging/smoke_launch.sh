#!/bin/bash
# Start a built app for real and wait until it has completed a count.
#
#   ./packaging/smoke_launch.sh "dist/Browser Tab Counter.app" [arm64|x86_64]
#
# "The process is alive" is not enough: a bundle can hang while importing. The
# proof is the first line in its history file. Uses a scratch home folder.
#
# EXPECT_TABS=<n>: also require that it counted at least n tabs, and set the alert
# threshold below that, so the notification code runs in the frozen app too.
set -euo pipefail
APP="$1"; ARCH="${2:-$(uname -m)}"
SCRATCH="$(mktemp -d)"
SUPPORT="$SCRATCH/Library/Application Support/BrowserTabCounter"
mkdir -p "$SUPPORT"
EXPECT="${EXPECT_TABS:-0}"
# first_run_done: no login item, please.
echo "{\"first_run_done\": true, \"threshold\": $((EXPECT > 1 ? EXPECT - 1 : 0))}" > "$SUPPORT/prefs.json"

HOME="$SCRATCH" arch "-$ARCH" "$APP/Contents/MacOS/Browser Tab Counter" > "$SCRATCH/log" 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null || true; rm -rf "$SCRATCH"' EXIT

for i in $(seq 1 90); do
    if [[ -s "$SUPPORT/history.csv" ]]; then
        sleep 3                                   # and it must survive it
        kill -0 $PID || { echo "died after its first count" >&2; cat "$SCRATCH/log" >&2; exit 1; }
        if grep -q Traceback "$SCRATCH/log"; then cat "$SCRATCH/log" >&2; exit 1; fi
        total="$(tail -1 "$SUPPORT/history.csv" | tr -d '\r' | cut -d, -f2)"
        [[ "$total" -ge "$EXPECT" ]] || { echo "counted $total, expected $EXPECT+" >&2; exit 1; }
        if [[ "$EXPECT" -gt 1 ]]; then
            grep -q '"alert_fired": true' "$SUPPORT/prefs.json" || { echo "alert didn't fire" >&2; exit 1; }
        fi
        echo "    $ARCH: first count after ${i}s: $(cat "$SUPPORT/history.csv")"
        exit 0
    fi
    kill -0 $PID 2>/dev/null || break
    sleep 1
done
echo "no count from the app ($ARCH)" >&2; cat "$SCRATCH/log" >&2; exit 1
