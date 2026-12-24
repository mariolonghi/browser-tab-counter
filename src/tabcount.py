"""Count open browser tabs across all running browsers on macOS.

Two counting methods, chosen per browser:

* **AppleScript** (via ``osascript``) — Safari + every Chromium-family browser
  (Chrome, Edge, Brave, Vivaldi, Opera, Arc, …). Needs the standard macOS
  *Automation* permission (user-granted, no admin) the first time each browser
  is queried.
* **Session-file parse** — Firefox and its forks (LibreWolf, Waterfox, Zen)
  have no usable tab-scripting API, so we read their ``sessionstore`` file
  instead. It is compressed with Mozilla's ``mozLz4`` container; we decode it
  with a small pure-Python LZ4 block decompressor (no third-party deps).

This module is UI-free so it can be exercised straight from the command line:

    python3 tabcount.py

NOTE on distribution: the Firefox path reads files under
``~/Library/Application Support/Firefox``. That works for a drag-to-install
(notarized) build, but NOT inside a Mac App Store sandbox — see the dossier's
distribution notes.
"""

from __future__ import annotations

import json
import re
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

# --------------------------------------------------------------------------
# Browser registry
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Browser:
    """A supported browser, identified by **bundle id**.

    Display names can be localised, renamed or differ per edition ("Firefox
    Developer Edition"), so they are only used for showing to people and as a
    last-resort match (see running_apps / find_running).
    """
    name: str                       # display name
    method: str                     # "chromium" | "safari" | "firefox"
    bundle_ids: tuple[str, ...]     # every edition this entry covers
    app_support: str = ""           # firefox: dir under ~/Library/Application Support


BROWSERS: list[Browser] = [
    Browser("Safari", "safari", ("com.apple.Safari",)),
    # Chromium family — all share the Chrome scripting dictionary.
    Browser("Google Chrome", "chromium", ("com.google.Chrome",)),
    Browser("Google Chrome Beta", "chromium", ("com.google.Chrome.beta",)),
    Browser("Google Chrome Canary", "chromium", ("com.google.Chrome.canary",)),
    Browser("Chromium", "chromium", ("org.chromium.Chromium",)),
    Browser("Microsoft Edge", "chromium", ("com.microsoft.edgemac",)),
    Browser("Brave Browser", "chromium", ("com.brave.Browser",)),
    Browser("Vivaldi", "chromium", ("com.vivaldi.Vivaldi",)),
    Browser("Opera", "chromium", ("com.operasoftware.Opera",)),
    Browser("Opera GX", "chromium", ("com.operasoftware.OperaGX",)),
    Browser("Arc", "chromium", ("company.thebrowser.Browser",)),
    Browser("Sidekick", "chromium", ("com.pushplaylabs.sidekick",)),
    Browser("Yandex", "chromium", ("ru.yandex.desktop.yandex-browser",)),
    # Firefox family — session-file parse. Regular Firefox, Developer Edition
    # and Nightly share the ~/Library/Application Support/Firefox/Profiles tree,
    # so ONE entry covers them all (separate ones would double-count).
    Browser("Firefox", "firefox",
            ("org.mozilla.firefox", "org.mozilla.firefoxdeveloperedition",
             "org.mozilla.nightly"), app_support="Firefox"),
    Browser("LibreWolf", "firefox",
            ("net.librewolf.librewolf", "org.mozilla.librewolf",
             "io.gitlab.librewolf-community.librewolf"), app_support="librewolf"),
    Browser("Waterfox", "firefox",
            ("net.waterfox.waterfox", "org.waterfoxproject.waterfox"),
            app_support="Waterfox"),
    Browser("Zen Browser", "firefox",
            ("app.zen-browser.zen", "org.mozilla.com.zen.browser"),
            app_support="zen"),
]


class Status(Enum):
    """The one state a browser's count is in. `tabs` only means something for OK."""
    NOT_RUNNING = "not_running"
    OK = "ok"
    NEEDS_PERMISSION = "needs_permission"
    TIMEOUT = "timeout"
    ERROR = "error"


@dataclass(frozen=True)
class BrowserCount:
    name: str
    status: Status
    tabs: int = 0
    detail: str = ""

    @property
    def running(self) -> bool:
        return self.status is not Status.NOT_RUNNING

    @property
    def ok(self) -> bool:
        return self.status is Status.OK


# --------------------------------------------------------------------------
# AppleScript path (Safari + Chromium)
# --------------------------------------------------------------------------

# Reply used by every script when the app isn't running. The check lives INSIDE the
# script, evaluated right before the `tell`: telling an app that has just quit
# would launch it again (issue #6), and a check made earlier in Python can be
# seconds out of date by then.
NOT_RUNNING_REPLY = "not-running"


def guarded(bundle_id: str, body: str) -> str:
    """Wrap `body` so it only ever talks to an app that is already running."""
    if not re.fullmatch(r"[A-Za-z0-9.\-]+", bundle_id):
        raise ValueError(f"unexpected bundle id: {bundle_id!r}")
    return (
        f'if application id "{bundle_id}" is running then\n'
        f'tell application id "{bundle_id}"\n'
        f"{body}\n"
        "end tell\n"
        "else\n"
        f'return "{NOT_RUNNING_REPLY}"\n'
        "end if"
    )


_COUNT_BODY = (
    "set n to 0\n"
    "repeat with w in windows\n"
    "  set n to n + (count of tabs of w)\n"
    "end repeat\n"
    "return n"
)


def _osascript(script: str, timeout: float = 5) -> tuple[bool, str]:
    """Run an AppleScript, returning (ok, stdout-or-stderr).

    Decode as UTF-8 explicitly: a py2app app launched from Finder runs under a
    C/POSIX locale, so subprocess text mode would otherwise default to ASCII and
    choke on non-ASCII tab titles (em dashes, ellipses, emoji, accents, …).
    """
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "timeout"
    if proc.returncode != 0:
        return False, proc.stderr.strip()
    return True, proc.stdout.strip()


# A browser with a very large number of tabs takes noticeably longer to answer
# even a bulk `count of tabs` (measured ~3-4 s at 1600 tabs), so the default 5 s
# left almost no headroom before the count silently failed. See issue #1.
COUNT_TIMEOUT = 20


def classify_error(err: str) -> Status:
    """Tell a denied permission apart from a slow or broken browser."""
    if err == "timeout" or "(-1712)" in err:          # errAETimeout
        return Status.TIMEOUT
    if "(-1743)" in err:                              # errAEEventNotPermitted
        return Status.NEEDS_PERMISSION
    return Status.ERROR


def _count_via_applescript(name: str, bundle_id: str) -> BrowserCount:
    ok, out = _osascript(guarded(bundle_id, _COUNT_BODY), timeout=COUNT_TIMEOUT)
    if not ok:
        return BrowserCount(name, classify_error(out), detail=out)
    if out == NOT_RUNNING_REPLY:
        return BrowserCount(name, Status.NOT_RUNNING)
    try:
        return BrowserCount(name, Status.OK, int(out))
    except ValueError:
        return BrowserCount(name, Status.ERROR, detail=f"bad output: {out!r}")


# --------------------------------------------------------------------------
# Firefox path (mozLz4 session-file parse)
# --------------------------------------------------------------------------

_MOZLZ4_MAGIC = b"mozLz40\0"
# Absolute ceiling for one decoded session. The size in the file header is only
# a claim, so it may lower this limit but never raise it.
MAX_SESSION_BYTES = 256 * 1024 * 1024


def _lz4_decompress_block(src: bytes, expected_size: int) -> bytes:
    """Decode a raw LZ4 block (the format Mozilla wraps in mozLz4).

    Pure Python so nothing needs compiling into the app bundle. Defensive
    against corrupt/malformed input: invalid match offsets raise ValueError
    (instead of silently producing garbage via negative indexing), and output
    is capped so a crafted file can't balloon memory. Callers treat any
    exception as "unreadable file" and skip it.
    """
    # Twice the declared size tolerates writers that pad.
    hard_cap = min(MAX_SESSION_BYTES, max(expected_size, 1024) * 2)
    out = bytearray()
    i, n = 0, len(src)
    while i < n:
        token = src[i]
        i += 1
        # literals
        lit_len = token >> 4
        if lit_len == 15:
            while True:
                b = src[i]
                i += 1
                lit_len += b
                if b != 255:
                    break
        if i + lit_len > n:
            raise ValueError("corrupt LZ4 block (truncated literals)")
        if len(out) + lit_len > hard_cap:
            raise ValueError("LZ4 output exceeds size cap")
        out += src[i:i + lit_len]
        i += lit_len
        if i >= n:
            break
        # match
        offset = src[i] | (src[i + 1] << 8)
        i += 2
        match_len = (token & 0x0F) + 4
        if (token & 0x0F) == 15:
            while True:
                b = src[i]
                i += 1
                match_len += b
                if b != 255:
                    break
        start = len(out) - offset
        if offset == 0 or start < 0:
            raise ValueError("corrupt LZ4 block (bad match offset)")
        if len(out) + match_len > hard_cap:
            raise ValueError("LZ4 output exceeds size cap")
        if offset >= match_len:                 # no overlap: one slice copy
            out += out[start:start + match_len]
        else:                                   # overlap repeats the last `offset` bytes
            pattern = bytes(out[start:])
            reps, rem = divmod(match_len, offset)
            out += pattern * reps + pattern[:rem]
    return bytes(out)


def _read_mozlz4(path: Path) -> bytes:
    data = path.read_bytes()
    if data[:8] != _MOZLZ4_MAGIC:
        raise ValueError("not a mozLz4 file")
    expected = int.from_bytes(data[8:12], "little")
    return _lz4_decompress_block(data[12:], expected)


def _firefox_profile_dirs(app_support: str) -> list[Path]:
    base = Path.home() / "Library" / "Application Support" / app_support / "Profiles"
    if not base.exists():
        return []
    return [p for p in base.iterdir() if p.is_dir()]


# <sys/fcntl.h> `struct flock` on macOS: start, len, pid, type, whence.
_FLOCK = "qqihh"


def _profile_is_open(profile_dir: Path) -> bool:
    """Whether a running Firefox holds this profile's lock.

    The mere existence of `.parentlock` proves nothing: Firefox leaves the file
    behind when it quits, so every profile ever used would look open (verified
    2026-12-24). What matters is whether a process holds the fcntl lock on it.
    F_GETLK only *asks*; actually taking the lock, however briefly, could make a
    Firefox that is starting up believe its profile is in use.
    """
    try:
        import fcntl
        with open(profile_dir / ".parentlock", "rb") as f:
            query = struct.pack(_FLOCK, 0, 0, 0, fcntl.F_WRLCK, 0)
            reply = struct.unpack(_FLOCK, fcntl.fcntl(f, fcntl.F_GETLK, query))
        return reply[3] != fcntl.F_UNLCK
    except OSError:
        # No lock file, or a filesystem without fcntl locks: Firefox then uses a
        # `lock` symlink, which it does remove on quit.
        return (profile_dir / "lock").is_symlink()


def _session_candidates(profile_dir: Path) -> list[Path]:
    """Freshest first: the live recovery file, its backup (in case we catch a
    write in progress), then the on-close sessionstore."""
    backups = profile_dir / "sessionstore-backups"
    return [backups / "recovery.jsonlz4", backups / "recovery.baklz4",
            profile_dir / "sessionstore.jsonlz4"]


def _read_firefox_session(profile_dir: Path) -> dict | None:
    """Decode the freshest usable session store for one profile."""
    for f in _session_candidates(profile_dir):
        try:
            data = json.loads(_read_mozlz4(f))
        except Exception:  # noqa: BLE001 - missing/truncated/odd file, try the next
            continue
        if isinstance(data, dict):
            return data
    return None


def _count_session_tabs(data: dict) -> int:
    """Sum tabs across every window in one profile's session data.

    Note: private-browsing windows are intentionally absent from the session
    store (Firefox never persists them), so their tabs cannot be counted here.
    """
    return sum(len(w.get("tabs", [])) for w in data.get("windows", []))


def active_profiles(app_support: str) -> list[Path]:
    """The profiles to read for a running Firefox — shared by count and export,
    so the two can never disagree about which profiles matter.

    Every *open* profile (a user can run several at once); if none can be
    identified, the most recently written one.
    """
    profiles = _firefox_profile_dirs(app_support)
    targets = [p for p in profiles if _profile_is_open(p)]
    if targets:
        return targets
    newest = None
    for p in profiles:
        try:
            mtime = _session_candidates(p)[0].stat().st_mtime
        except OSError:
            continue
        if newest is None or mtime > newest[1]:
            newest = (p, mtime)
    return [newest[0]] if newest else []


# profile -> (identity of its session files, tab count). Firefox rewrites its
# session every ~15 s at most, and not at all while idle, so most polls can
# reuse the previous answer instead of decoding megabytes again.
_session_cache: dict[Path, tuple[tuple, int]] = {}


def _session_identity(profile_dir: Path) -> tuple:
    ident = []
    for f in _session_candidates(profile_dir):
        try:
            st = f.stat()
            ident.append((st.st_mtime_ns, st.st_size, st.st_ino))
        except OSError:
            ident.append(None)
    return tuple(ident)


def _count_profile(profile_dir: Path) -> int | None:
    ident = _session_identity(profile_dir)
    hit = _session_cache.get(profile_dir)
    if hit and hit[0] == ident:
        return hit[1]
    data = _read_firefox_session(profile_dir)
    if data is None:
        return None
    n = _count_session_tabs(data)
    _session_cache[profile_dir] = (ident, n)
    return n


def _count_via_firefox(name: str, app_support: str) -> BrowserCount:
    """Total Firefox tabs, summed across the active profiles."""
    counts = [_count_profile(p) for p in active_profiles(app_support)]
    if not counts:
        return BrowserCount(name, Status.ERROR, detail="no readable profile")
    if any(n is None for n in counts):
        return BrowserCount(name, Status.ERROR, detail="no readable session file")
    return BrowserCount(name, Status.OK, sum(counts))


# --------------------------------------------------------------------------
# Running-app detection
# --------------------------------------------------------------------------


def running_apps() -> dict[str, str]:
    """{bundle id: display name} of the applications currently running.

    Prefers **NSWorkspace**, a local API call that needs no Automation
    permission and takes milliseconds; the System Events fallback (an Apple
    Event round-trip, ~2 s on a busy machine) is only for runs without PyObjC.
    """
    try:
        from AppKit import NSWorkspace
        found = {str(a.bundleIdentifier()): str(a.localizedName() or "")
                 for a in NSWorkspace.sharedWorkspace().runningApplications()
                 if a.bundleIdentifier()}
        if found:
            return found
    except Exception:  # noqa: BLE001 - fall through to the AppleScript route
        pass
    ok, out = _osascript(
        'tell application "System Events" to get bundle identifier of '
        "(processes where background only is false)"
    )
    if not ok:
        return {}
    return {b.strip(): "" for b in out.split(",") if b.strip()}


def find_running(browser: Browser, running: dict[str, str]) -> str | None:
    """The bundle id this browser is running under, or None.

    Falls back to the display name so an edition whose identifier we don't know
    (or that changes one day) is still counted rather than silently ignored.
    """
    for bundle_id in browser.bundle_ids:
        if bundle_id in running:
            return bundle_id
    known = {i for b in BROWSERS for i in b.bundle_ids}
    for bundle_id, name in running.items():
        if bundle_id not in known and name.strip().lower() == browser.name.lower():
            return bundle_id
    return None


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


def count_browser(browser: Browser, running: dict[str, str]) -> BrowserCount:
    bundle_id = find_running(browser, running)
    if bundle_id is None:
        return BrowserCount(browser.name, Status.NOT_RUNNING)
    try:
        if browser.method == "firefox":
            return _count_via_firefox(browser.name, browser.app_support)
        return _count_via_applescript(browser.name, bundle_id)
    except Exception as exc:  # noqa: BLE001 - one odd browser mustn't sink the rest
        return BrowserCount(browser.name, Status.ERROR,
                            detail=f"{type(exc).__name__}: {exc}")


def count_all(running: dict[str, str] | None = None) -> list[BrowserCount]:
    """Count tabs for every known browser that is currently running.

    Browsers are asked in parallel, so one that has stopped responding delays
    only itself.
    """
    if running is None:
        running = running_apps()
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda b: count_browser(b, running), BROWSERS))


def total_tabs(counts: list[BrowserCount]) -> int:
    """Sum over the browsers that answered. Check `ok` before calling it complete."""
    return sum(c.tabs for c in counts if c.ok)


if __name__ == "__main__":
    counts = count_all()
    active = [c for c in counts if c.running]
    if not active:
        print("No supported browsers are running.")
    for c in active:
        if c.ok:
            print(f"  {c.name:<26} {c.tabs}")
        else:
            print(f"  {c.name:<26} {c.status.value}: {c.detail}")
    print(f"\nTOTAL: {total_tabs(counts)} tab(s)")
