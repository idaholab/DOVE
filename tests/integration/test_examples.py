# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
Integration tests for the shipped examples.

Each example exposes ``build_system()``; here we build it, solve it, and assert
the solution respects every constraint the example declares. The checks live in
``_constraint_checks`` (adapted from idaholab/DOVE#46).
"""

import importlib.util
from pathlib import Path

import pytest
from pyomo.environ import SolverFactory

import _constraint_checks as cc

pytestmark = pytest.mark.integration

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "examples"


def _load(name):
    """Import an example module by file path (no __main__ side effects)."""
    path = EXAMPLES_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"dove_example_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ipopt_available():
    try:
        return bool(SolverFactory("ipopt").available(exception_flag=False))
    except Exception:
        return False


def test_capacity_factor_example():
    system = _load("capacity_factor_example").build_system()
    results = system.solve()
    cc.assert_all_constraints(system, results)


def test_minimums_example():
    system = _load("minimums_example").build_system()
    results = system.solve(model_type="price_taker")
    cc.assert_all_constraints(system, results)

    # market_1's minimum forces loss-making sales at the low-price steps; lifting
    # it must pay off, confirming the minimum is economically binding.
    market_1_port = system.comp_map["market_1"].ports[0]
    cc.assert_relaxation_improves_objective(
        system, market_1_port, "min_profile", [0, 0, 0], results
    )


@pytest.mark.parametrize("with_ramping", [True, False])
def test_ramping_example(with_ramping):
    system = _load("ramping_test").build_system(with_ramping=with_ramping)
    results = system.solve(model_type="price_taker")
    cc.assert_all_constraints(system, results)


def test_simple_demonstration_example():
    system = _load("simple_demonstration").build_system()
    results = system.solve(model_type="price_taker")
    cc.assert_all_constraints(system, results)


def test_storage_limits_example():
    system = _load("storage_limits").build_system()
    results = system.solve(model_type="price_taker")
    cc.assert_all_constraints(system, results)


def test_storage_test_example():
    system = _load("storage_test").build_system()
    results = system.solve()
    cc.assert_all_constraints(system, results)


@pytest.mark.skipif(not _ipopt_available(), reason="ipopt solver not available")
def test_transfer_example():
    system = _load("transfer_example").build_system()
    results = system.solve(solver="ipopt")
    cc.assert_all_constraints(system, results)
