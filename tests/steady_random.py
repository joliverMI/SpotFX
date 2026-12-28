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


@contextlib.contextmanager
def pinned(seed: int = 0):
    """The same for a measurement outside pytest, which also starts with no
    particles left behind by an earlier room (see `_no_carried_particles` in
    conftest.py)."""
    from fx.effects import particle_handoff

    particle_handoff._store.clear()
    reseed(seed)
    before = np.random.default_rng
    np.random.default_rng = default_rng
    try:
        yield
    finally:
        np.random.default_rng = before
