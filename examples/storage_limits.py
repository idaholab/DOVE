#!/usr/bin/env python
# Copyright 2024, Battelle Energy Alliance, LLC
""" """

import dove.core as dc


def build_system() -> dc.System:
    """Build the storage charge/discharge-rate demo system."""
    # Time series data:
    prices = [0, 0, 0, 2, 1]

    # Resources
    resrc = dc.Resource(name="resource")

    # Cashflows
    sales = dc.Revenue(
        name="sales",
        price_profile=prices,
        driver=("in", resrc),
    )

    # Components. Charge/discharge rates are absolute: the old max_charge_rate=0.25
    # and max_discharge_rate=0.5 were fractions of the level capacity (4), i.e. 1.0
    # and 2.0 in flow units.
    src = dc.source(
        name="source",
        resource=resrc,
        flow=dc.Port(
            capacity=2,
            fixed=True,
        ),
    )

    storg = dc.storage(
        name="storage",
        resource=resrc,
        reservoir=dc.Reservoir(capacity=4),
        charge=dc.Port(capacity=1.0),
        discharge=dc.Port(capacity=2.0),
    )

    snk = dc.sink(
        name="sink",
        resource=resrc,
        flow=dc.Port(profile=[10, 10, 10, 10, 10]),
        cashflows=[sales],
    )

    return dc.System(
        components=[src, storg, snk],
        resources=[resrc],
        dispatch_window=[0, 1, 2, 3, 4],
    )


if __name__ == "__main__":
    results = build_system().solve(model_type="price_taker")
    print(results)
