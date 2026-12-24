"""Check GitHub Releases to see whether a newer version is available.

Used by the About panel. Deliberately **user-initiated** (runs when About is
opened) rather than a silent background poll, so the app only contacts GitHub
when the user asks. It sends a plain GET to the public GitHub API — no user
data, no auth — and exposes only the usual IP/User-Agent of any HTTP request.

Standard library only (urllib + json); nothing extra to bundle.
"""

from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.request
from enum import Enum

from appinfo import GITHUB_REPO, RELEASES_PREFIX, RELEASES_URL, VERSION

# Use certifi's CA bundle so HTTPS verification works inside the frozen .app.
# (The system OpenSSL cert path is Homebrew-specific on the build machine and
# won't exist on a normal user's Mac, so we must bundle our own CA roots.)
try:
    import certifi
    _SSL_CONTEXT: ssl.SSLContext | None = ssl.create_default_context(cafile=certifi.where())
except Exception:  # noqa: BLE001 - fall back to system default if certifi is missing
    _SSL_CONTEXT = ssl.create_default_context()

_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
_OK_TTL = 600.0     # seconds — re-opening About won't re-hit the network
_ERROR_TTL = 5.0    # a failure isn't worth remembering; this absorbs a double click
_cache: dict = {"ts": 0.0, "result": None}


_VERSION_RE = re.compile(r"[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(.*)")


def version_key(tag: str | None) -> tuple[int, int, int, int]:
    """Sortable form of a version: 'v1.0' == '1.0.0', and a pre-release
    ('1.0-beta1') sorts before its final. Unparseable sorts lowest."""
    m = _VERSION_RE.fullmatch((tag or "").strip())
    if not m:
        return (0, 0, 0, 0)
    return (int(m[1]), int(m[2] or 0), int(m[3] or 0), 0 if m[4] else 1)


class State(Enum):
    CURRENT = "current"
    AVAILABLE = "available"
    OFFLINE = "offline"
    RATE_LIMITED = "rate_limited"
    FAILED = "failed"


_FAILURES = (State.OFFLINE, State.RATE_LIMITED, State.FAILED)


class UpdateStatus:
    """Outcome of one check: exactly one State, plus the release if we got one."""

    def __init__(self, state: State, latest: str = "", url: str = RELEASES_URL,
                 asset_url: str | None = None, detail: str = "") -> None:
        self.state = state
        self.latest = latest
        self.url = url
        self.asset_url = asset_url      # direct .dmg download URL (for self-update)
        self.detail = detail            # technical reason, for debugging

    @classmethod
    def from_release(cls, data: dict, current: str = VERSION) -> "UpdateStatus":
        latest = str(data.get("tag_name") or "").strip().lstrip("vV")
        if version_key(latest) == (0, 0, 0, 0):
            return cls(State.FAILED, detail=f"unexpected tag {latest!r}")
        # Only ever send the user to our own release pages, whatever the reply says.
        url = str(data.get("html_url") or "")
        if not url.startswith(RELEASES_PREFIX):
            url = RELEASES_URL
        dmg = next((a.get("browser_download_url") for a in data.get("assets") or []
                    if str(a.get("name", "")).lower().endswith(".dmg")), None)
        newer = version_key(latest) > version_key(current)
        return cls(State.AVAILABLE if newer else State.CURRENT, latest, url, dmg)

    @property
    def failed(self) -> bool:
        return self.state in _FAILURES

    @property
    def available(self) -> bool:
        return self.state is State.AVAILABLE

    def summary(self) -> str:
        """One-line status for the About panel."""
        from i18n import _
        if self.state is State.AVAILABLE:
            return _("⬆ Update available: v{latest} (you have v{current})").format(
                latest=self.latest, current=VERSION)
        if self.state is State.CURRENT:
            return _("✓ You're on the latest version (v{current})").format(
                current=VERSION)
        if self.state is State.OFFLINE:
            return _("Update check unavailable (offline?)")
        if self.state is State.RATE_LIMITED:
            return _("Update check unavailable (GitHub is busy, try again later)")
        return _("Update check failed")


def _fetch(timeout: float) -> UpdateStatus:
    req = urllib.request.Request(_API, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"BrowserTabCounter/{VERSION}",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CONTEXT) as resp:
            # Sanity cap (2 MB): a release JSON is a few KB; never slurp
            # an unexpectedly huge response into memory.
            return UpdateStatus.from_release(json.loads(resp.read(2 * 1024 * 1024)))
    except urllib.error.HTTPError as exc:
        state = State.RATE_LIMITED if exc.code in (403, 429) else State.FAILED
        return UpdateStatus(state, detail=f"HTTP {exc.code}")
    except urllib.error.URLError as exc:
        tls = isinstance(exc.reason, ssl.SSLError)
        return UpdateStatus(State.FAILED if tls else State.OFFLINE, detail=str(exc.reason))
    except OSError as exc:                  # includes timeouts while reading
        return UpdateStatus(State.OFFLINE, detail=f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 - an odd reply must not break About
        return UpdateStatus(State.FAILED, detail=f"{type(exc).__name__}: {exc}")


def cached() -> UpdateStatus | None:
    result = _cache["result"]
    if result is None:
        return None
    ttl = _ERROR_TTL if result.failed else _OK_TTL
    return result if time.monotonic() - _cache["ts"] < ttl else None


def check(timeout: float = 3.0, use_cache: bool = True) -> UpdateStatus:
    """Blocking; call it off the main thread."""
    if use_cache and (hit := cached()):
        return hit
    status = _fetch(timeout)
    _cache.update(ts=time.monotonic(), result=status)
    return status


if __name__ == "__main__":
    st = check(use_cache=False)
    print(st.state.value, "|", st.summary(), "|", st.url, "|", st.detail)
