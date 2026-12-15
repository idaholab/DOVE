# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
``dove.core.components``
========================

Component assembly for DOVE.

A component is a set of PORTS (its exchanges with the network) and RESERVOIRS
(its internal state) -- the subcomponents defined in ``dove.core.subcomponents``
-- plus an optional transfer function and cashflows. There are no
Source/Sink/Converter/Storage subclasses: a source is a `Component` with one
"out" port and no reservoir, a storage is an "in" port, an "out" port and one
reservoir. Nothing in the backend dispatches on component type — it iterates over
ports and reservoirs — so the factories below are ordinary functions.

Classes
-------
    - `Component`: ports + reservoirs + an optional transfer function + cashflows

Factories
---------
    - `source` / `sink` / `converter` / `storage`
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, get_args

from .resource import Resource
from .subcomponents import Direction, Port, Reservoir
from .transfers import RatioTransfer, TransferFunc

if TYPE_CHECKING:
    from .cashflow import CashFlow


# ===========================================================================
# Component
# ===========================================================================


@dataclass
class Component:
    """
    Ports, reservoirs, a transfer function tying the flows together, and cashflows.

    A source is a Component with one "out" port and no reservoir; a storage is an
    "in" port, an "out" port and one reservoir. The backend iterates over ports
    and reservoirs, so component "type" is purely which of them are present.
    """

    name: str
    ports: list[Port] = field(default_factory=list)
    reservoirs: list[Reservoir] = field(default_factory=list)
    transfer_fn: TransferFunc | None = None
    cashflows: list[CashFlow] = field(default_factory=list)

    @property
    def has_reservoir(self) -> bool:
        """Whether this component holds internal state (is a storage)."""
        return len(self.reservoirs) > 0

    def ports_by_direction(self, direction: Direction) -> list[Port]:
        """All ports pointing ``direction``."""
        return [p for p in self.ports if p.direction == direction]

    @property
    def consumes(self) -> list[Resource]:
        """Resources on this component's "in" ports."""
        return [p.resource for p in self.ports_by_direction("in") if p.resource is not None]

    @property
    def produces(self) -> list[Resource]:
        """Resources on this component's "out" ports."""
        return [p.resource for p in self.ports_by_direction("out") if p.resource is not None]

    def validate(self, horizon: int) -> None:
        """
        Check this component is well-formed, then validate each port and reservoir.

        Raises ValueError unless:
          - port keys are unique within each direction, and reservoir keys unique,
          - a non-storage component bounds at least one flow (some port carries a
            capacity or profile); a component whose every flow is unbounded would
            be pinned only by the system-wide balance, which is almost always a
            user error,
          - a storage component has at least one port,
          - every Port and Reservoir validates.

        Warns, rather than raises, when a non-storage component has more than one
        port and no transfer function: the flows beyond any bounded one are then
        constrained only by the system balance. That is a legitimate low-order
        model (e.g. a producer of several outputs from nothing), so it warns.

        Known gap: this does NOT catch a transfer function that is present but
        does not pin every secondary flow -- detecting that needs counting how
        many independent equations the transfer function supplies, which is not
        yet implemented (it depends on multi-output transfer-function support).
        Until then such a flow is silently unbounded and the capacity rule skips
        it; the warning above only fires when there is no transfer function at
        all. See ``rulelib.capacity_rule`` for the matching skip.

        Parameters
        ----------
        horizon : int
            Number of timesteps the system runs; passed through to port/reservoir
            series-length checks.
        """
        # Every port must declare a valid direction. Derived from Direction (so it can't
        # drift) and enforced at runtime -- a None/invalid direction is otherwise dropped
        # silently from the model (flow_keys skips it) and the solve succeeds with wrong data.
        directions = get_args(Direction)
        for p in self.ports:
            if p.direction not in directions:
                raise ValueError(
                    f"{self.name}: port '{p.key}' has direction {p.direction!r}; "
                    f"must be one of {directions}."
                )

        self._validate_flow_uniqueness(directions)
        res_keys = [r.key for r in self.reservoirs]
        if len(res_keys) != len(set(res_keys)):
            raise ValueError(f"{self.name}: duplicate reservoir keys {res_keys}.")

        bounded = [p for p in self.ports if p.capacity is not None or p._profile is not None]

        if self.has_reservoir:
            # A storage is bounded by its reservoir, so it only needs at least one port.
            if not self.ports:
                raise ValueError(f"{self.name}: a storage component needs at least one port.")
        else:
            # A non-storage component must bound at least one flow, otherwise nothing
            # limits it locally and it floats on the system balance (almost always a mistake).
            if not bounded:
                raise ValueError(
                    f"{self.name}: no port carries a capacity or profile. At least one flow "
                    f"must be bounded; a component with every flow unbounded is pinned only "
                    f"by the system balance. Flows: "
                    f"{[(p.key, p.direction) for p in self.ports]}."
                )
            # Several flows and no transfer function to tie them together, so the
            # extra flows are limited only by the system balance -- legitimate, but warn.
            if len(self.ports) > 1 and self.transfer_fn is None:
                warnings.warn(
                    f"{self.name}: has {len(self.ports)} flows and no transfer function, so "
                    f"flows beyond the bounded one are constrained only by the system balance.",
                    UserWarning,
                    stacklevel=2,
                )

        # Finally, each port and reservoir checks its own fields.
        for p in self.ports:
            p.validate(self.name, horizon)
        for r in self.reservoirs:
            r.validate(self.name, horizon)
        self._validate_reservoir_flows()

    def _validate_flow_uniqueness(self, directions: tuple[Direction, ...]) -> None:
        """
        Within each direction, flows must have unique keys and unique resources.

        A driver and the resource balance both identify a flow by (component,
        resource, direction), so two same-resource flows in one direction are
        indistinguishable and never needed.
        """
        for direction in directions:
            dports = self.ports_by_direction(direction)
            keys = [p.key for p in dports]
            if len(keys) != len(set(keys)):
                raise ValueError(
                    f"{self.name}: duplicate '{direction}' port keys {keys}; keys must be "
                    f"unique within a direction."
                )
            resources = [p.resource.name for p in dports if p.resource is not None]
            if len(resources) != len(set(resources)):
                raise ValueError(
                    f"{self.name}: duplicate '{direction}' flow resource(s) {resources}; a "
                    f"component can have at most one {direction!r} flow per resource."
                )

    def _validate_reservoir_flows(self) -> None:
        """
        Every reservoir needs a charge ("in") and discharge ("out") flow of its resource.

        The level balance resolves them by (resource, direction) -- unique per the
        flow-uniqueness rule -- so a reservoir missing either flow is rejected here
        rather than crashing at build. The ``storage()`` factory provides both.
        """
        for r in self.reservoirs:
            rname = r.resource.name if r.resource is not None else None
            dirs = {p.direction for p in self.ports if p.resource is not None and p.resource.name == rname}
            if not {"in", "out"} <= dirs:
                raise ValueError(
                    f"{self.name}: reservoir '{r.key}' needs a charge ('in') and discharge "
                    f"('out') flow of resource '{rname}'; build storages with the storage() factory."
                )


# ===========================================================================
# Factories — the user-facing surface
# ===========================================================================


def _adopt_port(
    flow: Port | None,
    resource: Resource,
    direction: Direction,
    *,
    fallback: Port | None = None,
) -> Port:
    """Fresh Port for a factory, with resource/direction set. A supplied ``flow`` is copied,
    never mutated, so reusing one Port across factory calls can't rewire a built component."""
    base = flow if flow is not None else (fallback if fallback is not None else Port())
    return replace(base, resource=resource, direction=direction)


def source(
    name: str,
    resource: Resource,
    flow: Port | None = None,
    *,
    cashflows: Sequence[CashFlow] = (),
) -> Component:
    """One "out" port of ``resource``, limited by ``flow``. No reservoir, no balance."""
    return Component(name=name, ports=[_adopt_port(flow, resource, "out")], cashflows=list(cashflows))


def sink(
    name: str,
    resource: Resource,
    flow: Port | None = None,
    *,
    cashflows: Sequence[CashFlow] = (),
) -> Component:
    """Mirror of ``source``: one "in" port of ``resource``, limited by ``flow``."""
    return Component(name=name, ports=[_adopt_port(flow, resource, "in")], cashflows=list(cashflows))


def converter(
    name: str,
    consumes: Sequence[Resource],
    produces: Sequence[Resource],
    principal: Port,
    transfer_fn: TransferFunc,
    *,
    cashflows: Sequence[CashFlow] = (),
) -> Component:
    """
    One "in" port per consumed resource and one "out" port per produced one, tied
    by ``transfer_fn``. Only the PRINCIPAL flow carries limits; the transfer
    function propagates them to the others.

    A resource consumed and produced by the same converter is not supported (it
    would mean one resource is both an "in" and an "out" flow on one component);
    this is rejected here rather than left to surface as a port-key collision.
    """
    both = set(consumes) & set(produces)
    if both:
        names = sorted(r.name for r in both)
        raise ValueError(
            f"{name}: resource(s) {names} found in both consumes and produces, which is "
            f"not supported. Please ensure consumed and produced resources are distinct."
        )

    # ``principal`` is read (not mutated) to decide which slot it fills; ``_adopt_port``
    # copies it into that slot so the caller's Port is never rewired.
    principal_res = principal.resource
    ports: list[Port] = []
    for r in consumes:
        is_principal = r == principal_res and principal.direction != "out"
        ports.append(_adopt_port(principal if is_principal else None, r, "in"))
    for r in produces:
        is_principal = r == principal_res and principal.direction != "in"
        ports.append(_adopt_port(principal if is_principal else None, r, "out"))
    return Component(
        name=name, ports=ports, transfer_fn=transfer_fn, cashflows=list(cashflows)
    )


def storage(
    name: str,
    resource: Resource,
    reservoir: Reservoir,
    charge: Port | None = None,
    discharge: Port | None = None,
    *,
    cashflows: Sequence[CashFlow] = (),
) -> Component:
    """
    An "in" port (charge) + an "out" port (discharge) + one Reservoir. Rates are
    absolute and default to the reservoir's capacity when omitted (DOVE's rate=1.0).
    """
    # Copy the reservoir and ports rather than mutating the caller's objects (same reuse
    # hazard as the Port factories); ports default to the reservoir's capacity as the rate.
    reservoir = replace(reservoir, resource=resource)
    rate = Port(capacity=reservoir.capacity)
    chg = _adopt_port(charge, resource, "in", fallback=rate)
    dis = _adopt_port(discharge, resource, "out", fallback=rate)
    return Component(
        name=name, ports=[chg, dis], reservoirs=[reservoir], cashflows=list(cashflows)
    )


__all__ = [
    "Component",
    "source",
    "sink",
    "converter",
    "storage",
]
