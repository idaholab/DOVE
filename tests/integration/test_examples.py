# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
Integration tests for the shipped examples.

Each example exposes ``build_system()``. For each we:
  1. compare the solved dispatch to a committed gold (``_gold``) -- the primary,
     high-sensitivity regression check;
  2. assert the dispatch is feasible wrt declared bounds (``_constraint_checks``) --
     a feasibility layer that catches extraction bugs and dropped constraints;
  3. where a constraint should bind, confirm relaxing it changes the optimum.

The constraint checks are adapted from idaholab/DOVE#46 (by @caleb-sitton-inl).
"""

import importlib.util
from pathlib import Path

import pytest
from pyomo.environ import SolverFactory

import _constraint_checks as cc
import _gold as gold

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


def test_capacity_factor_example(update_gold):
    system = _load("capacity_factor_example").build_system()
    results = system.solve()
    gold.assert_matches_gold(results, "capacity_factor_example", update=update_gold)
    cc.assert_dispatch_feasible(system, results)


def test_minimums_example(update_gold):
    system = _load("minimums_example").build_system()
    results = system.solve(model_type="price_taker")
    gold.assert_matches_gold(results, "minimums_example", update=update_gold)
    cc.assert_dispatch_feasible(system, results)

    # market_1's minimum forces loss-making sales at the low-price steps; lifting
    # it must pay off, confirming the minimum is economically binding.
    market_1_port = system.comp_map["market_1"].ports[0]
    cc.assert_relaxation_improves_objective(
        system, market_1_port, "min_profile", [0, 0, 0], results
    )


@pytest.mark.parametrize("with_ramping", [True, False])
def test_ramping_example(update_gold, with_ramping):
    system = _load("ramping_test").build_system(with_ramping=with_ramping)
    results = system.solve(model_type="price_taker")
    suffix = "with_ramping" if with_ramping else "without_ramping"
    gold.assert_matches_gold(results, f"ramping_test_{suffix}", update=update_gold)
    cc.assert_dispatch_feasible(system, results)

    if with_ramping:
        # The ramp-rate limit raises cost; loosening it must improve the objective.
        bop_out = system.comp_map["npp_bop"].ports_by_direction("out")[0]
        cc.assert_relaxation_improves_objective(system, bop_out, "ramp_limit", 1.0, results)


def test_simple_demonstration_example(update_gold):
    system = _load("simple_demonstration").build_system()
    results = system.solve(model_type="price_taker")
    gold.assert_matches_gold(results, "simple_demonstration", update=update_gold)
    cc.assert_dispatch_feasible(system, results)


def test_storage_limits_example(update_gold):
    system = _load("storage_limits").build_system()
    results = system.solve(model_type="price_taker")
    gold.assert_matches_gold(results, "storage_limits", update=update_gold)
    cc.assert_dispatch_feasible(system, results)


def test_storage_test_example(update_gold):
    system = _load("storage_test").build_system()
    results = system.solve()
    gold.assert_matches_gold(results, "storage_test", update=update_gold)
    cc.assert_dispatch_feasible(system, results)
    # NB: at the optimum this example's storage is unused, so there is no binding
    # storage constraint to relax here -- the gold frame guards its dispatch instead.


@pytest.mark.skipif(not _ipopt_available(), reason="ipopt solver not available")
def test_transfer_example(update_gold):
    system = _load("transfer_example").build_system()
    results = system.solve(solver="ipopt")
    gold.assert_matches_gold(results, "transfer_example", update=update_gold)
    cc.assert_dispatch_feasible(system, results)
