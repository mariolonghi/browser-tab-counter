"""Counts and exports from real browsers, including while tabs come and go.

    BTC_LIVE=1 ./.venv/bin/python tests/macos_browsers.py

Run it by hand, on a Mac where you don't mind it: it starts Chrome and Safari,
opens and closes tabs in them, and quits them. macOS will ask whether the
terminal may control each one, which is also why CI can't run this.
"""

from __future__ import annotations

import faulthandler
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import tabcount as t     # noqa: E402
import tabexport as x    # noqa: E402

TABS = 40


def browser(name):
    return next(b for b in t.BROWSERS if b.name == name)


def tell(b, body, timeout=20):
    ok, out = t._osascript(t.guarded(b.bundle_ids[0], body), timeout=timeout)
    assert ok, out
    return out


def wait_for(what, condition, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(1)
    raise AssertionError(f"timed out: {what}")


def running(b):
    # NSWorkspace only learns about launches and quits while a run loop turns;
    # the app always has one, this script doesn't.
    from Foundation import NSDate, NSRunLoop
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.2))
    return t.find_running(b, t.running_apps()) is not None


def count(b):
    return t.count_browser(b, {b.bundle_ids[0]: b.name})


def page(folder, name):
    path = os.path.join(folder, f"{name}.html")
    with open(path, "w") as f:
        f.write(f"<title>{name}</title>")
    return "file://" + path


def mispaired(rows):
    """Titles equal the file name, so any row where they differ got mixed up."""
    return [r for r in rows if re.fullmatch(r"[TN]\d+", r.title)
            and f"/{r.title}.html" not in r.url]


def exercise(name, gather, make_tab, folder):
    b = browser(name)
    # A closed browser must stay closed.
    assert not running(b)
    assert count(b).status is t.Status.NOT_RUNNING
    time.sleep(2)
    assert not running(b), f"counting launched {name}"

    print(f"{name}: stays closed when counted")
    # Not waiting for `open`: it only returns once the app has finished launching,
    # which a browser showing its welcome screen never does.
    first = page(folder, "T0")
    if name == "Safari":
        subprocess.Popen(["open", "-a", name, first])
    else:
        subprocess.Popen(["open", "-a", name, "--args", "--no-first-run",
                          "--no-default-browser-check",
                          f"--user-data-dir={folder}/profile", first])
    wait_for(f"{name} to start", lambda: running(b))
    wait_for(f"{name} to answer", lambda: count(b).tabs >= 1)
    print(f"{name}: answers")
    for i in range(1, TABS):
        tell(b, make_tab.format(url=page(folder, f"T{i}")))
    time.sleep(3)
    counted = count(b)
    rows = gather(b, b.bundle_ids[0])
    assert counted.ok and counted.tabs == len(rows) >= TABS, (counted, len(rows))
    assert not mispaired(rows)
    assert sum(r.title.startswith("T") for r in rows) >= TABS - 1, rows[:3]
    print(f"{name}: {counted.tabs} tabs, counted and exported alike")

    # Tabs coming and going while we read: right, or refused — never mixed up.
    stop, changes = threading.Event(), []

    def churn():
        while not stop.is_set():
            url = page(folder, f"N{len(changes)}")
            t._osascript(t.guarded(
                b.bundle_ids[0],
                "close tab 3 of window 1\n" + make_tab.format(url=url)))
            changes.append(url)

    thread = threading.Thread(target=churn, daemon=True)
    thread.start()
    results = {"read": 0, "refused": 0}
    try:
        for _ in range(8):
            began = time.monotonic()
            try:
                bad = mispaired(gather(b, b.bundle_ids[0]))
                assert not bad, bad[:3]
                results["read"] += 1
            except x.ExportError as exc:
                results["refused"] += 1
                print(f"  refused after {time.monotonic() - began:.1f}s: {exc}")
    finally:
        stop.set()
        thread.join()
    print(f"{name}: while {len(changes)} tabs changed: {results}, none mixed up")
    tell(b, "quit")


if __name__ == "__main__":
    if not os.environ.get("BTC_LIVE"):
        sys.exit("This opens and closes tabs in your browsers; set BTC_LIVE=1 if you mean it.")
    sys.stdout.reconfigure(line_buffering=True)
    faulthandler.dump_traceback_later(240, exit=True)     # say where, if it hangs
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        exercise("Google Chrome", x._chromium_gather,
                 'make new tab at end of tabs of window 1 with properties {{URL:"{url}"}}', d)
        exercise("Safari", x._safari_gather,
                 'tell window 1 to make new tab with properties {{URL:"{url}"}}', d)
