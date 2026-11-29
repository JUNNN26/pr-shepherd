"""Kill switch.

Three ways to halt the agent, checked before EVERY tool call:
1. ``SHEPHERD_STOP=1`` in the environment (or a ``.env`` value).
2. A ``STOP`` file in the run directory.
3. The in-memory flag, set by the status page's stop control.

When triggered, the run loop stops immediately, cancels pending calls
rather than finishing them, and records the halt in the trace.
"""

from __future__ import annotations

import os
from pathlib import Path


class KillSwitchTriggered(Exception):
    """Raised when the kill switch is active. The run stops, cleanly."""


class KillSwitch:
    def __init__(self, run_dir: str | Path = "."):
        self.run_dir = Path(run_dir)
        self._flag = False

    def trip(self) -> None:
        """Trip the switch from code / the status page."""
        self._flag = True

    @property
    def active(self) -> bool:
        if self._flag:
            return True
        if os.environ.get("SHEPHERD_STOP") == "1":
            return True
        if (self.run_dir / "STOP").exists():
            return True
        return False

    def check(self) -> None:
        """Call before every tool call. Raises if the switch is active."""
        if self.active:
            raise KillSwitchTriggered(
                "kill switch active (SHEPHERD_STOP=1, STOP file, or "
                "status-page stop); halting before the next tool call"
            )
