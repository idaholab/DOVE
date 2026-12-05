# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""Unit tests for the component factories: source, sink, converter, storage."""

import pytest

from dove.core import (
    Port,
    RatioTransfer,
    Resource,
    Reservoir,
    converter,
    sink,
    source,
    storage,
)

HORIZON = 2


# ===========================================================================
# source / sink
# ===========================================================================
@pytest.mark.unit()
def test_source_builds_one_out_port():
    e = Resource(name="e")
    comp = source(name="src", resource=e, flow=Port(capacity=10.0))
    assert comp.produces == [e]
    assert comp.consumes == []
    assert comp.transfer_fn is None  # a source has no transfer function
    assert len(comp.ports) == 1 and comp.ports[0].direction == "out"


@pytest.mark.unit()
def test_sink_builds_one_in_port():
    e = Resource(name="e")
    comp = sink(name="snk", resource=e, flow=Port(profile=[8.0]))
    assert comp.consumes == [e]
    assert comp.produces == []
    assert len(comp.ports) == 1 and comp.ports[0].direction == "in"


# ===========================================================================
# converter
# ===========================================================================
@pytest.mark.unit()
def test_converter_produced_principal_carries_limit_secondary_unbounded():
    steam = Resource(name="steam")
    elec = Resource(name="elec")
    comp = converter(
        name="gen",
        consumes=[steam],
        produces=[elec],
        principal=Port(resource=elec, capacity=3.0),
        transfer_fn=RatioTransfer(input_resources={steam: 1.0}, output_resources={elec: 1.0}),
    )
    assert comp.consumes == [steam] and comp.produces == [elec]
    elec_port = next(p for p in comp.ports if p.resource is elec)
    steam_port = next(p for p in comp.ports if p.resource is steam)
    assert elec_port.direction == "out" and elec_port.capacity == 3.0
    assert steam_port.direction == "in" and steam_port.capacity is None  # pinned by transfer fn
    comp.validate(HORIZON)  # valid despite the unbounded secondary flow


@pytest.mark.unit()
def test_converter_consumed_principal_carries_limit():
    # The principal may name a consumed resource just as well as a produced one.
    steam = Resource(name="steam")
    elec = Resource(name="elec")
    comp = converter(
        name="gen",
        consumes=[steam],
        produces=[elec],
        principal=Port(resource=steam, capacity=5.0),
        transfer_fn=RatioTransfer(input_resources={steam: 1.0}, output_resources={elec: 1.0}),
    )
    steam_port = next(p for p in comp.ports if p.resource is steam)
    elec_port = next(p for p in comp.ports if p.resource is elec)
    assert steam_port.direction == "in" and steam_port.capacity == 5.0
    assert elec_port.direction == "out" and elec_port.capacity is None
    comp.validate(HORIZON)


@pytest.mark.unit()
def test_converter_multi_consume_principal_one_of_them():
    steam = Resource(name="steam")
    heat = Resource(name="heat")
    elec = Resource(name="elec")
    comp = converter(
        name="gen",
        consumes=[steam, heat],
        produces=[elec],
        principal=Port(resource=steam, capacity=5.0),
        transfer_fn=RatioTransfer(
            input_resources={steam: 1.0, heat: 0.5}, output_resources={elec: 1.0}
        ),
    )
    assert {p.key for p in comp.ports_by_direction("in")} == {"steam", "heat"}
    assert [p.key for p in comp.ports_by_direction("out")] == ["elec"]


@pytest.mark.unit()
def test_converter_same_resource_consumed_and_produced_raises():
    e = Resource(name="electricity")
    with pytest.raises(ValueError, match="found in both consumes and produces"):
        converter(
            name="conv",
            consumes=[e],
            produces=[e],
            principal=Port(resource=e, capacity=15.0),
            transfer_fn=RatioTransfer(input_resources={e: 1.0}, output_resources={e: 1.0}),
        )


# ===========================================================================
# storage
# ===========================================================================
@pytest.mark.unit()
def test_storage_builds_two_ports_and_a_reservoir():
    e = Resource(name="e")
    comp = storage(
        name="batt",
        resource=e,
        reservoir=Reservoir(capacity=4.0, rte=0.9),
        charge=Port(capacity=1.0),
        discharge=Port(capacity=2.0),
    )
    assert comp.has_reservoir
    assert {p.direction for p in comp.ports} == {"in", "out"}
    assert comp.reservoirs[0].capacity == 4.0
    comp.validate(HORIZON)


@pytest.mark.unit()
def test_storage_rates_default_to_reservoir_capacity():
    e = Resource(name="e")
    comp = storage(name="batt", resource=e, reservoir=Reservoir(capacity=4.0))
    for p in comp.ports:
        assert p.capacity == 4.0  # DOVE's rate=1.0 -> absolute = level capacity
