# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
``dove.models.price_taker.rulelib``
====================================

Rule functions for price-taker pyomo optimization models (port ontology).

Each rule is parameterized by the flow or reservoir it constrains and reads its
limits off the owning ``Port``/``Reservoir``, rather than off a component plus a
``capacity_resource`` pointer. The physics is unchanged from DOVE's hand-written
rules; only where each rule reads its parameters moved.

Index conventions:
    flow key  = (component_name, port_key, direction)   over ``m.FLOW``
    level key = (component_name, reservoir_key)          over ``m.LEVEL``
    ``m.flow[flow_key, t]`` and ``m.level[level_key, t]`` are the decision vars.
"""

from typing import TYPE_CHECKING, Any

import pyomo.environ as pyo

if TYPE_CHECKING:
    from dove.core.cashflow import CashFlow
    from dove.core.components import Component


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _port(m: pyo.ConcreteModel, cname: str, pkey: str, direction: str) -> Any:
    """
    Look up the Port object behind a flow key.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).

    Returns
    -------
    Port
        The Port that owns this flow's limit fields.
    """
    return m.system.port_map[(cname, pkey, direction)]


def _reservoir(m: pyo.ConcreteModel, cname: str, rkey: str) -> Any:
    """
    Look up the Reservoir object behind a level key.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (level key part 1).
    rkey : str
        Reservoir key (level key part 2).

    Returns
    -------
    Reservoir
        The Reservoir that owns this level's fields.
    """
    return m.system.reservoir_map[(cname, rkey)]


def _reservoir_flow_key(comp: Any, resource_name: str, direction: str) -> tuple[str, str, str]:
    """
    Flow key for a reservoir's charge ("in") / discharge ("out") flow.

    Resolved by (resource, direction) -- a port's key need not equal the resource
    name. The flow-uniqueness rule makes the match unique and ``Component.validate``
    guarantees both flows exist, so this always finds one.
    """
    p = next(
        p for p in comp.ports
        if p.direction == direction and p.resource is not None and p.resource.name == resource_name
    )
    return (comp.name, p.key, direction)


def _ramps_apply(m: pyo.ConcreteModel, cname: str) -> bool:
    """
    Report whether ramp-rate rules apply to flows on this component.

    Ramp rules are scoped to flows on components with no reservoir, so a
    storage charge/discharge port is never ramp-limited. Charge and discharge
    rates are already bounded by the port capacities; a future release may
    choose to ramp-limit them as well.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name.

    Returns
    -------
    bool
        True if the component has no reservoir (so ramp rules apply to its flows).
    """
    return not m.system.comp_map[cname].has_reservoir


# ---------------------------------------------------------------------------
# transfer
# ---------------------------------------------------------------------------
def transfer_block_rule(b: pyo.Block, cname: str, t: int) -> None:
    """
    Populate a per-(component, timestep) block with the transfer-function
    constraints tying the component's flows together.

    Builds the input/output flow dicts from the component's "in"/"out" ports.
    One port per resource (non-storage) keeps the Resource keys unambiguous, so
    the transfer function is used exactly as in DOVE.

    Parameters
    ----------
    b : pyo.Block
        The block to populate, indexed by (component, timestep).
    cname : str
        The name of the component the block applies to.
    t : int
        The time step the block applies to.

    Returns
    -------
    None
        The block is populated in place.
    """
    m = b.model()
    comp = m.system.comp_map[cname]
    input_res_quantities = {
        p.resource.name: m.flow[(cname, p.key, "in"), t]
        for p in comp.ports_by_direction("in")
    }
    output_res_quantities = {
        p.resource.name: m.flow[(cname, p.key, "out"), t]
        for p in comp.ports_by_direction("out")
    }

    tf_requirements = comp.transfer_fn(input_res_quantities, output_res_quantities)

    if tf_requirements:

        def transfer_rule(b: pyo.Block, i: int) -> pyo.Expression:  # noqa: ARG001
            return tf_requirements[i]

        b.transfer_constr = pyo.Constraint(range(len(tf_requirements)), rule=transfer_rule)


# ---------------------------------------------------------------------------
# flow envelope
# ---------------------------------------------------------------------------
def capacity_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Upper envelope on a flow: equality if ``port.fixed``, else ``<=``.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The flow's upper-envelope constraint at time ``t``, or
        ``pyo.Constraint.Skip`` for a flow with no capacity or profile (an
        unbounded flow, pinned only by a transfer function or the resource bus).
    """
    port = _port(m, cname, pkey, direction)
    if port.capacity is None and port._profile is None:
        # No envelope: a non-principal converter flow the transfer function pins,
        # or a deliberately unbounded secondary flow. Nothing to bound here.
        return pyo.Constraint.Skip
    cap = port.capacity_at_timestep(t)
    if port.fixed:
        return m.flow[(cname, pkey, direction), t] == cap
    return m.flow[(cname, pkey, direction), t] <= cap


def minimum_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Lower envelope on a flow; skipped when the flow is fixed.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The flow's lower-envelope constraint at time ``t``, or
        ``pyo.Constraint.Skip`` when the flow is fixed or has no envelope.
    """
    port = _port(m, cname, pkey, direction)
    if port.fixed or (port.capacity is None and port._profile is None):
        return pyo.Constraint.Skip
    return m.flow[(cname, pkey, direction), t] >= port.minimum_at_timestep(t)


# ---------------------------------------------------------------------------
# ramp rate limits
# ---------------------------------------------------------------------------
def ramp_up_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Limit the rise in a flow between timesteps to ``ramp_limit x nameplate``.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The upward ramp-rate constraint, or ``pyo.Constraint.Skip`` at the first
        timestep or for a flow on a component whose ramps do not apply.
    """
    if not _ramps_apply(m, cname) or t == m.T.first():
        return pyo.Constraint.Skip
    port = _port(m, cname, pkey, direction)
    if port.nameplate is None:
        return pyo.Constraint.Skip
    key = (cname, pkey, direction)
    max_ramp = port.ramp_limit * port.nameplate
    return m.flow[key, t] - m.flow[key, m.T.prev(t)] <= max_ramp


def ramp_down_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Limit the fall in a flow between timesteps to ``ramp_limit x nameplate``.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The downward ramp-rate constraint, or ``pyo.Constraint.Skip`` at the first
        timestep or for a flow on a component whose ramps do not apply.
    """
    if not _ramps_apply(m, cname) or t == m.T.first():
        return pyo.Constraint.Skip
    port = _port(m, cname, pkey, direction)
    if port.nameplate is None:
        return pyo.Constraint.Skip
    key = (cname, pkey, direction)
    max_ramp = port.ramp_limit * port.nameplate
    return m.flow[key, m.T.prev(t)] - m.flow[key, t] <= max_ramp


# ---------------------------------------------------------------------------
# ramp frequency (MILP) -- registered only over RAMP_FLOW
# ---------------------------------------------------------------------------
def ramp_track_up_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Track upward ramp magnitude into ``ramp_up``.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The upward ramp-tracking constraint, or ``pyo.Constraint.Skip`` at the
        first timestep.
    """
    if t == m.T.first():
        return pyo.Constraint.Skip
    key = (cname, pkey, direction)
    return m.ramp_up[key, t] >= m.flow[key, t] - m.flow[key, m.T.prev(t)]


def ramp_track_down_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Track downward ramp magnitude into ``ramp_down``.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The downward ramp-tracking constraint, or ``pyo.Constraint.Skip`` at the
        first timestep.
    """
    if t == m.T.first():
        return pyo.Constraint.Skip
    key = (cname, pkey, direction)
    return m.ramp_down[key, t] >= m.flow[key, m.T.prev(t)] - m.flow[key, t]


def ramp_bin_up_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Gate upward ramp magnitude by its binary indicator.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The gating constraint on the upward ramp, or ``pyo.Constraint.Skip`` at
        the first timestep.
    """
    if t == m.T.first():
        return pyo.Constraint.Skip
    port = _port(m, cname, pkey, direction)
    key = (cname, pkey, direction)
    return m.ramp_up[key, t] <= port.nameplate * m.ramp_up_bin[key, t]


def ramp_bin_down_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Gate downward ramp magnitude by its binary indicator.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The gating constraint on the downward ramp, or ``pyo.Constraint.Skip`` at
        the first timestep.
    """
    if t == m.T.first():
        return pyo.Constraint.Skip
    port = _port(m, cname, pkey, direction)
    key = (cname, pkey, direction)
    return m.ramp_down[key, t] <= port.nameplate * m.ramp_down_bin[key, t]


def ramp_freq_window_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Allow at most one ramp event within the trailing ``ramp_freq`` window.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The ramp-frequency constraint over the trailing window, or
        ``pyo.Constraint.Skip`` at the first timestep.
    """
    if t == m.T.first():
        return pyo.Constraint.Skip
    port = _port(m, cname, pkey, direction)
    key = (cname, pkey, direction)
    t_ord = m.T.ord(t)
    window_start_ord = max(1, t_ord - port.ramp_freq + 1)
    freq_window = [t2 for t2 in m.T if window_start_ord <= m.T.ord(t2) <= t_ord]
    return sum(m.ramp_up_bin[key, tw] + m.ramp_down_bin[key, tw] for tw in freq_window) <= 1


def steady_state_upper_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Forbid an upward ramp while the flow is in steady state.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The steady-state upper-bound constraint, or ``pyo.Constraint.Skip`` at the
        first timestep.
    """
    if t == m.T.first():
        return pyo.Constraint.Skip
    port = _port(m, cname, pkey, direction)
    key = (cname, pkey, direction)
    big_m = 2 * port.nameplate
    return m.ramp_up[key, t] <= big_m * (1 - m.steady_bin[key, t])


def steady_state_lower_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Forbid a downward ramp while the flow is in steady state.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The steady-state lower-bound constraint, or ``pyo.Constraint.Skip`` at the
        first timestep.
    """
    if t == m.T.first():
        return pyo.Constraint.Skip
    port = _port(m, cname, pkey, direction)
    key = (cname, pkey, direction)
    big_m = 2 * port.nameplate
    return m.ramp_down[key, t] >= -big_m * (1 - m.steady_bin[key, t])


def state_selection_rule(
    m: pyo.ConcreteModel, cname: str, pkey: str, direction: str, t: int
) -> pyo.Expression:
    """
    Require exactly one of {up, down, steady} per timestep.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (flow key part 1).
    pkey : str
        Port key (flow key part 2).
    direction : str
        Flow direction, "in" or "out" (flow key part 3).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The exactly-one-state selection constraint.
    """
    key = (cname, pkey, direction)
    return m.ramp_up_bin[key, t] + m.ramp_down_bin[key, t] + m.steady_bin[key, t] == 1


# ---------------------------------------------------------------------------
# resource balance
# ---------------------------------------------------------------------------
def balance_rule(m: pyo.ConcreteModel, rname: str, t: int) -> pyo.Expression:
    """
    Enforce the per-resource bus balance: sum(out flows) == sum(in flows).

    Storage's charge ("in") and discharge ("out") ports participate as ordinary
    flows, so there is no special storage_change term.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    rname : str
        The resource whose bus balance is enforced.
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The balance constraint for resource ``rname`` at time ``t``.
    """
    production = sum(
        m.flow[(cname, pkey, direction), t]
        for (cname, pkey, direction) in m.FLOW
        if direction == "out" and _port(m, cname, pkey, direction).resource.name == rname
    )
    consumption = sum(
        m.flow[(cname, pkey, direction), t]
        for (cname, pkey, direction) in m.FLOW
        if direction == "in" and _port(m, cname, pkey, direction).resource.name == rname
    )
    return production - consumption == 0


# ---------------------------------------------------------------------------
# reservoir (level) dynamics
# ---------------------------------------------------------------------------
def level_balance_rule(m: pyo.ConcreteModel, cname: str, rkey: str, t: int) -> pyo.Expression:
    """
    Enforce the level recurrence: level[t] == prev + in*sqrt(rte) - out/sqrt(rte).

    ``in``/``out`` are the reservoir's charge/discharge port flows. At t=0 the
    previous level is the absolute ``initial_level`` var.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (level key part 1).
    rkey : str
        Reservoir key (level key part 2).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The level-balance constraint at time ``t``.
    """
    reservoir = _reservoir(m, cname, rkey)
    lkey = (cname, rkey)
    if t == m.T.first():
        prev = m.initial_level[lkey]
    else:
        prev = m.level[lkey, m.T.prev(t)]
    comp = m.system.comp_map[cname]
    rname = reservoir.resource.name
    inflow = m.flow[_reservoir_flow_key(comp, rname, "in"), t]
    outflow = m.flow[_reservoir_flow_key(comp, rname, "out"), t]
    root_rte = reservoir.rte**0.5
    return m.level[lkey, t] == prev + (inflow * root_rte - outflow / root_rte)


def level_limit_rule(m: pyo.ConcreteModel, cname: str, rkey: str, t: int) -> pyo.Expression:
    """
    Bound the stored level from above by the reservoir's level capacity.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (level key part 1).
    rkey : str
        Reservoir key (level key part 2).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The level upper-bound constraint at time ``t``.
    """
    reservoir = _reservoir(m, cname, rkey)
    return m.level[(cname, rkey), t] <= reservoir.capacity_at_timestep(t)


def level_minimum_rule(m: pyo.ConcreteModel, cname: str, rkey: str, t: int) -> pyo.Expression:
    """
    Enforce a reserve floor on stored level; skipped when none is set.

    This is a new capability with no DOVE equivalent (DOVE registered
    ``min_capacity_factor`` over non-storage only).

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (level key part 1).
    rkey : str
        Reservoir key (level key part 2).
    t : int
        The time step the constraint applies to.

    Returns
    -------
    pyo.Expression
        The level reserve-floor constraint at time ``t``, or
        ``pyo.Constraint.Skip`` when no floor is set.
    """
    reservoir = _reservoir(m, cname, rkey)
    floor = reservoir.minimum_at_timestep(t)
    if floor == 0.0:
        return pyo.Constraint.Skip
    return m.level[(cname, rkey), t] >= floor


def initial_storage_rule(m: pyo.ConcreteModel, cname: str, rkey: str) -> pyo.Expression:
    """
    Pin the initial level to initial_stored x capacity, if a fraction was given.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (level key part 1).
    rkey : str
        Reservoir key (level key part 2).

    Returns
    -------
    pyo.Expression
        The initial-level constraint, or ``pyo.Constraint.Skip`` when the
        reservoir has no user-set initial level.
    """
    reservoir = _reservoir(m, cname, rkey)
    if reservoir.initial_stored is None:
        return pyo.Constraint.Skip
    return m.initial_level[(cname, rkey)] == reservoir.initial_stored * reservoir.capacity


def periodic_storage_rule(m: pyo.ConcreteModel, cname: str, rkey: str) -> pyo.Expression:
    """
    Require the final level to return to the initial level.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    cname : str
        Component name (level key part 1).
    rkey : str
        Reservoir key (level key part 2).

    Returns
    -------
    pyo.Expression
        The periodicity constraint, or ``pyo.Constraint.Skip`` when the reservoir
        is not periodic.
    """
    reservoir = _reservoir(m, cname, rkey)
    if not reservoir.periodic:
        return pyo.Constraint.Skip
    lkey = (cname, rkey)
    return m.level[lkey, m.T.last()] == m.initial_level[lkey]


# ---------------------------------------------------------------------------
# cashflows / objective
# ---------------------------------------------------------------------------
def _resolve_driver(m: pyo.ConcreteModel, comp: "Component", cf: "CashFlow", t: int) -> Any:
    """
    Resolve a cashflow's driver to the Pyomo var it prices.

    ``cf.driver = (side, resource)`` with side in {"in", "out", "level"}. The flow
    or level is found by searching the component's ports/reservoirs for the matching
    direction and resource (a port's key need not equal the resource name), so a
    named port or reservoir resolves correctly; a side the component lacks raises a
    clear error listing its flows rather than a KeyError. At most one flow can match,
    since ``validate`` forbids two same-resource flows in a direction. When None: a
    component with exactly one flow uses it, otherwise it raises, naming them.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    comp : Component
        The component that owns the cashflow.
    cf : CashFlow
        The cashflow whose driver variable is being resolved.
    t : int
        The time step to resolve the driver at.

    Returns
    -------
    Any
        The Pyomo flow or level variable the cashflow prices at time ``t``.

    Raises
    ------
    ValueError
        If the driver is None and the component has more than one flow, or a
        ``(side, resource)`` driver matches no flow.
    """
    if cf.driver is None:
        if len(comp.ports) == 1:
            p = comp.ports[0]
            return m.flow[(comp.name, p.key, p.direction), t]
        raise ValueError(
            f"{cf.name}: cashflow on component '{comp.name}' has {len(comp.ports)} "
            f"flows; set driver=(side, resource). Available flows: "
            f"{[(p.key, p.direction) for p in comp.ports]}."
        )

    # Find the port/reservoir matching the driver's (side, resource), keying off its
    # real .key (a named port's key is not the resource name). available lists every flow
    # so a wrong side (e.g. "in" on a source) reports what the component actually has.
    side, resource = cf.driver
    if side == "level":
        cands = comp.reservoirs
        available = [("level", r.key) for r in comp.reservoirs]
    else:
        cands = [p for p in comp.ports if p.direction == side]
        available = [(p.direction, p.key) for p in comp.ports]
    matches = [c for c in cands if c.resource is not None and c.resource.name == resource.name]
    if not matches:
        raise ValueError(
            f"{cf.name}: driver {(side, resource.name)} matches no flow on component "
            f"'{comp.name}'; available: {available}."
        )
    sub = matches[0]
    return m.level[(comp.name, sub.key), t] if side == "level" else m.flow[(comp.name, sub.key, side), t]


def get_cashflow_dispatch_value(
    m: pyo.ConcreteModel, comp: "Component", cf: "CashFlow", t: int
) -> Any:
    """
    Resolve a cashflow's dispatch quantity at a timestep (public entry point).

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.
    comp : Component
        The component that owns the cashflow.
    cf : CashFlow
        The cashflow whose dispatch quantity is being resolved.
    t : int
        The time step to resolve at.

    Returns
    -------
    Any
        The Pyomo flow or level variable the cashflow prices at time ``t``.
    """
    return _resolve_driver(m, comp, cf, t)


def objective_rule(m: pyo.ConcreteModel) -> pyo.Expression:
    """
    Build the total economic value: each cashflow priced by its own driver flow.

    Parameters
    ----------
    m : pyo.ConcreteModel
        The model being built.

    Returns
    -------
    pyo.Expression
        The objective expression summing every cashflow over all timesteps.
    """
    total = 0
    for comp in m.system.components:
        for cf in comp.cashflows:
            for t in m.T:
                dispatch = get_cashflow_dispatch_value(m, comp, cf, t)
                total += cf.evaluate(t, dispatch)
    return total
