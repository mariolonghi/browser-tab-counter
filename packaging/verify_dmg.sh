#!/bin/bash
# Check a finished release .dmg the way a user's Mac and our own updater will,
# then start the app from it.
#
#   ./packaging/verify_dmg.sh dist/BrowserTabCounter-1.0.dmg
set -euo pipefail
cd "$(dirname "$0")/.."
DMG="$1"
WORK="$(mktemp -d)"
trap 'hdiutil detach -quiet "$WORK/mnt" 2>/dev/null || true; rm -rf "$WORK"' EXIT

xcrun stapler validate "$DMG"
spctl -a -t open --context context:primary-signature -v "$DMG"
hdiutil attach -quiet -nobrowse -readonly -mountpoint "$WORK/mnt" "$DMG"
APP="$WORK/Browser Tab Counter.app"
ditto "$WORK/mnt/Browser Tab Counter.app" "$APP"

xcrun stapler validate "$APP"
# Exactly the updater's rules: signature, bundle id + Team ID, notarized.
PYTHONPATH=src python3 - "$APP" <<'PY'
import pathlib, sys, selfupdate
selfupdate.verify_app(pathlib.Path(sys.argv[1]))
print("    the updater accepts it")
PY
found="$(codesign -d --entitlements - --xml "$APP" 2>/dev/null \
    | plutil -convert json -o - - | python3 -c 'import json,sys; print(*sorted(json.load(sys.stdin)))')"
wanted="com.apple.security.automation.apple-events com.apple.security.cs.allow-unsigned-executable-memory"
[[ "$found" == "$wanted" ]] || { echo "unexpected entitlements: $found" >&2; exit 1; }
echo "    entitlements OK"
./packaging/smoke_launch.sh "$APP"
