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

import warnings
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


def _check_in_unit_interval(where: str, label: str, series: NDArray[np.float64] | None) -> None:
    """
    Checks that: A factor is a fraction, so every value must be between 0 and 1.

    Raises unless every value in ``series`` lies in [0, 1]. No-op when series is None.
    """
    if series is None:
        return
    for i, value in enumerate(series):
        if not (0.0 <= value <= 1.0):
            raise ValueError(f"{where}: {label} value at timestep {i} ({value}) is not in [0, 1].")


def _check_covers_horizon(
    where: str, label: str, series: NDArray[np.float64] | None, horizon: int
) -> None:
    """
    Checks that: A time series must give a value for every timestep (or be a single value reused).

    Raises unless ``series`` is a scalar/length-1 or at least ``horizon`` long.
    """
    if series is not None and 1 < len(series) < horizon:
        raise ValueError(
            f"{where}: {label} has length {len(series)}, too short for the dispatch "
            f"window (needs a scalar or >= {horizon})."
        )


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

    def validate(self, comp_name: str, horizon: int) -> None:
        """
        Check this port's envelope is well-formed.

        Raises ValueError unless:
          - the normalized and absolute envelope forms are not both used
            (``capacity`` and/or its factors, vs ``profile``/``min_profile``),
          - ``capacity`` is non-negative,
          - every factor lies in [0, 1],
          - the minimum never exceeds the maximum at any timestep,
          - ``ramp_limit`` lies in [0, 1] and ``ramp_freq`` is a non-negative int,
          - every provided time series is scalar or at least ``horizon`` long.

        Warns, rather than raises, when ``fixed`` is combined with a minimum: the
        minimum is ignored so the dispatch can be fixed (matching DOVE), and the
        message names the component and the flow.

        A port with no envelope at all (neither capacity nor profile) is allowed
        here -- it is an unbounded flow pinned by a transfer function or the bus;
        whether that is legitimate is a component-level question handled in
        ``Component.validate``.

        Parameters
        ----------
        comp_name : str
            Owning component name, used in error messages.
        horizon : int
            Number of timesteps the system runs; series must cover it.
        """
        where = f"{comp_name}.{self.key}"
        has_minimum = self._min_capacity_factor is not None or self._min_profile is not None

        # A flow is bounded one way or the other: no mixing profile with capacity/factors.
        self._check_envelope_exclusive(where)

        # A capacity is a size, so it cannot be negative.
        if self.capacity is not None and self.capacity < 0:
            raise ValueError(f"{where}: capacity (={self.capacity}) cannot be negative.")

        # A capacity factor is a fraction of the nameplate, so it stays within 0 and 1.
        _check_in_unit_interval(where, "capacity_factor", self._capacity_factor)
        _check_in_unit_interval(where, "min_capacity_factor", self._min_capacity_factor)

        # Ramp limit is a fraction per step; ramp frequency is a whole, non-negative count.
        if not (0.0 <= self.ramp_limit <= 1.0):
            raise ValueError(f"{where}: ramp_limit (={self.ramp_limit}) is not in [0, 1].")
        if isinstance(self.ramp_freq, bool) or not isinstance(self.ramp_freq, int):
            raise ValueError(f"{where}: ramp_freq (={self.ramp_freq}) must be an integer.")
        if self.ramp_freq < 0:
            raise ValueError(f"{where}: ramp_freq (={self.ramp_freq}) cannot be negative.")

        # Every time series must cover the whole dispatch window.
        for label in ("capacity_factor", "min_capacity_factor", "profile", "min_profile"):
            _check_covers_horizon(where, label, getattr(self, f"_{label}"), horizon)

        # The floor must sit at or below the ceiling -- unless the flow is fixed, in which
        # case the minimum is ignored (so dispatch can be fixed, matching DOVE) and we warn.
        if self.fixed and has_minimum:
            warnings.warn(
                f"{where}: a minimum was specified alongside fixed=True; the minimum "
                f"is ignored so the dispatch can be fixed.",
                UserWarning,
                stacklevel=2,
            )
        elif has_minimum:
            self._check_minimum_within_maximum(where)

    def _check_envelope_exclusive(self, where: str) -> None:
        """
        Checks that: A flow is bounded one way or the other, not a mix: a port cannot have both a
        profile (min or max) and a capacity/capacity factor (min or max).

        Raises if the normalized and absolute envelope forms are both used.
        """
        has_normalized = (
            self.capacity is not None
            or self._capacity_factor is not None
            or self._min_capacity_factor is not None
        )
        has_absolute = self._profile is not None or self._min_profile is not None
        if has_normalized and has_absolute:
            raise ValueError(
                f"{where}: a flow uses either a normalized envelope "
                f"(capacity/capacity_factor/min_capacity_factor) or an absolute one "
                f"(profile/min_profile), not both."
            )

    def _check_minimum_within_maximum(self, where: str) -> None:
        """
        Checks that: A flow's floor cannot sit above its ceiling: the minimum must never exceed the
        maximum at any timestep.

        Raises if the lower envelope exceeds the upper one at any covered timestep.
        """
        covered = (self._capacity_factor, self._min_capacity_factor, self._profile, self._min_profile)
        length = max((len(s) for s in covered if s is not None), default=0)
        for t in range(length):
            try:
                lo, hi = self.minimum_at_timestep(t), self.capacity_at_timestep(t)
            except (IndexError, ValueError):
                break
            if lo > hi:
                raise ValueError(f"{where}: minimum ({lo}) exceeds maximum ({hi}) at timestep {t}.")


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

    def validate(self, comp_name: str, horizon: int) -> None:
        """
        Check this reservoir is well-formed.

        Raises ValueError unless:
          - a level ``capacity`` is present and non-negative (a storage's hold
            capacity is its fundamentally independent quantity -- required),
          - every factor lies in [0, 1] and ``rte`` lies in (0, 1],
          - the reserve floor never exceeds the level cap at any timestep,
          - every provided time series covers ``horizon``.

        Parameters
        ----------
        comp_name : str
            Owning component name, used in error messages.
        horizon : int
            Number of timesteps the system runs; series must cover it.
        """
        where = f"{comp_name}.{self.key}"

        # A reservoir must say how much it holds; the hold capacity is required and is a size.
        if self.capacity is None:
            raise ValueError(
                f"{where}: a reservoir requires a level capacity (how much it holds); "
                f"port rates are separate and optional."
            )
        if self.capacity < 0:
            raise ValueError(f"{where}: capacity (={self.capacity}) cannot be negative.")

        # Round-trip efficiency is a fraction, and a lossless reservoir is 1.0, so 0 < rte <= 1.
        if not (0.0 < self.rte <= 1.0):
            raise ValueError(f"{where}: rte (={self.rte}) is not in (0, 1].")

        # Capacity factors are fractions of the hold capacity, and each series covers the window.
        _check_in_unit_interval(where, "capacity_factor", self._capacity_factor)
        _check_in_unit_interval(where, "min_capacity_factor", self._min_capacity_factor)
        _check_covers_horizon(where, "capacity_factor", self._capacity_factor, horizon)
        _check_covers_horizon(where, "min_capacity_factor", self._min_capacity_factor, horizon)

        # A starting level must fit inside the reservoir: between empty and full.
        if self.initial is not None and not (0.0 <= self.initial <= self.capacity):
            raise ValueError(
                f"{where}: initial level (={self.initial}) is not in [0, {self.capacity}]."
            )

        # The reserve floor cannot sit above the level cap at any timestep.
        if self._min_capacity_factor is not None:
            for t in range(len(self._min_capacity_factor)):
                lo, hi = self.minimum_at_timestep(t), self.capacity_at_timestep(t)
                if lo > hi:
                    raise ValueError(
                        f"{where}: reserve floor ({lo}) exceeds level cap ({hi}) at timestep {t}."
                    )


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
            be pinned only by the system-wide balance (Case 3 -- user error),
          - a storage component has exactly one reservoir and at least one port,
          - every Port and Reservoir validates.

        Warns, rather than raises, when a non-storage component has more than one
        port and no transfer function: the flows beyond any bounded one are then
        constrained only by the system balance. That is a legitimate low-order
        model (an N-out-of-nothing producer; tracker HERON #20), so it warns.

        FIX (MIMO, deferred): this does NOT catch the precise case of a transfer
        function that is present but does not pin every secondary flow -- that
        needs equation-counting (check_transfer_complete / transfer_equation_count),
        deferred with the MIMO PolynomialTransfer work. Until then such a flow is
        silently unbounded and capacity_rule skips it. The coarse warning below
        only fires when there is no transfer function at all. See
        rulelib.capacity_rule for the matching skip.

        Parameters
        ----------
        horizon : int
            Number of timesteps the system runs; passed through to port/reservoir
            series-length checks.
        """
        # Two flows on the same component cannot share a name in the same direction.
        directions: tuple[Direction, ...] = ("in", "out")
        for direction in directions:
            keys = [p.key for p in self.ports_by_direction(direction)]
            if len(keys) != len(set(keys)):
                raise ValueError(
                    f"{self.name}: duplicate '{direction}' port keys {keys}; keys must be "
                    f"unique within a direction."
                )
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
