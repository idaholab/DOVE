# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""Unit tests for the subcomponents: Subcomponent base, Port, Reservoir."""

import numpy as np
import pytest

from dove.core import Port, Resource, Reservoir, Subcomponent

# Envelope validation happens at validate()-time (via System._validate /
# Component.validate), not at construction. HORIZON is the dispatch-window length
# passed to the port/reservoir validators.
HORIZON = 2


# ===========================================================================
# Shared base
# ===========================================================================
@pytest.mark.unit()
def test_port_and_reservoir_are_subcomponents():
    assert issubclass(Port, Subcomponent)
    assert issubclass(Reservoir, Subcomponent)


@pytest.mark.unit()
def test_key_falls_back_to_resource_name():
    assert Port(resource=Resource(name="steam")).key == "steam"
    assert Port(resource=Resource(name="steam"), name="charge").key == "charge"
    assert Reservoir(resource=Resource(name="steam")).key == "steam"


@pytest.mark.unit()
def test_series_coerced_to_arrays():
    p = Port(resource=Resource(name="e"), capacity=5.0, capacity_factor=[1.0, 0.8])
    assert isinstance(p._capacity_factor, np.ndarray)
    assert p._capacity_factor.tolist() == [1.0, 0.8]


@pytest.mark.unit()
@pytest.mark.parametrize(
    "field_name",
    ["capacity_factor", "min_capacity_factor", "profile", "min_profile"],
)
def test_series_cache_refreshes_on_reassignment(field_name):
    # Regression (PR #60 review): a series field reassigned AFTER construction must
    # re-coerce its cached ``_``-prefixed array. Previously the cache was filled once in
    # __post_init__, so a later ``port.capacity_factor = [...]`` left the old array in
    # place and the model was built from stale data (a silent wrong result).
    p = Port(resource=Resource(name="e"))
    setattr(p, field_name, [1.0, 0.5])
    cached = getattr(p, f"_{field_name}")
    assert isinstance(cached, np.ndarray)
    assert cached.tolist() == [1.0, 0.5]

    # Reassigning updates the cache; setting to None clears it.
    setattr(p, field_name, [0.25, 0.75])
    assert getattr(p, f"_{field_name}").tolist() == [0.25, 0.75]
    setattr(p, field_name, None)
    assert getattr(p, f"_{field_name}") is None


@pytest.mark.unit()
def test_envelope_getters_reflect_reassigned_series():
    # The derived getters/nameplate must follow a post-construction reassignment too,
    # not just the raw cache.
    p = Port(resource=Resource(name="e"), capacity=5.0, capacity_factor=[1.0, 0.8])
    assert p.capacity_at_timestep(1) == 4.0  # 5.0 * 0.8

    p.capacity_factor = [0.2, 0.4]
    assert p.capacity_at_timestep(1) == 2.0  # 5.0 * 0.4, not the stale 4.0

    # nameplate derives from the absolute profile cache, so it must track reassignment.
    q = Port(resource=Resource(name="e"), profile=[1.0, 7.0, 3.0])
    assert q.nameplate == 7.0
    q.profile = [2.0, 4.0]
    assert q.nameplate == 4.0


# ===========================================================================
# Port — envelope getters
# ===========================================================================
@pytest.mark.unit()
def test_port_normalized_envelope_getters():
    p = Port(
        resource=Resource(name="e"),
        capacity=5.0,
        capacity_factor=[1.0, 0.8],
        min_capacity_factor=[0.2, 0.4],
    )
    assert p.capacity_at_timestep(0) == 5.0
    assert p.capacity_at_timestep(1) == 4.0
    assert p.minimum_at_timestep(0) == 1.0
    assert p.minimum_at_timestep(1) == 2.0


@pytest.mark.unit()
def test_port_scalar_capacity_is_flat_and_minimum_defaults_zero():
    p = Port(resource=Resource(name="e"), capacity=2.0)
    assert p.capacity_at_timestep(1876) == 2.0  # flat for any timestep
    assert p.minimum_at_timestep(2025) == 0.0  # no minimum -> 0


@pytest.mark.unit()
def test_port_absolute_profile_getters():
    p = Port(resource=Resource(name="e"), profile=[4.0, 3.0], min_profile=[1.0, 0.5])
    assert p.capacity_at_timestep(0) == 4.0
    assert p.capacity_at_timestep(1) == 3.0
    assert p.minimum_at_timestep(0) == 1.0
    assert p.minimum_at_timestep(1) == 0.5


@pytest.mark.unit()
def test_port_nameplate_prefers_capacity_then_profile_peak():
    assert Port(resource=Resource(name="e"), capacity=5.0).nameplate == 5.0
    assert Port(resource=Resource(name="e"), profile=[1.0, 7.0, 3.0]).nameplate == 7.0
    assert Port(resource=Resource(name="e")).nameplate is None  # unbounded flow


# ===========================================================================
# Port — validate
# ===========================================================================
@pytest.mark.unit()
def test_port_validate_accepts_unbounded_flow():
    # A port with no envelope is legal at the port level (bounded elsewhere).
    Port(resource=Resource(name="e"), direction="in").validate("comp", HORIZON)


@pytest.mark.unit()
@pytest.mark.parametrize(
    "kwargs, msg_substr",
    [
        ({"capacity": 5.0, "profile": [1.0, 2.0]}, "either a normalized envelope"),
        ({"capacity": -1.0}, "capacity (=-1.0) cannot be negative"),
        ({"capacity": 5.0, "capacity_factor": [1.2]}, "capacity_factor value at timestep"),
        ({"capacity": 5.0, "min_capacity_factor": [1.2]}, "min_capacity_factor value at timestep"),
        ({"capacity": 5.0, "ramp_limit": 1.1}, "ramp_limit"),
        ({"capacity": 5.0, "ramp_freq": -1}, "ramp_freq (=-1) cannot be negative"),
        ({"capacity": 5.0, "ramp_freq": 0.5}, "must be an integer"),
        ({"capacity": 5.0, "capacity_factor": [0.1]}, "too short for the dispatch window"),
        ({"capacity": 5.0, "capacity_factor": 0.9}, "A single scalar value is not currently supported"),
        ({"profile": [-1.0, 2.0]}, "profile value at timestep 0 (-1.0) is negative"),
        (
            {"profile": [2.0, 2.0], "min_profile": [-1.0, 0.0]},
            "min_profile value at timestep 0 (-1.0) is negative",
        ),
        ({"capacity_factor": [0.5, 0.5]}, "no capacity is set"),
        ({"min_capacity_factor": [0.5, 0.5]}, "no capacity is set"),
        ({"min_profile": [0.5, 0.5]}, "no profile is set"),
        (
            {"capacity": 10.0, "capacity_factor": [0.1, 0.1], "min_capacity_factor": [0.2, 0.2]},
            "minimum (2.0) exceeds maximum (1.0)",
        ),
    ],
)
def test_port_validate_raises(kwargs, msg_substr):
    # Every provided series must cover the horizon (no length-1 broadcast), so the
    # min>max case uses horizon-length factors to reach the comparison; the "too short"
    # case uses a length-1 factor against HORIZON=2 to trip the length check.
    with pytest.raises(ValueError) as exc:
        Port(resource=Resource(name="e"), **kwargs).validate("comp", HORIZON)
    assert msg_substr in str(exc.value)


@pytest.mark.unit()
def test_port_fixed_with_minimum_warns():
    p = Port(
        resource=Resource(name="e"), capacity=4.0, min_capacity_factor=[0.25, 0.25], fixed=True
    )
    with pytest.warns(UserWarning, match="ignored so the dispatch can be fixed"):
        p.validate("comp", HORIZON)


@pytest.mark.unit()
def test_port_valid_ramp_settings_pass():
    p = Port(resource=Resource(name="e"), capacity=1.0, ramp_limit=0.4, ramp_freq=2)
    p.validate("comp", HORIZON)
    assert p.ramp_limit == 0.4
    assert p.ramp_freq == 2


@pytest.mark.unit()
@pytest.mark.parametrize("ramp_kwargs", [{"ramp_freq": 2}, {"ramp_limit": 0.5}])
def test_ramp_settings_require_a_nameplate(ramp_kwargs):
    # A flow with no capacity or profile has no nameplate to ramp against (e.g. a
    # converter's secondary flow, pinned by the transfer function). Setting a ramp limit
    # or frequency on it is rejected at validate
    unbounded = Port(resource=Resource(name="e"), direction="out", **ramp_kwargs)
    with pytest.raises(ValueError, match="require a capacity or profile"):
        unbounded.validate("comp", HORIZON)

    # The same settings are fine on a bounded flow.
    Port(resource=Resource(name="e"), direction="out", capacity=1.0, **ramp_kwargs).validate(
        "comp", HORIZON
    )


# ===========================================================================
# Reservoir — getters and validate
# ===========================================================================
@pytest.mark.unit()
def test_reservoir_getters_and_defaults():
    r = Reservoir(resource=Resource(name="e"), capacity=20.0)
    assert r.capacity_at_timestep(0) == 20.0
    assert r.minimum_at_timestep(0) == 0.0
    assert r.rte == 1.0
    assert r.periodic is True
    assert r.initial_stored is None  # optimizer-chosen


@pytest.mark.unit()
def test_reservoir_capacity_factor_scales_level_cap():
    r = Reservoir(
        resource=Resource(name="e"),
        capacity=10.0,
        capacity_factor=[1.0, 0.5],
        min_capacity_factor=[0.0, 0.25],
    )
    assert r.capacity_at_timestep(1) == 5.0
    assert r.minimum_at_timestep(1) == 2.5


@pytest.mark.unit()
@pytest.mark.parametrize(
    "kwargs, msg_substr",
    [
        ({}, "requires a level capacity"),
        (
            {"capacity": 4.0, "profile": [1.0, 2.0]},
            "reservoir profiles (profile/min_profile) are not yet supported",
        ),
        ({"capacity": 5.0, "rte": 1.5}, "rte (=1.5) is not in (0, 1]"),
        ({"capacity": 5.0, "rte": 0.0}, "rte (=0.0) is not in (0, 1]"),
        ({"capacity": 5.0, "capacity_factor": [1.2]}, "capacity_factor value at timestep"),
        ({"capacity": 5.0, "initial_stored": -0.5}, "initial_stored (=-0.5) is not in [0, 1]"),
        ({"capacity": 5.0, "initial_stored": 6.0}, "initial_stored (=6.0) is not in [0, 1]"),
    ],
)
def test_reservoir_validate_raises(kwargs, msg_substr):
    with pytest.raises(ValueError) as exc:
        Reservoir(resource=Resource(name="e"), **kwargs).validate("comp", HORIZON)
    assert msg_substr in str(exc.value)


@pytest.mark.unit()
def test_reservoir_valid_passes():
    Reservoir(resource=Resource(name="e"), capacity=4.0, rte=0.9, initial_stored=0.5).validate(
        "comp", HORIZON
    )
