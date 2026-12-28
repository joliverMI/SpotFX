"""One seed for every random generator a test would otherwise take from the OS.

An effect builds its own `np.random.default_rng()` when it activates, which for
a matrix effect is on its first frame, so a test that assigns `effect._rng`
right after attaching it is overwritten. Seeding the factory reaches every
generator, whenever it is built. Each one gets its own stream, numbered in the
order it is built since the last `reseed`.
"""
from __future__ import annotations

import contextlib
import random

import numpy as np

_unpatched = np.random.default_rng
_state = {"seed": 0, "built": 0}


def reseed(seed: int = 0) -> None:
    _state.update(seed=seed, built=0)
    random.seed(seed)
    np.random.seed(seed)


def default_rng(seed=None):
    if seed is None:
        _state["built"] += 1
        seed = [_state["seed"], _state["built"]]
    return _unpatched(seed)


def keep_finalizers_from_handing_off() -> None:
    """A room that is closed but not yet collected still holds a live effect.
    Whenever the collector reaches it, its `__del__` deactivates it, which
    publishes its particles under its virtual id, and a room built later under
    that id adopts them. When that happens depends on memory, not on the
    test, so nothing a finalizer publishes is kept."""
    from fx.effects import Effect, particle_handoff

    finalize = Effect.__del__
    if getattr(finalize, "_keeps_handoff", False):
        return

    def quiet(self):
        # the interpreter clears module globals before its last collection
        if particle_handoff is None or particle_handoff._store is None:
            return finalize(self)
        before = dict(particle_handoff._store)
        try:
            finalize(self)
        finally:
            particle_handoff._store.clear()
            particle_handoff._store.update(before)

    quiet._keeps_handoff = True
    Effect.__del__ = quiet


@contextlib.contextmanager
def pinned(seed: int = 0):
    """The same for a measurement outside pytest, which also starts with no
    particles left behind by an earlier room (see `_no_carried_particles` in
    conftest.py)."""
    from fx.effects import particle_handoff

    keep_finalizers_from_handing_off()
    particle_handoff._store.clear()
    reseed(seed)
    before = np.random.default_rng
    np.random.default_rng = default_rng
    try:
        yield
    finally:
        np.random.default_rng = before
