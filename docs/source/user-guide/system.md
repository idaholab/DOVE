# System Configuration

A DOVE model is built from a few object types that nest: **Resources** are the quantities that move through the system, **Components** act on those resources, and each component's individual flows are described by **Subcomponents** (**Ports** and **Reservoirs**). A **System** collects the resources and components and solves the dispatch problem.

The snippets below assume:

```python
import dove.core as dc
```

## Resources

A `Resource` is a named quantity that can be produced, consumed, converted, or stored — electricity, heat, hydrogen, and so on. It carries a name and an optional unit:

```python
elec = dc.Resource(name="electricity")
steam = dc.Resource(name="steam")
```

Here two resources are created, `elec` and `steam`, each identified by a unique name. Resource names must be unique within a system, and the same `Resource` object is shared by every component that exchanges it. The optional `unit` is for record-keeping only — it is not used in the optimization, so the user is responsible for keeping units consistent across the system.

## Subcomponents

A component engages a resource in one of two ways, and each is a subcomponent that carries the fields bounding it:

- a **`Port`** is one directed flow — the component *exchanges* a resource with the rest of the system;
- a **`Reservoir`** is stored internal state — the component *holds* a resource across timesteps.

A component has **at most one flow per resource and direction**. That `(resource, direction)` pair identifies the flow, so a single component never has two `"in"` flows of the same resource (or two `"out"` flows).

### The envelope

Both subcomponents bound a resource over time with an *envelope* — a per-timestep maximum and optional minimum. Either form is ultimately in resource units; they differ in how the per-timestep shape is expressed:

- **Absolute:** a `profile` lists the ceiling for each timestep directly, in resource units — the same units a `capacity` nameplate is given in (with an optional floor `min_profile`). Nonnegative.
- **Normalized:** a nameplate `capacity` (in those same resource units) sets the ceiling, and a dimensionless `capacity_factor` — a per-timestep fraction in `[0, 1]`, with an optional floor `min_capacity_factor` — scales it. It is the *factor* that is normalized, not the capacity.

Use one form or the other, not a mix. Time series are indexed directly by timestep and must cover the whole dispatch window — provide one value per timestep (a single scalar is not accepted).

```python
# absolute: the ceiling is 3 units, then 6
dc.Port(profile=[3, 6])

# normalized: a 3-unit nameplate, available at 50% then 100%
dc.Port(capacity=3, capacity_factor=[0.5, 1.0])
```

The first port is an absolute flow, its ceiling fixed at 3 units, then 6, in resource units. The second is a normalized flow — a 3-unit nameplate scaled to 50% of its capacity in the first timestep and 100% in the second.

### Ports

A `Port` adds flow-specific fields to the envelope:

- `direction` — `"in"` or `"out"`. You normally leave this unset; the factory that builds the component sets it.
- `fixed` — make the upper envelope an equality, pinning the flow to its maximum rather than bounding it.
- `ramp_limit` — the maximum change between timesteps, as a fraction of nameplate (default `1.0`, i.e. unconstrained).
- `ramp_freq` — the maximum number of ramp events per window (default `0`); nonzero values require a MILP solve.

Ramp limits need a nameplate (a `capacity` or `profile`) to bound against.

### Reservoirs

A `Reservoir` describes stored inventory and is used only by storage components. Its `capacity` is how much it can *hold*; how fast it fills and empties are the capacities of the component's charge and discharge ports. Fields:

- `capacity` — the level the reservoir holds (**required**).
- `rte` — round-trip efficiency in `(0, 1]` (default `1.0`, lossless), split evenly across charge and discharge.
- `initial_stored` — starting level as a fraction of capacity in `[0, 1]`; leave as `None` to let the optimizer choose.
- `periodic` — require the final level to return to the initial level (default `True`).

```python
dc.Reservoir(capacity=1, rte=0.9)
```

This reservoir holds up to 1 unit of its resource and loses 10% of energy over a full charge/discharge cycle (`rte=0.9`).

Absolute profiles are currently not supported for reservoirs; use `capacity` with an optional `capacity_factor`.

## Components

DOVE has four kinds of components, each created by calling a function of the same name: `source`, `sink`, `converter`, and `storage`. You describe a component's flow by giving it a `Port` (or, for storage, a `Reservoir`).

### Source and Sink

A `source` produces a resource (one `"out"` flow); a `sink` consumes a resource (one `"in"` flow). Pass the limiting port as `flow`:

```python
nuclear = dc.source(name="nuclear", resource=steam, flow=dc.Port(capacity=3))
grid    = dc.sink(name="grid", resource=elec, flow=dc.Port(profile=[3, 6]))
```

Here `nuclear` is a source that can produce up to 3 units of steam each timestep, and `grid` is a sink that consumes electricity following a fixed demand of 3 units, then 6.

### Converter

A `converter` turns one or more consumed resources into one or more produced resources, tied together by a transfer function. Only the **principal** flow carries limits; the transfer function propagates them to the other flows.

```python
gen = dc.converter(
    name="generator",
    consumes=[steam],
    produces=[elec],
    principal=dc.Port(resource=elec, capacity=3),
    transfer_fn=dc.RatioTransfer(
        input_resources={steam: 2.5},
        output_resources={elec: 1.0},
    ),
)
```

Here a converter named `generator` consumes steam and produces electricity. The `RatioTransfer` sets the conversion rate — every 2.5 units of steam yield 1 unit of electricity (a 40% conversion efficiency). The principal port caps electricity output at 3 units per timestep, and the transfer function propagates that limit back to the steam the component draws. A resource cannot be both consumed and produced by the same converter.

### Storage

A `storage` component charges and discharges a single resource through a reservoir. It has an `"in"` (charge) port, an `"out"` (discharge) port, and one `Reservoir`. The charge and discharge rates default to the reservoir's capacity when omitted:

```python
battery = dc.storage(name="battery", resource=elec, reservoir=dc.Reservoir(capacity=1, rte=0.9))
```

This `battery` stores electricity in a reservoir that holds 1 unit at 90% round-trip efficiency. Because no charge or discharge ports are given, both rates default to the reservoir's 1-unit capacity.

### Cashflows

Any component can carry `cashflows` — `dc.Revenue` or `dc.Cost` — used to build the objective. Each has a `name`, an `alpha` (the per-unit value, default `1.0`), and an optional per-timestep `price_profile`:

```python
grid = dc.sink(
    name="grid",
    resource=elec,
    flow=dc.Port(profile=[3, 6]),
    cashflows=[dc.Revenue(name="elec_sales", alpha=1.0)],
)
```

Here the `grid` sink earns revenue of 1 per unit of electricity it consumes (`alpha=1.0`). With no `price_profile` given, that rate applies at every timestep; a `price_profile` would instead set a per-timestep price.

## Building and solving a System

A `System` collects the components and resources and the `dispatch_window` — the list of timesteps to optimize over:

```python
sys = dc.System(
    components=[nuclear, gen, battery, grid],
    resources=[steam, elec],
    dispatch_window=[0, 1],
)
results = sys.solve(model_type="price_taker")
```

This assembles the four components and two resources into a `System` optimized over two timesteps (`dispatch_window=[0, 1]`) and solves it with the price-taker model. `solve` validates the system, builds the optimization model, solves it, and returns the results. Validation checks that component and resource names are unique, that every port and reservoir is well-formed, and that each time series covers the dispatch window; a problem is raised as a `ValueError` describing the offending component and flow.

Components and resources can also be added after construction with `add_component` and `add_resource`, and `summary()` prints the counts of components, flows, reservoirs, and resources.

For the full list of parameters on each class, see the <project:../api/dove.rst>.
