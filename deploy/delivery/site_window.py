"""The driver's current read limit, inherited only by synchronous subreads.

Some verifiers take a FieldJob or a journal and cannot carry the order (or
its authority). A limit can only stop a read. It never establishes identity,
chooses a source, or permits an effect.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from typing import NamedTuple

from .common import require


class _Limit(NamedTuple):
    owner: int
    start: int
    through: int
    reason: str


# Keep immutable frames so narrowing a copied context cannot affect another.
_stack = ContextVar("site_read_limits", default=())


def _limit(ctx):
    stack = _stack.get()
    if ctx is None:
        return stack[-1] if stack else None
    return next((item for item in reversed(stack) if item.owner == id(ctx)), None)


def check(ctx=None, *, at=None):
    limit = _limit(ctx)
    if limit is not None:
        from .site_control import now_ms
        require(limit.start <= (now_ms() if at is None else at) < limit.through, limit.reason)


@contextmanager
def part():
    """Bracket one acquisition. Preserve the port's original error on failure."""
    check()
    yield
    check()


def shorten(ctx, through, reason):
    """A newly verified cutoff applies to this caller even after the inner read returns."""
    stack = _stack.get()
    if stack:
        _stack.set(tuple(item._replace(through=through, reason=reason)
                         if item.owner == id(ctx) and through < item.through else item for item in stack))


@contextmanager
def restrict(ctx, start, through, reason):
    """A local purpose can be shorter without cancelling another reader's rights."""
    prior = _limit(ctx)
    if prior is not None:
        start = max(start, prior.start)
        if prior.through <= through:
            through, reason = prior.through, prior.reason
    _stack.set((*_stack.get(), _Limit(id(ctx), start, through, reason)))
    try:
        with part():
            yield
    finally:
        # Resetting to the entry token would revive a superseded outer deadline.
        _stack.set(_stack.get()[:-1])
