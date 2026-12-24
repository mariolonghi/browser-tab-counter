"""Browser Tab Counter — a macOS menu-bar indicator.

Shows a single number near the clock: the total open tabs across all running
browsers. Click it for a per-browser breakdown, an About/troubleshoot panel, a
"re-request permissions" action, and a launch-at-login toggle.

Run:
    ./.venv/bin/python src/app.py

Requires the macOS *Automation* permission (user-granted, no admin) the first
time it queries each browser.

Threading rule: anything that can take time (asking browsers, the network, the
updater) runs in `_in_background`; all state and all UI belong to the main
thread. There are therefore no locks: `_polling` and `_busy` are only ever read
and written on the main thread.
"""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import rumps
from PyObjCTools import AppHelper

import appinfo
import history
import login_item
import notify
import permissions
import prefs
import selfupdate
import state
import tabexport
import updates
from i18n import _, format_date, ngettext
from tabcount import BROWSERS, Status, count_all, running_apps

# name -> counting method, for the About panel's permission summary.
_METHOD = {b.name: b.method for b in BROWSERS}


def _in_background(work, done) -> None:
    """Run work() on a thread, then done(result, error) on the main thread.

    `done` is delivered in the run loop's default mode, i.e. never while the menu
    or one of our dialogs is open: it may rebuild the menu or show a dialog.
    """
    def run():
        result, error = None, None
        try:
            result = work()
        except Exception as exc:  # noqa: BLE001 - reported by `done`
            error = exc
        AppHelper.callAfter(AppHelper.callLater, 0, done, result, error)

    threading.Thread(target=run, daemon=True).start()


def _activate() -> None:
    """Bring our dialogs to the front; a menu-bar app has no window to do it."""
    import AppKit
    app = AppKit.NSApplication.sharedApplication()
    if app.respondsToSelector_("activate"):       # macOS 14+
        app.activate()
    else:
        app.activateIgnoringOtherApps_(True)


def alert(title, message, **buttons) -> int:
    """1 = ok, 0 = cancel, -1 = other."""
    _activate()
    return rumps.alert(title=title, message=message, **buttons)


def _problem(status: Status) -> str:
    """Why a running browser has no number."""
    if status is Status.TIMEOUT:
        return _("not responding")
    if status is Status.NEEDS_PERMISSION:
        return _("permission?")
    return _("could not be read")


def build_about_text(counts, update_line: str | None = None) -> str:
    """Assemble the About/troubleshoot panel text from a list of BrowserCount."""
    inst = appinfo.install_date()
    inst_s = format_date(inst) if inst else "—"

    perm_lines = []
    for c in counts:
        if not c.running:
            continue
        if _METHOD.get(c.name) == "firefox":
            perm_lines.append(f"   • {c.name}: {_('session file (no prompt)')}")
        elif c.ok:
            perm_lines.append(f"   • {c.name}: {_('granted ✓')}")
        elif c.status is Status.NEEDS_PERMISSION:
            perm_lines.append(f"   • {c.name}: {_('needs permission ✗')}")
        else:
            perm_lines.append(f"   • {c.name}: {_problem(c.status)}")
    if not perm_lines:
        perm_lines = [f"   • {_('(no supported browsers running)')}"]

    version_block = _("Version {version}").format(version=appinfo.VERSION) + "\n"
    if update_line:
        version_block += f"{update_line}\n"

    return (
        version_block
        + f"{appinfo.BUNDLE_ID}\n"
        + _("Installed: {date}").format(date=inst_s) + "\n"
        + _("Polls every {n}s").format(n=prefs.get("poll_seconds")) + "\n"
        "\n"
        + _("Browser permissions (Automation):") + "\n"
        + "\n".join(perm_lines)
        + "\n\n"
        + _("Developer: Mario Longhi — mariolonghi.com")
    )


class TabCounterApp(rumps.App):
    def __init__(self) -> None:
        super().__init__(appinfo.APP_NAME, title="⧉ …", quit_button=None)
        self._counts = None           # last result; None = not counted yet
        self._polling = False         # a count is running in the background
        self._poll_again = False      # …and another was asked for meanwhile
        self._busy = None             # "about" | "export" | "update": one at a time
        self._rendered = None         # what the menu currently shows
        self._login_on = False
        self._tracker = state.Tracker()
        self._alert = state.ThresholdAlert(fired=prefs.get("alert_fired"))
        self._pacer = state.PollPacer(prefs.get("poll_seconds"))
        self._startup_login_item()
        self._render_menu()
        self.timer = rumps.Timer(self._tick, prefs.get("poll_seconds"))
        self.timer.start()            # first tick fires as soon as the app runs
        AppHelper.callLater(1, self._report_update_result)

    # ---- menu --------------------------------------------------------------

    def _menu_state(self) -> tuple:
        """Everything the menu depends on. Same state, same menu: no rebuild."""
        counts = (None if self._counts is None else
                  tuple(c for c in self._counts if c.running))
        return (counts, history.menu_summary(), prefs.get("threshold"),
                self._login_on, self._busy)

    def _render_menu(self) -> None:
        wanted = self._menu_state()
        if wanted == self._rendered:
            return
        counts, summary, threshold, login_on, busy = wanted
        self.menu.clear()
        if counts is None:
            self.menu.add(rumps.MenuItem(_("Counting…")))
        elif not counts:
            self.menu.add(rumps.MenuItem(_("No browsers running")))
        else:
            total = sum(c.tabs for c in counts if c.ok)
            self.menu.add(rumps.MenuItem(
                ngettext("{n} tab total", "{n} tabs total", total).format(n=total)))
            self.menu.add(rumps.separator)
            for c in counts:
                value = c.tabs if c.ok else f"— ({_problem(c.status)})"
                self.menu.add(rumps.MenuItem(f"{c.name}:  {value}"))

        # Tabs-over-time summary — click it to download the history CSV.
        self.menu.add(rumps.separator)
        self.menu.add(rumps.MenuItem(summary, callback=self.download_history))

        # An item without a callback is greyed out.
        self.menu.add(rumps.separator)
        self.menu.add(rumps.MenuItem(_("Refresh now"), callback=self.refresh))
        self.menu.add(rumps.MenuItem(
            _("Reading tabs…") if busy == "export" else _("Export open tabs…"),
            callback=None if busy else self.export_tabs))
        label = (_("Alert threshold: {n}").format(n=threshold) if threshold
                 else _("Alert threshold: off"))
        self.menu.add(rumps.MenuItem(label, callback=self.set_threshold))

        # Permissions submenu.
        perms = rumps.MenuItem(_("Permissions"))
        perms.add(rumps.MenuItem(_("Re-request browser permissions"),
                                 callback=self.rerequest_permissions))
        perms.add(rumps.MenuItem(_("Open Automation settings…"),
                                 callback=self.open_permission_settings))
        self.menu.add(perms)

        login = rumps.MenuItem(_("Launch at Login"), callback=self.toggle_login)
        login.state = 1 if login_on else 0
        self.menu.add(login)

        self.menu.add(rumps.separator)
        about = {"about": _("Checking for updates…"),
                 "update": _("Downloading and verifying the update…"),
                 }.get(busy, _("About {app}").format(app=appinfo.APP_NAME))
        self.menu.add(rumps.MenuItem(about, callback=None if busy else self.show_about))
        self.menu.add(rumps.MenuItem(
            _("Quit"), callback=None if busy == "update" else rumps.quit_application))
        self._rendered = wanted

    def _set_busy(self, what: str | None) -> None:
        self._busy = what
        self._render_title()
        self._render_menu()

    def _render_title(self) -> None:
        if self._busy == "update":
            self.title = "⧉ ↓"
        elif self._counts is not None:
            self.title = self._snapshot.title(prefs.get("threshold"))

    # ---- polling -----------------------------------------------------------

    def _tick(self, _timer) -> None:
        if self._pacer.due(time.monotonic()):
            self._poll()

    def refresh(self, _sender=None) -> None:
        """Count now, whatever the pace."""
        if self._polling:
            self._poll_again = True
        else:
            self._poll()

    def _poll(self) -> None:
        if self._polling:
            return
        self._polling = True
        self._pacer.started(time.monotonic())
        running = running_apps()
        _in_background(lambda: count_all(running), self._counted)

    def _counted(self, counts, error) -> None:
        self._polling = False
        if error is not None:             # unexpected: say so, don't show old numbers
            self._counts = None
            self.title = "⧉ ?"
        else:
            self._counts = counts = self._tracker.clarify(counts)
            self._pacer.result(time.monotonic(), counts)
            self._snapshot = snap = self._tracker.snapshot(counts)
            self._render_title()
            self._check_threshold(snap)
            if snap.settled:
                try:
                    history.maybe_record(snap.total)
                except OSError:
                    pass                  # retried on the next poll
        self._login_on = self._read_login()
        self._render_menu()
        if self._poll_again:
            self._poll_again = False
            self._poll()

    def _check_threshold(self, snap) -> None:
        threshold = prefs.get("threshold")
        notify_now = self._alert.update(snap, threshold)
        # Saved so a relaunch while over the limit doesn't notify again.
        if self._alert.fired != prefs.get("alert_fired"):
            prefs.update("alert_fired", self._alert.fired)
        if notify_now:
            notify.send(
                _("Over your {n}-tab limit").format(n=threshold),
                _("You have {n} tabs open.").format(n=snap.total))

    # ---- actions -----------------------------------------------------------

    @staticmethod
    def _read_login() -> bool:
        try:
            return login_item.is_enabled()
        except Exception:  # noqa: BLE001
            return False

    def _startup_login_item(self) -> None:
        """Default new installs to Launch at Login (once: turning it off sticks),
        and carry the setting over from older versions."""
        # Not from source, nor from the disk image or Downloads: whatever we
        # registered there would be gone tomorrow. Wait for a real install.
        if not appinfo.is_stable_install():
            self._login_on = self._read_login()
            return
        # An existing folder means an earlier run, even if prefs.json was lost;
        # don't turn back on something the user may have turned off.
        first_run = (not prefs.get("first_run_done")
                     and not history.HISTORY_PATH.exists())
        try:
            login_item.migrate()
            # Only once the choice is on record; if it can't be saved we'd be
            # overriding the user at every launch.
            if (prefs.update("first_run_done", True) and first_run
                    and not login_item.needs_approval()):
                login_item.enable()
        except Exception:  # noqa: BLE001 - best effort, never block startup
            pass
        self._login_on = self._read_login()

    def toggle_login(self, _sender) -> None:
        try:
            self._login_on = login_item.toggle()
            blocked = not self._login_on and login_item.needs_approval()
        except Exception as exc:  # noqa: BLE001 - surface, don't crash the menu bar
            alert(_("Launch at Login"),
                  _("Couldn't update setting:\n{error}").format(error=exc))
            return
        self._render_menu()
        if blocked and alert(
                _("Launch at Login"),
                _("This is switched off in System Settings › General › Login "
                  "Items. Turn it on there."),
                ok=_("Open Settings"), cancel=_("Cancel")) == 1:
            login_item.open_settings()

    def rerequest_permissions(self, _sender) -> None:
        ok, msg = permissions.reset_automation()
        # Forget who answered before: from now on a browser that keeps us waiting
        # is one whose prompt is still open, not one that hangs.
        self._tracker = state.Tracker()
        # Bring the app forward so macOS is willing to present the Automation
        # prompt (background agents are otherwise sometimes denied silently).
        _activate()
        # Firing a count now triggers fresh Automation prompts for running browsers.
        self.refresh()
        if ok:
            body = _(
                "Cleared the previous Automation choices.\n\n"
                "macOS will now ask again the next time each browser is "
                "checked — click Allow on those prompts.\n\n"
                "If nothing appears, use “Open Automation settings…” and enable "
                "each browser under “{app}”."
            ).format(app=appinfo.APP_NAME)
        else:
            body = (
                _("Couldn't reset the permissions automatically")
                + (f":\n{msg}\n\n" if msg else ".\n\n")
                + _("Open Automation settings and enable each browser under "
                    "“{app}”.").format(app=appinfo.APP_NAME)
            )
        result = alert(
            title=_("Re-request Browser Permissions"),
            message=body,
            ok=_("OK"),
            other=_("Open Automation settings…"),
        )
        if result == -1:
            permissions.open_automation_settings()

    def open_permission_settings(self, _sender) -> None:
        permissions.open_automation_settings()

    def set_threshold(self, _sender) -> None:
        window = rumps.Window(
            message=_("Show ⚠️ and notify once when the total goes above this "
                      "many tabs.\nEnter 0 to turn the alert off."),
            title=_("Alert Threshold"),
            default_text=str(prefs.get("threshold")),
            ok=_("Save"),
            cancel=_("Cancel"),
            dimensions=(120, 22),
        )
        _activate()
        response = window.run()
        if not response.clicked:
            return
        try:
            value = max(0, int(response.text.strip()))
        except ValueError:
            alert(_("Alert Threshold"),
                  _("Please enter a whole number (0 turns the alert off)."))
            return
        prefs.update("threshold", value)
        self._alert.fired = False         # new limit: it may fire again
        self._render_title()
        self._render_menu()
        if value:
            # Ask macOS now, while the user is here to answer, and be honest if
            # the notification half of the feature isn't going to work.
            notify.request(lambda allowed: allowed or AppHelper.callAfter(
                AppHelper.callLater, 0, self._warn_no_notifications))
        self.refresh()

    def _warn_no_notifications(self) -> None:
        alert(_("Alert Threshold"),
              _("Notifications are off for this app, so only the ⚠️ in the menu "
                "bar will show. You can allow them in System Settings › "
                "Notifications."))

    def download_history(self, _sender) -> None:
        """Save a copy of the tab-count history CSV wherever the user chooses."""
        if not history.HISTORY_PATH.exists():
            alert(_("Tab History"),
                        _("No history recorded yet — it starts filling in within "
                          "a few minutes of running."))
            return
        default_name = f"{appinfo.APP_NAME} - {_('tab history')} - {datetime.now():%Y-%m-%d}.csv"
        path = self._ask_save_path(default_name, title=_("Save Tab History"))
        if not path:
            return
        try:
            shutil.copyfile(history.HISTORY_PATH, path)
            os.chmod(path, 0o600)
        except OSError as exc:
            alert(_("Tab History"),
                        _("Couldn't save the file:\n{error}").format(error=exc))
            return
        subprocess.run(["open", "-R", path], capture_output=True)  # reveal in Finder

    def export_tabs(self, _sender) -> None:
        """Gather every open tab right now, then ask where to save it."""
        if self._busy:
            return
        self._set_busy("export")
        self.refresh()                    # keep the number in step with the export
        running = running_apps()
        _in_background(lambda: tabexport.gather_all(running), self._gathered)

    def _gathered(self, snapshot, error) -> None:
        try:
            self._save_export(snapshot, error)
        finally:
            self._set_busy(None)

    def _save_export(self, snapshot, error) -> None:
        if error is not None:
            alert(_("Export Open Tabs"),
                  _("Couldn't read the open tabs:\n{error}").format(error=error))
            return
        rows = snapshot.rows
        if not rows:
            alert(_("Export Open Tabs"),
                  _("No open tabs found in the running browsers."))
            return

        # Let the user pick a format. ok = CSV, other = HTML, cancel = abort.
        choice = alert(
            _("Export Open Tabs"),
            ngettext(
                "{n} open tab found.\n\nChoose a format:\n\n"
                "• Spreadsheet (CSV) — open in Numbers, Excel, anything.\n"
                "• Web page (HTML) — a sortable table with clickable links, "
                "viewable in any browser.",
                "{n} open tabs found.\n\nChoose a format:\n\n"
                "• Spreadsheet (CSV) — open in Numbers, Excel, anything.\n"
                "• Web page (HTML) — a sortable table with clickable links, "
                "viewable in any browser.",
                len(rows)).format(n=len(rows)),
            ok=_("Spreadsheet (CSV)"),
            cancel=_("Cancel"),
            other=_("Web page (HTML)"),
        )
        if choice == 0:                       # cancelled
            return
        as_html = (choice == -1)
        ext = "html" if as_html else "csv"

        default_name = (f"{appinfo.APP_NAME} - {_('open tabs')} - "
                        f"{snapshot.captured:%Y-%m-%d-%H%M%S}.{ext}")
        path = self._ask_save_path(default_name, title=_("Export Open Tabs"))
        if not path:
            return
        try:
            if as_html:
                tabexport.write_html(rows, path, snapshot.captured)
            else:
                tabexport.write_csv(rows, path)
        except OSError as exc:
            alert(_("Export Open Tabs"),
                  _("Couldn't write the file:\n{error}").format(error=exc))
            return
        subprocess.run(["open", "-R", path], capture_output=True)  # reveal in Finder

    def _ask_save_path(self, default_name: str,
                       title: str = "Save") -> str | None:
        """A native Save panel; falls back to ~/Downloads if it can't be shown."""
        try:
            import AppKit
            _activate()
            panel = AppKit.NSSavePanel.savePanel()
            panel.setNameFieldStringValue_(default_name)
            panel.setTitle_(title)
            if panel.runModal() == 1:            # NSModalResponseOK
                return panel.URL().path()
            return None                          # user cancelled
        except Exception:  # noqa: BLE001 - AppKit unavailable / panel failed
            return str(Path.home() / "Downloads" / default_name)

    # ---- about + updates ---------------------------------------------------

    def show_about(self, _sender) -> None:
        if self._busy:
            return
        self._set_busy("about")
        _in_background(updates.check, self._update_checked)

    def _update_checked(self, status, error) -> None:
        self._set_busy(None)
        if error is not None:
            status = updates.UpdateStatus(updates.State.FAILED, detail=str(error))
        body = build_about_text(self._counts or [], update_line=status.summary())
        website = {"other": _("Visit mariolonghi.com")}

        if status.failed:
            result = alert(appinfo.APP_NAME, body, ok=_("OK"),
                           cancel=_("Check again"), **website)
            if result == 0:
                self.show_about(None)
        elif not status.available:
            result = alert(appinfo.APP_NAME, body, ok=_("OK"), **website)
        elif selfupdate.can_self_update()[0] and status.asset_url:
            result = alert(
                appinfo.APP_NAME, body,
                ok=_("Update now to v{latest}").format(latest=status.latest),
                cancel=_("Later"), other=_("Release notes"))
            if result == 1:
                self._start_update(status)
            elif result == -1:
                permissions.open_website(status.url)
            return
        else:
            # Running from source, or a read-only install: open the page.
            result = alert(appinfo.APP_NAME, body, ok=_("Download update"),
                           cancel=_("Close"), **website)
            if result == 1:
                permissions.open_website(status.url)
        if result == -1:
            permissions.open_website(appinfo.WEBSITE)

    def _start_update(self, status) -> None:
        """Download + verify + stage the new version, then quit so the helper can
        swap the bundle and relaunch us."""
        self._set_busy("update")
        _in_background(
            lambda: selfupdate.perform_update(status.asset_url, status.latest),
            lambda _result, error: self._update_staged(status, error))

    def _update_staged(self, status, error) -> None:
        if error is None:
            rumps.quit_application()      # the helper is waiting for this
            return
        self._set_busy(None)
        if alert(_("Update"),
                 _("Couldn't update automatically:\n{error}").format(error=error),
                 ok=_("Open download page"), cancel=_("Cancel")) == 1:
            permissions.open_website(status.url)

    def _report_update_result(self) -> None:
        """First launch after a self-update: say how it went."""
        updated = selfupdate.take_result()
        if updated:
            notify.send(appinfo.APP_NAME,
                        _("Updated to v{version}").format(version=appinfo.VERSION))
        elif updated is False:
            if alert(_("Update"),
                     _("The update couldn't be installed. You still have "
                       "v{version}.").format(version=appinfo.VERSION),
                     ok=_("Open download page"), cancel=_("Cancel")) == 1:
                permissions.open_website(appinfo.RELEASES_URL)


def _claim_single_instance() -> bool:
    """False if another copy is running: two would fight over prefs and history,
    and show two numbers. The lock vanishes with the process, however it ends."""
    global _instance_lock
    try:
        prefs.ensure_dir()
        _instance_lock = open(prefs.APP_SUPPORT / ".lock", "w")
    except OSError:
        return True               # can't tell; better to run than not
    try:
        fcntl.flock(_instance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    except OSError:
        return True


if __name__ == "__main__":
    if _claim_single_instance():
        TabCounterApp().run()
