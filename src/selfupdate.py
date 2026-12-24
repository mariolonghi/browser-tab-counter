"""In-app self-update: download the latest release DMG, verify it's genuinely
ours, swap the app bundle in place, and relaunch.

Safety model (the whole thing hinges on this):
  * HTTPS download from GitHub (certifi-backed, reused from updates.py).
  * Before anything is installed, the exact copy that will be installed must be
    intact, notarized, signed by our pinned Team ID, carry our bundle id, and be
    newer than what is running. A tampered, fake, unrelated or *older* "update"
    therefore cannot be installed. The helper checks the signature once more
    right before the swap.

Only runs when the app is a frozen bundle in a user-writable location (the normal
drag-to-install case) — no admin/sudo needed because the app is user-owned. The
caller falls back to opening the release page otherwise. No new dependencies.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

import appinfo
import prefs
from i18n import _
from updates import _SSL_CONTEXT, version_key

TEAM_ID = "ZWXAL8XA46"   # pinned: only ever install builds signed by us

# Where release assets may legitimately come from. The cryptographic gate is
# verify_app(); this allow-list is defense-in-depth so we never even fetch from
# an unexpected place.
_ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com",
                  "release-assets.githubusercontent.com")
_MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024   # sanity cap; our DMGs are ~30 MB


# Who the update must come from, in codesign's own requirement language, so
# macOS evaluates it rather than us parsing display output.
IDENTITY_REQUIREMENT = (
    f'=identifier "{appinfo.BUNDLE_ID}" and anchor apple generic '
    f'and certificate leaf[subject.OU] = "{TEAM_ID}"'
)

# Written by the swap helper, read once by the relaunched app.
RESULT_PATH = prefs.APP_SUPPORT / "update-result"


class UpdateError(Exception):
    pass


# --------------------------------------------------------------------------
# Preconditions
# --------------------------------------------------------------------------

def can_self_update() -> tuple[bool, str]:
    """Whether an in-place self-update can apply in this run."""
    if not appinfo.is_frozen():
        return False, _("running from source")
    app = appinfo.bundle_path()
    if app.suffix != ".app":
        return False, _("not an .app bundle")
    if not os.access(app, os.W_OK) or not os.access(app.parent, os.W_OK):
        return False, _("the install location isn't writable")
    return True, ""


# --------------------------------------------------------------------------
# Download + mount + verify
# --------------------------------------------------------------------------

def _check_url(url: str) -> None:
    """HTTPS + GitHub hosts only (defense-in-depth; verify_app is the real gate)."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (
        host in _ALLOWED_HOSTS or host.endswith(".githubusercontent.com")
    ):
        raise UpdateError(_("unexpected update URL, refusing to download"))


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """GitHub redirects downloads to its CDN; hold every hop to the same rule."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(
    urllib.request.HTTPSHandler(context=_SSL_CONTEXT), _CheckedRedirects())


def _download(url: str, dest: Path, timeout: float = 30) -> None:
    """`timeout` is per network read, not for the whole download."""
    _check_url(url)
    req = urllib.request.Request(url, headers={
        "User-Agent": f"BrowserTabCounter/{appinfo.VERSION}",
    })
    written = 0
    with _opener.open(req, timeout=timeout) as r:
        with open(dest, "wb") as f:
            while chunk := r.read(1024 * 1024):
                written += len(chunk)
                if written > _MAX_DOWNLOAD_BYTES:
                    raise UpdateError(_("update download is unexpectedly large"))
                f.write(chunk)


def _mount(dmg: Path, mount: Path) -> None:
    mount.mkdir()
    proc = _run_tool(["hdiutil", "attach", str(dmg), "-readonly", "-nobrowse",
                      "-noautoopen", "-mountpoint", str(mount)])
    if proc.returncode != 0:
        raise UpdateError(f"couldn't open the update image: {proc.stderr.strip()}")


def _unmount(mount: Path) -> None:
    for extra in ([], ["-force"]):
        try:
            if _run_tool(["hdiutil", "detach", str(mount), "-quiet", *extra],
                         timeout=30).returncode == 0:
                return
        except UpdateError:
            pass


def _find_app(mount: Path) -> Path:
    for p in mount.iterdir():
        if p.suffix == ".app":
            return p
    raise UpdateError(_("no application found inside the update"))


def _run_tool(cmd: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    """Run a system tool, turning "couldn't run it at all" into an UpdateError.

    For the verification tools that means failing CLOSED: if codesign/spctl are
    missing or hang, we refuse the update rather than let it through unverified.
    """
    try:
        return subprocess.run(cmd, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(
            _("couldn't verify the download (verification tools unavailable)")
        ) from exc


def verify_app(app: Path) -> None:
    """Reject anything that isn't an intact, notarized build of THIS app by us.

      1. codesign --verify --deep --strict — nothing was modified after signing.
      2. The identity requirement — our bundle id, our Team ID, Apple's chain.
      3. `notarized` + spctl — Apple's ticket, and Gatekeeper's verdict. Both,
         because spctl only reflects local policy, which can be switched off.
    """
    verify = ["codesign", "--verify", "--deep", "--strict"]
    if _run_tool([*verify, str(app)]).returncode != 0:
        raise UpdateError(_("the download's code signature is invalid"))
    if _run_tool([*verify, "-R", IDENTITY_REQUIREMENT, str(app)]).returncode != 0:
        raise UpdateError(_("the download isn't signed by the expected developer"))
    if (_run_tool([*verify, "-R", "=notarized", str(app)]).returncode != 0
            or _run_tool(["spctl", "-a", "-t", "exec", str(app)]).returncode != 0):
        raise UpdateError(_("the download isn't notarized / accepted by macOS"))


def _check_version(app: Path, expected: str) -> None:
    """A signature proves origin, not freshness: without this, an old release of
    ours could be served as an "update" and bring its bugs back."""
    try:
        with (app / "Contents" / "Info.plist").open("rb") as f:
            found = str(plistlib.load(f)["CFBundleShortVersionString"])
    except Exception as exc:  # noqa: BLE001 - unreadable plist: refuse
        raise UpdateError(_("the download doesn't match the announced version")) from exc
    if version_key(found) != version_key(expected):
        raise UpdateError(_("the download doesn't match the announced version"))
    if version_key(found) <= version_key(appinfo.VERSION):
        raise UpdateError(_("the download isn't newer than the installed version"))


# --------------------------------------------------------------------------
# Swap + relaunch (detached helper)
# --------------------------------------------------------------------------

def _incoming(target: Path) -> Path:
    return target.with_name(f".{target.stem}.incoming.app")


def _outgoing(target: Path) -> Path:
    return target.with_name(f".{target.stem}.outgoing.app")


def _swap_script(staged: Path, target: Path, wait_pid: int, workdir: Path) -> str:
    """Wait for us to quit, swap the bundle, relaunch, report, clean up.

    The slow copy goes to a sibling of the target while the old app is still in
    place. The swap itself is two renames on one volume, with signals ignored,
    so there is no moment at which a half-copied app sits at the install path.
    """
    return f"""#!/bin/bash
target={_q(target)}
staged={_q(staged)}
incoming={_q(_incoming(target))}
outgoing={_q(_outgoing(target))}
workdir={_q(workdir)}
result={_q(RESULT_PATH)}
requirement={_q(IDENTITY_REQUIREMENT)}
trap '' HUP INT TERM
outcome=failed
# Wait up to 60 s for the running app to exit; never swap underneath it.
for _ in $(seq 1 600); do kill -0 {wait_pid} 2>/dev/null || break; sleep 0.1; done
if ! kill -0 {wait_pid} 2>/dev/null; then
  rm -rf "$incoming" "$outgoing"
  if ditto "$staged" "$incoming" \
     && codesign --verify --deep --strict -R "$requirement" "$incoming"; then
    xattr -dr com.apple.quarantine "$incoming" 2>/dev/null
    if mv "$target" "$outgoing"; then
      if mv "$incoming" "$target"; then outcome=ok; else mv "$outgoing" "$target"; fi
    fi
  fi
  rm -rf "$incoming"
  if [ -d "$target" ]; then rm -rf "$outgoing"; fi
fi
mkdir -p "$(dirname "$result")" && echo "$outcome" > "$result"
open "$target"
rm -rf "$workdir"
"""


def _spawn_swap_helper(staged: Path, target: Path, wait_pid: int,
                       workdir: Path) -> None:
    helper = workdir / "swap.sh"
    helper.write_text(_swap_script(staged, target, wait_pid, workdir),
                      encoding="utf-8")
    subprocess.Popen(
        ["/bin/bash", str(helper)],
        start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _q(p) -> str:
    """Single-quote a value for the shell helper."""
    return "'" + str(p).replace("'", "'\\''") + "'"


def take_result() -> bool | None:
    """How the last self-update ended: True, False, or None if there wasn't one.
    Reading it clears it, so the user hears about it once."""
    try:
        outcome = RESULT_PATH.read_text(encoding="utf-8").strip()
        RESULT_PATH.unlink()
    except (OSError, ValueError):
        return None
    return outcome == "ok"


# --------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------

def perform_update(dmg_url: str, expected_version: str) -> None:
    """Download -> stage -> verify the staged copy -> spawn swap helper.

    Blocking; call it off the main thread. On return, the caller MUST quit the
    app so the helper can replace + relaunch it. Raises UpdateError with a
    user-friendly message on any problem, leaving nothing behind.
    """
    ok, why = can_self_update()
    if not ok:
        raise UpdateError(why)
    workdir = Path(tempfile.mkdtemp(prefix="btc-update-"))     # mode 0700
    handed_over = False
    try:
        staged = stage(dmg_url, expected_version, workdir)
        _spawn_swap_helper(staged, appinfo.bundle_path(), os.getpid(), workdir)
        handed_over = True
    except UpdateError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"couldn't prepare the update: {exc}") from exc
    finally:
        if not handed_over:
            shutil.rmtree(workdir, ignore_errors=True)


def stage(dmg_url: str, expected_version: str, workdir: Path) -> Path:
    """Fetch the release into `workdir` and return a fully verified app bundle."""
    dmg, mount = workdir / "update.dmg", workdir / "mnt"
    try:
        _download(dmg_url, dmg)
    except UpdateError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"download failed: {exc}") from exc
    try:
        _mount(dmg, mount)
        source = _find_app(mount)
        staged = workdir / source.name
        if _run_tool(["ditto", str(source), str(staged)]).returncode != 0:
            raise UpdateError("couldn't copy the update")
    finally:
        _unmount(mount)
        dmg.unlink(missing_ok=True)
    # Verify the copy we are about to install, not the one we copied it from.
    verify_app(staged)
    _check_version(staged, expected_version)
    return staged


if __name__ == "__main__":
    # Manual check: download + verify a release DMG without installing it.
    #   python src/selfupdate.py <dmg url> <version>
    import sys
    print("can_self_update:", can_self_update())
    if len(sys.argv) > 2:
        with tempfile.TemporaryDirectory(prefix="btc-verify-") as d:
            print("verified:", stage(sys.argv[1], sys.argv[2], Path(d)).name)
