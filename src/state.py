"""What the indicator should show — pure logic, no UI, no I/O.

Turns a list of per-browser results into one Snapshot, and decides when the
threshold alert fires. Kept apart from app.py so every transition is testable.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from tabcount import BrowserCount, Status, total_tabs

# A browser that fails this many polls in a row stops being "a hiccup": the
# rest of the numbers are then used as they are instead of waiting for it.
MAX_HICCUPS = 3


@dataclass(frozen=True)
class Snapshot:
    total: int          # tabs in the browsers that answered
    complete: bool      # every running browser answered
    settled: bool       # no browser is in a passing hiccup, so `total` is usable
                        # as a measurement (history, re-arming the alert)

    def title(self, threshold: int) -> str:
        if not self.complete and not self.total:
            return "⧉ ?"                      # unknown is not zero
        number = f"{self.total}" if self.complete else f"{self.total}+"
        over = 0 < threshold < self.total
        return f"⧉ ⚠️ {number}" if over else f"⧉ {number}"


class Tracker:
    """Remembers how long each browser has been failing."""

    def __init__(self) -> None:
        self._failures: dict[str, int] = {}
        self._answered: set[str] = set()

    def clarify(self, counts: list[BrowserCount]) -> list[BrowserCount]:
        """A browser that has never answered and times out isn't slow: macOS is
        showing its permission prompt, and the script waits for the user."""
        self._answered |= {c.name for c in counts if c.ok}
        return [replace(c, status=Status.NEEDS_PERMISSION)
                if c.status is Status.TIMEOUT and c.name not in self._answered else c
                for c in counts]

    def snapshot(self, counts: list[BrowserCount]) -> Snapshot:
        failing = {c.name: self._failures.get(c.name, 0) + 1 for c in counts
                   if c.status in (Status.TIMEOUT, Status.ERROR)}
        self._failures = failing              # anyone who recovered is forgotten
        return Snapshot(
            total=total_tabs(counts),
            complete=all(c.ok for c in counts if c.running),
            # …and if browsers are open but none can be read, there is no
            # measurement at all, however long that lasts.
            settled=(all(n > MAX_HICCUPS for n in failing.values())
                     and (any(c.ok for c in counts)
                          or not any(c.running for c in counts))),
        )


class ThresholdAlert:
    """Fires once per upward crossing, with hysteresis.

    `fired` is the whole state. It re-arms only when the total drops clearly
    below the limit, so hovering around it doesn't nag, and only on a settled
    snapshot, so one unanswered poll doesn't look like closing 150 tabs.
    """

    def __init__(self, fired: bool = False) -> None:
        self.fired = fired

    def update(self, snap: Snapshot, threshold: int) -> bool:
        """Advance the state; True if the user should be notified now."""
        if threshold <= 0:
            self.fired = False
        elif snap.total > threshold:
            if not self.fired:
                self.fired = True
                return True
        elif snap.settled and snap.total <= threshold - max(1, threshold // 20):
            self.fired = False
        return False


class PollPacer:
    """How long to wait between polls: the base rate while things change, slower
    once the numbers have been still for a while."""

    STILL_AFTER = 60.0      # seconds without a change
    SLOW = 10.0

    def __init__(self, base: float) -> None:
        self.base = base
        self._last_poll = float("-inf")
        self._last_change = float("-inf")
        self._seen = None

    def due(self, now: float) -> bool:
        still = now - self._last_change >= self.STILL_AFTER
        wait = max(self.base, self.SLOW) if still else self.base
        # Half a second of slack: timers fire a hair early or late.
        return now - self._last_poll >= wait - 0.5

    def started(self, now: float) -> None:
        self._last_poll = now

    def result(self, now: float, counts) -> None:
        if counts != self._seen:
            self._seen = counts
            self._last_change = now
