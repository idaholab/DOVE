# Models

A *model* turns a configured <project:./system.md> into an optimization problem and solves it. You choose one when you call `solve` (or `build`) on a system:

```python
results = sys.solve(model_type="price_taker")
```

DOVE currently provides one model type, the **price taker**, which is also the default.

## Price Taker

A price taker is a market participant that accepts market prices as given and optimizes its dispatch against them, without influencing those prices. Prices enter through the components' cashflows (the `alpha` and optional `price_profile` on each `Revenue` or `Cost`).

The model is built with [Pyomo](https://www.pyomo.org/). It is a linear program (LP); it becomes a mixed-integer program (MILP) only when a flow sets `ramp_freq`, which introduces binary variables.

### What it optimizes

The objective is to **maximize total economic value** — the sum of every component's cashflows across every timestep, with `Revenue` counting positively and `Cost` negatively.

### Decision variables

- one **flow** per port per timestep (nonnegative; a storage component's charge and discharge are ordinary flows);
- one stored **level** per reservoir per timestep.

### Constraints

- **Resource balance:** on each resource, total production equals total consumption at every timestep.
- **Operating range:** each flow stays within its per-timestep maximum and minimum (from the port's `capacity`/`capacity_factor` or `profile`).
- **Transfers:** a converter's flows are tied together by its transfer function.
- **Reservoir dynamics:** the stored level carries over between timesteps with round-trip efficiency applied, bounded by the reservoir's `capacity`, and honoring `initial_stored` and `periodic`.
- **Ramping:** flows respect their `ramp_limit` between timesteps; `ramp_freq` additionally caps how often a flow may ramp.

### Solving and results

`solve` uses the [Cbc](https://github.com/coin-or/Cbc) solver by default; pass `solver="..."` to use any other Pyomo-supported solver (you must have it installed):

```python
results = sys.solve(model_type="price_taker", solver="ipopt")
```

The returned `results` is a `pandas.DataFrame` indexed by timestep, with a column for each flow (consumption on `"in"` flows shown negative), a column for each reservoir level, and `net_cashflow` and `objective` columns.
