#!/bin/bash
# Launch at Login for real: a new install registers itself, and an install that
# used the pre-1.0 LaunchAgent is moved over. CI only (needs sudo, and adds a
# login item):   ./packaging/check_login_item.sh dist/BrowserTabCounter-1.0.dmg
set -euo pipefail
[[ -n "${CI:-}" ]] || { echo "only for CI's disposable Macs" >&2; exit 2; }
ID=com.mariolonghi.browsertabcounter
WORK="$(mktemp -d)"
hdiutil attach -quiet -nobrowse -readonly -mountpoint "$WORK/mnt" "$1"
ditto "$WORK/mnt/Browser Tab Counter.app" "/Applications/Browser Tab Counter.app"
hdiutil detach -quiet "$WORK/mnt"

# As 0.11.0 left it: settings, and a plist holding the app's path.
SUPPORT="$HOME/Library/Application Support/BrowserTabCounter"
PLIST="$HOME/Library/LaunchAgents/$ID.plist"
# The app's own login item is "2.<id>"; the old LaunchAgent is listed too, under
# another prefix. In each record the Disposition comes before the Identifier.
enabled_in() {
    awk -v id="$ID" '/^ *#[0-9]+:/ { on = 0 }
        /^ *Disposition:/ { on = /\[enabled, allowed/ }
        /^ *Identifier:/ && on && $2 == "2." id { found = 1 }
        END { exit !found }'
}
registered() { sudo sfltool dumpbtm | enabled_in; }
records() { sudo sfltool dumpbtm | grep -B8 -A8 "Identifier: .*$ID" || true; }
start_and_stop() {
    "/Applications/Browser Tab Counter.app/Contents/MacOS/Browser Tab Counter" &
    local pid=$!
    for _ in $(seq 1 60); do [[ -s "$SUPPORT/history.csv" ]] && break; sleep 1; done
    kill -0 "$pid"; kill "$pid"; wait "$pid" 2>/dev/null || true
}
case "$2" in
    new) ;;
    upgrade)
        mkdir -p "$SUPPORT" "$(dirname "$PLIST")"
        echo '{"first_run_done": true, "threshold": 100}' > "$SUPPORT/prefs.json"
        plutil -create xml1 "$PLIST"
        plutil -insert Label -string "$ID" "$PLIST"
        plutil -insert ProgramArguments -json '["/usr/bin/open","/Volumes/Old/Browser Tab Counter.app"]' "$PLIST"
        plutil -insert RunAtLoad -bool true "$PLIST" ;;
esac
if registered; then echo "already registered; this proves nothing" >&2; records >&2; exit 1; fi
start_and_stop
registered || { echo "not registered as a login item" >&2; records >&2; exit 1; }
[[ ! -e "$PLIST" ]] || { echo "the old LaunchAgent is still there" >&2; exit 1; }
echo "    $2 install: registered as a login item"
