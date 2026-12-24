"""Tests for the state logic: what the indicator shows, when the alert fires,
what survives on disk, and how update checks are remembered.

Run:  ./.venv/bin/python tests/test_state.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import time
import types
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import appinfo      # noqa: E402
import history      # noqa: E402
import login_item   # noqa: E402
import prefs        # noqa: E402
import state        # noqa: E402
import updates      # noqa: E402
from tabcount import BrowserCount, Status  # noqa: E402


def chrome(tabs=None, status=Status.OK):
    return BrowserCount("Chrome", status, tabs or 0)


def safari(tabs=None, status=Status.OK):
    return BrowserCount("Safari", status, tabs or 0)


# ---- indicator -------------------------------------------------------------

def test_unknown_is_never_shown_as_zero():
    snap = state.Tracker().snapshot
    assert snap([]).title(0) == "⧉ 0"                                  # nothing running
    assert snap([chrome(0)]).title(0) == "⧉ 0"                         # really zero
    assert snap([chrome(status=Status.NEEDS_PERMISSION)]).title(0) == "⧉ ?"
    assert snap([chrome(7), safari(status=Status.TIMEOUT)]).title(0) == "⧉ 7+"
    assert snap([chrome(7), safari(status=Status.NOT_RUNNING)]).title(0) == "⧉ 7"
    assert snap([chrome(150)]).title(100) == "⧉ ⚠️ 150"
    assert snap([chrome(100)]).title(100) == "⧉ 100"


def test_a_hiccup_does_not_renotify():
    """Issue #7: 150 tabs, one unanswered poll, 150 again -> one notification."""
    tracker, alert = state.Tracker(), state.ThresholdAlert()
    polls = [chrome(150), chrome(status=Status.TIMEOUT), chrome(150)]
    assert [alert.update(tracker.snapshot([c]), 100) for c in polls] == [True, False, False]


def test_alert_has_hysteresis_and_rearms():
    tracker, alert = state.Tracker(), state.ThresholdAlert()
    fired = [alert.update(tracker.snapshot([chrome(n)]), 100)
             for n in (100, 101, 100, 101, 96, 101, 95, 101)]
    assert fired == [False, True, False, False, False, False, False, True]
    # A limit of 1 can still re-arm.
    alert = state.ThresholdAlert()
    assert [alert.update(tracker.snapshot([chrome(n)]), 1) for n in (2, 0, 2)] \
        == [True, False, True]
    # Fired state carried over a relaunch.
    assert not state.ThresholdAlert(fired=True).update(tracker.snapshot([chrome(150)]), 100)


def test_a_permanently_failing_browser_does_not_block_the_rest():
    tracker = state.Tracker()
    counts = [chrome(5), safari(status=Status.ERROR)]
    settled = [tracker.snapshot(counts).settled for _ in range(5)]
    assert settled == [False, False, False, True, True]
    # A denied permission isn't a hiccup at all.
    assert state.Tracker().snapshot(
        [chrome(5), safari(status=Status.NEEDS_PERMISSION)]).settled


def test_nothing_readable_is_not_a_measurement():
    """It used to put a 0 in the history while the permission prompt was open."""
    tracker = state.Tracker()
    for status in (Status.NEEDS_PERMISSION, Status.ERROR):
        assert not any(tracker.snapshot([chrome(status=status)]).settled for _ in range(6))
    assert tracker.snapshot([]).settled and tracker.snapshot([chrome(0)]).settled


def test_an_unanswered_permission_prompt_is_not_a_slow_browser():
    tracker, slow = state.Tracker(), [chrome(status=Status.TIMEOUT)]
    assert tracker.clarify(slow)[0].status is Status.NEEDS_PERMISSION
    tracker.clarify([chrome(3)])
    assert tracker.clarify(slow)[0].status is Status.TIMEOUT


def test_polling_slows_down_when_nothing_changes():
    p = state.PollPacer(4)
    assert p.due(0)
    p.started(0); p.result(0, "a")
    assert not p.due(2) and p.due(4)
    p.started(100); p.result(100, "a")            # a minute without change
    assert not p.due(104) and p.due(110)
    p.result(110, "b")                            # moving again
    p.started(110)
    assert p.due(114)


# ---- prefs -----------------------------------------------------------------

class _Folder:
    """Point prefs + history at a scratch folder."""

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (prefs.APP_SUPPORT, prefs.PREFS_PATH, history.HISTORY_PATH)
        d = pathlib.Path(self.tmp.name) / "support"
        prefs.APP_SUPPORT, prefs.PREFS_PATH = d, d / "prefs.json"
        history.HISTORY_PATH = d / "history.csv"
        prefs._cache, history._rows = None, None
        history._last_sample = float("-inf")
        return d

    def __exit__(self, *exc):
        prefs.APP_SUPPORT, prefs.PREFS_PATH, history.HISTORY_PATH = self.saved
        prefs._cache = history._rows = None
        self.tmp.cleanup()


def test_damaged_prefs_fall_back_to_defaults():
    for text in ('{"threshold": "100"}', '{"threshold": null}', '{"threshold": -1}',
                 '{"threshold": true}', "[1, 2]", "", "{trunc", '"x"',
                 '{"poll_seconds": 0, "first_run_done": 1}', "[" * 100_000):
        with _Folder() as d:
            d.mkdir()
            prefs.PREFS_PATH.write_text(text)
            assert prefs.load() == prefs.DEFAULTS, text[:40]
    with _Folder() as d:
        d.mkdir()
        prefs.PREFS_PATH.write_text('{"threshold": 100, "poll_seconds": "x"}')
        assert prefs.get("threshold") == 100          # good keys survive bad ones


def test_prefs_survive_a_failed_write():
    with _Folder() as d:
        assert prefs.update("threshold", 5)
        assert json.loads(prefs.PREFS_PATH.read_text())["threshold"] == 5
        prefs.PREFS_PATH = d / "missing" / "prefs.json"
        assert prefs.update("threshold", 9) is False  # not saved…
        assert prefs.get("threshold") == 9            # …but in effect


# ---- history ---------------------------------------------------------------

_TRIM_AT = 86400 // history.SAMPLE_INTERVAL       # expired rows that trigger a trim


def test_history_round_trip_and_trim():
    with _Folder():
        old = datetime.now() - timedelta(days=8)
        for i in range(_TRIM_AT):
            history.record(i, old + timedelta(seconds=i))
        assert len(history._load()) == _TRIM_AT       # not yet: a day's worth first
        history.record(42)                            # triggers the trim
        history._rows = None                          # re-read from disk
        assert [v for _, v in history._load()] == [42]
        assert not history.HISTORY_PATH.with_suffix(".csv.tmp").exists()
        assert "42" in history.menu_summary()


def test_failed_trim_leaves_the_old_log_intact():
    with _Folder():
        old = datetime.now() - timedelta(days=8)
        for i in range(_TRIM_AT):
            history.record(i, old)
        before = history.HISTORY_PATH.read_bytes()
        real, history.os = history.os, types.SimpleNamespace(
            fsync=lambda fd: (_ for _ in ()).throw(OSError("disk full")))
        try:
            history.record(1)
            raise AssertionError("expected OSError")
        except OSError:
            pass
        finally:
            history.os = real
        assert history.HISTORY_PATH.read_bytes() == before


def test_failed_sample_is_retried():
    with _Folder():
        real, history.record = history.record, lambda total: (_ for _ in ()).throw(OSError())
        try:
            history.maybe_record(1)
        except OSError:
            pass
        history.record = real
        history.maybe_record(2)                       # no 5-minute wait
        history.maybe_record(3)                       # now throttled
        assert [v for _, v in history._load()] == [2]


# ---- login item (LaunchAgent fallback) ------------------------------------

def test_login_plist_must_point_at_this_app():
    import plistlib
    with tempfile.TemporaryDirectory() as d:
        real, login_item.PLIST_PATH = login_item.PLIST_PATH, pathlib.Path(d) / "x.plist"
        try:
            assert not login_item.is_enabled()
            login_item.enable()
            assert login_item.is_enabled()
            # What 0.x wrote when first opened from the disk image.
            login_item.PLIST_PATH.write_bytes(plistlib.dumps(
                {"ProgramArguments": ["/usr/bin/open", "/Volumes/X/X.app"]}))
            assert not login_item.is_enabled()
            login_item.PLIST_PATH.write_text("not a plist")
            assert not login_item.is_enabled()
            login_item.disable()
            assert not login_item.PLIST_PATH.exists()
        finally:
            login_item.PLIST_PATH = real


# ---- updates ---------------------------------------------------------------

def test_version_ordering():
    key = updates.version_key
    ordered = ["junk", "0.9.0", "v0.10.0", "0.11.0", "1.0-beta1", "v1.0", "1.0.1", "1.1", "10.0"]
    assert sorted(ordered, key=key) == ordered
    assert key("V1.0") == key("1.0.0")


def test_release_reply_is_not_trusted():
    parse = updates.UpdateStatus.from_release
    good = parse({"tag_name": "v99.0", "html_url": appinfo.RELEASES_PREFIX + "tag/v99.0",
                  "assets": [{"name": "A.dmg", "browser_download_url": "https://x"}]})
    assert good.available and good.asset_url == "https://x" and good.url.endswith("v99.0")
    evil = parse({"tag_name": "v99.0", "html_url": "https://evil.example/"})
    assert evil.url == appinfo.RELEASES_URL and evil.asset_url is None
    assert parse({"tag_name": "v0.1.0"}).state is updates.State.CURRENT
    assert parse({}).state is updates.State.FAILED


def test_failures_are_not_remembered():
    results = [updates.UpdateStatus(updates.State.OFFLINE),
               updates.UpdateStatus(updates.State.CURRENT, "1.0")]
    real, updates._fetch = updates._fetch, lambda timeout: results.pop(0)
    try:
        updates._cache.update(ts=0.0, result=None)
        assert updates.check().failed
        updates._cache["ts"] = time.monotonic() - 10     # ten seconds later
        assert not updates.check().failed                # asked again
        assert not updates.check().failed                # success is cached
    finally:
        updates._fetch = real
        updates._cache.update(ts=0.0, result=None)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("all state tests passed")
