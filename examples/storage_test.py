# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
""" """

import numpy as np

import dove.core as dc


def build_system() -> dc.System:
    """Build the storage arbitrage demo system."""
    ############################
    ### System Resources
    ############################
    elec = dc.Resource(name="electricity")
    steam = dc.Resource(name="steam")

    ############################
    ### Time-Series Profiles
    ############################
    linear_price = np.arange(0.1, 2.2, 0.1)
    spike_price = np.zeros(len(linear_price), dtype=np.float64)
    spike_price.put((0, 11, 20), 10)

    ##########################
    ### Component Definitions
    ##########################

    # A Source produces a single resource. A fixed port pins the flow to its
    # capacity at every timestep. There are no cashflows on producing steam here.
    steamer = dc.source(
        name="steamer",
        resource=steam,
        flow=dc.Port(
            capacity=100,
            fixed=True,
        ),
    )

    # A storage holds a single resource (one Reservoir) and dispatches it later
    # when advantageous.
    steam_storage = dc.storage(
        name="steam_storage",
        resource=steam,
        reservoir=dc.Reservoir(
            capacity=100,
            rte=0.9,
        ),
    )

    # A converter consumes and produces resources tied by a transfer function; the
    # principal (steam) port carries the capacity limit.
    gen = dc.converter(
        name="generator",
        consumes=[steam],
        produces=[elec],
        principal=dc.Port(
            resource=steam,
            capacity=90,
        ),
        transfer_fn=dc.RatioTransfer(
            input_resources={steam: 1.0},
            output_resources={elec: 0.5},
        ),
    )

    # A sink consumes one resource, typically a "grid"/"market" the system serves.
    # Revenue cashflows motivate the optimizer to dispatch to that market.
    market_linear = dc.sink(
        name="market_linear",
        resource=elec,
        flow=dc.Port(profile=[2] * len(linear_price)),
        cashflows=[
            dc.Revenue(
                name="esales",
                price_profile=linear_price,
            )
        ],  # Time Varying Revenue
    )

    market_spike = dc.sink(
        name="market_spike",
        resource=elec,
        flow=dc.Port(profile=[40] * len(linear_price)),
        cashflows=[
            dc.Revenue(
                name="esales",
                price_profile=spike_price,
            )
        ],  # Time Varying Revenue
    )

    steam_offload = dc.sink(
        name="steam_offload",
        resource=steam,
        flow=dc.Port(profile=[100] * len(linear_price)),
        cashflows=[
            dc.Revenue(
                name="steam_offload",
                alpha=0.01,
            )
        ],  # Constant Revenue
    )

    ############################
    ### System Definition
    ############################
    return dc.System(
        components=[steamer, steam_storage, gen, market_linear, market_spike, steam_offload],
        resources=[elec, steam],
        dispatch_window=np.arange(0, len(linear_price)),
    )


if __name__ == "__main__":
    results = build_system().solve()
    print(results)
