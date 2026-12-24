#!/bin/bash
# Start a built app for real and wait until it has completed a count.
#
#   ./packaging/smoke_launch.sh "dist/Browser Tab Counter.app" [arm64|x86_64]
#
# "The process is alive" is not enough: a bundle can hang while importing. The
# proof is the first line in its history file. Uses a scratch home folder.
set -euo pipefail
APP="$1"; ARCH="${2:-$(uname -m)}"
SCRATCH="$(mktemp -d)"
SUPPORT="$SCRATCH/Library/Application Support/BrowserTabCounter"
mkdir -p "$SUPPORT"
echo '{"first_run_done": true}' > "$SUPPORT/prefs.json"      # no login item, please

HOME="$SCRATCH" arch "-$ARCH" "$APP/Contents/MacOS/Browser Tab Counter" > "$SCRATCH/log" 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null || true; rm -rf "$SCRATCH"' EXIT

for i in $(seq 1 90); do
    if [[ -s "$SUPPORT/history.csv" ]]; then
        sleep 3                                   # and it must survive it
        kill -0 $PID || { echo "died after its first count" >&2; cat "$SCRATCH/log" >&2; exit 1; }
        if grep -q Traceback "$SCRATCH/log"; then cat "$SCRATCH/log" >&2; exit 1; fi
        echo "    $ARCH: first count after ${i}s: $(cat "$SUPPORT/history.csv")"
        exit 0
    fi
    kill -0 $PID 2>/dev/null || break
    sleep 1
done
echo "no count from the app ($ARCH)" >&2; cat "$SCRATCH/log" >&2; exit 1
