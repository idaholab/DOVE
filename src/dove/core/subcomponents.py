# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
``dove.core.subcomponents``
===========================

The parts a ``Component`` is built from.

A component engages a resource in one of two ways, and each way is a
**subcomponent** that carries the fields limiting it:

    - `Port`: one directed, rate-limited flow -- the component EXCHANGES a resource
    - `Reservoir`: internal state of one resource -- the component HOLDS a resource

Both are bounded, time-varying handles on a single resource, so they share a
base, `Subcomponent`, that owns the resource reference and the envelope (the
min/max limits over time). The ``Component`` that assembles them lives in
``dove.core.components``.

Classes
-------
    - `Subcomponent`: base -- a named, resource-owning quantity with a min/max envelope
    - `Port`: a Subcomponent that is one directed flow (adds direction/ramp/fixed)
    - `Reservoir`: a Subcomponent that is stored state (adds initial/periodic/rte)

Types
-----
    - `TimeDependent`: a per-timestep series (one value per timestep; scalars not currently accepted)
    - `Direction`: a port's direction, "in" or "out"
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar, Literal, TypeAlias

import numpy as np
from numpy.typing import NDArray

from .resource import Resource

# A per-timestep series: one value for each timestep in the dispatch window.
#
# NOTE: a single scalar is NOT currently accepted for the envelope fields
# (capacity_factor, min_capacity_factor, profile, min_profile) -- a provided series must
# cover the whole horizon (see ``_check_covers_horizon``). This is a deliberate choice for
# now: supply a full-length array. It is left open to adding scalar "same value at every
# timestep" broadcast semantics later if users request it. (The nameplate ``capacity`` is a
# separate scalar field and is unaffected.)
TimeDependent: TypeAlias = Sequence[float] | NDArray[np.float64]

# A port's direction. One flow per port, so storage uses two.
Direction: TypeAlias = Literal["in", "out"]


def _as_series(value: TimeDependent | None) -> NDArray[np.float64] | None:
    """
    Coerce a sequence/array to a 1-D float array, or pass through None.

    A scalar is still coerced here (to a length-1 array) rather than rejected outright, so a
    mistaken scalar surfaces as a clear "too short for the dispatch window" error from
    ``_check_covers_horizon`` instead of a cryptic one; scalars are not currently an accepted
    input (see ``TimeDependent``).
    """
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


def _check_nonnegative(where: str, label: str, series: NDArray[np.float64] | None) -> None:
    """
    Checks that: an absolute envelope is a magnitude, so every value must be >= 0.

    Raises unless every value in ``series`` is nonnegative. No-op when series is None.
    A negative upper bound would make the dispatch constraint ``|x| <= (negative)``
    infeasible, so a negative profile is rejected here rather than surfacing later as a
    silently infeasible model.
    """
    if series is None:
        return
    for i, value in enumerate(series):
        if value < 0:
            raise ValueError(f"{where}: {label} value at timestep {i} ({value}) is negative.")


def _check_covers_horizon(
    where: str, label: str, series: NDArray[np.float64] | None, horizon: int
) -> None:
    """
    Checks that: a provided time series gives a value for every timestep.

    Each envelope series is indexed directly by timestep, with no broadcast, so any provided
    series must cover the whole dispatch window -- at least ``horizon`` long. A single scalar
    is not currently accepted (see ``TimeDependent``); supply a value per timestep. Raises
    unless ``series`` is None or at least ``horizon`` long.
    """
    if series is not None and len(series) < horizon:
        raise ValueError(
            f"{where}: {label} has length {len(series)}, too short for the dispatch "
            f"window; provide a value per timestep (length >= {horizon}). A single scalar "
            f"value is not currently supported."
        )


# ===========================================================================
# Subcomponent — the shared base: a named, resource-owning bounded quantity
# ===========================================================================


@dataclass
class Subcomponent:
    """
    A named handle on one resource, bounded by a min/max envelope over time.

    This is the part a ``Component`` is built from, shared by ``Port`` (a flow)
    and ``Reservoir`` (stored state). It owns the resource reference and the
    envelope; the subclasses add what makes a flow a flow (direction, ramping)
    or a store a store (initial level, periodicity, efficiency).

    The envelope is written one of two mutually exclusive ways: NORMALIZED, a
    nameplate ``capacity`` optionally scaled by a ``capacity_factor`` in [0,1];
    or ABSOLUTE, a nonnegative ``profile`` already in resource units.

    Attributes
    ----------
    resource : Resource | None
        The resource this subcomponent handles. Supplied by the factory when omitted.
    name : str | None
        Optional; defaults to the resource name via ``key``.
    capacity : float | None
        Nameplate capacity (normalized envelope).
    capacity_factor, min_capacity_factor : TimeDependent | None
        Per-timestep fractions in [0,1] scaling the nameplate.
    profile, min_profile : TimeDependent | None
        Absolute per-timestep envelope, in resource units. Nonnegative (a magnitude).
    """

    resource: Resource | None = None
    name: str | None = None

    capacity: float | None = None
    capacity_factor: TimeDependent | None = None
    min_capacity_factor: TimeDependent | None = None

    profile: TimeDependent | None = None
    min_profile: TimeDependent | None = None

    # Why each envelope field exists twice -- a public and a ``_``-prefixed version:
    # the two hold the SAME data in two shapes, for two jobs.
    #   - The public field (``capacity_factor``) is the INPUT shape: what the user writes,
    #     and they may be loose about it -- a scalar (0.5), a list, or an array are all fine.
    #   - The private field (``_capacity_factor``) is the WORKING shape: that input coerced
    #     once to a standardized 1-D array (or None). Every reader that does the actual math
    #     (capacity_at_timestep, nameplate, validators, builder -- ~20 sites, some per
    #     timestep) reads this, so none of them has to re-ask "scalar, list, or array?".
    # (Think form-field-text vs. parsed-value.) We keep both rather than collapsing to one
    # coerced field because a dataclass compares fields with ``==``, and an ndarray-valued
    # field breaks the generated __eq__ ("truth value of an array is ambiguous"); the plain
    # public value keeps equality working.
    #
    # Each public field keeps its coerced array cached under its leading-underscore name
    # (``capacity_factor`` -> ``_capacity_factor``, etc.). ``__setattr__`` keeps each cache
    # in sync on every assignment, so a public field reassigned AFTER construction (e.g.
    # ``port.capacity_factor = [...]``) cannot leave a stale array behind.
    #
    # These caches are declared ClassVar (default None) so the dataclass does NOT treat
    # them as fields -- if it did, __init__ would assign their None default AFTER
    # __setattr__ had already cached the coerced array, clobbering it; and they would also
    # leak into the generated __repr__/__eq__ (ndarray __eq__ even breaks dataclass
    # equality). __setattr__ instead sets a per-instance attribute that shadows the
    # class-level None. The set of these ClassVars is the single source of truth for which
    # fields __setattr__ coerces: a public field is a "series field" iff a ``_<name>``
    # cache slot exists.
    _capacity_factor: ClassVar[NDArray[np.float64] | None] = None
    _min_capacity_factor: ClassVar[NDArray[np.float64] | None] = None
    _profile: ClassVar[NDArray[np.float64] | None] = None
    _min_profile: ClassVar[NDArray[np.float64] | None] = None

    def __setattr__(self, name: str, value: object) -> None:
        """
        Set an attribute, refreshing the coerced array cache for envelope fields.

        Assigning a public series field -- one that has a ``_<name>`` cache slot, i.e.
        ``capacity_factor``, ``min_capacity_factor``, ``profile``, ``min_profile`` --
        whether in __init__ or later, also rewrites its cached ``_``-prefixed array via
        ``_as_series``, so the cache can never go stale.
        """
        super().__setattr__(name, value)
        if not name.startswith("_") and hasattr(type(self), f"_{name}"):
            super().__setattr__(f"_{name}", _as_series(value))

    @property
    def key(self) -> str:
        """``name``, falling back to the resource name."""
        if self.name is not None:
            return self.name
        assert self.resource is not None, (
            f"{type(self).__name__} needs a resource or an explicit name"
        )
        return self.resource.name

    @property
    def nameplate(self) -> float | None:
        """
        The scalar the envelope peaks at: ``capacity`` if set, else the max of an
        absolute ``profile`` (mirroring DOVE's fabricated
        ``installed_capacity = max(demand_profile)`` for profile-only quantities).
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
            raise ValueError(f"'{self.key}' has no capacity or profile")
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

    @property
    def _has_minimum(self) -> bool:
        """Whether any lower-envelope series was given."""
        return self._min_capacity_factor is not None or self._min_profile is not None

    def _check_envelope_exclusive(self, where: str) -> None:
        """
        Checks that: the envelope is given one way, not a mix -- a subcomponent cannot
        have both a profile (min or max) and a capacity/capacity factor (min or max).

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
                f"{where}: uses either a normalized envelope "
                f"(capacity/capacity_factor/min_capacity_factor) or an absolute one "
                f"(profile/min_profile), not both."
            )

    def _check_minimum_within_maximum(self, where: str) -> None:
        """
        Checks that: the floor cannot sit above the ceiling -- the minimum must never
        exceed the maximum at any timestep.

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

    def _validate_envelope(self, where: str, horizon: int) -> None:
        """
        Run the envelope checks shared by every subcomponent.

        Covers: the normalized/absolute forms are not both used; capacity is
        non-negative; factors lie in [0, 1]; absolute profiles are non-negative;
        every series covers ``horizon``. Leaves the minimum-vs-maximum check to the
        caller, since a flow that is fixed ignores its minimum (see ``Port.validate``).
        """
        # The envelope is given one way or the other, not a mix.
        self._check_envelope_exclusive(where)

        # A capacity is a size, so it cannot be negative.
        if self.capacity is not None and self.capacity < 0:
            raise ValueError(f"{where}: capacity (={self.capacity}) cannot be negative.")

        # A capacity factor is a fraction of the nameplate, so it stays within 0 and 1.
        _check_in_unit_interval(where, "capacity_factor", self._capacity_factor)
        _check_in_unit_interval(where, "min_capacity_factor", self._min_capacity_factor)

        # An absolute profile is a magnitude in resource units, so it cannot be negative.
        _check_nonnegative(where, "profile", self._profile)
        _check_nonnegative(where, "min_profile", self._min_profile)

        # Every time series must cover the whole dispatch window.
        for label in ("capacity_factor", "min_capacity_factor", "profile", "min_profile"):
            _check_covers_horizon(where, label, getattr(self, f"_{label}"), horizon)


# ===========================================================================
# Port — a subcomponent that is one directed flow
# ===========================================================================


@dataclass
class Port(Subcomponent):
    """
    A point where a component exchanges one resource with the network, plus
    everything that constrains that exchange.

    Each port has exactly one flow, so the limit fields (inherited from
    ``Subcomponent``) live here rather than in a separate record.

    Attributes
    ----------
    direction : Direction | None
        "in" or "out". Supplied by the factory when omitted.
    fixed : bool
        Make the upper envelope an equality (today's ``flexibility="fixed"``).
    ramp_limit : float
        Max change between timesteps as a fraction of nameplate. Default 1.0.
    ramp_freq : int
        Max ramp events per window; needs MILP binaries. Default 0.
    """

    direction: Direction | None = None
    fixed: bool = False
    ramp_limit: float = 1.0
    ramp_freq: int = 0

    def validate(self, comp_name: str, horizon: int) -> None:
        """
        Check this port's envelope and ramp settings are well-formed.

        Raises ValueError unless the shared envelope checks pass (see
        ``Subcomponent._validate_envelope``) and, in addition:
          - ``ramp_limit`` lies in [0, 1] and ``ramp_freq`` is a non-negative int,
          - the minimum never exceeds the maximum at any timestep.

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

        self._validate_envelope(where, horizon)

        # Ramp limit is a fraction per step; ramp frequency is a whole, non-negative count.
        if not (0.0 <= self.ramp_limit <= 1.0):
            raise ValueError(f"{where}: ramp_limit (={self.ramp_limit}) is not in [0, 1].")
        if isinstance(self.ramp_freq, bool) or not isinstance(self.ramp_freq, int):
            raise ValueError(f"{where}: ramp_freq (={self.ramp_freq}) must be an integer.")
        if self.ramp_freq < 0:
            raise ValueError(f"{where}: ramp_freq (={self.ramp_freq}) cannot be negative.")

        # The floor must sit at or below the ceiling -- unless the flow is fixed, in which
        # case the minimum is ignored (so dispatch can be fixed, matching DOVE) and we warn.
        if self.fixed and self._has_minimum:
            warnings.warn(
                f"{where}: a minimum was specified alongside fixed=True; the minimum "
                f"is ignored so the dispatch can be fixed.",
                UserWarning,
                stacklevel=2,
            )
        elif self._has_minimum:
            self._check_minimum_within_maximum(where)


# ===========================================================================
# Reservoir — a subcomponent that is stored internal state
# ===========================================================================


@dataclass
class Reservoir(Subcomponent):
    """
    Internal storage of one resource: a Level variable per timestep, >= 0.

    A Reservoir's ``capacity`` is how much it can HOLD; how fast it fills and
    empties are the capacities of the component's ports. ``rte`` is folded into
    the single-equation level balance,

        level[t] == level[t-1] + inflow*sqrt(rte) - outflow/sqrt(rte)

    so losses are split evenly across charge and discharge.

    Attributes
    ----------
    initial : float | None
        Starting level; None lets the optimizer choose.
    periodic : bool
        Require the final level to return to the initial level. Default True.
    rte : float
        Round-trip efficiency in (0, 1]. Default 1.0 (lossless).
    """

    initial: float | None = None
    periodic: bool = True
    rte: float = 1.0

    def validate(self, comp_name: str, horizon: int) -> None:
        """
        Check this reservoir is well-formed.

        Raises ValueError unless the shared envelope checks pass (see
        ``Subcomponent._validate_envelope``) and, in addition:
          - a level ``capacity`` is present (a reservoir must say how much it
            holds; port rates are separate and optional),
          - an absolute ``profile`` is NOT used (reservoir profiles are not yet
            supported -- use ``capacity`` with an optional ``capacity_factor``),
          - ``rte`` lies in (0, 1],
          - the initial level fits between empty and the capacity,
          - the reserve floor never exceeds the level cap at any timestep.

        Parameters
        ----------
        comp_name : str
            Owning component name, used in error messages.
        horizon : int
            Number of timesteps the system runs; series must cover it.
        """
        where = f"{comp_name}.{self.key}"

        # TODO: Reservoir profiles are a planned capability but not yet wired through the
        # backend; reject them explicitly rather than silently ignore them.
        if self._profile is not None or self._min_profile is not None:
            raise ValueError(
                f"{where}: reservoir profiles (profile/min_profile) are not yet supported; "
                f"use capacity with an optional capacity_factor."
            )

        # A reservoir must say how much it can hold; the hold capacity is required.
        if self.capacity is None:
            raise ValueError(
                f"{where}: a reservoir requires a level capacity (how much it holds); "
                f"port rates are separate and optional."
            )

        # Round-trip efficiency is a fraction, and a lossless reservoir is 1.0, so 0 < rte <= 1.
        if not (0.0 < self.rte <= 1.0):
            raise ValueError(f"{where}: rte (={self.rte}) is not in (0, 1].")

        # Shared envelope checks (capacity sign, factor ranges, series coverage).
        self._validate_envelope(where, horizon)

        # A starting level must fit inside the reservoir: between empty and full.
        if self.initial is not None and not (0.0 <= self.initial <= self.capacity):
            raise ValueError(
                f"{where}: initial level (={self.initial}) is not in [0, {self.capacity}]."
            )

        # The reserve floor cannot sit above the level cap at any timestep.
        if self._has_minimum:
            self._check_minimum_within_maximum(where)


__all__ = [
    "Subcomponent",
    "Port",
    "Reservoir",
    "Direction",
    "TimeDependent",
]
