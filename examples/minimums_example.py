# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""This example demonstrates how to force the activity of Components to exceed a minimum value."""

import dove.core as dc


def build_system() -> dc.System:
    """Build the minimum-activity demo system."""
    res = dc.Resource(name="res")
    production = dc.source(
        name="production",
        resource=res,
        flow=dc.Port(
            capacity=6,
            capacity_factor=[0.75, 1.0, 0.75],
            min_capacity_factor=[0.5, 0.5, 0.5],
        ),
        cashflows=[
            dc.Cost(
                name="OM_costs",
                price_profile=[2, 2, 2],
            )
        ],
    )

    market_1 = dc.sink(
        name="market_1",
        resource=res,
        flow=dc.Port(
            profile=[3, 3, 4],
            min_profile=[1, 2, 2],
        ),
        cashflows=[
            dc.Revenue(
                name="price_spike",
                price_profile=[1, 1, 8],
            )
        ],
    )

    market_2 = dc.sink(
        name="market_2",
        resource=res,
        flow=dc.Port(
            capacity=2,
            min_capacity_factor=[0.25, 0.5, 0.5],
        ),
        cashflows=[
            dc.Revenue(
                name="sales",
                price_profile=[1, 3, 3],
            )
        ],
    )

    return dc.System(
        components=[production, market_1, market_2],
        resources=[res],
        dispatch_window=[0, 1, 2],
    )


if __name__ == "__main__":
    results = build_system().solve(model_type="price_taker")
    print(results)
