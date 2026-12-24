"""Launch-at-login, without admin rights.

* **macOS 13+ (installed app):** `SMAppService`, the system's own login-item
  service. It follows the app when it moves, and its status is what System
  Settings › General › Login Items shows, so our checkmark can't disagree.
* **Older macOS, or running from source:** a per-user LaunchAgent plist. Writing
  it is enough for the next login; we don't `launchctl load` it, since that
  would start a second copy right away.

Versions before 1.0 always used the plist, with the app's path baked in. It went
stale when the app moved or was first opened from the disk image (issue #9);
`migrate()` replaces it.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

import appinfo
from appinfo import BUNDLE_ID

PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{BUNDLE_ID}.plist"

# SMAppServiceStatus
_ENABLED = 1
_REQUIRES_APPROVAL = 2


class LoginItemError(Exception):
    pass


def _service():
    """The SMAppService for this app, or None where it doesn't apply."""
    if not appinfo.is_frozen():
        return None
    try:
        from ServiceManagement import SMAppService
        return SMAppService.mainAppService()
    except Exception:  # noqa: BLE001 - macOS 11/12
        return None


# --------------------------------------------------------------------------
# LaunchAgent (fallback)
# --------------------------------------------------------------------------

def _program_arguments() -> list[str]:
    if appinfo.is_frozen():
        # By identifier, resolved at login: survives moving or renaming the app.
        return ["/usr/bin/open", "-b", BUNDLE_ID]
    return [sys.executable, str(Path(__file__).resolve().parent / "app.py")]


def _plist_enabled() -> bool:
    """True only if the plist exists AND would start this very app."""
    try:
        with PLIST_PATH.open("rb") as f:
            return plistlib.load(f).get("ProgramArguments") == _program_arguments()
    except Exception:  # noqa: BLE001 - missing, unreadable or malformed
        return False


def _write_plist() -> None:
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    with PLIST_PATH.open("wb") as f:
        plistlib.dump({
            "Label": BUNDLE_ID,
            "ProgramArguments": _program_arguments(),
            "RunAtLoad": True,
            "ProcessType": "Interactive",
        }, f)


def _remove_plist() -> None:
    if not PLIST_PATH.exists():
        return
    if appinfo.is_frozen():
        # Deregister it if launchd has it loaded. Safe while we're running: it
        # only ever started us through `open`, so we aren't its child. (From
        # source we would be, and this would stop us, hence the condition.)
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{BUNDLE_ID}"],
                       capture_output=True, timeout=10)
    PLIST_PATH.unlink(missing_ok=True)


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def is_enabled() -> bool:
    service = _service()
    return service.status() == _ENABLED if service else _plist_enabled()


def needs_approval() -> bool:
    """Registered, but switched off by the user in System Settings."""
    service = _service()
    return bool(service) and service.status() == _REQUIRES_APPROVAL


def enable() -> None:
    service = _service()
    if service is None:
        _write_plist()
        return
    ok, error = service.registerAndReturnError_(None)
    if not ok and service.status() != _REQUIRES_APPROVAL:
        raise LoginItemError(error.localizedDescription() if error else "unknown error")
    _remove_plist()


def disable() -> None:
    service = _service()
    if service is not None and service.status() in (_ENABLED, _REQUIRES_APPROVAL):
        ok, error = service.unregisterAndReturnError_(None)
        if not ok:
            raise LoginItemError(
                error.localizedDescription() if error else "unknown error")
    _remove_plist()


def toggle() -> bool:
    """Flip the state; return the new enabled value."""
    if is_enabled():
        disable()
    else:
        enable()
    return is_enabled()


def migrate() -> None:
    """Carry the user's choice over from a pre-1.0 plist: its presence means they
    had this on, whatever path is inside. No plist means nothing to do."""
    if (appinfo.is_stable_install() and PLIST_PATH.exists()
            and (_service() is not None or not _plist_enabled())):
        enable()


def open_settings() -> None:
    service = _service()
    if service is not None:
        type(service).openSystemSettingsLoginItems()


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action in ("enable", "disable", "toggle"):
        {"enable": enable, "disable": disable, "toggle": toggle}[action]()
    print(f"launch-at-login: {'ON' if is_enabled() else 'OFF'}")
