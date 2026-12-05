# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
These tests check that the optimization is working properly given a
variety of cashflow configurations on components in the system.
"""

import numpy as np
import pandas as pd
import pytest

import dove.core as dc


@pytest.fixture()
def generic_system_setup():
    def _generic_system_setup(
        source_cfs=None,
        converter_cfs=None,
        storage_cfs=None,
        sink_cfs=None,
        times=1,
        storage_initial=0.0,
    ):
        # Creates a generic system that can be used for simple tests on economics edge cases

        # Resources
        steam = dc.Resource(name="steam")
        electricity = dc.Resource(name="electricity")

        # Source: force the system to do something with a minimum on the out flow.
        source = dc.source(
            name="steam_source",
            resource=steam,
            flow=dc.Port(capacity=100, min_capacity_factor=np.full(times, 0.5)),
            cashflows=source_cfs or (),
        )

        converter = dc.converter(
            name="steam_to_elec_converter",
            consumes=[steam],
            produces=[electricity],
            principal=dc.Port(resource=steam, capacity=100),
            transfer_fn=dc.RatioTransfer(
                input_resources={steam: 1.0}, output_resources={electricity: 0.5}
            ),
            cashflows=converter_cfs or (),
        )

        # Storage: rates were fractions of capacity (0.5 * 40 = 20 absolute each way);
        # initial was a fraction of capacity, now absolute (0.0 fraction -> 0.0 absolute).
        # initial is pinned by default so the SOC trajectory has a unique optimum -- without
        # an explicit value, and with no cashflow on the level/charge/discharge directly, the
        # solver may place the periodic wraparound point at any timestep with no objective
        # change, making exact per-timestep levels non-reproducible across solver builds. Pass
        # storage_initial=None to exercise that free-default (see the free-initial test).
        storage = dc.storage(
            name="elec_storage",
            resource=electricity,
            reservoir=dc.Reservoir(capacity=40, rte=0.9, initial=storage_initial),
            charge=dc.Port(capacity=20),
            discharge=dc.Port(capacity=20),
            cashflows=storage_cfs or (),
        )

        sink = dc.sink(
            name="elec_sink",
            resource=electricity,
            flow=dc.Port(profile=np.full(times, 100)),
            cashflows=sink_cfs or (),
        )

        dispatch_window = np.arange(0, times)

        return dc.System(
            components=[source, converter, storage, sink],
            resources=[steam, electricity],
            dispatch_window=dispatch_window,
        )

    return _generic_system_setup


@pytest.mark.integration()
def test_with_no_cfs(generic_system_setup):
    sys = generic_system_setup(source_cfs=[], sink_cfs=[])
    results = sys.solve("price_taker")
    print(results)

    # Storage charge is an "in" port (sign-flipped -> consumes), discharge an "out"
    # port (produces), and SOC is the reservoir level.
    expected = pd.DataFrame(
        {
            "steam_source_steam_produces": [50.0],
            "steam_to_elec_converter_electricity_produces": [25.0],
            "steam_to_elec_converter_steam_consumes": [-50.0],
            "elec_storage_electricity_level": [0.0],
            "elec_storage_electricity_consumes": [0.0],
            "elec_storage_electricity_produces": [0.0],
            "elec_sink_electricity_consumes": [-25.0],
            "net_cashflow": [0.0],
            "objective": [0.0],
        }
    )

    pd.testing.assert_frame_equal(results, expected, check_like=True, atol=1e-8)


@pytest.mark.integration()
def test_with_costs_only(generic_system_setup):
    times = 4

    source_cost = dc.Cost(name="steam_source_fuel_cost", price_profile=np.arange(1 + times, 1))
    sink_cost = dc.Cost(name="export_cost", alpha=1)

    sys = generic_system_setup(source_cfs=[source_cost], sink_cfs=[sink_cost], times=times)
    results = sys.solve("price_taker")
    print(results)

    expected = pd.DataFrame(
        {
            "steam_source_steam_produces": [50.0, 50.0, 50.0, 50.0],
            "steam_to_elec_converter_electricity_produces": [25.0, 25.0, 25.0, 25.0],
            "steam_to_elec_converter_steam_consumes": [-50.0, -50.0, -50.0, -50.0],
            "elec_storage_electricity_level": [0.0, 0.0, 2.108185, 0.0],
            "elec_storage_electricity_consumes": [-20.0, -20.0, -20.0, -20.0],
            "elec_storage_electricity_produces": [18.0, 18.0, 16.0, 20.0],
            "elec_sink_electricity_consumes": [-23.0, -23.0, -21.0, -25.0],
            "net_cashflow": [-73.0, -73.0, -71.0, -75.0],
            "objective": [-292.0, -292.0, -292.0, -292.0],
        }
    )

    pd.testing.assert_frame_equal(results, expected, check_like=True, atol=1e-8)


@pytest.mark.integration()
def test_with_costs_only_and_free_initial(generic_system_setup):
    """
    Same scenario as test_with_costs_only, but elec_storage's initial level is left at its
    default (None / optimizer-chosen) instead of pinned to 0.0. Since no cashflow targets
    elec_storage's level/charge/discharge directly, and the source's cost here has no real
    per-timestep variation (an empty price_profile), there's no economic signal distinguishing
    *when* storage charges/discharges or what level trajectory it follows -- many
    equally-optimal schedules exist (same objective, same multiset of per-timestep net_cashflow
    values, just permuted across timesteps). Different solver builds have been observed to land
    on different, equally valid schedules here, so this test only asserts the columns that are
    genuinely pinned down (non-storage production, objective) and separately verifies the
    solver's actual level trajectory is internally self-consistent, rather than asserting one
    specific per-timestep charge/discharge/level trajectory.
    """
    times = 4

    source_cost = dc.Cost(name="steam_source_fuel_cost", price_profile=np.arange(1 + times, 1))
    sink_cost = dc.Cost(name="export_cost", alpha=1)

    sys = generic_system_setup(
        source_cfs=[source_cost],
        sink_cfs=[sink_cost],
        times=times,
        storage_initial=None,
    )
    results = sys.solve("price_taker")
    print(results)

    # Columns pinned down regardless of which equally-optimal storage schedule is found.
    expected = pd.DataFrame(
        {
            "steam_source_steam_produces": [50.0, 50.0, 50.0, 50.0],
            "steam_to_elec_converter_electricity_produces": [25.0, 25.0, 25.0, 25.0],
            "steam_to_elec_converter_steam_consumes": [-50.0, -50.0, -50.0, -50.0],
            "objective": [-292.0, -292.0, -292.0, -292.0],
        }
    )
    pd.testing.assert_frame_equal(results[expected.columns], expected, atol=1e-8)

    # net_cashflow sums to the same total regardless of per-timestep schedule.
    assert abs(results["net_cashflow"].sum() - -292.0) < 1e-6

    # Verify the level trajectory the solver actually returned is internally consistent with
    # the level-balance recurrence, whatever specific schedule it happens to be. Charge is the
    # "in" flow (reported as a negative consumes column); discharge the "out" produces column.
    storage = sys.comp_map["elec_storage"]
    rte_sqrt = storage.reservoirs[0].rte**0.5
    level = results["elec_storage_electricity_level"].tolist()
    charge = [-v for v in results["elec_storage_electricity_consumes"].tolist()]
    discharge = results["elec_storage_electricity_produces"].tolist()

    prev_level = level[-1]  # periodic=True ties the wraparound point to level[last]
    for t in range(times):
        expected_level_t = prev_level + charge[t] * rte_sqrt - discharge[t] / rte_sqrt
        assert abs(expected_level_t - level[t]) < 1e-6, (
            f"level balance violated at t={t}: expected {expected_level_t}, got {level[t]}"
        )
        prev_level = level[t]


@pytest.mark.integration()
def test_with_revenues_only(generic_system_setup):
    times = 4

    elec_sales = dc.Revenue(name="elec_sales", price_profile=np.array([1, 1, 3, 1]))

    sys = generic_system_setup(sink_cfs=[elec_sales], times=times)
    results = sys.solve("price_taker")
    print(results)

    expected = pd.DataFrame(
        {
            "steam_source_steam_produces": [100.0, 100.0, 100.0, 100.0],
            "steam_to_elec_converter_electricity_produces": [50.0, 50.0, 50.0, 50.0],
            "steam_to_elec_converter_steam_consumes": [-100.0, -100.0, -100.0, -100.0],
            "elec_storage_electricity_level": [2.108185, 21.081851, 0.0, 0.0],
            "elec_storage_electricity_consumes": [-2.222222, -20.0, 0.0, 0.0],
            "elec_storage_electricity_produces": [0.0, 0.0, 20.0, 0.0],
            "elec_sink_electricity_consumes": [-47.777778, -30.0, -70.0, -50.0],
            "net_cashflow": [47.777778, 30.0, 210.0, 50.0],
            "objective": [337.777778, 337.777778, 337.777778, 337.777778],
        }
    )

    pd.testing.assert_frame_equal(results, expected, check_like=True, atol=1e-8)


@pytest.mark.integration()
def test_cashflow_combos(generic_system_setup):
    times = 4

    source1_fuel_cost = dc.Cost(name="source1_fuel_cost", price_profile=[1, 3, 2, 1])
    source1_input_elec_cost = dc.Cost(name="source1_input_elec_cost", alpha=2)

    source2_fuel_cost = dc.Cost(name="source2_fuel_cost", price_profile=[3, 4, 3, 5])
    source2_revenue = dc.Revenue(
        name="source2_revenue", alpha=1
    )  # Not sure what practical scenario this would refer to

    sink_elec_sales_regular = dc.Revenue(
        name="sink1_elec_sales_regular", price_profile=[10, 10.5, 11, 11.5]
    )
    sink_elec_sales_spike = dc.Revenue(name="sink1_elec_sales_spike", price_profile=[0, 10, 0, 0])

    sys = generic_system_setup(
        source_cfs=[source1_fuel_cost, source1_input_elec_cost],
        sink_cfs=[sink_elec_sales_regular, sink_elec_sales_spike],
        times=times,
    )

    sys.add_component(
        dc.source(
            name="elec_source",
            resource=sys.res_map["electricity"],
            flow=dc.Port(capacity=20, min_capacity_factor=np.full(times, 0.5)),
            cashflows=[source2_fuel_cost, source2_revenue],
        )
    )
    results = sys.solve()
    print(results)

    expected = pd.DataFrame(
        {
            "steam_source_steam_produces": [100.0, 100.0, 100.0, 100.0],
            "elec_source_electricity_produces": [20.0, 20.0, 20.0, 20.0],
            "steam_to_elec_converter_electricity_produces": [50.0, 50.0, 50.0, 50.0],
            "steam_to_elec_converter_steam_consumes": [-100.0, -100.0, -100.0, -100.0],
            "elec_storage_electricity_level": [18.973666, 0.0, 0.0, 0.0],
            "elec_storage_electricity_consumes": [-20.0, 0.0, 0.0, 0.0],
            "elec_storage_electricity_produces": [0.0, 18.0, 0.0, 0.0],
            "elec_sink_electricity_consumes": [-50.0, -88.0, -70.0, -70.0],
            "net_cashflow": [160.0, 1244.0, 330.0, 425.0],
            "objective": [2159.0, 2159.0, 2159.0, 2159.0],
        }
    )

    pd.testing.assert_frame_equal(results, expected, check_like=True, atol=1e-8)
