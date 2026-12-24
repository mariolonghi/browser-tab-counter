# Browser Tab Counter

A tiny **macOS menu-bar app** that answers one question at a glance:

> **How many browser tabs do I have open right now — across all my browsers?**

It shows a single number near the clock (e.g. `⧉ 147`). Click it for a
per-browser breakdown. No admin rights, no browser extension, no account.

---

## 🚀 Install (60 secs)

1. **[Download the latest version](https://github.com/mariolonghi/browser-tab-counter/releases/latest)** — grab the `BrowserTabCounter-x.y.z.dmg` file.
2. **Open it**, then **drag** the app onto the **Applications** folder in the window.
3. **Double-click** the app in Applications to start it.
4. A **`⧉` number appears in your menu bar** — that's it, there's no window to keep open.

**First time you run it,** macOS asks permission to read each browser
(*"…wants access to control Safari"*). Just click **OK** on each one — it's a
normal per-user permission, no admin needed, and the app only ever *counts* tabs,
never reads what's in them. (Firefox needs no pop-up.)

That's all you need to get going. Everything below is optional detail.

---

## 👀 What it looks like
```
menu bar:  … ⧉ 8  🔋  🔎  Wed 16:32     (⧉ ⚠️ 8 when over your alert threshold)
              └─ click ─┐
                        ▼
              ┌────────────────────────────────────┐
              │ 8 tab(s) total                     │
              ├────────────────────────────────────┤
              │ Safari:                          2 │
              │ Microsoft Edge:                  4 │
              │ Firefox:                         2 │
              ├────────────────────────────────────┤
              │ Today ▁▂▃▅▇▆▄  5-61 · avg 34       │ ← click to save
              ├────────────────────────────────────┤
              │ Refresh now                        │
              │ Export open tabs… (csv or HTML)    │
              │ Alert threshold: off               │
              │ Permissions                      ▸ │
              │ ✓ Launch at Login                  │
              ├────────────────────────────────────┤
              │ About Browser Tab Counter          │
              │ Quit                               │
              └────────────────────────────────────┘
```

## Key info
<details>
<summary><strong>🔐 Fixing the permission pop-ups</strong></summary>

The first time the app reads each browser, macOS shows an **Automation** pop-up
asking to control that browser. Click **OK** — you'll see one per browser you use
(Safari, Chrome, Edge, …). It's a normal per-user permission, **not** an admin
action, and the app only *counts* tabs.

- **Clicked *Don't Allow* or missed a prompt?** Use the menu →
  **Permissions → Re-request browser permissions**. It clears the previous choice
  and asks again. There's also **Permissions → Open Automation settings…** to jump
  straight to *System Settings → Privacy & Security → Automation*.
- A browser showing `— (permission?)` in the dropdown just means its permission is
  still off. `— (not responding)` means the browser itself is stuck or very busy.
- If a browser can't be read, the number says so: `⧉ 12+` is "at least 12", and
  `⧉ ?` means none of your browsers could be read.
- **Firefox needs no pop-up** — it's counted by reading its own session file.

</details>

<details>
<summary><strong>ℹ️ About panel & automatic updates</strong></summary>

The menu → **About Browser Tab Counter** shows the version, install date, poll
interval, and each running browser's permission status — handy when something
isn't counting. It also links to mariolonghi.com.

**Update check & one-click self-update.** Opening About checks GitHub and tells
you whether you're on the latest version. If a newer one exists, click **Update
now** and the app updates *itself* — it downloads the new release, **verifies it's
notarized, signed by the same developer and really newer** (a fake or older
"update" can't install), swaps itself in place, and relaunches. If anything goes
wrong, the version you have stays put and the app tells you. No admin, no manual dragging. (Running from
source or a read-only location? It falls back to a **Download update** button.)
The check runs only when you open About and sends no personal data. If it can't
reach GitHub it says so, and you can check again.

</details>

<details>
<summary><strong>⚠️ Alert threshold</strong></summary>

Menu → **Alert threshold** lets you pick a number. When your total goes **above**
it, the indicator adds a **`⚠️`** (so it reads `⧉ ⚠️ N`) and you get a single
notification (it re-arms once the count drops about 5% below the limit, so hovering
around it doesn't nag). Enter **0** to turn it off. Your choice is saved locally.
macOS asks once whether the app may send notifications; if you decline, the `⚠️`
still works.

</details>

<details>
<summary><strong>📈 Tabs over time</strong></summary>

The dropdown shows a tiny **sparkline** of today's total with **min · avg · max**.
The app samples the total every few minutes into a small, capped local file
(≈ a week of history, a few KB — **counts only, never tab content**).
**Click the sparkline** to save a copy of that history as a CSV.

</details>

<details>
<summary><strong>📄 Export open tabs</strong></summary>

Menu → **Export open tabs…** takes a snapshot of every tab open *right now* and
saves it wherever you choose, in your pick of format:

- **Spreadsheet (CSV)** — open it in Numbers, Excel, or anything else.
- **Web page (HTML)** — a self-contained page you can double-click: the same data
  as a table, with **clickable links** and **sortable columns**. It works offline
  and loads nothing from the internet.

Each row captures as much as the browser exposes: `browser, window, tab, active,
pinned, loading, window_mode, last_accessed, title, url`, and the file ends with a
note saying which app version generated it. The file is readable only by your own
user account. In the CSV, a title that a spreadsheet would run as a formula gets a
leading `'`, so a web page can't smuggle one in.

This is the one action that reads tab **titles and URLs** — so it's **on demand
only**, **read-only**, and **local** (nothing is kept or sent).
Private/incognito windows aren't included (browsers don't expose them).

</details>

<details>
<summary><strong>⭐ Launch at login</strong></summary>

**On by default** — a new install starts itself each time you log in (it's a
menu-bar utility, after all). Don't want that? Menu → **Launch at Login** to
toggle it off. No admin required. You'll also find it in *System Settings → General
→ Login Items* (on macOS 11–12 it uses a per-user LaunchAgent instead).

</details>

<details>
<summary><strong>🌍 Languages</strong></summary>

The app speaks **English, Swedish, Spanish, German, French, Portuguese and
Dutch**, and picks whichever your Mac prefers — no setting to find. Menus,
dialogs, the About panel, the permission prompt and the exported HTML report are
all translated, and dates follow your language too.

Want a different one just for this app? **System Settings → General → Language
& Region → Applications → +**, pick *Browser Tab Counter* and a language.

</details>

<details>
<summary><strong>👋 Quitting</strong></summary>

Click the `⧉` menu → **Quit**.

</details>

<details>
<summary><strong>🌐 Which browsers are counted</strong></summary>

| Family | Browsers | How |
|--------|----------|-----|
| **Chromium** | Chrome (+ Beta/Canary), Chromium, Edge, Brave, Vivaldi, Opera, Opera GX, Arc, Sidekick, Yandex | AppleScript (Automation permission) |
| **WebKit** | Safari | AppleScript (Automation permission) |
| **Gecko** | Firefox, LibreWolf, Waterfox, Zen | Reads the browser's own session file — no permission pop-up |

Only **running** browsers are counted; a closed browser contributes 0 and is
never launched just to count it.

</details>

## Techinical stuff
<details>
<summary><strong>🛠️ Build from source & project layout</strong></summary>

Requirements: macOS 11+ and Python **3.13** (what releases are built with; the
system `/usr/bin/python3` is too old). For a build that also runs on older macOS
versions than yours, use the python.org installer rather than Homebrew.

```bash
git clone https://github.com/mariolonghi/browser-tab-counter.git
cd browser-tab-counter
./packaging/install_deps.sh python3.13     # .venv with locked, hash-checked versions
```

Run the menu-bar app, or just the counter in the terminal (handy for testing):

```bash
./.venv/bin/python src/app.py
./.venv/bin/python src/tabcount.py
```

Run the tests:

```bash
for t in tests/test_*.py tests/macos_app.py; do ./.venv/bin/python "$t"; done
```

Build the distributable `.dmg`:

```bash
./packaging/build_dmg.sh          # → dist/BrowserTabCounter-<version>.dmg
```

`build_dmg.sh` signs with a Developer ID certificate if one is present (and can
notarize + staple the result), otherwise it falls back to an ad-hoc signature.
**If you need info on signing and notarizing, reach out.**

**Releasing:** set `VERSION` in `src/appinfo.py`, run the *Build & release DMG*
workflow by hand to prove the build, then push the tag `v<VERSION>`.

**Polling less often:** the app counts every 4 s and slows to 10 s when nothing
changes. To change the 4, quit the app and set `"poll_seconds"` (2–300) in
`~/Library/Application Support/BrowserTabCounter/prefs.json`.

**Project layout**

```
src/          the app
packaging/    everything to build & sign the .dmg
tests/        regression tests
```

| Path | Purpose |
|------|---------|
| `src/app.py` | rumps menu-bar app: polls, renders the number, About + Permissions menus |
| `src/state.py` | What the indicator shows, when the alert fires, poll pace — pure logic |
| `src/notify.py` | Notifications (UserNotifications framework) |
| `src/tabcount.py` | UI-free tab-counting logic (AppleScript + Firefox mozLz4 parse); also a CLI |
| `src/appinfo.py` | Shared metadata (version, bundle id, install date) — no heavy deps |
| `src/permissions.py` | Re-trigger Automation prompts (`tccutil`) + open settings pane |
| `src/updates.py` | Check GitHub Releases for a newer version (certifi-backed HTTPS) |
| `src/selfupdate.py` | In-app self-update: download → verify (notarized + Team ID) → swap → relaunch |
| `src/prefs.py` | Local settings store (`prefs.json`) — threshold, etc. |
| `src/i18n.py` | Language detection (macOS `AppleLanguages`) + `_()` / plurals / dates |
| `src/translations.py` | Swedish, Spanish, German, French, Portuguese, Dutch catalogues (English is the source) |
| `packaging/locales/` | `InfoPlist.strings` per language — the Automation prompt text |
| `packaging/check_locales.py` | Fails if a language is advertised without a UI catalogue (run in CI) |
| `src/history.py` | Tabs-over-time sampling → capped `history.csv` + sparkline |
| `src/tabexport.py` | On-demand snapshot of all open tabs → CSV (title/URL + extras) |
| `src/login_item.py` | Launch-at-login toggle (`SMAppService`, or a LaunchAgent on macOS 11–12) |
| `packaging/setup.py` | py2app bundle config (`LSUIElement`, Automation usage string) |
| `packaging/entitlements.plist` | Hardened-runtime entitlements (for Developer ID / notarization) |
| `packaging/build_dmg.sh` | Build → sign (Developer ID *or* ad-hoc) → `.dmg` → optional notarize |
| `tests/test_firefox_counting.py` | Regression tests for multi-window / multi-profile counting |
| `tests/test_tabexport.py` | Tests for the CSV export (columns, quoting, Firefox extras) |
| `tests/test_selfupdate.py` | Tests for the self-updater's pure logic (quoting, verify, team pin) |
| `tests/test_i18n.py` | Translation coverage, placeholders, plurals, English fallback |
| `tests/test_state.py` | Indicator, alert, settings, history and update-check states |
| `tests/macos_app.py` | Drives the real menu-bar app through its states, with stand-in browsers |
| `tests/macos_browsers.py` | Counts and exports from real Chrome and Safari; run by hand, as it needs someone to answer the permission prompt |
| `packaging/install_deps.sh` | Creates `.venv` from the locked requirements |
| `packaging/verify_dmg.sh` | Checks a finished DMG like a user's Mac and the updater do, and starts it |
| `requirements*.in` / `.txt` | Dependencies / the exact versions and hashes they resolve to |

</details>

<details>
<summary><strong>📌 Notes & limitations</strong></summary>

**How Firefox counting works & its caveats.** Firefox has no tab-scripting API,
so tabs are counted by reading its `sessionstore` files (windows × tabs, summed).
That's accurate for normal multi-window use and sums across **multiple open
profiles**, but two limits are inherent to the approach:

- **~15 s lag.** Firefox only rewrites its session file on a timer (and pauses
  when idle), so a tab you just opened/closed takes a few seconds to show up.
- **Private windows aren't counted.** Firefox deliberately never writes private
  browsing windows to disk, so their tabs are invisible to any external counter.
- Session restore must be enabled (the default). If a profile is set to never save
  history/session, its tabs can't be read.

Chromium/Safari counts (via AppleScript) don't have these caveats — they're
real-time. Making Firefox real-time too would require the macOS Accessibility API
(an extra permission + fragile UI parsing) — not currently done.

- **`rumps`,** the menu-bar library, hasn't had a release since 2022. It is small
  and does what this app needs, so it stays, pinned by hash and with its outdated
  notification code replaced by our own.
- **No Mac App Store build.** The App Store requires sandboxing, which blocks
  reading Firefox's session file (and realistically needs a native Swift rewrite).
  This project targets **drag-to-install** only.
- The design dossier (the "why") is kept separately from this code repo.

</details>

## 🙏 Shoutout

This project is a hyper-simplified use case around tab usage. There are much more
complete tab-managers available in the market. Special shout-out to
[auspy](https://github.com/auspy) who maintains the SupaSidebar tool.


## 🔒 Disclaimer

- **Privacy.** Once installed, this app does not send any information to the
  internet. No cloud linkage, no account, no telemetry. Your settings and the
  tab-history log stay on your Mac in
  `~/Library/Application Support/BrowserTabCounter/`. *(The only network use is the
  optional update check, which runs only when you open the About window — a
  read-only request to GitHub, no personal data.)*
- **Support.** The app is provided free to use, with limited support.
- **Found a security problem?** Please report it **privately** via
  [**Report a vulnerability**](https://github.com/mariolonghi/browser-tab-counter/security/advisories/new)
  (repo → Security tab), not a public issue. See [SECURITY.md](SECURITY.md) for
  scope and what to expect.

---

## License

MIT — see [LICENSE](LICENSE).
