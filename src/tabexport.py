"""Export a snapshot of every open tab to a CSV — on demand only.

Unlike the counter (which reads only numbers), this captures each tab's **title
and URL** plus whatever extras a browser exposes (active/pinned/loading/window
mode/last-accessed). It is therefore strictly **user-initiated** from the menu,
**read-only**, **local**, and keeps nothing: it gathers when asked, writes the
file the user picks, and forgets.

Sources (same mechanisms as counting, no new permissions):
  * Safari + Chromium — AppleScript.
  * Firefox family — the sessionstore we already parse.

Private/incognito windows don't appear (browsers don't expose them), same as the
count.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import html
import os
from dataclasses import dataclass
from datetime import datetime

import appinfo
import tabcount
from i18n import _, format_datetime, language, ngettext

# Control-char delimiters — vanishingly unlikely inside a title/URL.
_FS = "\x1f"
_RS = "\x1e"


class ExportError(Exception):
    """A browser could not be read. Raised rather than returning an empty
    list, so a timeout is never silently presented as "you have no tabs".
    """


# Reading every tab is bulk-fetched now, so even thousands of tabs finish in
# about a second. The generous ceiling is a safety net, not the normal path.
GATHER_TIMEOUT = 60

# CSV column order.
FIELDS = [
    "browser", "window", "tab", "active", "pinned", "loading",
    "window_mode", "last_accessed", "title", "url",
]


@dataclass
class Tab:
    browser: str
    window: int
    tab: int
    active: str = "no"        # yes/no
    pinned: str = ""          # yes/no/"" (Firefox)
    loading: str = ""         # yes/no/"" (Chromium)
    window_mode: str = ""     # normal/incognito/"" (Chromium)
    last_accessed: str = ""   # ISO 8601/"" (Firefox)
    title: str = ""
    url: str = ""


@dataclass(frozen=True)
class Snapshot:
    rows: list[Tab]
    captured: datetime        # when the tabs were read, not when the file is saved


# --------------------------------------------------------------------------
# AppleScript gather (Safari + Chromium)
# --------------------------------------------------------------------------

# Ask for each property of *every* tab in one go. Reading `title of t` per tab
# costs one Apple Event round-trip each, so a browser with hundreds of tabs took
# tens of seconds (measured: 53 ms/tab, ~11 s for 213 tabs). Bulk access is one
# round-trip per property per window, which is ~27x faster and scales with the
# number of windows rather than tabs. See issue #1.
#
# The price of bulk reads: titles and URLs arrive in separate round-trips, and a
# tab opened or closed in between would shift one list against the other, giving
# tabs each other's URLs. So the URLs are read before AND after the titles; if
# they differ the window was changing, and it is read again.
_CHANGED = 9001               # our own error number: "wouldn't hold still"


def _gather_body(title_property: str, before: str, extras: str, columns: str) -> str:
    return (
        "set FS to (character id 31)\n"
        "set acc to {}\n"
        "set wi to 0\n"
        "repeat with w in windows\n"
        "  set wi to wi + 1\n"
        "  set n to 0\n"
        "  try\n"
        "    set n to count of tabs of w\n"
        "  on error m number e\n"
        # Not every window has tabs (Safari lists some panels). Only "no such
        # thing" means that; a timeout or denied permission must surface.
        "    if e is not in {-1728, -1700, -1719} then error m number e\n"
        "  end try\n"
        "  if n > 0 then\n"
        f"{before}"
        "    set stable to false\n"
        "    repeat 6 times\n"
        "      set u1 to URL of every tab of w\n"
        f"      set tt to {title_property} of every tab of w\n"
        f"{extras}"
        "      set uu to URL of every tab of w\n"
        "      considering case\n"
        "        if u1 = uu and (count of tt) = (count of uu) then set stable to true\n"
        "      end considering\n"
        "      if stable then exit repeat\n"
        "      delay 0.3\n"
        "    end repeat\n"
        f'    if not stable then error "changing" number {_CHANGED}\n'
        "    repeat with k from 1 to (count of tt)\n"
        f"      set end of acc to ((wi as text) & FS & (k as text) & FS & {columns}"
        " & FS & (item k of tt) & FS & (item k of uu))\n"
        "    end repeat\n"
        "  end if\n"
        "end repeat\n"
        "set AppleScript's text item delimiters to (character id 30)\n"
        "set outp to acc as text\n"
        "set AppleScript's text item delimiters to \"\"\n"
        "return outp"
    )


_CHROMIUM_BODY = _gather_body(
    "title",
    before=(
        "    set atc to (active tab index of w)\n"
        '    set wmode to "normal"\n'
        "    try\n"
        "      set wmode to (mode of w)\n"
        "    end try\n"
        "    set ll to {}\n"
    ),
    extras=(
        "      try\n"
        "        set ll to loading of every tab of w\n"
        "      end try\n"
    ),
    columns='(atc as text) & FS & wmode & FS & my itemText(ll, k)',
)
# Handlers can't be defined inside a tell/if block, so it follows the script.
_ITEM_TEXT = (
    "\non itemText(xs, k)\n"
    "  if k > (count of xs) then return \"\"\n"
    "  return (item k of xs) as text\n"
    "end itemText"
)

_SAFARI_BODY = _gather_body(
    "name",
    before=(
        "    set cti to 0\n"
        "    try\n"
        "      set cti to (index of current tab of w)\n"
        "    end try\n"
    ),
    extras="",
    columns="(cti as text)",
)


def _yesno(value: str) -> str:
    """AppleScript booleans arrive as "true"/"false"; the CSV uses yes/no."""
    v = (value or "").strip().lower()
    return "yes" if v == "true" else ("no" if v == "false" else "")


def _records(out: str):
    for rec in out.split(_RS):
        rec = rec.strip("\n")
        if rec:
            yield rec.split(_FS)


def _run_gather(browser: tabcount.Browser, script: str, width: int):
    """Run a gather script; yields its records, raising if it couldn't be read."""
    ok, out = tabcount._osascript(script, timeout=GATHER_TIMEOUT)
    if not ok:
        reason = out or "?"
        if f"({_CHANGED})" in out:
            reason = _("the tabs were changing while being read, please try again")
        elif tabcount.classify_error(out) is tabcount.Status.TIMEOUT:
            reason = _("not responding")
        elif tabcount.classify_error(out) is tabcount.Status.NEEDS_PERMISSION:
            reason = _("needs permission ✗")
        raise ExportError(f"{browser.name}: {reason}")
    if out == tabcount.NOT_RUNNING_REPLY:         # quit since we looked
        return
    for p in _records(out):
        if len(p) != width:
            raise ExportError(f"{browser.name}: unexpected reply")
        yield p


def _text(value: str) -> str:
    """A tab without a title/URL comes back as AppleScript's `missing value`."""
    return "" if value == "missing value" else value


def _chromium_gather(browser: tabcount.Browser, bundle_id: str) -> list[Tab]:
    script = tabcount.guarded(bundle_id, _CHROMIUM_BODY) + _ITEM_TEXT
    return [
        Tab(browser=browser.name, window=int(wi), tab=int(ti),
            active="yes" if ti == atc else "no",
            loading=_yesno(loading), window_mode=_text(mode),
            title=_text(title), url=_text(url))
        for wi, ti, atc, mode, loading, title, url in _run_gather(browser, script, 7)
    ]


def _safari_gather(browser: tabcount.Browser, bundle_id: str) -> list[Tab]:
    script = tabcount.guarded(bundle_id, _SAFARI_BODY)
    return [
        Tab(browser=browser.name, window=int(wi), tab=int(ti),
            active="yes" if ti == cti else "no",
            title=_text(title), url=_text(url))
        for wi, ti, cti, title, url in _run_gather(browser, script, 5)
    ]


# --------------------------------------------------------------------------
# Firefox gather (session file)
# --------------------------------------------------------------------------

def _current_entry(tab: dict) -> dict:
    """The page a tab is showing. `entries` is its whole back/forward history and
    `index` (1-based) the position in it; after going Back it isn't the last."""
    entries = tab.get("entries") or []
    if not entries:
        return {}
    index = tab.get("index")
    if not isinstance(index, int) or not 1 <= index <= len(entries):
        index = len(entries)
    return entries[index - 1]


def _firefox_gather(browser: tabcount.Browser) -> list[Tab]:
    profiles = tabcount.active_profiles(browser.app_support)
    if not profiles:
        raise ExportError(f"{browser.name}: {_('could not be read')}")
    rows: list[Tab] = []
    offset = 0                                    # window numbers across profiles
    for profile in profiles:
        data = tabcount._read_firefox_session(profile)
        if data is None:
            raise ExportError(f"{browser.name}: {_('could not be read')}")
        windows = data.get("windows", [])
        for wi, w in enumerate(windows, start=offset + 1):
            selected = w.get("selected", 0)
            for ti, t in enumerate(w.get("tabs", []), start=1):
                last = ""
                ms = t.get("lastAccessed")
                if ms:
                    try:
                        last = datetime.fromtimestamp(ms / 1000).isoformat(timespec="seconds")
                    except (ValueError, OSError, OverflowError, TypeError):
                        last = ""
                # A tab with no history yet (new, or not restored) still counts:
                # the export must agree with the number in the menu bar.
                cur = _current_entry(t)
                rows.append(Tab(
                    browser=browser.name, window=wi, tab=ti,
                    active="yes" if ti == selected else "no",
                    pinned="yes" if t.get("pinned") else "no",
                    last_accessed=last,
                    title=cur.get("title") or "", url=cur.get("url") or "",
                ))
        offset += len(windows)
    return rows


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def gather_all(running: dict[str, str] | None = None) -> Snapshot:
    """Snapshot every open tab across running browsers. On demand only.
    Blocking; call it off the main thread."""
    if running is None:
        running = tabcount.running_apps()
    captured = datetime.now()
    rows: list[Tab] = []
    for b in tabcount.BROWSERS:
        bundle_id = tabcount.find_running(b, running)
        if bundle_id is None:
            continue
        if b.method == "firefox":
            rows += _firefox_gather(b)
        elif b.method == "safari":
            rows += _safari_gather(b, bundle_id)
        else:
            rows += _chromium_gather(b, bundle_id)
    return Snapshot(rows, captured)


def open_private(path: str, newline: str | None = None):
    """Open for writing, readable by this user only: the list of open URLs can
    include password-reset links and private documents."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)                          # also when overwriting a file
    return os.fdopen(fd, "w", newline=newline, encoding="utf-8")


# Spreadsheets run a cell that starts like this as a formula, and titles are
# whatever a web page says they are (CWE-1236). A leading quote means "text".
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n")


def _csv_safe(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_STARTS) else text


def disclaimer_text() -> str:
    """Plain-text provenance note for the CSV footer row. The HTML report shows
    the same information as markup (with a real link) in its <footer>; both read
    APP_NAME / VERSION / GITHUB_REPO from appinfo, so they can't drift."""
    return (
        f"Generated by {appinfo.APP_NAME} v{appinfo.VERSION}, a macOS menu-bar "
        "app that counts your open browser tabs across every browser. "
        "This file is a local snapshot: it was created on your Mac and nothing "
        f"was sent anywhere. https://github.com/{appinfo.GITHUB_REPO}"
    )


def write_csv(rows: list[Tab], path: str) -> int:
    with open_private(path, newline="") as f:
        writer = csv.writer(f)
        writer.writerow(FIELDS)
        for r in rows:
            writer.writerow([_csv_safe(getattr(r, k)) for k in FIELDS])
        # Blank separator + provenance line, so it reads as a footnote rather
        # than another data row when opened in a spreadsheet.
        writer.writerow([])
        writer.writerow([disclaimer_text()])
    return len(rows)


# --------------------------------------------------------------------------
# HTML report (self-contained, links clickable, sortable columns)
# --------------------------------------------------------------------------

# Only these schemes get turned into clickable links. Anything else (javascript:,
# data:, file:, custom app schemes…) is shown as plain text, so opening the
# report can never execute something odd on a click.
_LINKABLE_SCHEMES = ("http://", "https://")

_HTML_STYLE = """
:root { color-scheme: light dark; }
body { font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif;
       margin: 2rem 1.5rem; }
h1 { font-size: 1.25rem; margin: 0 0 .25rem; }
p.meta { color: #888; margin: 0 0 1.25rem; }
.wrap { overflow-x: auto; }              /* never break the page layout */
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: .35rem .6rem; border-bottom: 1px solid rgba(127,127,127,.28);
         white-space: nowrap; }
th { position: sticky; top: 0; background: Canvas; cursor: pointer;
     user-select: none; border-bottom-width: 2px; }
th:hover { background: rgba(127,127,127,.15); }
th .arrow { opacity: .5; font-size: .8em; }
tbody tr:nth-child(even) { background: rgba(127,127,127,.05); }
tbody tr:hover { background: rgba(127,127,127,.13); }
footer { margin-top: 1.5rem; padding-top: .9rem; color: #888; font-size: 12px;
         border-top: 1px solid rgba(127,127,127,.28); }
footer a { color: inherit; }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
/* Keep long titles/URLs on one line with an ellipsis; the full text is in the
   tooltip (and, for links, the href), so nothing is lost. */
td.title, td.url { max-width: 38ch; overflow: hidden; text-overflow: ellipsis; }
td.url a { color: inherit; text-decoration-color: rgba(127,127,127,.6); }
"""

# Sorting: click a header to sort by that column, click again to reverse.
# Numeric columns sort numerically, everything else case-insensitively.
_HTML_SCRIPT = """
document.querySelectorAll('th').forEach(function (th, idx) {
  th.addEventListener('click', function () {
    var tbody = th.closest('table').querySelector('tbody');
    var rows = Array.prototype.slice.call(tbody.rows);
    var numeric = th.dataset.numeric === '1';
    var dir = th.dataset.dir === 'asc' ? -1 : 1;
    document.querySelectorAll('th').forEach(function (o) {
      delete o.dataset.dir;
      var a = o.querySelector('.arrow'); if (a) a.textContent = '';
    });
    th.dataset.dir = dir === 1 ? 'asc' : 'desc';
    var arrow = th.querySelector('.arrow');
    if (arrow) arrow.textContent = dir === 1 ? '▲' : '▼';
    rows.sort(function (a, b) {
      var x = a.cells[idx].dataset.sort, y = b.cells[idx].dataset.sort;
      if (numeric) return (parseFloat(x) - parseFloat(y)) * dir;
      return x.toLowerCase().localeCompare(y.toLowerCase()) * dir;
    });
    rows.forEach(function (r) { tbody.appendChild(r); });
  });
});
"""

# Everything is escaped already; this makes the browser refuse to run or load
# anything but our one sorting script even if an escape were ever missed.
_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
    "form-action 'none'; script-src 'sha256-"
    + base64.b64encode(hashlib.sha256(_HTML_SCRIPT.encode()).digest()).decode() + "'"
)

_NUMERIC_FIELDS = {"window", "tab"}

# Same columns as the CSV, but ordered for reading: what the tab *is* (title and
# link) comes before the per-tab flags.
_HTML_FIELDS = ["browser", "window", "tab", "title", "url",
                "active", "pinned", "loading", "window_mode", "last_accessed"]

_REPO_URL = html.escape(f"https://github.com/{appinfo.GITHUB_REPO}", quote=True)


def _cell_html(field: str, value) -> str:
    """One <td>. Everything is escaped; only http(s) URLs become links.

    Long title/URL cells are clipped with an ellipsis in CSS and carry the full
    text as a tooltip, so the table stays readable without losing anything.
    """
    text = "" if value is None else str(value)
    esc = html.escape(text)
    sort_key = html.escape(text, quote=True)
    tip = f' title="{sort_key}"' if field in ("title", "url") else ""

    if field == "url" and text.lower().startswith(_LINKABLE_SCHEMES):
        href = html.escape(text, quote=True)
        return (f'<td class="url" data-sort="{sort_key}"{tip}>'
                f'<a href="{href}" target="_blank" rel="noopener noreferrer">'
                f'{esc}</a></td>')
    css = ' class="num"' if field in _NUMERIC_FIELDS else (
        f' class="{field}"' if field in ("title", "url") else "")
    return f'<td{css} data-sort="{sort_key}"{tip}>{esc}</td>'


def write_html(rows: list[Tab], path: str, captured: datetime | None = None) -> int:
    """Write a self-contained HTML report: one row per tab, sortable columns,
    clickable links. No external assets, so it works offline from disk."""
    when = format_datetime(captured or datetime.now())
    browsers = sorted({r.browser for r in rows})

    head = "".join(
        f"<th data-numeric='{1 if f in _NUMERIC_FIELDS else 0}'>"
        f"{html.escape(_(f.replace(chr(95), chr(32))))} <span class='arrow'></span></th>"
        for f in _HTML_FIELDS
    )
    body = "\n".join(
        "<tr>" + "".join(_cell_html(f, getattr(r, f)) for f in _HTML_FIELDS) + "</tr>"
        for r in rows
    )

    doc = f"""<!DOCTYPE html>
<html lang="{language()}">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{_CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Open tabs {html.escape(when)}</title>
<style>{_HTML_STYLE}</style>
</head>
<body>
<h1>{_('Open browser tabs')}</h1>
<p class="meta">{html.escape(ngettext("{n} tab across {browsers} · captured {when} · click a column heading to sort", "{n} tabs across {browsers} · captured {when} · click a column heading to sort", len(rows)).format(n=len(rows), browsers=", ".join(browsers) or _("no browsers"), when=when))}</p>
<div class="wrap">
<table>
<thead><tr>{head}</tr></thead>
<tbody>
{body}
</tbody>
</table>
</div>
<footer>
Generated by <strong>{html.escape(appinfo.APP_NAME)}</strong>
v{html.escape(appinfo.VERSION)}, a macOS menu-bar app that counts your open
browser tabs across every browser.
This file is a local snapshot: it was created on your Mac and nothing was sent
anywhere.<br>
<a href="{_REPO_URL}" target="_blank" rel="noopener noreferrer">{html.escape(appinfo.GITHUB_REPO)}</a>
</footer>
<script>{_HTML_SCRIPT}</script>
</body>
</html>
"""
    with open_private(path) as f:
        f.write(doc)
    return len(rows)


if __name__ == "__main__":
    import sys
    dest = sys.argv[1] if len(sys.argv) > 1 else "open-tabs.csv"
    tabs = gather_all().rows
    n = write_html(tabs, dest) if dest.lower().endswith(".html") else write_csv(tabs, dest)
    print(f"wrote {n} tab(s) to {dest}")
    for r in tabs[:12]:
        print(f"  [{r.browser}] w{r.window}t{r.tab} active={r.active} {r.title[:45]!r}")
