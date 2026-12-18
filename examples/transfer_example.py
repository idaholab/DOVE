# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
""" """

from pathlib import Path

import dove.core as dc

OUTPUT_DIR = Path(__file__).parent / "output"


def build_system() -> dc.System:
    """Build the transfer-function demo system (ratio + polynomial transfers)."""
    funding = dc.Resource(name="funding")
    labor = dc.Resource(name="labor")
    collaboration = dc.Resource(name="collaboration")
    work = dc.Resource(name="work")

    funding_source = dc.source(
        name="FundingSource",
        resource=funding,
        flow=dc.Port(
            capacity=200,
            fixed=True,
        ),
    )

    labor_source = dc.source(
        name="LaborSource",
        resource=labor,
        flow=dc.Port(
            capacity=500,
            fixed=True,
        ),
    )

    collaboration_source = dc.source(
        name="CollaborationSource",
        resource=collaboration,
        flow=dc.Port(
            capacity=100,
            fixed=True,
        ),
    )

    balance_ratio_1 = dc.converter(
        name="BalanceRatio1",
        consumes=[funding],
        produces=[work],
        principal=dc.Port(
            resource=funding,
            capacity=100,
        ),
        transfer_fn=dc.RatioTransfer(
            input_resources={funding: 1.0},
            output_resources={work: 0.25},
        ),
    )

    balance_ratio_2 = dc.converter(
        name="BalanceRatio2",
        consumes=[collaboration],
        produces=[funding, work],
        principal=dc.Port(
            resource=collaboration,
            capacity=100,
        ),
        transfer_fn=dc.RatioTransfer(
            input_resources={collaboration: 1.0},
            output_resources={funding: 0.2, work: 0.1},
        ),
    )

    quadratic = dc.converter(
        name="Quadratic",
        consumes=[funding, labor],
        produces=[work],
        principal=dc.Port(
            resource=funding,
            capacity=100,
        ),
        transfer_fn=dc.PolynomialTransfer(
            terms=[
                (0.9, {funding: 1}),
                (1, {labor: 1}),
                (1e-6, {funding: 1, labor: 2}),
            ]
        ),
    )

    work_sink = dc.sink(
        name="Milestones",
        resource=work,
        flow=dc.Port(profile=[6e3]),
        cashflows=[
            dc.Revenue(
                name="proposals",
                alpha=1.0,
            )
        ],
    )

    funding_sink = dc.sink(
        name="Outsource",
        resource=funding,
        flow=dc.Port(profile=[150]),
        cashflows=[
            dc.Cost(
                name="contracts",
                alpha=1.0,
            )
        ],
    )

    labor_sink = dc.sink(
        name="BusyWork",
        resource=labor,
        flow=dc.Port(profile=[500]),
        cashflows=[
            dc.Cost(
                name="other_work",
                alpha=1.0,
            )
        ],
    )

    return dc.System(
        components=[
            funding_source,
            labor_source,
            collaboration_source,
            balance_ratio_1,
            balance_ratio_2,
            quadratic,
            work_sink,
            funding_sink,
            labor_sink,
        ],
        resources=[funding, labor, collaboration, work],
    )


if __name__ == "__main__":
    results = build_system().solve(solver="ipopt")
    print(results)
    OUTPUT_DIR.mkdir(exist_ok=True)
    results.to_csv(OUTPUT_DIR / "example_transfers.csv")
