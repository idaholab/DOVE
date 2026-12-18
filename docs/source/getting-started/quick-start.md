# Quick Start

```{admonition} New nomenclature (as of PR #60, merged 2026-12-18)
:class: note

DOVE configures each component flow through a **Port**, and storage inventory through a
**Reservoir**. The examples below use this syntax.
```

DOVE contains three main types of objects: Resources, Components, and Systems. Components are
in turn described by **Subcomponents** — Ports and Reservoirs — which carry the per-flow settings.
- **Resources** refer to quantities that can be produced, consumed, converted, and stored. Examples are electricity, heat, hydrogen, etc.
- **Components** are objects that perform actions on resources. Four types of Components are available in DOVE. Sources produce a specified resource; Sinks consume a specified resource; Converters change one or more resource into one or more other resources; and Storage components store resources across multiple timesteps.
- **Subcomponents** describe a component's individual flows. A **Port** represents one flow of a resource into or out of a component and carries that flow's limits (e.g. `capacity`, `capacity_factor`, `profile`). A component has at most one flow per resource and direction. A **Reservoir** (Storage only) describes the stored inventory — its `capacity` and round-trip efficiency (`rte`).
- **Systems** each contain a set of Resources and a set of Components and are responsible for solving the optimization problem. Systems also take an argument to specify the time window over which the optimization should run. Usually only one system is created for each dispatch problem.

Each kind of component is created by calling a function of the same name — `source`, `sink`, `converter`, or `storage`. You set a component's flow limits by giving it a `Port`, and a storage component's size with a `Reservoir`. The example below shows each of these in use.

Consider a simple energy system with a nuclear power plant and generator, wind turbines, and battery storage, connected to a grid. The resource flow for this system is shown below:

```{figure} ../assets/energy_flow_diagram_minimal.png
:width: 600px

Resource Flow Diagram for Simple Dispatch Problem
```

Dispatch for this system can be economically optimized using DOVE in a python script:

```{literalinclude} ../../../examples/simple_demonstration.py
   :language: python
   :linenos:
```

Here are the formatted, complete results from this script:
```{csv-table} Formatted Results from CSV
   :file: ../../../examples/output/simple_demo.csv
   :header-rows: 1
```

For additional examples, please see the <project:../user-guide/examples.md> page.
