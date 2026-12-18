# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""This example demonstrates how to use capacity factors for Components."""

import numpy as np

import dove.core as dc


def build_system() -> dc.System:
    """Build the capacity-factor demo system."""
    elec = dc.Resource(name="electricity")

    # This is a capacity factor time series, which is accepted directly
    wind_cap_fac_ts = np.array(
        [
            7.55000000e-10,
            6.27905200e-02,
            1.25333234e-01,
            1.87381315e-01,
            2.48689888e-01,
            3.09016995e-01,
            3.68124553e-01,
            4.25779292e-01,
            4.81753675e-01,
            5.35826796e-01,
            5.87785253e-01,
            6.37423990e-01,
            6.84547106e-01,
            7.28968628e-01,
            7.70513243e-01,
            8.09016995e-01,
            8.44327926e-01,
            8.76306680e-01,
            9.04827053e-01,
            9.29776486e-01,
            9.51056517e-01,
        ]
    )

    # This is a real capacity time series, which must be normalized
    solar_generation_ts = np.array(
        [
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.82579345,
            4.01695425,
            6.77281572,
            8.79473751,
            9.86361303,
            9.86361303,
            8.79473751,
            6.77281572,
            4.01695425,
            0.82579345,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
        ]
    )

    # Normalize solar capacity time series
    solar_installed_capacity = np.max(solar_generation_ts)
    solar_cap_fac_ts = solar_generation_ts / solar_installed_capacity  # Elementwise division

    wind = dc.source(
        name="wind",
        resource=elec,
        flow=dc.Port(
            capacity=10,
            capacity_factor=wind_cap_fac_ts,
        ),
    )

    solar = dc.source(
        name="solar",
        resource=elec,
        flow=dc.Port(
            capacity=solar_installed_capacity,
            capacity_factor=solar_cap_fac_ts,
        ),
    )

    npp = dc.source(
        name="npp",
        resource=elec,
        flow=dc.Port(capacity=20),
        cashflows=[
            dc.Cost(
                name="var_OM",
                alpha=3.5e3,
            )
        ],
    )

    grid = dc.sink(
        name="grid",
        resource=elec,
        flow=dc.Port(
            profile=[40] * len(wind_cap_fac_ts),
            fixed=True,
        ),
        cashflows=[
            dc.Revenue(
                name="e_sales",
                alpha=50e3,
            )
        ],
    )

    importelec = dc.source(
        name="import",
        resource=elec,
        flow=dc.Port(capacity=100),
        cashflows=[
            dc.Cost(
                name="import",
                alpha=1e6,
            )
        ],
    )

    exportelec = dc.sink(
        name="export",
        resource=elec,
        flow=dc.Port(profile=[100] * len(wind_cap_fac_ts)),
        cashflows=[
            dc.Cost(
                name="export",
                alpha=1e6,
            )
        ],
    )

    return dc.System(
        components=[wind, solar, npp, grid, importelec, exportelec],
        resources=[elec],
        dispatch_window=np.arange(0, len(wind_cap_fac_ts)),
    )


if __name__ == "__main__":
    results = build_system().solve()
    print(results)
