# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
``dove.core.components``
========================

Component ontology for DOVE (PFL — Port-Field Limits).

A component is a set of PORTS (its exchanges with the network) and RESERVOIRS
(its internal state), and each one carries the fields that limit it. There are no
Source/Sink/Converter/Storage subclasses: a source is a `Component` with one
"out" port and no reservoir, a storage is an "in" port, an "out" port and one
reservoir. Nothing in the backend dispatches on component type — it iterates over
ports and reservoirs — so the factories below are ordinary functions.

Classes
-------
    - `Port`: one directed, rate-limited flow, owning the fields that limit it
    - `Reservoir`: internal storage of one resource, with its own level capacity
    - `Component`: ports + reservoirs + an optional transfer function + cashflows

Factories
---------
    - `source` / `sink` / `converter` / `storage`

Types
-----
    - `TimeDependent`: scalar or per-timestep series
    - `Direction`: a port's direction, "in" or "out"
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, TypeAlias

import numpy as np
from numpy.typing import NDArray

from .resource import Resource
from .transfers import RatioTransfer, TransferFunc

if TYPE_CHECKING:
    from .cashflow import CashFlow

TimeDependent: TypeAlias = float | Sequence[float] | NDArray[np.float64]

# A port's direction. One flow per port, so storage uses two.
Direction: TypeAlias = Literal["in", "out"]


def _as_series(value: TimeDependent | None) -> NDArray[np.float64] | None:
    """Coerce a scalar/sequence to a 1-D float array, or pass through None."""
    if value is None:
        return None
    return np.asarray(value, float).ravel()


# ===========================================================================
# Port — one directed flow, owning the fields that limit it
# ===========================================================================


@dataclass
class Port:
    """
    A point where a component exchanges one resource with the network, plus
    everything that constrains that exchange.

    Each port has exactly one flow, so the limit fields live here rather than in a
    separate record. The upper/lower envelope is written one of two mutually
    exclusive ways: NORMALIZED, a nameplate ``capacity`` optionally scaled by a
    ``capacity_factor`` in [0,1]; or ABSOLUTE, a ``profile`` already in flow units.

    Attributes
    ----------
    resource : Resource | None
        The resource exchanged. Supplied by the factory when omitted.
    direction : Direction | None
        "in" or "out". Supplied by the factory when omitted.
    name : str | None
        Optional; defaults to the resource name via ``key``.
    capacity : float | None
        Nameplate capacity (normalized envelope).
    capacity_factor, min_capacity_factor : TimeDependent | None
        Per-timestep fractions in [0,1] scaling the nameplate.
    profile, min_profile : TimeDependent | None
        Absolute per-timestep envelope, in flow units.
    fixed : bool
        Make the upper envelope an equality (today's ``flexibility="fixed"``).
    ramp_limit : float
        Max change between timesteps as a fraction of nameplate. Default 1.0.
    ramp_freq : int
        Max ramp events per window; needs MILP binaries. Default 0.
    """

    resource: Resource | None = None
    direction: Direction | None = None
    name: str | None = None

    capacity: float | None = None
    capacity_factor: TimeDependent | None = None
    min_capacity_factor: TimeDependent | None = None

    profile: TimeDependent | None = None
    min_profile: TimeDependent | None = None

    fixed: bool = False
    ramp_limit: float = 1.0
    ramp_freq: int = 0

    # Series fields, coerced to arrays in __post_init__ (the public fields above
    # accept scalar/sequence input; these hold the normalized arrays).
    _capacity_factor: NDArray[np.float64] | None = field(init=False, repr=False, default=None)
    _min_capacity_factor: NDArray[np.float64] | None = field(init=False, repr=False, default=None)
    _profile: NDArray[np.float64] | None = field(init=False, repr=False, default=None)
    _min_profile: NDArray[np.float64] | None = field(init=False, repr=False, default=None)

    def __post_init__(self) -> None:
        self._capacity_factor = _as_series(self.capacity_factor)
        self._min_capacity_factor = _as_series(self.min_capacity_factor)
        self._profile = _as_series(self.profile)
        self._min_profile = _as_series(self.min_profile)

    @property
    def key(self) -> str:
        """``name``, falling back to the resource name."""
        if self.name is not None:
            return self.name
        assert self.resource is not None, "Port needs a resource or an explicit name"
        return self.resource.name

    @property
    def nameplate(self) -> float | None:
        """
        The scalar capacity ramp limits scale against: ``capacity`` if set, else
        the max of an absolute ``profile`` (mirroring DOVE's fabricated
        ``installed_capacity = max(demand_profile)`` for profile-only flows).
        """
        if self.capacity is not None:
            return self.capacity
        if self._profile is not None and len(self._profile) > 0:
            return float(np.max(self._profile))
        return None

    def capacity_at_timestep(self, t: int) -> float:
        """Upper envelope at timestep ``t`` (absolute profile, or nameplate x factor)."""
        if self._profile is not None:
            return float(self._profile[t])
        if self.capacity is None:
            raise ValueError(f"port '{self.key}' has no capacity or profile")
        if self._capacity_factor is not None and len(self._capacity_factor) > 0:
            return self.capacity * float(self._capacity_factor[t])
        return self.capacity

    def minimum_at_timestep(self, t: int) -> float:
        """Lower envelope at timestep ``t`` (0 if none specified)."""
        if self._min_profile is not None:
            return float(self._min_profile[t])
        if (
            self.capacity is not None
            and self._min_capacity_factor is not None
            and len(self._min_capacity_factor) > 0
        ):
            return self.capacity * float(self._min_capacity_factor[t])
        return 0.0


# ===========================================================================
# Reservoir — internal state, with its own capacity
# ===========================================================================


@dataclass
class Reservoir:
    """
    Internal storage of one resource: a Level variable per timestep, >= 0.

    A Reservoir's ``capacity`` is how much it can HOLD; how fast it fills and
    empties are the capacities of the component's ports. ``rte`` is folded into
    the single-equation level balance,

        level[t] == level[t-1] + inflow*sqrt(rte) - outflow/sqrt(rte)

    which preserves bit-for-bit parity with DOVE's SOC recurrence.
    """

    resource: Resource | None = None
    name: str | None = None

    capacity: float | None = None
    capacity_factor: TimeDependent | None = None
    min_capacity_factor: TimeDependent | None = None

    initial: float | None = None
    periodic: bool = True
    rte: float = 1.0

    _capacity_factor: NDArray[np.float64] | None = field(init=False, repr=False, default=None)
    _min_capacity_factor: NDArray[np.float64] | None = field(init=False, repr=False, default=None)

    def __post_init__(self) -> None:
        self._capacity_factor = _as_series(self.capacity_factor)
        self._min_capacity_factor = _as_series(self.min_capacity_factor)

    @property
    def key(self) -> str:
        """``name``, falling back to the resource name."""
        if self.name is not None:
            return self.name
        assert self.resource is not None, "Reservoir needs a resource or an explicit name"
        return self.resource.name

    def capacity_at_timestep(self, t: int) -> float:
        """Level cap at timestep ``t`` (capacity x factor)."""
        assert self.capacity is not None, "Reservoir requires a level capacity"
        if self._capacity_factor is not None and len(self._capacity_factor) > 0:
            return self.capacity * float(self._capacity_factor[t])
        return self.capacity

    def minimum_at_timestep(self, t: int) -> float:
        """Reserve floor on stored level at timestep ``t`` (0 if none)."""
        assert self.capacity is not None, "Reservoir requires a level capacity"
        if self._min_capacity_factor is not None and len(self._min_capacity_factor) > 0:
            return self.capacity * float(self._min_capacity_factor[t])
        return 0.0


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


# ===========================================================================
# Factories — the user-facing surface
# ===========================================================================


def source(
    name: str,
    resource: Resource,
    flow: Port | None = None,
    *,
    cashflows: Sequence[CashFlow] = (),
) -> Component:
    """One "out" port of ``resource``, limited by ``flow``. No reservoir, no balance."""
    port = flow if flow is not None else Port()
    port.resource = resource
    port.direction = "out"
    return Component(name=name, ports=[port], cashflows=list(cashflows))


def sink(
    name: str,
    resource: Resource,
    flow: Port | None = None,
    *,
    cashflows: Sequence[CashFlow] = (),
) -> Component:
    """Mirror of ``source``: one "in" port of ``resource``, limited by ``flow``."""
    port = flow if flow is not None else Port()
    port.resource = resource
    port.direction = "in"
    return Component(name=name, ports=[port], cashflows=list(cashflows))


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
    """
    principal_res = principal.resource
    ports: list[Port] = []
    for r in consumes:
        ports.append(principal if r == principal_res and principal.direction != "out" else Port())
        ports[-1].resource = r
        ports[-1].direction = "in"
    for r in produces:
        ports.append(principal if r == principal_res and principal.direction != "in" else Port())
        ports[-1].resource = r
        ports[-1].direction = "out"
    # Ensure the principal's direction is pinned from whether it is consumed/produced.
    if principal_res in produces:
        principal.direction = "out"
    elif principal_res in consumes:
        principal.direction = "in"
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
    reservoir.resource = resource
    chg = charge if charge is not None else Port(capacity=reservoir.capacity)
    dis = discharge if discharge is not None else Port(capacity=reservoir.capacity)
    chg.resource = resource
    chg.direction = "in"
    dis.resource = resource
    dis.direction = "out"
    return Component(
        name=name, ports=[chg, dis], reservoirs=[reservoir], cashflows=list(cashflows)
    )


# Re-exported so ``RatioTransfer`` is importable alongside the components it ties.
__all__ = [
    "Port",
    "Reservoir",
    "Component",
    "Direction",
    "TimeDependent",
    "source",
    "sink",
    "converter",
    "storage",
    "RatioTransfer",
]
