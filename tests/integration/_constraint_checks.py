# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
A *feasibility* layer for example dispatch: assert the reported solution is
feasible with respect to the bounds each component declares, and that a few
constraints are economically binding.

What this layer does and does NOT prove
---------------------------------------
These feasibility checks recompute each bound from the SAME subcomponent methods
the solver's rules use (``capacity_at_timestep``, ``minimum_at_timestep``,
``nameplate``, the rte level recurrence -- see ``price_taker/rulelib.py``). A
solver never violates the constraints it was handed, so a check that shares that
code path can only catch two things:

    1. a results-EXTRACTION bug (wrong column name or flipped sign), or
    2. a constraint that was dropped from the model entirely.

It canNOT catch a bug inside those shared methods, and it says nothing about
whether the dispatch is *optimal* or the cashflows are right -- a wrong-but-feasible
dispatch passes everything here. Optimality/regression is the job of the gold
comparison in ``_gold.py``; the one non-tautological check below is the
relaxation test, which re-solves and confirms a constraint actually binds.

Adapted from ``examples/check_constraints_working.py`` in idaholab/DOVE#46
(by @caleb-sitton-inl); rewritten against the port ontology.

Column conventions (from the price-taker builder): a port flow is
``{comp}_{port.key}_{consumes|produces}`` ("in" flows stored negative), a
reservoir level is ``{comp}_{reservoir.key}_level``, ``objective`` is maximized.
"""

from __future__ import annotations

import numpy as np

TOL = 1e-5
BALANCE_TOL = 1e-4


def _flow(results, comp_name, port):
    """Magnitude of a port's flow over the horizon."""
    label = "consumes" if port.direction == "in" else "produces"
    return np.abs(results[f"{comp_name}_{port.key}_{label}"].to_numpy())


def _bounded(port):
    """A port limited by a nameplate or an absolute profile."""
    return port.capacity is not None or port.profile is not None


def _port_for(comp, resource_name, direction):
    """The component's port of ``resource_name`` in ``direction`` (or None)."""
    for p in comp.ports:
        if p.direction == direction and p.resource is not None and p.resource.name == resource_name:
            return p
    return None


def assert_capacity_respected(system, results, tol=TOL):
    """Every bounded flow stays at or below its upper envelope."""
    horizon = len(system.dispatch_window)
    for name, comp in system.comp_map.items():
        for port in comp.ports:
            if not _bounded(port):
                continue  # unbounded flow, pinned by a transfer fn or the system balance
            flow = _flow(results, name, port)
            for t in range(horizon):
                cap = port.capacity_at_timestep(t)
                assert flow[t] <= cap + tol, (
                    f"{name}.{port.key}: flow {flow[t]} exceeds capacity {cap} at t={t}"
                )


def assert_minimum_respected(system, results, tol=TOL):
    """Every flow with a declared minimum stays at or above it (fixed flows exempt)."""
    horizon = len(system.dispatch_window)
    for name, comp in system.comp_map.items():
        for port in comp.ports:
            if port.fixed:
                continue  # minimum is ignored for a fixed flow
            if port.min_capacity_factor is None and port.min_profile is None:
                continue
            flow = _flow(results, name, port)
            for t in range(horizon):
                lo = port.minimum_at_timestep(t)
                assert flow[t] >= lo - tol, (
                    f"{name}.{port.key}: flow {flow[t]} below minimum {lo} at t={t}"
                )


def assert_fixed_respected(system, results, tol=TOL):
    """A fixed flow is pinned to its upper envelope at every timestep."""
    horizon = len(system.dispatch_window)
    for name, comp in system.comp_map.items():
        for port in comp.ports:
            if not port.fixed:
                continue
            flow = _flow(results, name, port)
            for t in range(horizon):
                cap = port.capacity_at_timestep(t)
                assert abs(flow[t] - cap) <= tol, (
                    f"{name}.{port.key}: fixed flow {flow[t]} != capacity {cap} at t={t}"
                )


def assert_ramp_limit_respected(system, results, tol=TOL):
    """A port with a sub-unity ramp limit never changes faster than it allows."""
    for name, comp in system.comp_map.items():
        for port in comp.ports:
            if port.ramp_limit >= 1.0 or port.nameplate is None:
                continue
            flow = _flow(results, name, port)
            ramps = np.abs(np.diff(flow))
            allowed = port.ramp_limit * port.nameplate
            assert np.all(ramps <= allowed + tol), (
                f"{name}.{port.key}: max ramp {np.max(ramps)} exceeds allowed {allowed}"
            )


def assert_ramp_freq_respected(system, results):
    """
    A port with ``ramp_freq > 0`` has at most one ramp event per trailing window
    of that length (mirrors ``rulelib.ramp_freq_window_rule``).

    A "ramp event" is read heuristically from the flow trace as a step larger than
    a small fraction of the nameplate; the solver counts it via binaries we cannot
    see in the results, so this is an approximate completeness check, not exact.
    """
    for name, comp in system.comp_map.items():
        for port in comp.ports:
            if port.ramp_freq <= 0 or port.nameplate is None:
                continue
            flow = _flow(results, name, port)
            thr = 1e-6 * port.nameplate
            events = np.abs(np.diff(flow)) > thr
            window = port.ramp_freq
            for i in range(len(events) - window + 1):
                count = int(np.sum(events[i : i + window]))
                assert count <= 1, (
                    f"{name}.{port.key}: {count} ramp events in a {window}-step window "
                    f"starting at t={i + 1}; ramp_freq allows 1"
                )


def assert_storage_level_within_bounds(system, results, tol=TOL):
    """Each reservoir level stays within its capacity and minimum envelope."""
    horizon = len(system.dispatch_window)
    for name, comp in system.comp_map.items():
        for r in comp.reservoirs:
            level = results[f"{name}_{r.key}_level"].to_numpy()
            for t in range(horizon):
                hi = r.capacity_at_timestep(t)
                lo = r.minimum_at_timestep(t)
                assert level[t] <= hi + tol, (
                    f"{name}.{r.key}: level {level[t]} exceeds capacity {hi} at t={t}"
                )
                assert level[t] >= lo - tol, (
                    f"{name}.{r.key}: level {level[t]} below minimum {lo} at t={t}"
                )


def assert_storage_balance(system, results, tol=BALANCE_TOL):
    """
    Each reservoir obeys its level recurrence, honoring rte, initial level and periodicity.

        level[t] == level[t-1] + charge[t]*sqrt(rte) - discharge[t]/sqrt(rte)
    """
    for name, comp in system.comp_map.items():
        for r in comp.reservoirs:
            level = results[f"{name}_{r.key}_level"].to_numpy()
            rname = r.resource.name
            charge = _flow(results, name, _port_for(comp, rname, "in"))
            discharge = _flow(results, name, _port_for(comp, rname, "out"))
            root = r.rte**0.5

            for t in range(1, len(level)):
                expected = level[t - 1] + charge[t] * root - discharge[t] / root
                assert abs(level[t] - expected) <= tol, (
                    f"{name}.{r.key}: level balance off at t={t} ({level[t]} != {expected})"
                )

            # Back out the initial level from the t=0 balance.
            init = level[0] - charge[0] * root + discharge[0] / root
            if r.initial_stored is not None:
                target = r.initial_stored * r.capacity
                assert abs(init - target) <= tol, (
                    f"{name}.{r.key}: initial level {init} != {target}"
                )
            if r.periodic:
                assert abs(level[-1] - init) <= tol, (
                    f"{name}.{r.key}: final level {level[-1]} != initial {init} (periodic)"
                )


def assert_dispatch_feasible(system, results):
    """Run every feasibility check against a solved system."""
    assert_capacity_respected(system, results)
    assert_minimum_respected(system, results)
    assert_fixed_respected(system, results)
    assert_ramp_limit_respected(system, results)
    assert_ramp_freq_respected(system, results)
    assert_storage_level_within_bounds(system, results)
    assert_storage_balance(system, results)


def relax_and_resolve(system, subcomponent, attribute, new_value, model_type="price_taker", **solver_kw):
    """
    Re-solve ``system`` with one subcomponent attribute changed, then restore it.

    ``solve`` caches the built model, so the model is rebuilt explicitly. The
    original value is restored (and the model rebuilt against it) on the way out.
    """
    original = getattr(subcomponent, attribute)
    setattr(subcomponent, attribute, new_value)
    try:
        system.build(model_type)
        return system.solve(model_type, **solver_kw)
    finally:
        setattr(subcomponent, attribute, original)
        system.build(model_type)


def assert_relaxation_improves_objective(
    system, subcomponent, attribute, new_value, orig_results, *, strict=True, tol=TOL, **solver_kw
):
    """
    Relaxing a binding constraint must not lower the maximized objective, and
    (with ``strict``) must raise it -- evidence the constraint was economically binding.

    This is the one check here that is not tautological against the builder: it
    re-solves and compares optima, so it fails if the constraint is silently absent.
    """
    orig_obj = float(orig_results["objective"].iloc[0])
    relaxed = relax_and_resolve(system, subcomponent, attribute, new_value, **solver_kw)
    new_obj = float(relaxed["objective"].iloc[0])
    if strict:
        assert new_obj > orig_obj + tol, (
            f"relaxing {attribute}->{new_value} did not improve objective "
            f"({new_obj} <= {orig_obj}); constraint was not binding"
        )
    else:
        assert new_obj >= orig_obj - tol, (
            f"relaxing {attribute}->{new_value} lowered objective ({new_obj} < {orig_obj})"
        )
