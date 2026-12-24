#!/bin/bash
# Build a distributable .dmg for Browser Tab Counter.
#
#   ./packaging/build_dmg.sh          (run from anywhere; it cd's to the repo root)
#
# The two halves can run separately. CI does, so that the code that needs our
# dependencies never runs on the machine that holds the signing key:
#   ./packaging/build_dmg.sh build    -> dist/Browser Tab Counter.app, unsigned
#   ./packaging/build_dmg.sh package  -> sign, notarize, dmg (Apple's tools only)
#
# Signing behaviour is automatic:
#   * If a "Developer ID Application" certificate is in your keychain (paid
#     Apple Developer Program), the app is signed with it + the hardened runtime
#     + entitlements.plist  ->  eligible for notarization.
#   * Otherwise it falls back to an ad-hoc signature (runs on Apple Silicon, but
#     users need the one-time right-click -> Open).
#
# Notarization (optional, needs the Developer ID signature above) runs when you
# provide notarytool credentials, either:
#   NOTARY_PROFILE=<name>                       # from `notarytool store-credentials`
#   NOTARY_KEYCHAIN=<path>                      # …if not in the login keychain
# or:
#   NOTARY_APPLE_ID=... NOTARY_TEAM_ID=... NOTARY_PASSWORD=<app-specific-pw>
#
# Override the signing identity explicitly with:  SIGN_IDENTITY="Developer ID Application: ..."
set -euo pipefail
# Run from the repo root (this script lives in packaging/). All paths below are
# relative to the repo root so dist/ lands there, as the CI workflow expects.
cd "$(dirname "$0")/.."

APP_NAME="Browser Tab Counter"
PY="./.venv/bin/python"
APP="dist/${APP_NAME}.app"
ENTITLEMENTS="packaging/entitlements.plist"
STEP="${1:-all}"

case "$STEP" in all|build|package) ;; *) echo "usage: $0 [build|package]" >&2; exit 2 ;; esac

if [[ "$STEP" != "package" ]]; then
    echo "==> Cleaning previous build"
    rm -rf build dist

    echo "==> Building .app (py2app)"
    "$PY" packaging/setup.py py2app >/dev/null
    ./packaging/check_bundle.sh "$APP"
fi
[[ "$STEP" == "build" ]] && exit 0

VERSION="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP/Contents/Info.plist")"
DMG_PATH="dist/BrowserTabCounter-${VERSION}.dmg"

# ----------------------------------------------------------------------------
# Sign
# ----------------------------------------------------------------------------
IDENTITY="${SIGN_IDENTITY:-}"
if [[ -z "$IDENTITY" ]]; then
    # Auto-detect a Developer ID Application identity.
    IDENTITY="$(security find-identity -v -p codesigning \
        | grep -o '"Developer ID Application:.*"' | head -1 | tr -d '"' || true)"
fi

if [[ -n "$IDENTITY" ]]; then
    echo "==> Signing (inside-out) with Developer ID + hardened runtime:"
    echo "    $IDENTITY"
    # `codesign --deep` silently skips some nested Mach-O binaries, which then
    # fail notarization ("not signed with a valid Developer ID" / "no secure
    # timestamp"). So sign every nested binary explicitly, deepest first, then
    # seal the app bundle last.
    #   1) all .so / .dylib libraries
    find "$APP/Contents" -type f \( -name "*.so" -o -name "*.dylib" \) -print0 \
        | xargs -0 codesign --force --timestamp --options runtime --sign "$IDENTITY"
    #   1b) executables in MacOS/ (main binary + py2app's secondary `python`)
    find "$APP/Contents/MacOS" -type f -print0 \
        | xargs -0 codesign --force --timestamp --options runtime --sign "$IDENTITY"
    #   2) nested frameworks (their internal Mach-O binaries)
    while IFS= read -r -d '' fw; do
        codesign --force --timestamp --options runtime --sign "$IDENTITY" "$fw"
    done < <(find "$APP/Contents/Frameworks" -maxdepth 1 -name "*.framework" -type d -print0 2>/dev/null)
    #   3) finally the whole app bundle, WITH entitlements (no --deep)
    codesign --force --timestamp --options runtime \
        --entitlements "$ENTITLEMENTS" --sign "$IDENTITY" "$APP"
    NOTARIZABLE=1
else
    echo "==> No Developer ID cert found — ad-hoc signing (not notarizable)"
    codesign --force --deep --sign - "$APP"
    NOTARIZABLE=0
fi
codesign --verify --deep --strict "$APP" && echo "    signature OK"

# ----------------------------------------------------------------------------
# Resolve notary credentials (if any)
# ----------------------------------------------------------------------------
NOTARY_ARGS=()
HAVE_NOTARY=0
if [[ "$NOTARIZABLE" == "1" ]]; then
    if [[ -n "${NOTARY_PROFILE:-}" ]]; then
        NOTARY_ARGS=(--keychain-profile "$NOTARY_PROFILE"); HAVE_NOTARY=1
        [[ -n "${NOTARY_KEYCHAIN:-}" ]] && NOTARY_ARGS+=(--keychain "$NOTARY_KEYCHAIN")
    elif [[ -n "${NOTARY_APPLE_ID:-}" && -n "${NOTARY_TEAM_ID:-}" && -n "${NOTARY_PASSWORD:-}" ]]; then
        NOTARY_ARGS=(--apple-id "$NOTARY_APPLE_ID" --team-id "$NOTARY_TEAM_ID" --password "$NOTARY_PASSWORD")
        HAVE_NOTARY=1
    fi
    if [[ "$HAVE_NOTARY" == "1" ]] && ! xcrun --find notarytool >/dev/null 2>&1; then
        echo "==> WARNING: notarytool not found (install full Xcode). Skipping notarization."
        HAVE_NOTARY=0
    fi
fi

# submit <file>: notarize it and wait, but not forever — a stuck submission would
# otherwise hold the CI runner until its own limit, hours later.
submit() {
    local out id
    out="$(xcrun notarytool submit "$1" "${NOTARY_ARGS[@]}" --wait --timeout 45m 2>&1)" || true
    echo "$out"
    grep -q "status: Accepted" <<<"$out" && return 0
    id="$(awk '/id:/{print $2; exit}' <<<"$out")"
    echo "==> NOTARIZATION FAILED — fetching the detailed issue log:"
    [[ -n "$id" ]] && xcrun notarytool log "$id" "${NOTARY_ARGS[@]}" || true
    return 1
}

# ----------------------------------------------------------------------------
# Notarize + staple the APP itself (so the ticket travels with it — works even
# on a first launch while offline). notarytool takes a zip, not a bare .app.
# ----------------------------------------------------------------------------
if [[ "$HAVE_NOTARY" == "1" ]]; then
    echo "==> Notarizing the app (this can take a few minutes)…"
    ZIP="dist/${APP_NAME}.zip"
    ditto -c -k --keepParent "$APP" "$ZIP"
    submit "$ZIP"
    rm -f "$ZIP"
    echo "==> Stapling ticket to the app"
    xcrun stapler staple "$APP"
    xcrun stapler validate "$APP" && echo "    app staple OK"
fi

# ----------------------------------------------------------------------------
# Package DMG (from the now-stapled app)
# ----------------------------------------------------------------------------
echo "==> Staging DMG layout"
STAGE="dist/dmg-stage"
rm -rf "$STAGE"; mkdir -p "$STAGE"
ditto "$APP" "$STAGE/${APP_NAME}.app"
ln -s /Applications "$STAGE/Applications"

echo "==> Creating DMG"
rm -f "$DMG_PATH"
hdiutil create -volname "$APP_NAME" -srcfolder "$STAGE" -ov -format UDZO "$DMG_PATH" >/dev/null
rm -rf "$STAGE"

# Code-sign the DMG itself. Notarizing without this leaves the .dmg "not signed
# at all", so Gatekeeper rejects the download ("no usable signature") even
# though a ticket is stapled. Signing must happen BEFORE notarization.
if [[ "$NOTARIZABLE" == "1" ]]; then
    echo "==> Signing the DMG"
    codesign --force --timestamp --sign "$IDENTITY" "$DMG_PATH"
fi

# ----------------------------------------------------------------------------
# Notarize + staple the DMG itself, so the downloaded .dmg also opens cleanly
# (the app-staple above covers the app once installed; this covers the download).
# ----------------------------------------------------------------------------
if [[ "$HAVE_NOTARY" == "1" ]]; then
    echo "==> Notarizing the DMG (this can take a few minutes)…"
    submit "$DMG_PATH"
    echo "==> Stapling the DMG"
    xcrun stapler staple "$DMG_PATH"
    xcrun stapler validate "$DMG_PATH" && echo "    dmg staple OK"
elif [[ "$NOTARIZABLE" == "1" ]]; then
    echo "==> NOTE: signed with Developer ID but NOT notarized (no notary creds)."
else
    echo "==> NOTE: ad-hoc build — users need right-click -> Open on first launch."
fi

echo "==> Done: ${DMG_PATH}"
ls -lh "$DMG_PATH"
