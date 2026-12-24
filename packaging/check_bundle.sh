#!/bin/bash
# Checks on a built .app that only fail on somebody else's Mac otherwise.
#
#   ./packaging/check_bundle.sh "dist/Browser Tab Counter.app"
#
#  * No binary may need a newer macOS than Info.plist promises. The runner's
#    Python or a dependency wheel can raise that floor without anyone noticing.
#  * No build tooling inside.
set -euo pipefail
APP="$1"
promised="$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' "$APP/Contents/Info.plist")"
bad=0; seen=0

while IFS= read -r -d '' f; do
    needs="$(otool -l "$f" 2>/dev/null | awk '
        /LC_BUILD_VERSION/{b=1} /LC_VERSION_MIN_MACOSX/{v=1}
        b && $1=="minos"{print $2; b=0} v && $1=="version"{print $2; v=0}' \
        | sort -V | tail -1)"
    [[ -z "$needs" ]] && continue
    seen=$((seen + 1))
    if [[ "$(printf '%s\n%s\n' "$needs" "$promised" | sort -V | tail -1)" != "$promised" \
          && "$needs" != "$promised".0 ]]; then
        echo "needs macOS $needs, Info.plist promises $promised: ${f#"$APP"/}" >&2
        bad=1
    fi
done < <(find "$APP/Contents" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -u+x \) -print0)
[[ "$seen" -gt 0 ]] || { echo "found no binaries in $APP" >&2; exit 1; }

for junk in setuptools pip pkg_resources tkinter; do
    if find "$APP/Contents/Resources" -name "$junk" -type d | grep -q .; then
        echo "build tooling in the bundle: $junk" >&2; bad=1
    fi
done

[[ "$bad" == 0 ]] && echo "    bundle OK ($seen binaries, macOS $promised+, $(du -sh "$APP" | cut -f1 | tr -d ' '))"
exit "$bad"
