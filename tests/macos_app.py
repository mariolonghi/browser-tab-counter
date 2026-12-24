"""Drives the real menu-bar app through its states, in a real run loop.

Run:  ./.venv/bin/python tests/macos_app.py      (macOS with a login session)

Browsers, network and dialogs are stand-ins, and settings go to a scratch home
folder, so it neither needs permissions nor touches your own installation. Not
named test_*: the other suites also run on Linux, where there is no AppKit.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import traceback

_home = tempfile.TemporaryDirectory()
os.environ["HOME"] = _home.name             # before anything reads Path.home()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import rumps                                # noqa: E402
from PyObjCTools import AppHelper           # noqa: E402

import app as btc                           # noqa: E402
import notify                               # noqa: E402
import prefs                                # noqa: E402
import tabexport                            # noqa: E402
import updates                              # noqa: E402
from tabcount import BrowserCount, Status   # noqa: E402

assert str(prefs.APP_SUPPORT).startswith(_home.name)

TITLES = {"about": btc._("About {app}").format(app=btc.appinfo.APP_NAME),
          "export": btc._("Export open tabs…")}


class World:
    """What the stand-ins answer, and what they were asked."""
    counts = [BrowserCount("Chrome", Status.OK, 7)]
    delay = 0.0
    calls = running = most_at_once = 0
    alerts: list = []
    answers: list = []
    notifications: list = []
    status = updates.UpdateStatus(updates.State.CURRENT, "1.0")


def fake_count(_running):
    assert threading.current_thread() is not threading.main_thread()
    World.calls += 1
    World.running += 1
    World.most_at_once = max(World.most_at_once, World.running)
    time.sleep(World.delay)
    World.running -= 1
    return list(World.counts)


def fake_alert(title=None, message="", **buttons):
    assert threading.current_thread() is threading.main_thread()
    World.alerts.append(message)
    return World.answers.pop(0) if World.answers else 1


def fake_check():
    assert threading.current_thread() is not threading.main_thread()
    time.sleep(0.5)
    return World.status


def failing_update(url, version):
    time.sleep(0.5)
    raise btc.selfupdate.UpdateError("no luck")


btc.count_all, rumps.alert, updates.check = fake_count, fake_alert, fake_check
btc.selfupdate.can_self_update = lambda: (True, "")
btc.selfupdate.perform_update = failing_update
btc.permissions.open_website = lambda *a: None
notify.send = lambda title, body: World.notifications.append(body)
prefs.update("poll_seconds", 2)
prefs.update("threshold", 100)


def scenario(app):
    """Yields conditions; the driver resumes once each one holds."""
    assert app.title == "⧉ …" and btc._("Counting…") in app.menu
    yield lambda: app.title == "⧉ 7"
    assert "Chrome:  7" in app.menu

    # A browser that hangs: the number says so, the UI stays alive, polls don't
    # pile up, and an impatient "Refresh now" is remembered.
    World.counts, World.delay = [BrowserCount("Chrome", Status.TIMEOUT)], 2.0
    app.refresh()
    app.refresh()
    app.refresh()
    before = World.calls
    yield lambda: app.title == "⧉ ?"
    World.delay = 0.0
    yield lambda: World.calls >= before + 1 and not app._polling
    assert World.most_at_once == 1, World.most_at_once

    # Over the limit, one hiccup, over the limit: a single notification.
    for counts in ([BrowserCount("Chrome", Status.OK, 150)],
                   [BrowserCount("Chrome", Status.ERROR)],
                   [BrowserCount("Chrome", Status.OK, 150)]):
        World.counts = counts
        done = World.calls
        app.refresh()
        yield lambda: World.calls > done and not app._polling
    assert app.title == "⧉ ⚠️ 150"
    assert len(World.notifications) == 1, World.notifications
    assert prefs.load(reload=True)["alert_fired"] is True

    # About: checks in the background, and can't be opened twice.
    app.show_about(None)
    app.show_about(None)
    assert app._busy == "about" and btc._("Checking for updates…") in app.menu
    yield lambda: app._busy is None
    assert len(World.alerts) == 1 and TITLES["about"] in app.menu

    # An update that fails says so, and the app carries on.
    World.status = updates.UpdateStatus(updates.State.AVAILABLE, "99.0",
                                        asset_url="https://github.com/x.dmg")
    World.alerts, World.answers = [], [1, 0]
    app.show_about(None)
    yield lambda: app._busy == "update"
    assert app.title == "⧉ ↓"
    yield lambda: app._busy is None
    assert "no luck" in World.alerts[-1] and app.title == "⧉ ⚠️ 150"

    # An export that fails says so too, and leaves the menu usable.
    def boom(_running):
        raise tabexport.ExportError("Chrome: nope")
    tabexport.gather_all = boom
    app.export_tabs(None)
    assert app._busy == "export" and btc._("Reading tabs…") in app.menu
    yield lambda: app._busy is None
    assert "nope" in World.alerts[-1] and TITLES["export"] in app.menu


def drive(app):
    steps, state = scenario(app), {"until": None, "deadline": 0.0, "beat": None, "gap": 0.0}

    def finish(code):
        print("menu-bar app scenario passed" if code == 0 else "FAILED")
        sys.stdout.flush()
        os._exit(code)

    def beat():
        now = time.monotonic()
        # From the first count on: AppKit's own launch isn't ours to time.
        if state["beat"] is not None and World.calls:
            state["gap"] = max(state["gap"], now - state["beat"])
        state["beat"] = now
        try:
            if state["until"] is None or state["until"]():
                state["until"] = next(steps)
                state["deadline"] = now + 15
            elif now > state["deadline"]:
                raise AssertionError(f"stuck; title is {app.title!r}")
        except StopIteration:
            print(f"longest main-thread stall: {state['gap'] * 1000:.0f} ms")
            return finish(0 if state["gap"] < 1.5 else 1)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return finish(1)
        AppHelper.callLater(0.05, beat)

    AppHelper.callLater(0, beat)


if __name__ == "__main__":
    the_app = btc.TabCounterApp()
    drive(the_app)
    the_app.run()
