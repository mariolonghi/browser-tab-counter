"""Regression tests for Firefox tab counting.

Focus on the accuracy cases that bit us on multi-window / multi-profile setups.
Run with:  ./.venv/bin/python -m pytest test_firefox_counting.py   (or just run it)
No third-party deps required — plain asserts, runnable directly.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile

# App modules live in ../src.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import tabcount as t  # noqa: E402


def test_sum_across_multiple_windows():
    data = {"windows": [
        {"tabs": [{}, {}, {}, {}]},   # 4 tabs
        {"tabs": [{}, {}]},           # 2 tabs
    ]}
    assert t._count_session_tabs(data) == 6


def test_empty_and_missing_windows():
    assert t._count_session_tabs({"windows": []}) == 0
    assert t._count_session_tabs({}) == 0
    # A window with no "tabs" key contributes 0, not a crash.
    assert t._count_session_tabs({"windows": [{}, {"tabs": [{}]}]}) == 1


def test_closed_windows_not_counted():
    # Tabs of already-closed windows must not be included.
    data = {
        "windows": [{"tabs": [{}, {}]}],
        "_closedWindows": [{"tabs": [{}, {}, {}]}],
    }
    assert t._count_session_tabs(data) == 2


def _mozlz4(data: dict) -> bytes:
    """A valid mozLz4 file holding `data` as one run of literals."""
    raw = json.dumps(data).encode()
    n, header = len(raw), b"mozLz40\0" + len(raw).to_bytes(4, "little")
    if n < 15:
        return header + bytes([n << 4]) + raw
    rest, ext = n - 15, b""
    while rest >= 255:
        ext, rest = ext + b"\xff", rest - 255
    return header + b"\xf0" + ext + bytes([rest]) + raw


def _profile(root, name, tabs):
    backups = pathlib.Path(root) / name / "sessionstore-backups"
    backups.mkdir(parents=True)
    (backups / "recovery.jsonlz4").write_bytes(
        _mozlz4({"windows": [{"tabs": [{}] * tabs}]}))
    return backups.parent


def _with(replacements, fn):
    saved = {k: getattr(t, k) for k in replacements}
    for k, v in replacements.items():
        setattr(t, k, v)
    try:
        return fn()
    finally:
        for k, v in saved.items():
            setattr(t, k, v)


def test_only_open_profiles_are_summed():
    with tempfile.TemporaryDirectory() as d:
        a, b, closed = (_profile(d, n, k) for n, k in (("a", 3), ("b", 1), ("c", 50)))
        got = _with({"_firefox_profile_dirs": lambda app: [a, b, closed],
                     "_profile_is_open": lambda p: p in (a, b)},
                    lambda: t._count_via_firefox("Firefox", "Firefox"))
        assert (got.status, got.tabs) == (t.Status.OK, 4)


def test_unreadable_open_profile_is_an_error_not_zero():
    with tempfile.TemporaryDirectory() as d:
        a = _profile(d, "a", 3)
        (a / "sessionstore-backups" / "recovery.jsonlz4").write_bytes(b"junk")
        got = _with({"_firefox_profile_dirs": lambda app: [a],
                     "_profile_is_open": lambda p: True},
                    lambda: t._count_via_firefox("Firefox", "Firefox"))
        assert got.status is t.Status.ERROR


def test_session_is_decoded_again_only_when_it_changes():
    with tempfile.TemporaryDirectory() as d:
        p = _profile(d, "a", 3)
        calls = []
        real = t._read_firefox_session
        spy = {"_read_firefox_session": lambda q: calls.append(q) or real(q)}
        assert _with(spy, lambda: (t._count_profile(p), t._count_profile(p))) == (3, 3)
        assert len(calls) == 1
        f = p / "sessionstore-backups" / "recovery.jsonlz4"
        f.write_bytes(_mozlz4({"windows": [{"tabs": [{}] * 5}]}))
        assert t._count_profile(p) == 5


def test_a_leftover_lock_file_does_not_mean_open():
    """Firefox leaves .parentlock behind when it quits; only a held lock counts."""
    if sys.platform != "darwin":
        return                                   # struct flock differs elsewhere
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d)
        assert not t._profile_is_open(p)
        lock = p / ".parentlock"
        lock.touch()
        assert not t._profile_is_open(p)
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import fcntl,sys; f=open(sys.argv[1],'r+');"
             "fcntl.lockf(f,fcntl.LOCK_EX); print('held',flush=True); sys.stdin.read()",
             str(lock)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            holder.stdout.readline()
            assert t._profile_is_open(p)
        finally:
            holder.communicate()
        assert not t._profile_is_open(p)


def test_lz4_matches_and_limits():
    # literal "abc", then a match of 7 at offset 3 (overlapping), then "Z"
    assert t._lz4_decompress_block(b"\x33abc\x03\x00\x10Z", 11) == b"abcabcabcaZ"
    # literal "abcdefgh", then a match of 4 at offset 8 (not overlapping)
    assert t._lz4_decompress_block(b"\x80abcdefgh\x08\x00\x10Z", 13) == b"abcdefghabcdZ"
    bomb = b"\x1fa\x01\x00" + b"\xff" * 100_000 + b"\x00\x00"
    for bad, size in ((b"\x10a\x05\x00\x00", 0),     # offset before the start
                      (b"\xa0abc", 0),               # promises 10 literals, has 3
                      (bomb, 100)):                  # expands far past its claim
        try:
            t._lz4_decompress_block(bad, size)
            raise AssertionError("accepted a corrupt block")
        except ValueError:
            pass


def test_every_edition_is_recognised_by_bundle_id():
    firefox = next(b for b in t.BROWSERS if b.name == "Firefox")
    for running in ({"org.mozilla.firefoxdeveloperedition": "Firefox Developer Edition"},
                    {"org.mozilla.nightly": "Firefox Nightly"},
                    {"org.mozilla.firefox": "renamed by the user"}):
        assert t.find_running(firefox, running) in firefox.bundle_ids
    assert t.find_running(firefox, {"org.example": "Something"}) is None
    # Unknown identifier, familiar name: still counted.
    assert t.find_running(firefox, {"org.new.id": "Firefox"}) == "org.new.id"
    ids = [i for b in t.BROWSERS for i in b.bundle_ids]
    assert len(ids) == len(set(ids)) and all(b.bundle_ids for b in t.BROWSERS)


def test_scripts_never_launch_a_closed_browser():
    script = t.guarded("com.google.Chrome", t._COUNT_BODY)
    assert script.startswith('if application id "com.google.Chrome" is running then')
    got = _with({"_osascript": lambda s, timeout=5: (True, t.NOT_RUNNING_REPLY)},
                lambda: t._count_via_applescript("Chrome", "com.google.Chrome"))
    assert got.status is t.Status.NOT_RUNNING
    try:
        t.guarded('x" to quit --', "")
        raise AssertionError("accepted a hostile bundle id")
    except ValueError:
        pass


def test_errors_are_told_apart():
    assert t.classify_error("timeout") is t.Status.TIMEOUT
    assert t.classify_error(
        "execution error: Not authorized to send Apple events. (-1743)"
    ) is t.Status.NEEDS_PERMISSION
    assert t.classify_error("execution error: odd (-10000)") is t.Status.ERROR


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("all counting tests passed")
