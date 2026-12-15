# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
""" """

import pandas as pd
import pyomo.environ as pyo
import pytest

import dove.core as dc
from dove.models import BUILDER_REGISTRY
from dove.models.price_taker.rulelib import get_cashflow_dispatch_value

# Flow keys are (component, port_key, direction); level keys are (component, reservoir_key).
# Pyomo flattens m.flow[(c,p,d), t] -> (c, p, d, t) and m.level[(c,r), t] -> (c, r, t).
FLOW_KEYS = [
    ("steam_source", "steam", "out"),
    ("steam_to_elec_converter", "steam", "in"),
    ("steam_to_elec_converter", "electricity", "out"),
    ("elec_sink", "electricity", "in"),
    ("steam_storage", "steam", "in"),
    ("steam_storage", "steam", "out"),
    ("elec_storage", "electricity", "in"),
    ("elec_storage", "electricity", "out"),
]
LEVEL_KEYS = [
    ("steam_storage", "steam"),
    ("elec_storage", "electricity"),
]
# Only the converter's principal (steam in) sets ramp_freq>0, so it alone gets MILP binaries.
RAMP_FLOW_KEYS = [("steam_to_elec_converter", "steam", "in")]


@pytest.fixture()
def create_example_system():
    """
    A simple system to test the builder on: multiple resources, storage and
    non-storage components, multiple timesteps.
    """
    steam = dc.Resource("steam")
    elec = dc.Resource("electricity")
    resources = [steam, elec]

    steam_source = dc.source(
        name="steam_source",
        resource=steam,
        flow=dc.Port(capacity=2.0),
    )

    steam_to_elec_converter = dc.converter(
        name="steam_to_elec_converter",
        consumes=[steam],
        produces=[elec],
        principal=dc.Port(resource=steam, capacity=1.0, ramp_limit=0.4, ramp_freq=2),
        transfer_fn=dc.RatioTransfer(input_resources={steam: 1.0}, output_resources={elec: 0.5}),
    )

    elec_sink = dc.sink(
        name="elec_sink",
        resource=elec,
        flow=dc.Port(profile=[1.0, 1.0, 1.0], min_profile=[0.5, 0.5, 0.5]),
        cashflows=[
            dc.Revenue(name="sales", price_profile=[3.0, 0.0, 1.0]),
            dc.Cost(name="incidental", alpha=1.0),
        ],
    )

    # initial_stored is a fraction of capacity, in [0, 1].
    steam_storage = dc.storage(
        name="steam_storage",
        resource=steam,
        reservoir=dc.Reservoir(capacity=1.0, initial_stored=0.5, periodic=True),
    )

    # Rates were fractions of capacity: 0.5*2.0 = 1.0 charge, 0.25*2.0 = 0.5 discharge.
    elec_storage = dc.storage(
        name="elec_storage",
        resource=elec,
        reservoir=dc.Reservoir(capacity=2.0, initial_stored=0.2, periodic=False),
        charge=dc.Port(capacity=1.0),
        discharge=dc.Port(capacity=0.5),
    )

    components = [steam_source, steam_to_elec_converter, elec_sink, steam_storage, elec_storage]
    dispatch_window = [0, 1, 2]
    return dc.System(components, resources, dispatch_window)


@pytest.fixture()
def builder_setup(create_example_system):
    price_taker_builder_cls = BUILDER_REGISTRY["price_taker"]
    price_taker_builder = price_taker_builder_cls(create_example_system)
    price_taker_builder.model = pyo.ConcreteModel()
    price_taker_builder.model.system = price_taker_builder.system
    return price_taker_builder


@pytest.mark.unit()
def test_add_sets(builder_setup):
    builder_setup._add_sets()
    m = builder_setup.model

    assert set(m.FLOW.data()) == set(FLOW_KEYS)
    assert set(m.LEVEL.data()) == set(LEVEL_KEYS)
    assert set(m.RAMP_FLOW.data()) == set(RAMP_FLOW_KEYS)
    assert set(m.R.data()) == {"steam", "electricity"}
    assert list(m.T.data()) == [0, 1, 2]  # order matters here


@pytest.mark.unit()
def test_add_variables(builder_setup):
    builder_setup._add_sets()
    builder_setup._add_variables()
    m = builder_setup.model
    T = [0, 1, 2]

    expected_flow = {(c, p, d, t) for (c, p, d) in FLOW_KEYS for t in T}
    expected_level = {(c, r, t) for (c, r) in LEVEL_KEYS for t in T}
    expected_initial = set(LEVEL_KEYS)
    expected_ramp = {(c, p, d, t) for (c, p, d) in RAMP_FLOW_KEYS for t in T}

    assert set(m.flow.get_values().keys()) == expected_flow
    assert set(m.level.get_values().keys()) == expected_level
    assert set(m.initial_level.get_values().keys()) == expected_initial

    assert set(m.ramp_up.get_values().keys()) == expected_ramp
    assert set(m.ramp_down.get_values().keys()) == expected_ramp
    assert set(m.ramp_up_bin.get_values().keys()) == expected_ramp
    assert set(m.ramp_down_bin.get_values().keys()) == expected_ramp
    assert set(m.steady_bin.get_values().keys()) == expected_ramp


@pytest.mark.unit()
def test_add_transfer_block(builder_setup):
    builder_setup._add_sets()
    builder_setup._add_variables()
    builder_setup._add_transfer_block()
    m = builder_setup.model

    b = getattr(m, "transfer", None)
    assert b is not None
    # Only the converter carries a transfer_fn, so only it gets a block.
    expected_keys = {("steam_to_elec_converter", t) for t in [0, 1, 2]}
    assert set(b.keys()) == expected_keys

    # Transfer: steam/1.0 == electricity/0.5  <=>  steam == 2*electricity.
    m.flow.set_values(
        {
            ("steam_to_elec_converter", "steam", "in", 0): 0.0,
            ("steam_to_elec_converter", "electricity", "out", 0): 1.0,  # 0 == 2 -> fails
            ("steam_to_elec_converter", "steam", "in", 1): 2.0,
            ("steam_to_elec_converter", "electricity", "out", 1): 1.0,  # 2 == 2 -> ok
            ("steam_to_elec_converter", "steam", "in", 2): 1.0,
            ("steam_to_elec_converter", "electricity", "out", 2): 0.0,  # 1 == 0 -> fails
        }
    )
    expected = {
        ("steam_to_elec_converter", 0): False,
        ("steam_to_elec_converter", 1): True,
        ("steam_to_elec_converter", 2): False,
    }
    for key, feasible in expected.items():
        constr = b[key].transfer_constr
        assert set(constr.keys()) == {0}  # one requirement for this transfer
        assert constr[0].equality
        assert (constr[0].lb <= constr[0].body() <= constr[0].ub) == feasible


@pytest.fixture()
def add_constraints_setup(builder_setup):
    builder_setup._add_sets()
    builder_setup._add_variables()
    builder_setup._add_constraints()
    return builder_setup


@pytest.fixture()
def check_constraint():
    def _check_constraint(
        model: pyo.ConcreteModel,
        constr_name: str,
        is_equality_constr: bool,
        expected_result: dict,
    ) -> None:
        """
        Ensure a constraint exists, has the expected keys and (in)equality type, and
        is satisfied exactly where expected.

        Parameters
        ----------
        model : pyo.ConcreteModel
            The model holding the constraint.
        constr_name : str
            The constraint's attribute name on the model.
        is_equality_constr : bool
            Whether the constraint is an equality (created with ==).
        expected_result : dict
            Maps each expected constraint key (a tuple) to the bool feasibility expected there.
        """
        actual_constr = getattr(model, constr_name, None)
        assert actual_constr is not None
        assert set(actual_constr.keys()) == set(expected_result.keys())

        for case, value in expected_result.items():
            specific_constr = actual_constr[case]
            assert specific_constr.equality == is_equality_constr
            assert specific_constr.has_lb() or specific_constr.has_ub()
            satisfies_lb = (
                (specific_constr.body() >= specific_constr.lb) if specific_constr.has_lb() else True
            )
            satisfies_ub = (
                (specific_constr.body() <= specific_constr.ub) if specific_constr.has_ub() else True
            )
            assert (satisfies_lb and satisfies_ub) == value

    return _check_constraint


@pytest.mark.unit()
def test_capacity_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    # Capacity now covers EVERY flow, storage charge/discharge included. Set one flow
    # per bounded port under/at/over its cap. The converter's electricity "out" port is
    # unbounded (pinned by the transfer fn), so it gets no capacity constraint.
    m.flow.set_values(
        {
            ("steam_source", "steam", "out", 0): 1.0,  # < 2.0 ok
            ("steam_source", "steam", "out", 1): 2.0,  # = 2.0 ok
            ("steam_source", "steam", "out", 2): 3.0,  # > 2.0 fail
            ("steam_to_elec_converter", "steam", "in", 0): 0.0,  # < 1.0 ok
            ("steam_to_elec_converter", "steam", "in", 1): 1.0,  # = 1.0 ok
            ("steam_to_elec_converter", "steam", "in", 2): 2.0,  # > 1.0 fail
            ("elec_sink", "electricity", "in", 0): 0.0,  # < 1.0 ok
            ("elec_sink", "electricity", "in", 1): 1.0,  # = 1.0 ok
            ("elec_sink", "electricity", "in", 2): 2.0,  # > 1.0 fail
            ("steam_storage", "steam", "in", 0): 0.0,
            ("steam_storage", "steam", "in", 1): 1.0,  # = 1.0 ok
            ("steam_storage", "steam", "in", 2): 2.0,  # > 1.0 fail
            ("steam_storage", "steam", "out", 0): 0.0,
            ("steam_storage", "steam", "out", 1): 1.0,
            ("steam_storage", "steam", "out", 2): 0.0,
            ("elec_storage", "electricity", "in", 0): 0.0,
            ("elec_storage", "electricity", "in", 1): 1.0,  # = 1.0 ok
            ("elec_storage", "electricity", "in", 2): 2.0,  # > 1.0 fail
            ("elec_storage", "electricity", "out", 0): 0.0,
            ("elec_storage", "electricity", "out", 1): 0.5,  # = 0.5 ok
            ("elec_storage", "electricity", "out", 2): 1.0,  # > 0.5 fail
        }
    )

    expected = {
        ("steam_source", "steam", "out", 0): True,
        ("steam_source", "steam", "out", 1): True,
        ("steam_source", "steam", "out", 2): False,
        ("steam_to_elec_converter", "steam", "in", 0): True,
        ("steam_to_elec_converter", "steam", "in", 1): True,
        ("steam_to_elec_converter", "steam", "in", 2): False,
        ("elec_sink", "electricity", "in", 0): True,
        ("elec_sink", "electricity", "in", 1): True,
        ("elec_sink", "electricity", "in", 2): False,
        ("steam_storage", "steam", "in", 0): True,
        ("steam_storage", "steam", "in", 1): True,
        ("steam_storage", "steam", "in", 2): False,
        ("steam_storage", "steam", "out", 0): True,
        ("steam_storage", "steam", "out", 1): True,
        ("steam_storage", "steam", "out", 2): True,
        ("elec_storage", "electricity", "in", 0): True,
        ("elec_storage", "electricity", "in", 1): True,
        ("elec_storage", "electricity", "in", 2): False,
        ("elec_storage", "electricity", "out", 0): True,
        ("elec_storage", "electricity", "out", 1): True,
        ("elec_storage", "electricity", "out", 2): False,
    }
    check_constraint(m, "capacity", False, expected)


@pytest.mark.unit()
def test_minimum_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    # minimum is registered over every BOUNDED flow (skipped only when fixed or with no
    # envelope at all). Flows with no explicit minimum get a trivial >= 0; elec_sink
    # carries a real minimum (min_profile [0.5,0.5,0.5]). The unbounded converter
    # electricity-out flow is skipped. Set a representative subset and check both a
    # trivial-minimum flow and the real-minimum one.
    m.flow.set_values(
        {
            ("elec_sink", "electricity", "in", 0): 0.0,  # < 0.5 fail
            ("elec_sink", "electricity", "in", 1): 0.5,  # = 0.5 ok
            ("elec_sink", "electricity", "in", 2): 1.0,  # > 0.5 ok
            ("steam_source", "steam", "out", 0): 0.0,  # >= 0 (trivial) ok
            ("steam_source", "steam", "out", 1): 1.0,
            ("steam_source", "steam", "out", 2): 2.0,
        }
    )
    # minimum covers every bounded flow; assert the keys we set, feasibility per above.
    expected = {
        ("elec_sink", "electricity", "in", 0): False,
        ("elec_sink", "electricity", "in", 1): True,
        ("elec_sink", "electricity", "in", 2): True,
        ("steam_source", "steam", "out", 0): True,
        ("steam_source", "steam", "out", 1): True,
        ("steam_source", "steam", "out", 2): True,
    }
    actual = m.minimum
    # The unbounded converter electricity-out flow has no minimum constraint.
    assert ("steam_to_elec_converter", "electricity", "out", 0) not in actual
    for key, feasible in expected.items():
        c = actual[key]
        assert not c.equality
        assert (c.body() >= c.lb) == feasible


@pytest.mark.unit()
def test_resource_balance_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    # Balance per resource: sum(out) - sum(in) == 0. Storage charge ("in") and discharge
    # ("out") participate as ordinary flows -- no special storage_change term.
    m.flow.set_values(
        {
            # steam: out = source + storage discharge; in = converter + storage charge
            ("steam_source", "steam", "out", 0): 1.0,
            ("steam_storage", "steam", "out", 0): 1.0,
            ("steam_to_elec_converter", "steam", "in", 0): 1.0,
            ("steam_storage", "steam", "in", 0): 0.0,  # out 2 - in 1 = 1 != 0 -> fail
            ("steam_source", "steam", "out", 1): 2.0,
            ("steam_storage", "steam", "out", 1): 1.0,
            ("steam_to_elec_converter", "steam", "in", 1): 2.0,
            ("steam_storage", "steam", "in", 1): 1.0,  # out 3 - in 3 = 0 -> ok
            ("steam_source", "steam", "out", 2): 1.0,
            ("steam_storage", "steam", "out", 2): 1.0,
            ("steam_to_elec_converter", "steam", "in", 2): 1.0,
            ("steam_storage", "steam", "in", 2): 2.0,  # out 2 - in 3 = -1 -> fail
            # electricity: out = converter + storage discharge; in = sink + storage charge
            ("steam_to_elec_converter", "electricity", "out", 0): 1.0,
            ("elec_storage", "electricity", "out", 0): 1.0,
            ("elec_sink", "electricity", "in", 0): 1.0,
            ("elec_storage", "electricity", "in", 0): 0.0,  # out 2 - in 1 = 1 -> fail
            ("steam_to_elec_converter", "electricity", "out", 1): 1.0,
            ("elec_storage", "electricity", "out", 1): 1.0,
            ("elec_sink", "electricity", "in", 1): 1.0,
            ("elec_storage", "electricity", "in", 1): 1.0,  # out 2 - in 2 = 0 -> ok
            ("steam_to_elec_converter", "electricity", "out", 2): 1.0,
            ("elec_storage", "electricity", "out", 2): 1.0,
            ("elec_sink", "electricity", "in", 2): 1.0,
            ("elec_storage", "electricity", "in", 2): 0.0,  # out 2 - in 1 = 1 -> fail
        }
    )
    expected = {
        ("steam", 0): False,
        ("steam", 1): True,
        ("steam", 2): False,
        ("electricity", 0): False,
        ("electricity", 1): True,
        ("electricity", 2): False,
    }
    check_constraint(m, "resource_balance", True, expected)


@pytest.mark.unit()
def test_level_balance_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    # level[t] == prev + in*sqrt(rte) - out/sqrt(rte); rte defaults 1.0. At t=0, prev
    # is initial_level. steam_storage initial 0.5, elec_storage initial 0.4.
    m.initial_level.set_values({("steam_storage", "steam"): 0.5, ("elec_storage", "electricity"): 0.4})
    m.flow.set_values(
        {
            ("steam_storage", "steam", "in", 0): 1.0,
            ("steam_storage", "steam", "in", 1): 2.0,
            ("steam_storage", "steam", "in", 2): 0.0,
            ("steam_storage", "steam", "out", 0): 0.0,
            ("steam_storage", "steam", "out", 1): 1.0,
            ("steam_storage", "steam", "out", 2): 0.0,
            ("elec_storage", "electricity", "in", 0): 1.0,
            ("elec_storage", "electricity", "in", 1): 2.0,
            ("elec_storage", "electricity", "in", 2): 0.0,
            ("elec_storage", "electricity", "out", 0): 0.0,
            ("elec_storage", "electricity", "out", 1): 1.0,
            ("elec_storage", "electricity", "out", 2): 0.0,
        }
    )
    m.level.set_values(
        {
            # steam: t0 expects 0.5+1=1.5 (set 0.0 -> fail); t1 expects prev+2-1; t2 expects prev+0
            ("steam_storage", "steam", 0): 0.0,
            ("steam_storage", "steam", 1): 1.0,
            ("steam_storage", "steam", 2): 2.0,
            ("elec_storage", "electricity", 0): 0.0,
            ("elec_storage", "electricity", 1): 1.0,
            ("elec_storage", "electricity", 2): 2.0,
        }
    )
    # t0: level 0.0 != 0.5+1.0 -> fail. t1: 1.0 == 0.0+2-1=1.0 -> ok. t2: 2.0 == 1.0+0 -> fail.
    expected = {
        ("steam_storage", "steam", 0): False,
        ("steam_storage", "steam", 1): True,
        ("steam_storage", "steam", 2): False,
        ("elec_storage", "electricity", 0): False,
        ("elec_storage", "electricity", 1): True,
        ("elec_storage", "electricity", 2): False,
    }
    check_constraint(m, "level_balance", True, expected)


@pytest.mark.unit()
def test_level_limit_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    # steam_storage capacity 1.0, elec_storage capacity 2.0.
    m.level.set_values(
        {
            ("steam_storage", "steam", 0): 0.0,  # < 1 ok
            ("steam_storage", "steam", 1): 1.0,  # = 1 ok
            ("steam_storage", "steam", 2): 2.0,  # > 1 fail
            ("elec_storage", "electricity", 0): 1.0,  # < 2 ok
            ("elec_storage", "electricity", 1): 2.0,  # = 2 ok
            ("elec_storage", "electricity", 2): 3.0,  # > 2 fail
        }
    )
    expected = {
        ("steam_storage", "steam", 0): True,
        ("steam_storage", "steam", 1): True,
        ("steam_storage", "steam", 2): False,
        ("elec_storage", "electricity", 0): True,
        ("elec_storage", "electricity", 1): True,
        ("elec_storage", "electricity", 2): False,
    }
    check_constraint(m, "level_limit", False, expected)


@pytest.mark.unit()
def test_periodic_storage_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    # Only steam_storage is periodic (elec_storage periodic=False -> no constraint key).
    m.initial_level.set_values({("steam_storage", "steam"): 0.5, ("elec_storage", "electricity"): 0.4})
    m.level.set_values(
        {
            ("steam_storage", "steam", 0): 0.0,
            ("steam_storage", "steam", 1): 1.0,
            ("steam_storage", "steam", 2): 0.0,  # final 0.0 != initial 0.5 -> fail
            ("elec_storage", "electricity", 0): 1.0,
            ("elec_storage", "electricity", 1): 2.0,
            ("elec_storage", "electricity", 2): 2.0,  # not periodic -> skipped
        }
    )
    expected = {("steam_storage", "steam"): False}
    check_constraint(m, "periodic_storage", True, expected)


@pytest.mark.unit()
def test_ramp_up_limit_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    # Ramp applies to non-storage bounded flows (storage excluded, unbounded elec-out
    # skipped). Converter steam-in has ramp_limit 0.4 * nameplate 1.0 = 0.4; source and
    # sink use default ramp_limit 1.0 (held flat so only the converter can fail).
    m.flow.set_values(
        {
            ("steam_to_elec_converter", "steam", "in", 0): 0.0,
            ("steam_to_elec_converter", "steam", "in", 1): 0.4,  # == 0.4 ok
            ("steam_to_elec_converter", "steam", "in", 2): 1.0,  # 0.6 > 0.4 fail
            ("steam_source", "steam", "out", 0): 1.0,
            ("steam_source", "steam", "out", 1): 1.0,
            ("steam_source", "steam", "out", 2): 1.0,
            ("elec_sink", "electricity", "in", 0): 0.75,
            ("elec_sink", "electricity", "in", 1): 0.75,
            ("elec_sink", "electricity", "in", 2): 0.75,
        }
    )
    expected = {
        ("steam_to_elec_converter", "steam", "in", 1): True,
        ("steam_to_elec_converter", "steam", "in", 2): False,
        ("steam_source", "steam", "out", 1): True,
        ("steam_source", "steam", "out", 2): True,
        ("elec_sink", "electricity", "in", 1): True,
        ("elec_sink", "electricity", "in", 2): True,
    }
    check_constraint(m, "ramp_up_limit", False, expected)


@pytest.mark.unit()
def test_ramp_down_limit_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    m.flow.set_values(
        {
            ("steam_to_elec_converter", "steam", "in", 0): 1.0,
            ("steam_to_elec_converter", "steam", "in", 1): 0.6,  # drop 0.4 == 0.4 ok
            ("steam_to_elec_converter", "steam", "in", 2): 0.0,  # drop 0.6 > 0.4 fail
            ("steam_source", "steam", "out", 0): 1.0,
            ("steam_source", "steam", "out", 1): 1.0,
            ("steam_source", "steam", "out", 2): 1.0,
            ("elec_sink", "electricity", "in", 0): 0.75,
            ("elec_sink", "electricity", "in", 1): 0.75,
            ("elec_sink", "electricity", "in", 2): 0.75,
        }
    )
    expected = {
        ("steam_to_elec_converter", "steam", "in", 1): True,
        ("steam_to_elec_converter", "steam", "in", 2): False,
        ("steam_source", "steam", "out", 1): True,
        ("steam_source", "steam", "out", 2): True,
        ("elec_sink", "electricity", "in", 1): True,
        ("elec_sink", "electricity", "in", 2): True,
    }
    check_constraint(m, "ramp_down_limit", False, expected)


@pytest.mark.unit()
def test_ramp_track_up_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    key = ("steam_to_elec_converter", "steam", "in")
    m.flow.set_values({(*key, 0): 0.0, (*key, 1): 0.4, (*key, 2): 0.8})
    m.ramp_up.set_values({(*key, 0): 0.0, (*key, 1): 0.4, (*key, 2): 0.3})
    expected = {(*key, 1): True, (*key, 2): False}
    check_constraint(m, "ramp_track_up", False, expected)


@pytest.mark.unit()
def test_ramp_track_down_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    key = ("steam_to_elec_converter", "steam", "in")
    m.flow.set_values({(*key, 0): 0.8, (*key, 1): 0.4, (*key, 2): 0.0})
    m.ramp_down.set_values({(*key, 0): 1.0, (*key, 1): 0.4, (*key, 2): 0.3})
    expected = {(*key, 1): True, (*key, 2): False}
    check_constraint(m, "ramp_track_down", False, expected)


@pytest.mark.unit()
def test_ramp_bin_up_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    key = ("steam_to_elec_converter", "steam", "in")
    m.ramp_up.set_values({(*key, 0): 0.2, (*key, 1): 0.2, (*key, 2): 0.2})
    m.ramp_up_bin.set_values({(*key, 0): 0, (*key, 1): 1, (*key, 2): 0})
    expected = {(*key, 1): True, (*key, 2): False}
    check_constraint(m, "ramp_bin_up", False, expected)


@pytest.mark.unit()
def test_ramp_bin_down_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    key = ("steam_to_elec_converter", "steam", "in")
    m.ramp_down.set_values({(*key, 0): 0.2, (*key, 1): 0.2, (*key, 2): 0.2})
    m.ramp_down_bin.set_values({(*key, 0): 0, (*key, 1): 1, (*key, 2): 0})
    expected = {(*key, 1): True, (*key, 2): False}
    check_constraint(m, "ramp_bin_down", False, expected)


@pytest.mark.unit()
def test_state_selection_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    key = ("steam_to_elec_converter", "steam", "in")
    m.ramp_up_bin.set_values({(*key, 0): 0, (*key, 1): 1, (*key, 2): 0})
    m.ramp_down_bin.set_values({(*key, 0): 0, (*key, 1): 0, (*key, 2): 1})
    m.steady_bin.set_values({(*key, 0): 0, (*key, 1): 0, (*key, 2): 1})
    expected = {
        (*key, 0): False,  # 0 bins set -> fail
        (*key, 1): True,  # 1 bin set -> ok
        (*key, 2): False,  # 2 bins set -> fail
    }
    check_constraint(m, "state_selection", True, expected)


@pytest.mark.unit()
def test_steady_state_upper_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    key = ("steam_to_elec_converter", "steam", "in")
    m.steady_bin.set_values({(*key, 0): 1, (*key, 1): 1, (*key, 2): 1})
    m.ramp_up.set_values({(*key, 0): 0.0, (*key, 1): 0.0, (*key, 2): 0.2})
    expected = {(*key, 1): True, (*key, 2): False}
    check_constraint(m, "steady_state_upper", False, expected)


@pytest.mark.unit()
def test_steady_state_lower_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    key = ("steam_to_elec_converter", "steam", "in")
    m.steady_bin.set_values({(*key, 0): 1, (*key, 1): 1, (*key, 2): 1})
    m.ramp_down.set_values({(*key, 0): 0.0, (*key, 1): 0.0, (*key, 2): -0.2})
    expected = {(*key, 1): True, (*key, 2): False}
    check_constraint(m, "steady_state_lower", False, expected)


@pytest.mark.unit()
def test_ramp_freq_window_constraint(add_constraints_setup, check_constraint):
    m = add_constraints_setup.model
    key = ("steam_to_elec_converter", "steam", "in")
    m.ramp_up_bin.set_values({(*key, 0): 0, (*key, 1): 1, (*key, 2): 0})
    m.ramp_down_bin.set_values({(*key, 0): 0, (*key, 1): 0, (*key, 2): 1})
    expected = {(*key, 1): True, (*key, 2): False}  # second event in window -> fail
    check_constraint(m, "ramp_freq_window", False, expected)


@pytest.mark.unit()
def test_add_objective(add_constraints_setup):
    add_constraints_setup._add_objective()
    obj = add_constraints_setup.model.objective
    assert isinstance(obj, pyo.Objective)
    assert obj.rule is not None
    assert not obj.is_minimizing()


@pytest.mark.unit()
def test_build(create_example_system):
    builder = BUILDER_REGISTRY["price_taker"](create_example_system)
    returned = builder.build()

    assert isinstance(builder.model, pyo.ConcreteModel)
    assert builder.model.system is create_example_system

    for set_name in ["FLOW", "LEVEL", "RAMP_FLOW", "R", "T"]:
        assert isinstance(getattr(builder.model, set_name, None), pyo.Set)

    for var_name in ["flow", "level", "initial_level"]:
        assert isinstance(getattr(builder.model, var_name, None), pyo.Var)

    assert isinstance(getattr(builder.model, "transfer", None), pyo.Block)

    for constr_name in [
        "capacity",
        "minimum",
        "resource_balance",
        "level_balance",
        "level_limit",
        "level_minimum",
        "initial_storage",
        "periodic_storage",
    ]:
        assert isinstance(getattr(builder.model, constr_name, None), pyo.Constraint)

    assert isinstance(getattr(builder.model, "objective", None), pyo.Objective)
    assert returned is builder


@pytest.mark.unit()
def test_extract_results(create_example_system):
    builder = BUILDER_REGISTRY["price_taker"](create_example_system)
    builder.build()
    m = builder.model

    # Set every flow and level so extract_results can read them all.
    m.flow.set_values(
        {
            ("steam_source", "steam", "out", 0): 0.5,
            ("steam_source", "steam", "out", 1): 1.0,
            ("steam_source", "steam", "out", 2): 1.5,
            ("steam_to_elec_converter", "steam", "in", 0): 1.0,
            ("steam_to_elec_converter", "steam", "in", 1): 1.0,
            ("steam_to_elec_converter", "steam", "in", 2): 1.0,
            ("steam_to_elec_converter", "electricity", "out", 0): 0.5,
            ("steam_to_elec_converter", "electricity", "out", 1): 0.5,
            ("steam_to_elec_converter", "electricity", "out", 2): 0.5,
            ("elec_sink", "electricity", "in", 0): 0.9,
            ("elec_sink", "electricity", "in", 1): 0.5,
            ("elec_sink", "electricity", "in", 2): 0.5,
            ("steam_storage", "steam", "in", 0): 0.0,
            ("steam_storage", "steam", "in", 1): 0.0,
            ("steam_storage", "steam", "in", 2): 0.5,
            ("steam_storage", "steam", "out", 0): 0.5,
            ("steam_storage", "steam", "out", 1): 0.0,
            ("steam_storage", "steam", "out", 2): 0.0,
            ("elec_storage", "electricity", "in", 0): 0.0,
            ("elec_storage", "electricity", "in", 1): 0.0,
            ("elec_storage", "electricity", "in", 2): 0.0,
            ("elec_storage", "electricity", "out", 0): 0.4,
            ("elec_storage", "electricity", "out", 1): 0.0,
            ("elec_storage", "electricity", "out", 2): 0.0,
        }
    )
    m.level.set_values(
        {
            ("steam_storage", "steam", 0): 0.0,
            ("steam_storage", "steam", 1): 0.0,
            ("steam_storage", "steam", 2): 0.5,
            ("elec_storage", "electricity", 0): 0.0,
            ("elec_storage", "electricity", 1): 0.0,
            ("elec_storage", "electricity", 2): 0.0,
        }
    )
    m.objective.set_value(1.3)

    actual = builder.extract_results()

    expected = pd.DataFrame(
        {
            "steam_source_steam_produces": [0.5, 1.0, 1.5],
            "steam_to_elec_converter_steam_consumes": [-1.0, -1.0, -1.0],
            "steam_to_elec_converter_electricity_produces": [0.5, 0.5, 0.5],
            "elec_sink_electricity_consumes": [-0.9, -0.5, -0.5],
            "steam_storage_steam_consumes": [-0.0, -0.0, -0.5],
            "steam_storage_steam_produces": [0.5, 0.0, 0.0],
            "elec_storage_electricity_consumes": [-0.0, -0.0, -0.0],
            "elec_storage_electricity_produces": [0.4, 0.0, 0.0],
            "steam_storage_steam_level": [0.0, 0.0, 0.5],
            "elec_storage_electricity_level": [0.0, 0.0, 0.0],
            "net_cashflow": [1.8, -0.5, 0.0],
            "objective": [1.3, 1.3, 1.3],
        }
    )
    pd.testing.assert_frame_equal(actual, expected, check_like=True)


# ===========================================================================
# Cashflow driver resolution (get_cashflow_dispatch_value / _resolve_driver)
# ===========================================================================
@pytest.mark.unit()
def test_driver_none_single_flow_uses_that_flow():
    # A source has exactly one flow, so driver=None resolves to it unambiguously.
    e = dc.Resource("e")
    src = dc.source(
        name="src",
        resource=e,
        flow=dc.Port(capacity=5.0),
        cashflows=[dc.Revenue(name="sales")],  # driver=None
    )
    m = dc.System([src, dc.sink(name="snk", resource=e, flow=dc.Port(profile=[1.0]))], [e], [0]).build(
        "price_taker"
    ).model
    var = get_cashflow_dispatch_value(m, src, src.cashflows[0], 0)
    assert var is m.flow[("src", "e", "out"), 0]


@pytest.mark.unit()
def test_driver_none_multiple_flows_raises():
    # A storage has two flows (charge + discharge), so driver=None is ambiguous ->
    # raise, naming the available flows (the anti-footgun replacing driver_var's
    # silent default). The objective rule invokes the resolver during build(), so
    # the ambiguity surfaces there.
    e = dc.Resource("e")
    stor = dc.storage(
        name="batt",
        resource=e,
        reservoir=dc.Reservoir(capacity=4.0),
        cashflows=[dc.Revenue(name="sales")],  # driver=None, but 2 flows
    )
    sys = dc.System(
        [dc.source(name="src", resource=e, flow=dc.Port(capacity=5.0)), stor], [e], [0]
    )
    with pytest.raises(ValueError, match="has 2 flows; set driver="):
        sys.build("price_taker")


@pytest.mark.unit()
@pytest.mark.parametrize("side", ["in", "out"])
def test_driver_explicit_flow_side_resolves_to_flow_var(side):
    # An explicit (side, resource) picks the storage's charge ("in") or discharge
    # ("out") flow directly.
    e = dc.Resource("e")
    stor = dc.storage(
        name="batt",
        resource=e,
        reservoir=dc.Reservoir(capacity=4.0),
        cashflows=[dc.Cost(name="wear", driver=(side, e))],
    )
    m = dc.System(
        [dc.source(name="src", resource=e, flow=dc.Port(capacity=5.0)), stor], [e], [0]
    ).build("price_taker").model
    var = get_cashflow_dispatch_value(m, stor, stor.cashflows[0], 0)
    assert var is m.flow[("batt", "e", side), 0]


@pytest.mark.unit()
def test_driver_level_resolves_to_level_var():
    # driver=("level", resource) prices the stored level rather than a flow.
    e = dc.Resource("e")
    stor = dc.storage(
        name="batt",
        resource=e,
        reservoir=dc.Reservoir(capacity=4.0),
        cashflows=[dc.Cost(name="holding", driver=("level", e))],
    )
    m = dc.System(
        [dc.source(name="src", resource=e, flow=dc.Port(capacity=5.0)), stor], [e], [0]
    ).build("price_taker").model
    var = get_cashflow_dispatch_value(m, stor, stor.cashflows[0], 0)
    assert var is m.level[("batt", "e"), 0]


@pytest.mark.unit()
@pytest.mark.parametrize(
    "stor_kwargs",
    [
        {"reservoir": dc.Reservoir(name="soc", capacity=4.0)},
        {
            "reservoir": dc.Reservoir(capacity=4.0),
            "charge": dc.Port(name="charge", capacity=4.0),
        },
    ],
    ids=["named-reservoir", "named-charge-port"],
)
def test_storage_with_named_port_or_reservoir_builds(stor_kwargs):
    # level_balance resolves charge/discharge flows by resource+direction
    e = dc.Resource("e")
    stor = dc.storage(name="batt", resource=e, **stor_kwargs)
    m = dc.System(
        [dc.source(name="src", resource=e, flow=dc.Port(capacity=5.0)), stor], [e], [0]
    ).build("price_taker").model
    assert m.level_balance[("batt", stor.reservoirs[0].key), 0] is not None


@pytest.mark.unit()
def test_driver_resolves_flow_on_named_port():
    # driver=(side, resource) resolves through the port's real key
    e = dc.Resource("e")
    src = dc.source(
        name="s3",
        resource=e,
        flow=dc.Port(name="gen", capacity=1.0),
        cashflows=[dc.Revenue(name="r", driver=("out", e), price_profile=[1.0])],
    )
    m = dc.System(
        [src, dc.sink(name="d", resource=e, flow=dc.Port(capacity=5.0))], [e], [0]
    ).build("price_taker").model
    var = get_cashflow_dispatch_value(m, src, src.cashflows[0], 0)
    assert var is m.flow[("s3", "gen", "out"), 0]


@pytest.mark.unit()
def test_driver_resolves_level_on_named_reservoir():
    # driver=("level", resource) resolves through the reservoir's real key.
    e = dc.Resource("e")
    stor = dc.storage(
        name="b",
        resource=e,
        reservoir=dc.Reservoir(name="soc", capacity=4.0),
        cashflows=[dc.Cost(name="hold", driver=("level", e), price_profile=[1.0])],
    )
    m = dc.System(
        [dc.source(name="src", resource=e, flow=dc.Port(capacity=5.0)), stor], [e], [0]
    ).build("price_taker").model
    var = get_cashflow_dispatch_value(m, stor, stor.cashflows[0], 0)
    assert var is m.level[("b", "soc"), 0]


@pytest.mark.unit()
def test_driver_missing_side_raises():
    # A driver pointing at a side the component doesn't have (here "in" on a source)
    # gives a clear error naming the available flows, not an opaque KeyError.
    e = dc.Resource("e")
    src = dc.source(
        name="s4",
        resource=e,
        flow=dc.Port(capacity=1.0),
        cashflows=[dc.Cost(name="c", driver=("in", e), price_profile=[1.0])],
    )
    sys = dc.System([src, dc.sink(name="d", resource=e, flow=dc.Port(capacity=5.0))], [e], [0])
    with pytest.raises(ValueError, match="matches no flow"):
        sys.build("price_taker")


