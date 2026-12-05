# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
``dove.models.price_taker.builder``
========================

Price Taker Builder Module

This module provides a builder class for creating price taker optimization models
within the DOVE framework. A price taker represents a market participant that
accepts energy market prices as given and optimizes operations accordingly.

The PriceTakerBuilder constructs a Pyomo optimization model with:
- Sets for flows, reservoirs, resources, and time periods
- Variables for port flows and reservoir levels
- Constraints for resource balances, flow envelopes, and reservoir dynamics
- An economic objective function optimizing market participation

Storage is not special-cased: its charge and discharge are ordinary port flows
on the shared resource bus, and its stored level is an ordinary reservoir.

Notes
-----
The price taker model focuses on economic optimization of resource flows
without attempting to influence market prices.

See Also
dove.models.base.BaseModelBuilder : Parent class providing the base builder interface
"""

from typing import Any, Self

import pandas as pd
import pyomo.environ as pyo

from dove.models import register_builder
from dove.models.base import BaseModelBuilder

from . import rulelib as prl


@register_builder("price_taker")
class PriceTakerBuilder(BaseModelBuilder):
    """
    Builder class for creating price taker optimization models.

    This class implements the builder pattern to construct a price taker optimization
    model step by step. A price taker model represents a participant in an energy
    market that accepts prices as given and optimizes their operations accordingly.

    The builder adds sets, variables, constraints, and an objective function to
    the optimization model, and provides methods to solve it and extract results.

    Attributes
    ----------
    model : pyo.ConcreteModel
        The Pyomo concrete model being constructed.
    system : object
        The energy system being modeled, containing components, resources, and time indices.

    Examples
    --------
    >>> builder = PriceTakerBuilder(system)
    >>> model = builder.build().solve()
    >>> results = builder.extract_results()
    """

    def build(self) -> Self:
        """
        Build the price taker optimization model.

        Creates a Pyomo concrete model and adds the necessary sets, variables,
        constraints, and objective function to formulate the price taker
        optimization problem.

        Returns
        -------
        Self
            The builder instance, allowing for method chaining.
        """
        self.model: pyo.ConcreteModel = pyo.ConcreteModel()
        self.model.system = self.system

        self._add_sets()
        self._add_variables()
        self._add_transfer_block()
        self._add_constraints()
        self._add_objective()

        return self

    def solve(self, **kw: Any) -> pyo.ConcreteModel:
        """
        Solve the built optimization model.

        Parameters
        ----------
        **kw : Any
            Keyword arguments for the solver configuration.
            - solver : str, optional
                The solver to use for optimization, default is 'cbc'.

        Returns
        -------
        pyo.ConcreteModel
            The solved Pyomo model.
        """
        self.solver = pyo.SolverFactory(kw.pop("solver", "cbc"))
        return self.solver.solve(self.model, **kw)

    def extract_results(self) -> pd.DataFrame:
        """
        Extract results from the solved model into a DataFrame.

        Collects each port's flow (signed by direction) and each reservoir's level.

        Returns
        -------
        pd.DataFrame
            A DataFrame containing the optimization results with time index
            and columns for each component-resource flow and storage variables.
        """
        m = self.model
        data = {}
        T = self.system.dispatch_window
        net_cashflow = [0.0] * len(T)
        for comp in self.system.components:
            for port in comp.ports:
                # Everything is a positive flow; flip the sign on "in" ports so the
                # column reads as a consumption.
                sign = -1 if port.direction == "in" else 1
                label = "consumes" if port.direction == "in" else "produces"
                key = (comp.name, port.key, port.direction)
                vals = [pyo.value(m.flow[key, t]) * sign for t in T]
                data[f"{comp.name}_{port.key}_{label}"] = vals

            for reservoir in comp.reservoirs:
                lkey = (comp.name, reservoir.key)
                data[f"{comp.name}_{reservoir.key}_level"] = [
                    pyo.value(m.level[lkey, t]) for t in T
                ]

            for cf in comp.cashflows:
                for t in T:
                    dispatch = pyo.value(prl.get_cashflow_dispatch_value(m, comp, cf, t))
                    net_cashflow[t] += cf.evaluate(t, dispatch)

        data["net_cashflow"] = net_cashflow
        data["objective"] = [float(pyo.value(m.objective))]
        return pd.DataFrame(data, index=T)

    def _add_sets(self) -> None:
        """
        Add sets to the optimization model.

        Creates sets for:
        - FLOW: flows, keyed (component, port_key, direction)
        - LEVEL: reservoirs, keyed (component, reservoir_key)
        - RAMP_FLOW: the subset of flows that declare a ramp frequency (gets
          MILP binaries). Scoped per flow, so a model pays for binaries only on
          the flows that ask for them.
        - R: Resources
        - T: Time periods (ordered)
        """
        system = self.model.system

        self.model.FLOW = pyo.Set(initialize=system.flow_keys, dimen=3)
        self.model.LEVEL = pyo.Set(initialize=system.level_keys, dimen=2)
        ramp_flows = [
            key for key, port in system.port_map.items() if getattr(port, "ramp_freq", 0) > 0
        ]
        self.model.RAMP_FLOW = pyo.Set(initialize=ramp_flows, dimen=3)
        self.model.R = pyo.Set(initialize=[r.name for r in self.system.resources])
        self.model.T = pyo.Set(initialize=self.system.dispatch_window, ordered=True)

    def _add_variables(self) -> None:
        """
        Add decision variables to the optimization model.

        Creates variables for:
        - flow: one per port, keyed (component, port_key, direction)
        - level: one per reservoir, keyed (component, reservoir_key)
        - initial_level: starting level per reservoir (absolute, bounded by capacity)
        - ramp_up/ramp_down: track ramping between time periods (RAMP_FLOW only)
        - ramp_up_bin/ramp_down_bin: binary indicators for ramping events (RAMP_FLOW only)
        - steady_bin: binary indicator for steady state operation (RAMP_FLOW only)
        """
        m = self.model
        # One flow var per port; one level var per reservoir. Storage's charge and
        # discharge are ordinary port flows, so there is no separate soc/charge/
        # discharge family and no STORAGE/NON_STORAGE split.
        m.flow = pyo.Var(m.FLOW, m.T, within=pyo.NonNegativeReals)
        m.level = pyo.Var(m.LEVEL, m.T, within=pyo.NonNegativeReals)

        # initial_level is ABSOLUTE (unlike DOVE's fractional initial_stored), so
        # its upper bound must be stated explicitly as the reservoir's level capacity.
        reservoir_map = self.system.reservoir_map

        def _init_bounds(_m: pyo.ConcreteModel, cname: str, rkey: str) -> tuple[float, float]:
            reservoir = reservoir_map[(cname, rkey)]
            assert reservoir.capacity is not None, (
                f"{cname}.{rkey}: storage requires a level capacity"
            )
            return (0.0, reservoir.capacity)

        m.initial_level = pyo.Var(m.LEVEL, within=pyo.NonNegativeReals, bounds=_init_bounds)

        # Ramp-tracking vars are declared only over the flows that set ramp_freq>0
        # (RAMP_FLOW), not the whole flow set. They track ramp events for the
        # frequency limit; the binaries force the flow difference to 0 when unset.
        # Not physical flows -- don't use them in the objective.
        if len(m.RAMP_FLOW) > 0:
            m.ramp_up = pyo.Var(m.RAMP_FLOW, m.T, within=pyo.NonNegativeReals)
            m.ramp_down = pyo.Var(m.RAMP_FLOW, m.T, within=pyo.NonNegativeReals)
            m.ramp_up_bin = pyo.Var(m.RAMP_FLOW, m.T, within=pyo.Binary)
            m.ramp_down_bin = pyo.Var(m.RAMP_FLOW, m.T, within=pyo.Binary)
            m.steady_bin = pyo.Var(m.RAMP_FLOW, m.T, within=pyo.Binary)

    def _add_transfer_block(self) -> None:
        """
        Add a block to the optimization model to handle constraints related to resource transfer.

        Only components that carry a transfer_fn get a block; storage's physics is
        the level balance, not a transfer.
        """
        m = self.model
        transfer_comps = [
            c.name for c in self.system.components if c.transfer_fn is not None
        ]
        m.TRANSFER_COMP = pyo.Set(initialize=transfer_comps)
        m.transfer = pyo.Block(m.TRANSFER_COMP, m.T, rule=prl.transfer_block_rule)

    def _add_constraints(self) -> None:
        """
        Add constraints to the optimization model.

        Adds various constraints including:
        - Resource transfer constraints
        - Flow capacity and minimum constraints (per flow, charge/discharge included)
        - Resource balance constraints
        - Reservoir level balance, level limit, and level minimum constraints
        - Initial and periodic level constraints
        - Ramping constraints (rate limits and frequency limits)
        - Steady state definition and state selection
        """
        m = self.model

        # Envelope constraints, per flow. Capacity and minimum apply to every
        # flow (storage charge/discharge included -- that is what folds the old
        # charge_limit/discharge_limit/soc minimum into one uniform pair).
        m.capacity = pyo.Constraint(m.FLOW, m.T, rule=prl.capacity_rule)
        m.minimum = pyo.Constraint(m.FLOW, m.T, rule=prl.minimum_rule)

        m.resource_balance = pyo.Constraint(m.R, m.T, rule=prl.balance_rule)

        # Reservoir Constraints
        m.level_balance = pyo.Constraint(m.LEVEL, m.T, rule=prl.level_balance_rule)
        m.level_limit = pyo.Constraint(m.LEVEL, m.T, rule=prl.level_limit_rule)
        m.level_minimum = pyo.Constraint(m.LEVEL, m.T, rule=prl.level_minimum_rule)
        m.initial_storage = pyo.Constraint(m.LEVEL, rule=prl.initial_storage_rule)
        m.periodic_storage = pyo.Constraint(m.LEVEL, rule=prl.periodic_storage_rule)

        # Ramp rate limits, per flow. Scoped to flows on components with no
        # reservoir, reproducing today's exclusion of storage from ramp rules (PARITY: a
        # uniform ramp_limit=1.0 default would otherwise emit storage ramp rows
        # absent from the baseline -- see rulelib _ramps_apply).
        m.ramp_up_limit = pyo.Constraint(m.FLOW, m.T, rule=prl.ramp_up_rule)
        m.ramp_down_limit = pyo.Constraint(m.FLOW, m.T, rule=prl.ramp_down_rule)

        # Ramp Frequency Constraints -- only over RAMP_FLOW (the flows with binaries).
        m.ramp_track_up = pyo.Constraint(m.RAMP_FLOW, m.T, rule=prl.ramp_track_up_rule)
        m.ramp_track_down = pyo.Constraint(m.RAMP_FLOW, m.T, rule=prl.ramp_track_down_rule)
        m.ramp_bin_up = pyo.Constraint(m.RAMP_FLOW, m.T, rule=prl.ramp_bin_up_rule)
        m.ramp_bin_down = pyo.Constraint(m.RAMP_FLOW, m.T, rule=prl.ramp_bin_down_rule)
        m.state_selection = pyo.Constraint(m.RAMP_FLOW, m.T, rule=prl.state_selection_rule)
        m.steady_state_upper = pyo.Constraint(m.RAMP_FLOW, m.T, rule=prl.steady_state_upper_rule)
        m.steady_state_lower = pyo.Constraint(m.RAMP_FLOW, m.T, rule=prl.steady_state_lower_rule)
        m.ramp_freq_window = pyo.Constraint(m.RAMP_FLOW, m.T, rule=prl.ramp_freq_window_rule)

    def _add_objective(self) -> None:
        """
        Add the objective function to the optimization model.

        Sets a maximization objective based on the price taker objective rule
        defined in the rulelib module.
        """
        self.model.objective = pyo.Objective(rule=prl.objective_rule, sense=pyo.maximize)
