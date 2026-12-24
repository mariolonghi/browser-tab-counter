"""Tests for the self-updater's pure logic (not the network/mount I/O).

Run:  ./.venv/bin/python tests/test_selfupdate.py
"""

from __future__ import annotations

import os
import pathlib
import plistlib
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import selfupdate  # noqa: E402


def test_shell_quoting_is_injection_safe():
    # A path with spaces, quotes, and shell metacharacters must be safely quoted.
    nasty = "/Applications/Browser Tab Counter.app; rm -rf ~ '$(x)'"
    q = selfupdate._q(nasty)
    assert q.startswith("'") and q.endswith("'")
    # The only way a single quote appears inside is via the '\'' escape.
    inner = q[1:-1]
    assert "'" not in inner.replace("'\\''", "")


def test_verify_rejects_missing_app():
    try:
        selfupdate.verify_app(selfupdate.Path("/no/such/app.app"))
        raise AssertionError("should have rejected a non-existent app")
    except selfupdate.UpdateError:
        pass


def test_team_id_is_pinned():
    assert selfupdate.TEAM_ID == "ZWXAL8XA46"


def test_url_allowlist():
    ok = [
        "https://github.com/mariolonghi/browser-tab-counter/releases/download/v1/x.dmg",
        "https://objects.githubusercontent.com/anything",
        "https://release-assets.githubusercontent.com/x.dmg",
    ]
    bad = [
        "http://github.com/x.dmg",                    # not https
        "https://evil.example.com/x.dmg",             # wrong host
        "https://github.com.evil.example/x.dmg",      # host suffix trick
        "file:///tmp/x.dmg",                          # local file scheme
        "https://foogithubusercontent.com/x.dmg",     # missing dot boundary
    ]
    for url in ok:
        selfupdate._check_url(url)
    for url in bad:
        try:
            selfupdate._check_url(url)
            raise AssertionError(f"should have rejected {url}")
        except selfupdate.UpdateError:
            pass


def test_redirects_are_held_to_the_allowlist():
    h = selfupdate._CheckedRedirects()
    req = selfupdate.urllib.request.Request("https://github.com/x.dmg")
    for bad in ("http://github.com/x.dmg", "https://evil.example/x.dmg"):
        try:
            h.redirect_request(req, None, 302, "Found", {}, bad)
            raise AssertionError(f"followed a redirect to {bad}")
        except selfupdate.UpdateError:
            pass
    assert h.redirect_request(req, None, 302, "Found", {},
                              "https://release-assets.githubusercontent.com/x")


def _app_with_version(folder, version):
    contents = pathlib.Path(folder) / "X.app" / "Contents"
    contents.mkdir(parents=True)
    with (contents / "Info.plist").open("wb") as f:
        plistlib.dump({"CFBundleShortVersionString": version}, f)
    return contents.parent


def test_only_the_announced_newer_version_is_accepted():
    cases = [("99.0", "99.0", True),
             ("0.6.2", "0.6.2", False),        # a genuine but older release
             ("0.6.2", "99.0", False),         # older build behind a new tag
             (selfupdate.appinfo.VERSION, selfupdate.appinfo.VERSION, False)]
    for found, announced, ok in cases:
        with tempfile.TemporaryDirectory() as d:
            app = _app_with_version(d, found)
            try:
                selfupdate._check_version(app, announced)
                accepted = True
            except selfupdate.UpdateError:
                accepted = False
        assert accepted is ok, (found, announced)


def _run_swap(d, *, codesign_ok=True, incoming_ok=True):
    """Run the real helper script with macOS-only tools replaced by stand-ins."""
    d = pathlib.Path(d)
    bin_, work = d / "bin", d / "it's work"
    bin_.mkdir()
    (work / "new.app").mkdir(parents=True)
    (work / "new.app" / "v").write_text("new")
    target = d / "Apps" / "My App.app"
    target.mkdir(parents=True)
    (target / "v").write_text("old")
    tools = {"ditto": 'cp -R "$1" "$2"' if incoming_ok else "exit 1",
             "codesign": "exit 0" if codesign_ok else "exit 1",
             "xattr": "exit 0", "open": f'echo opened > "{d}/opened"'}
    for name, body in tools.items():
        (bin_ / name).write_text("#!/bin/bash\n" + body + "\n")
        (bin_ / name).chmod(0o755)
    orig = selfupdate.RESULT_PATH
    selfupdate.RESULT_PATH = d / "support" / "update-result"
    try:
        gone = subprocess.Popen(["true"])
        gone.wait()
        script = selfupdate._swap_script(work / "new.app", target, gone.pid, work)
        subprocess.run(["bash", "-c", script], check=True, timeout=30,
                       env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"})
        assert (d / "opened").exists() and not work.exists()
        leftovers = [p.name for p in target.parent.iterdir()]
        assert leftovers == ["My App.app"], leftovers
        outcome = selfupdate.take_result()
        assert selfupdate.take_result() is None        # reported once only
        return (target / "v").read_text(), outcome
    finally:
        selfupdate.RESULT_PATH = orig


def test_swap_replaces_the_app_or_leaves_it_alone():
    for kwargs, expected in [({}, ("new", True)),
                             ({"codesign_ok": False}, ("old", False)),
                             ({"incoming_ok": False}, ("old", False))]:
        with tempfile.TemporaryDirectory() as d:
            assert _run_swap(d, **kwargs) == expected, kwargs


if __name__ == "__main__":
    test_shell_quoting_is_injection_safe()
    test_verify_rejects_missing_app()
    test_team_id_is_pinned()
    test_url_allowlist()
    test_redirects_are_held_to_the_allowlist()
    test_only_the_announced_newer_version_is_accepted()
    test_swap_replaces_the_app_or_leaves_it_alone()
    print("all self-update tests passed")
