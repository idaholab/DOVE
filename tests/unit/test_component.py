# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""Unit tests for the Component class: structure helpers and validate()."""

import pytest

from dove.core import Component, Port, Resource, Reservoir

HORIZON = 2


# ===========================================================================
# Structure helpers
# ===========================================================================
@pytest.mark.unit()
def test_component_port_helpers():
    e = Resource(name="e")
    s = Resource(name="s")
    comp = Component(
        name="c",
        ports=[
            Port(resource=s, direction="in", capacity=1.0),
            Port(resource=e, direction="out", capacity=1.0),
        ],
    )
    assert comp.consumes == [s]
    assert comp.produces == [e]
    assert [p.key for p in comp.ports_by_direction("in")] == ["s"]
    assert comp.has_reservoir is False


@pytest.mark.unit()
def test_component_has_reservoir():
    e = Resource(name="e")
    comp = Component(
        name="c",
        ports=[Port(resource=e, direction="in", capacity=1.0)],
        reservoirs=[Reservoir(resource=e, capacity=4.0)],
    )
    assert comp.has_reservoir is True


# ===========================================================================
# validate() — structural checks
# ===========================================================================
@pytest.mark.unit()
def test_validate_rejects_duplicate_port_keys():
    e = Resource(name="e")
    comp = Component(
        name="c",
        ports=[
            Port(resource=e, direction="out", capacity=1.0),
            Port(resource=e, direction="out", capacity=2.0),
        ],
    )
    with pytest.raises(ValueError, match="duplicate 'out' port keys"):
        comp.validate(HORIZON)


@pytest.mark.unit()
def test_validate_rejects_duplicate_resource_in_direction():
    # Two "out" flows of the same resource (distinct keys, one named) pass the key
    # check but are still rejected: a driver and the resource balance identify a flow
    # by (component, resource, direction), so same-resource flows are not allowed.
    e = Resource(name="e")
    comp = Component(
        name="c",
        ports=[
            Port(resource=e, direction="out", capacity=1.0),
            Port(resource=e, name="gen2", direction="out", capacity=2.0),
        ],
    )
    with pytest.raises(ValueError, match="at most one 'out' flow per resource"):
        comp.validate(HORIZON)


@pytest.mark.unit()
@pytest.mark.parametrize("bad_direction", [None, "sideways"])
def test_validate_rejects_invalid_port_direction(bad_direction):
    # A port in a component must declare a valid direction. A None/invalid direction would
    # otherwise be silently dropped from the model (flow_keys skips it) and the solve would
    # succeed on wrong data, rather than erroring.
    e = Resource(name="e")
    comp = Component(name="c", ports=[Port(resource=e, direction=bad_direction, capacity=1.0)])
    with pytest.raises(ValueError, match="must be one of"):
        comp.validate(HORIZON)


@pytest.mark.unit()
def test_validate_rejects_duplicate_reservoir_keys():
    e = Resource(name="e")
    comp = Component(
        name="c",
        ports=[Port(resource=e, direction="in", capacity=1.0)],
        reservoirs=[Reservoir(resource=e, capacity=4.0), Reservoir(resource=e, capacity=8.0)],
    )
    with pytest.raises(ValueError, match="duplicate reservoir keys"):
        comp.validate(HORIZON)


@pytest.mark.unit()
def test_validate_unbounded_nonstorage_raises():
    # Every flow unbounded, no reservoir -> pinned only by the balance (user error).
    e = Resource(name="e")
    comp = Component(name="c", ports=[Port(resource=e, direction="out")])
    with pytest.raises(ValueError, match="no port carries a capacity or profile"):
        comp.validate(HORIZON)


@pytest.mark.unit()
def test_validate_multi_flow_no_transfer_warns():
    e = Resource(name="e")
    h = Resource(name="h")
    comp = Component(
        name="c",
        ports=[
            Port(resource=e, direction="out", capacity=5.0),
            Port(resource=h, direction="out"),
        ],
    )
    with pytest.warns(UserWarning, match="no transfer function"):
        comp.validate(HORIZON)


@pytest.mark.unit()
def test_validate_storage_needs_a_port():
    e = Resource(name="e")
    comp = Component(name="c", reservoirs=[Reservoir(resource=e, capacity=4.0)])
    with pytest.raises(ValueError, match="needs at least one port"):
        comp.validate(HORIZON)


@pytest.mark.unit()
def test_validate_reservoir_needs_charge_and_discharge_flows():
    # A storage's level balance resolves its charge/discharge flows by (resource,
    # direction); a reservoir missing one side (here no "out" flow) is rejected at
    # validate rather than crashing at build.
    e = Resource(name="e")
    comp = Component(
        name="c",
        ports=[Port(resource=e, direction="in", capacity=1.0)],
        reservoirs=[Reservoir(resource=e, capacity=4.0)],
    )
    with pytest.raises(ValueError, match="needs a charge .'in'. and discharge"):
        comp.validate(HORIZON)


# ===========================================================================
# validate() — delegation to ports and reservoirs
# ===========================================================================
@pytest.mark.unit()
def test_validate_delegates_to_ports():
    e = Resource(name="e")
    comp = Component(
        name="c", ports=[Port(resource=e, direction="out", capacity=5.0, capacity_factor=[1.5])]
    )
    with pytest.raises(ValueError, match="capacity_factor value at timestep"):
        comp.validate(HORIZON)


@pytest.mark.unit()
def test_validate_delegates_to_reservoirs():
    e = Resource(name="e")
    comp = Component(
        name="c",
        ports=[Port(resource=e, direction="in", capacity=1.0)],
        reservoirs=[Reservoir(resource=e, capacity=4.0, rte=1.5)],
    )
    with pytest.raises(ValueError, match="rte"):
        comp.validate(HORIZON)
