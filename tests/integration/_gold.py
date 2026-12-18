# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
Gold-value regression for example dispatch.

The primary, high-sensitivity check: compare a freshly solved results frame to a
committed reference. Unlike the feasibility layer, this catches ANY change
in the optimal solution -- dispatch, levels, cashflows, objective -- because the
gold is an independent artifact, not recomputed from the same code the solver uses.

Caveat: this only works where the optimum is UNIQUE. A degenerate LP (e.g. a
storage with a free ``initial_stored``, where the periodic wraparound point can
sit at any timestep with no objective change) has per-timestep values that are
not reproducible across solver/platform builds, so its gold would be fragile.
Regenerate golds with ``pytest --update-gold`` after an intended change.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

GOLD_DIR = Path(__file__).parent / "gold"

RTOL = 1e-6
ATOL = 1e-6


def assert_matches_gold(results, name, *, update=False, rtol=RTOL, atol=ATOL):
    """
    Compare ``results`` to the committed gold ``name``.csv, or (re)write it when
    ``update`` is set or no gold exists yet.
    """
    GOLD_DIR.mkdir(exist_ok=True)
    path = GOLD_DIR / f"{name}.csv"

    if update or not path.exists():
        results.to_csv(path)
        return

    gold = pd.read_csv(path, index_col=0)
    pd.testing.assert_frame_equal(
        results, gold, check_like=True, check_dtype=False, rtol=rtol, atol=atol
    )
