# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""Unit tests for the System container: setup, maps, validation, solve dispatch."""

import pytest

import dove.core as dc

### FIXTURE DEFINITIONS


@pytest.fixture(
    params=[
        "populate_at_initialization",
        "populate_after_initialization",
        "populate_some_at_intialization",
    ]
)
def initialize_and_populate_system(request):
    def _initialize_and_populate_system(components, resources, **kw):
        if request.param == "populate_at_initialization":
            sys = dc.System(components=components, resources=resources, **kw)
        elif request.param == "populate_after_initialization":
            sys = dc.System(**kw)
            for res in resources:
                sys.add_resource(res)
            for comp in components:
                sys.add_component(comp)
        else:
            # Populate some at initialization
            sys = dc.System(components=components[:1], resources=resources[:1], **kw)

            # Populate the rest after
            for res in resources[1:]:
                sys.add_resource(res)
            for comp in components[1:]:
                sys.add_component(comp)

        return sys

    return _initialize_and_populate_system


### TEST DEFINITIONS


@pytest.mark.unit()
def test_system_initialization_empty():
    sys = dc.System()
    assert isinstance(sys.components, list)
    assert sys.components == []
    assert isinstance(sys.resources, list)
    assert sys.resources == []


@pytest.mark.unit()
def test_system_summary(capsys):
    r = dc.Resource(name="res")
    src = dc.source(name="src", resource=r, flow=dc.Port(capacity=4.0))
    snk = dc.sink(name="sink", resource=r, flow=dc.Port(profile=[2.0]))
    stor = dc.storage(name="storage", resource=r, reservoir=dc.Reservoir(capacity=1.0))
    sys = dc.System(components=[src, snk, stor], resources=[r])

    sys.summary()  # Pytest will automatically capture stdout
    captured = capsys.readouterr()

    # Just quick checks that we print something relatively helpful.
    assert "res" in captured.out
    assert "src" in captured.out
    assert "sink" in captured.out
    assert "storage" in captured.out


@pytest.mark.unit()
def test_system_setup(initialize_and_populate_system):
    """Tests __init__, add_component, add_resource, comp_map/res_map, and flow/level keys."""
    r_w = dc.Resource(name="water")
    r_e = dc.Resource(name="electricity")

    src = dc.source(
        name="src",
        resource=r_w,
        flow=dc.Port(capacity=10.0),
        cashflows=[dc.Cost(name="src_cf", alpha=2)],
    )
    snk = dc.sink(
        name="sink",
        resource=r_e,
        flow=dc.Port(profile=[3.0, 3.0, 3.0]),
        cashflows=[dc.Cost(name="sink_cf", alpha=2)],
    )
    conv = dc.converter(
        name="conv",
        consumes=[r_w],
        produces=[r_e],
        principal=dc.Port(resource=r_w, capacity=8.0),
        transfer_fn=dc.RatioTransfer(input_resources={r_w: 1.0}, output_resources={r_e: 1.0}),
        cashflows=[dc.Cost(name="conv_cf", alpha=2)],
    )
    stor = dc.storage(
        name="storage",
        resource=r_e,
        reservoir=dc.Reservoir(capacity=2.0),
        cashflows=[dc.Cost(name="storage_cf", alpha=2)],
    )

    # Automatically test with each setup methodology (at init / after / split).
    sys = initialize_and_populate_system(
        components=[src, snk, conv, stor],
        resources=[r_w, r_e],
        dispatch_window=[1, 2, 4],
    )

    # Component list and map
    for comp in (src, snk, conv, stor):
        assert comp in sys.components
    assert sys.comp_map["src"] is src
    assert sys.comp_map["sink"] is snk
    assert sys.comp_map["conv"] is conv
    assert sys.comp_map["storage"] is stor

    # Flow keys: every port, keyed (component, port_key, direction).
    flow_keys = set(sys.flow_keys)
    assert ("src", "water", "out") in flow_keys
    assert ("sink", "electricity", "in") in flow_keys
    assert ("conv", "water", "in") in flow_keys
    assert ("conv", "electricity", "out") in flow_keys
    assert ("storage", "electricity", "in") in flow_keys
    assert ("storage", "electricity", "out") in flow_keys

    # Level keys: only the storage's reservoir.
    assert set(sys.level_keys) == {("storage", "electricity")}

    # port_map / reservoir_map resolve to the owning objects.
    assert sys.port_map[("src", "water", "out")] is src.ports[0]
    assert sys.reservoir_map[("storage", "electricity")] is stor.reservoirs[0]

    # Resource list and map
    assert r_w in sys.resources and r_e in sys.resources
    assert sys.res_map["water"] is r_w
    assert sys.res_map["electricity"] is r_e

    # Dispatch window
    assert sys.dispatch_window == [1, 2, 4]


@pytest.mark.unit()
def test_adding_duplicate_component_name_raises_error(initialize_and_populate_system):
    r = dc.Resource(name="res")
    c1 = dc.source(name="c", resource=r, flow=dc.Port(capacity=1.0))
    c2 = dc.source(name="c", resource=r, flow=dc.Port(capacity=2.0))
    with pytest.raises(ValueError) as exc:
        sys = initialize_and_populate_system(resources=[r], components=[c1, c2])
        sys.solve("price_taker")
    assert "Component names must be unique" in str(exc.value)


@pytest.mark.unit()
def test_adding_duplicate_resource_name_raises_error(initialize_and_populate_system):
    r1 = dc.Resource(name="res")
    r2 = dc.Resource(name="res")
    c1 = dc.source(name="c1", resource=r1, flow=dc.Port(capacity=1.0))
    c2 = dc.source(name="c2", resource=r2, flow=dc.Port(capacity=2.0))
    with pytest.raises(ValueError) as exc:
        sys = initialize_and_populate_system(resources=[r1, r2], components=[c1, c2])
        sys.solve("price_taker")
    assert "Resource names must be unique" in str(exc.value)


@pytest.mark.unit()
@pytest.mark.parametrize(
    "flow, cashflows, msg_substr",
    [
        (dc.Port(capacity=1.0, capacity_factor=[0.9]), (), "capacity_factor has length 1"),
        (dc.Port(capacity=1.0, min_capacity_factor=[0.5]), (), "min_capacity_factor has length 1"),
        (dc.Port(profile=[1.0]), (), "profile has length 1"),
        (
            dc.Port(capacity=1.0),
            (dc.Cost(name="cost", price_profile=[1.0]),),
            "cost price_profile is of insufficient length",
        ),
    ],
)
def test_insufficient_time_series_data_raises_error(flow, cashflows, msg_substr):
    # A dispatch window of length 2 against length-1 series on a port/reservoir (via
    # Component.validate) or a cashflow price_profile (checked by System._validate).
    r = dc.Resource(name="res")
    c = dc.sink(name="sink", resource=r, flow=flow, cashflows=cashflows)
    with pytest.raises(ValueError) as exc:
        sys = dc.System(components=[c], resources=[r], dispatch_window=[0, 1])
        sys.solve("price_taker")
    assert msg_substr in str(exc.value)


@pytest.mark.unit()
def test_multiple_insufficient_time_series_accumulate():
    # The cashflow price_profile check in System._validate accumulates across
    # components rather than failing on the first (component/port validation itself
    # is raise-on-first, but the cashflow pass gathers all its messages).
    r = dc.Resource(name="res")
    src = dc.source(
        name="src",
        resource=r,
        flow=dc.Port(capacity=1.0),
        cashflows=[dc.Cost(name="src_cf", price_profile=[1.0])],
    )
    snk = dc.sink(
        name="sink",
        resource=r,
        flow=dc.Port(profile=[1.0, 1.0]),
        cashflows=[dc.Cost(name="sink_cf", price_profile=[1.0])],
    )
    with pytest.raises(ValueError) as exc:
        dc.System(components=[src, snk], resources=[r], dispatch_window=[0, 1]).solve("price_taker")
    msg = str(exc.value)
    assert "src_cf price_profile is of insufficient length" in msg
    assert "sink_cf price_profile is of insufficient length" in msg


@pytest.mark.unit()
def test_solve_with_unknown_model_type_raises_error():
    r = dc.Resource(name="res")
    src = dc.source(name="src", resource=r, flow=dc.Port(capacity=1.0))
    snk = dc.sink(name="sink", resource=r, flow=dc.Port(profile=[1.0]))
    sys = dc.System(components=[src, snk], resources=[r])

    with pytest.raises(ValueError):
        sys.solve(model_type="quantum_mechanical")  # no such model
