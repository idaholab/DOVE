# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
Solver-free regression test guarding the storage formulation bit-for-bit.

WHAT THIS IS
------------
A check on the *generated optimization model*, not on solved numbers. It builds
a fixed Source -> Storage -> Sink case through ``dove.core`` and asserts the
resulting constraint matrix, objective, and variable bounds reduce exactly to a
committed reference (``storage_parity_reference.json``). The reference encodes the
storage formulation that is intended to hold -- level balance, level limits,
periodicity, the round-trip-efficiency terms -- so any change to ``rulelib.py`` /
``builder.py`` that perturbs the storage model's math will fail this test.

WHY THE SHARED VOCABULARY
-------------------------
Each decision variable is renamed into a shared vocabulary (``to_shared``) before
comparison, so the check is on the *math* rather than on variable spellings. The
vocabulary recognizes both the current port-ontology names
(``level``/``flow[...,in|out]``/``initial_level``) and the older
``soc``/``charge``/``discharge``/``initial_stored`` names; the reference was
captured so that the two forms canonicalize identically when the math matches.
Two benign formulation differences are normalized away:

  A. Fractional vs. absolute initial level. A fractional ``initial_stored`` (in
     [0,1], scaled by capacity inside the constraints) and an absolute
     ``initial_level`` describe the same feasible set. Any ``initial_stored``
     coefficient (and its bounds) is scaled by 1/capacity during canonicalization
     so both land on the same absolute ``INIT`` token.
  B. Redundant standalone ``var >= 0`` rows (implied by the NonNegativeReals
     domain) are dropped from both sides, so their presence or absence does not
     register as a difference.

Anything else that differs is a real divergence and fails the test.

RE-FREEZING
-----------
Only re-freeze when you intend to change the reference matrix (and can justify
why the storage formulation moved). Run this file directly:
``python test_storage_parity.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pyomo.environ as pyo
import pytest
from pyomo.repn import generate_standard_repn

import dove.core as dc

# --- the storage parity case ------------------------------------------------
# Source (fixed) -> Storage -> Sink, over a 5-step horizon, checked at round-trip
# efficiency 1.0 and 0.81 (the 0.81 run exercises the rte terms in the balance).
HORIZON = 5
LEVEL_CAP = 4.0
MAX_CHARGE_RATE = 0.25  # fraction of capacity -> absolute rate 1.0
MAX_DISCHARGE_RATE = 0.5  # fraction of capacity -> absolute rate 2.0
PRICE = [0.0, 0.0, 0.0, 2.0, 1.0]
RTES = (1.0, 0.81)

REFERENCE_PATH = Path(__file__).with_name("storage_parity_reference.json")


def build_storage_model(rte: float) -> pyo.ConcreteModel:
    """
    Build the parity case through ``dove.core`` and return the Pyomo model.

    This is the only place the test touches the public component API. If that API
    changes, update the construction call here; the frozen reference only needs
    re-freezing when the storage *formulation* changes, not when the surface API
    does.
    """
    resrc = dc.Resource("resource")
    src = dc.source(
        "source", resrc, dc.Port(capacity=2, fixed=True)
    )
    storg = dc.storage(
        "storage",
        resrc,
        dc.Reservoir(capacity=LEVEL_CAP, rte=rte),
        charge=dc.Port(capacity=LEVEL_CAP * MAX_CHARGE_RATE),
        discharge=dc.Port(capacity=LEVEL_CAP * MAX_DISCHARGE_RATE),
    )
    snk = dc.sink(
        "sink",
        resrc,
        dc.Port(profile=[10] * HORIZON),
        cashflows=[dc.Revenue(name="sales", price_profile=np.array(PRICE), driver=("in", resrc))],
    )
    system = dc.System([src, storg, snk], [resrc], list(range(HORIZON)))
    return system.build("price_taker").model


# --- shared vocabulary ------------------------------------------------------
# Map variable names onto a common token so a row's canonical form depends on the
# math, not the spelling. Each entry: (regex, replacement).
import re  # noqa: E402

_RENAMES = [
    # Port-ontology names -- handle discharge/out before charge/in.
    (re.compile(r"^flow\[storage,resource,out,(\d+)\]$"), r"DIS[\1]"),
    (re.compile(r"^flow\[storage,resource,in,(\d+)\]$"), r"CHG[\1]"),
    (re.compile(r"^flow\[source,resource,out,(\d+)\]$"), r"SRC_OUT[\1]"),
    (re.compile(r"^flow\[sink,resource,in,(\d+)\]$"), r"SNK_IN[\1]"),
    (re.compile(r"^level\[storage,resource,(\d+)\]$"), r"LEVEL[\1]"),
    (re.compile(r"^initial_level\[storage,resource\]$"), "INIT"),
    # Current (main) names.
    (re.compile(r"^discharge\[storage,(\d+)\]$"), r"DIS[\1]"),
    (re.compile(r"^charge\[storage,(\d+)\]$"), r"CHG[\1]"),
    (re.compile(r"^soc\[storage,(\d+)\]$"), r"LEVEL[\1]"),
    (re.compile(r"^flow\[source,resource,(\d+)\]$"), r"SRC_OUT[\1]"),
    (re.compile(r"^flow\[sink,resource,(\d+)\]$"), r"SNK_IN[\1]"),
    (re.compile(r"^initial_stored\[storage\]$"), "INIT"),
]


def to_shared(name: str) -> str:
    """Rename a Pyomo variable into the shared vocabulary; unknown names pass through."""
    for pattern, repl in _RENAMES:
        new, n = pattern.subn(repl, name)
        if n:
            return new
    return name


def _is_initial_fraction(name: str) -> bool:
    """True for today's fractional ``initial_stored`` (benign difference A)."""
    return name.startswith("initial_stored")


# --- canonicalization -------------------------------------------------------
def _canon_row(expr: pyo.Constraint) -> tuple:
    """
    One constraint -> ``(lo, sorted((shared_name, coef), ...), up)`` in the shared
    vocabulary, with the fractional-initial coefficient absolutized (difference A).
    """
    repn = generate_standard_repn(expr.body, compute_values=True)
    terms: dict[str, float] = {}
    for v, c in zip(repn.linear_vars, repn.linear_coefs):
        coef = float(c)
        if _is_initial_fraction(v.name):
            coef /= LEVEL_CAP  # fraction x capacity -> absolute
        key = to_shared(v.name)
        terms[key] = terms.get(key, 0.0) + coef
    terms = {k: round(v, 10) for k, v in terms.items() if abs(v) > 1e-12}
    const = float(repn.constant)
    lo = None if expr.lower is None else round(float(pyo.value(expr.lower)) - const, 10)
    up = None if expr.upper is None else round(float(pyo.value(expr.upper)) - const, 10)
    return (lo, tuple(sorted(terms.items())), up)


def _is_redundant_nonneg(row: tuple) -> bool:
    """Standalone ``var >= 0`` row, implied by the variable domain (difference B)."""
    lo, terms, up = row
    return lo == 0.0 and up is None and len(terms) == 1 and terms[0][1] == 1.0


def _row_key(row: tuple) -> str:
    """Deterministic, JSON/round-trip-stable string key for a canonical row."""
    lo, terms, up = row
    body = ";".join(f"{n}:{repr(c)}" for n, c in terms)
    return f"{repr(lo)}|{body}|{repr(up)}"


def canonical_row_keys(model: pyo.ConcreteModel) -> set[str]:
    """The model's constraint matrix as a set of canonical row keys (differences A & B normalized)."""
    keys = set()
    for constr in model.component_objects(pyo.Constraint, active=True):
        for idx in constr:
            row = _canon_row(constr[idx])
            if _is_redundant_nonneg(row):
                continue
            keys.add(_row_key(row))
    return keys


def objective_key(model: pyo.ConcreteModel) -> str:
    """The maximize objective as a canonical key in the shared vocabulary."""
    repn = generate_standard_repn(model.objective.expr, compute_values=True)
    terms = {}
    for v, c in zip(repn.linear_vars, repn.linear_coefs):
        coef = float(c)
        if _is_initial_fraction(v.name):
            coef /= LEVEL_CAP
        terms[to_shared(v.name)] = round(coef, 10)
    return ";".join(f"{n}:{repr(c)}" for n, c in sorted(terms.items()))


def var_bounds(model: pyo.ConcreteModel) -> dict[str, list]:
    """Variable bounds in the shared vocabulary, with fractional-initial bounds absolutized."""
    bounds: dict[str, list] = {}
    for v in model.component_objects(pyo.Var, active=True):
        for idx in v:
            vi = v[idx]
            scale = (1.0 / LEVEL_CAP) if _is_initial_fraction(vi.name) else 1.0
            lb = None if vi.lb is None else round(vi.lb / scale, 10)
            ub = None if vi.ub is None else round(vi.ub / scale, 10)
            bounds[to_shared(vi.name)] = [lb, ub]
    return bounds


def _snapshot(rte: float) -> dict:
    model = build_storage_model(rte)
    return {
        "rows": sorted(canonical_row_keys(model)),
        "objective": objective_key(model),
        "bounds": var_bounds(model),
    }


# --- the gate ---------------------------------------------------------------
def _load_reference() -> dict:
    assert REFERENCE_PATH.exists(), (
        f"missing parity reference {REFERENCE_PATH.name}; regenerate with "
        f"`python {Path(__file__).name}`"
    )
    return json.loads(REFERENCE_PATH.read_text())


@pytest.mark.unit()
@pytest.mark.parametrize("rte", RTES)
def test_storage_model_matches_frozen_reference(rte: float) -> None:
    """The generated model's matrix, objective, and bounds equal the committed reference."""
    reference = _load_reference()[str(rte)]
    actual = _snapshot(rte)

    ref_rows, act_rows = set(reference["rows"]), set(actual["rows"])
    missing = ref_rows - act_rows
    extra = act_rows - ref_rows
    assert not missing and not extra, (
        f"rte={rte}: constraint matrix diverged from reference.\n"
        f"  rows only in reference ({len(missing)}): {sorted(missing)}\n"
        f"  rows only in model ({len(extra)}): {sorted(extra)}"
    )
    assert actual["objective"] == reference["objective"], f"rte={rte}: objective diverged"
    assert actual["bounds"] == reference["bounds"], (
        f"rte={rte}: variable bounds diverged (watch INIT absolute bound).\n"
        f"  reference: {reference['bounds']}\n  model: {actual['bounds']}"
    )


def _freeze() -> None:
    reference = {str(rte): _snapshot(rte) for rte in RTES}
    REFERENCE_PATH.write_text(json.dumps(reference, indent=2, sort_keys=True) + "\n")
    print(f"wrote {REFERENCE_PATH}")
    for rte in RTES:
        print(f"  rte={rte}: {len(reference[str(rte)]['rows'])} rows")


if __name__ == "__main__":
    _freeze()
