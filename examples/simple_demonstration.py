# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
Demonstrates a minimal example of using DOVE. See images/energy_flow_diagram_minimal.png
for a diagram of resource flows in the system set up here.
"""

from pathlib import Path

import dove.core as dc

OUTPUT_DIR = Path(__file__).parent / "output"


def build_system() -> dc.System:
    """Build the minimal demonstration system."""
    steam = dc.Resource(name="steam")
    elec = dc.Resource(name="electricity")

    nuclear = dc.source(
        name="nuclear",
        resource=steam,
        flow=dc.Port(capacity=3),
    )
    gen = dc.converter(
        name="generator",
        consumes=[steam],
        produces=[elec],
        principal=dc.Port(
            resource=elec,
            capacity=3,
        ),
        transfer_fn=dc.RatioTransfer(
            input_resources={steam: 2.5},
            output_resources={elec: 1.0},
        ),
    )
    wind = dc.source(
        name="wind",
        resource=elec,
        flow=dc.Port(
            capacity=2,
            capacity_factor=[0.5, 1.0],
        ),
    )
    battery = dc.storage(
        name="battery",
        resource=elec,
        reservoir=dc.Reservoir(
            capacity=1,
            rte=0.9,
        ),
    )
    grid = dc.sink(
        name="grid",
        resource=elec,
        flow=dc.Port(profile=[3, 6]),
        cashflows=[
            dc.Revenue(
                name="elec_sales",
                alpha=1.0,
            )
        ],
    )

    return dc.System(
        components=[nuclear, gen, wind, battery, grid],
        resources=[steam, elec],
        dispatch_window=[0, 1],
    )


if __name__ == "__main__":
    results = build_system().solve(model_type="price_taker")
    print(results)
    OUTPUT_DIR.mkdir(exist_ok=True)
    results.to_csv(OUTPUT_DIR / "simple_demo.csv")
