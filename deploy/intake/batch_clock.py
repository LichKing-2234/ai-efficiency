"""Order only the local samples already taken during one serial first-batch check."""
from contextlib import contextmanager
from contextvars import ContextVar

from delivery import goal
from delivery.common import require


DRIFT = "changed-goal-batch"
MS = 1_000_000
SECOND = 1_000_000_000
_window = ContextVar("intake_batch_window", default=None)


@contextmanager
def serial():
    """A recheck has its own cursor. Restore the live one even on a failed comparison."""
    token = _window.set((None, None))
    try:
        yield
    finally:
        _window.reset(token)


def begin(start, through):
    """Earlier identity checks precede entry. Only the batch itself must fit this window."""
    sample(start)
    lower, limit = _window.get()
    require(limit is None and type(through) is int and start < through, DRIFT)
    _window.set((lower, through * MS))


def checkpoint():
    """Check the caller's own use of a result, only after entering the batch window."""
    window = _window.get()
    if window is not None and window[1] is not None:
        sample(goal.now_ms())


def sample(value, *, unit=MS):
    """Compare at the recorded resolution. Return the original sample, never the bound."""
    window = _window.get()
    if window is not None:
        lower, limit = window
        require(type(value) is int, DRIFT)
        # A coarse intermediate sample must overlap or follow the latest
        # lower bound. It cannot erase a finer observation on either side.
        lower = value * unit if lower is None else max(lower, value * unit)
        require((limit is None or lower < limit) and lower < (value + 1) * unit, DRIFT)
        _window.set((lower, limit))
    return value
