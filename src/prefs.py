"""Tiny local preferences store.

A single JSON file under the app's Application Support directory. No cloud, no
telemetry — just user-owned settings on disk. Shared by the threshold alert and
the tabs-over-time history (which keeps its data alongside).

The file is read once and validated; after that memory is the source of truth
and every change is written through. A damaged file or a full disk can therefore
cost persistence, but never crash the app (issue #8).
"""

from __future__ import annotations

import json
from pathlib import Path

APP_SUPPORT = Path.home() / "Library" / "Application Support" / "BrowserTabCounter"
PREFS_PATH = APP_SUPPORT / "prefs.json"

DEFAULTS: dict = {
    "threshold": 0,           # alert when total > threshold; 0 = off
    "alert_fired": False,     # already notified for the current crossing
    "poll_seconds": 4,        # base poll interval (edit prefs.json to change it)
    "first_run_done": False,  # first launch enables Launch-at-Login by default
}


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


_VALID = {
    "threshold": lambda v: _is_int(v) and v >= 0,
    "alert_fired": lambda v: isinstance(v, bool),
    "poll_seconds": lambda v: _is_int(v) and 2 <= v <= 300,
    "first_run_done": lambda v: isinstance(v, bool),
}

_cache: dict | None = None


def _coerce(data) -> dict:
    """Known keys with sane values; anything else falls back to its default."""
    out = dict(DEFAULTS)
    if isinstance(data, dict):
        out.update({k: data[k] for k, ok in _VALID.items()
                    if k in data and ok(data[k])})
    return out


def ensure_dir() -> None:
    APP_SUPPORT.mkdir(parents=True, exist_ok=True)


def load(reload: bool = False) -> dict:
    global _cache
    if _cache is None or reload:
        try:
            raw = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            raw = {}
        _cache = _coerce(raw)
    return dict(_cache)


def get(key: str):
    return load()[key]


def update(key: str, value) -> bool:
    """Set a value. True if it was also saved; False if only kept in memory."""
    global _cache
    _cache = _coerce({**load(), key: value})
    # Atomic write (temp file + rename): a crash mid-write can never leave a
    # truncated/corrupt prefs.json behind.
    tmp = PREFS_PATH.with_suffix(".json.tmp")
    try:
        ensure_dir()
        tmp.write_text(json.dumps(_cache, indent=2), encoding="utf-8")
        tmp.replace(PREFS_PATH)
        return True
    except OSError:
        return False


if __name__ == "__main__":
    print("prefs path:", PREFS_PATH)
    print("current:", load())
