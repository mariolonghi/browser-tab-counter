"""Tabs-over-time mini-log — deliberately tiny.

Samples the *total* tab count every few minutes into a capped CSV ring buffer
(timestamp,total), and renders a Unicode sparkline + today's min/avg/max for the
menu. Counts only — never any tab content. A few tens of KB at most.
"""

from __future__ import annotations

import csv
import os
import time
from datetime import datetime
from pathlib import Path

import prefs
from i18n import _

HISTORY_PATH: Path = prefs.APP_SUPPORT / "history.csv"
SAMPLE_INTERVAL = 300          # seconds between samples (5 min)
MAX_AGE_DAYS = 7               # ring-buffer horizon

_BLOCKS = "▁▂▃▄▅▆▇█"

# Monotonic seconds, so changing the clock can't stall or flood the log.
_last_sample = float("-inf")
_rows: list[tuple[datetime, int]] | None = None      # the log, held in memory after first read


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

def record(total: int, when: datetime | None = None) -> None:
    """Append one sample, dropping rows past the horizon. Raises OSError."""
    rows = _load()
    now = when or datetime.now()
    cutoff = time.time() - MAX_AGE_DAYS * 86400
    kept = [r for r in rows if r[0].timestamp() >= cutoff]
    prefs.ensure_dir()
    # Rewriting is only needed once a day's worth has expired, not every sample.
    if len(rows) - len(kept) >= 86400 // SAMPLE_INTERVAL:
        kept.append((now, total))
        _rewrite(kept)
        rows[:] = kept
    else:
        with HISTORY_PATH.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([now.isoformat(timespec="seconds"), total])
        rows.append((now, total))


def maybe_record(total: int) -> None:
    """Record at most once per SAMPLE_INTERVAL (call it as often as you like).

    A failed write raises OSError and is retried on the next call.
    """
    global _last_sample
    now = time.monotonic()
    if now - _last_sample >= SAMPLE_INTERVAL:
        record(total)
        _last_sample = now


def _rewrite(rows: list[tuple[datetime, int]]) -> None:
    """Atomic: a crash leaves the old log or the new one, never half of it."""
    tmp = HISTORY_PATH.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        for ts, v in rows:
            w.writerow([ts.isoformat(timespec="seconds"), v])
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(HISTORY_PATH)


# --------------------------------------------------------------------------
# Reading / rendering
# --------------------------------------------------------------------------

def _load() -> list[tuple[datetime, int]]:
    global _rows
    if _rows is None:
        _rows = _read_rows()
    return _rows


def _read_rows() -> list[tuple[datetime, int]]:
    out: list[tuple[datetime, int]] = []
    try:
        # errors="replace": a damaged byte spoils one row, not the whole log.
        with HISTORY_PATH.open(newline="", encoding="utf-8", errors="replace") as f:
            for row in csv.reader(f):
                if len(row) < 2:
                    continue
                try:
                    out.append((datetime.fromisoformat(row[0]), int(row[1])))
                except ValueError:
                    continue
    except (OSError, csv.Error):
        pass
    return out


def sparkline(values: list[int]) -> str:
    if not values:
        return ""
    lo, hi = min(values), max(values)
    if hi == lo:
        return _BLOCKS[3] * len(values)
    span = hi - lo
    return "".join(_BLOCKS[int((v - lo) / span * (len(_BLOCKS) - 1))] for v in values)


def today_samples() -> list[int]:
    today = datetime.now().date()
    return [v for ts, v in _load() if ts.date() == today]


# Cap the whole summary line so the dropdown stays narrow no matter how many
# samples pile up during the day.
_MAX_WIDTH = 45


def menu_summary(max_width: int = _MAX_WIDTH) -> str:
    """One-line, width-capped summary for the dropdown.

    The sparkline is sized to fit whatever budget is left after the label and
    stats, so the menu never grows wider than ~max_width characters.
    """
    vals = today_samples()
    if not vals:
        return _("Tab history: collecting…")
    lo, hi, avg = min(vals), max(vals), round(sum(vals) / len(vals))
    prefix = _("Today") + " "
    suffix = f"  {lo}-{hi} · {_('avg')} {avg}"
    budget = max(8, max_width - len(prefix) - len(suffix))
    spark = sparkline(vals[-budget:])
    return f"{prefix}{spark}{suffix}"


if __name__ == "__main__":
    print("history path:", HISTORY_PATH)
    print("today samples:", today_samples())
    print("summary:", menu_summary())
