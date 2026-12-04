# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
``dove.core.system``
====================

Module containing the System class for modeling energy systems.

The System class forms the central component of DOVE models, connecting
resources and components in a coherent framework for optimization and simulation.
The System manages time series data, component interactions, and provides
methods for building and solving optimization problems.

Classes
--------
    - `System`: Main class for creating and managing DOVE energy system models.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self, cast

from dove.models import BUILDER_REGISTRY

from . import Component, Resource
from .components import Port, Reservoir

if TYPE_CHECKING:
    from dove.models.base import BaseModelBuilder


class System:
    """
    The main class for creating and managing energy system models.

    A System represents a collection of components and resources that form
    an energy system. It provides methods for adding components and resources,
    validating the system configuration, and solving optimization problems.

    Attributes
    ----------
    components : list[Component]
        The components in the system.
    resources : list[Resource]
        The resources in the system.
    time_index : list[int]
        The time periods for simulation.
    comp_map : dict[str, Component]
        A mapping of component names to component objects.
    res_map : dict[str, Resource]
        A mapping of resource names to resource objects.
    """

    def __init__(
        self,
        components: list[Component] | None = None,
        resources: list[Resource] | None = None,
        dispatch_window: list[int] | None = None,
    ) -> None:
        """
        Initialize a System instance and validate it.

        Parameters
        ----------
        components : list[Component] | None, optional
            The components to include in the system. If None, an empty list is used.
        resources : list[Resource] | None, optional
            The resources to include in the system. If None, an empty list is used.
        dispatch_window : list[int] | None, optional
            The time indices for simulation. If None, [0] is used.
        """
        self.components: list[Component] = [] if components is None else components
        self.resources: list[Resource] = [] if resources is None else resources
        self.dispatch_window = [0] if dispatch_window is None else dispatch_window
        self.comp_map: dict[str, Component] = {comp.name: comp for comp in self.components}
        self.res_map: dict[str, Resource] = {res.name: res for res in self.resources}

        self._built_model: BaseModelBuilder | None = None

    @property
    def flow_keys(self) -> list[tuple[str, str, str]]:
        """Every flow in the system, keyed ``(component, port_key, direction)``."""
        return [
            (cn, p.key, p.direction)
            for cn, comp in self.comp_map.items()
            for p in comp.ports
            if p.direction is not None
        ]

    @property
    def level_keys(self) -> list[tuple[str, str]]:
        """Every store in the system, keyed ``(component, store_key)``."""
        return [
            (cn, s.key) for cn, comp in self.comp_map.items() for s in comp.stores
        ]

    @property
    def port_map(self) -> dict[tuple[str, str, str], Port]:
        """Map each flow key to its ``Port`` object."""
        return {
            (cn, p.key, p.direction): p
            for cn, comp in self.comp_map.items()
            for p in comp.ports
            if p.direction is not None
        }

    @property
    def store_map(self) -> dict[tuple[str, str], Reservoir]:
        """Map each level key to its ``Reservoir`` object (keyed by owning component)."""
        return {
            (cn, s.key): s for cn, comp in self.comp_map.items() for s in comp.stores
        }

    def summary(self) -> None:
        """
        Print a summary of the system configuration.

        Displays information about the number and names of components and resources,
        categorizes components into storage and non-storage types, and shows
        the time horizon length.
        """
        info = {
            "num_components": len(self.components),
            "component_names": [c.name for c in self.components],
            "num_flows": len(self.flow_keys),
            "num_levels": len(self.level_keys),
            "num_resources": len(self.resources),
            "resource_names": [r.name for r in self.resources],
            "dispatch_window_length": len(self.dispatch_window),
        }
        print(info)

    def add_component(self, comp: Component) -> Self:
        """
        Add a component to the system.

        Parameters
        ----------
        comp : Component
            The component to add.

        Returns
        -------
        Self
            The system instance for method chaining.
        """
        self.components.append(comp)
        self.comp_map[comp.name] = comp
        return self

    def add_resource(self, res: Resource) -> Self:
        """
        Add a resource to the system.

        Parameters
        ----------
        res : Resource
            The resource to add.

        Returns
        -------
        Self
            The system instance for method chaining.
        """
        self.resources.append(res)
        self.res_map[res.name] = res
        return self

    def _validate(self) -> None:
        """
        Validate the system.

        Checks that:
        - Component names are unique
        - Resource names are unique
        - Time series data has been provided that covers the dispatch_window
        """
        # Check for unique component names
        component_names = [comp.name for comp in self.components]
        if len(component_names) != len(set(component_names)):
            raise ValueError("Component names must be unique!")

        # Check for unique resource names
        resource_names = [res.name for res in self.resources]
        if len(resource_names) != len(set(resource_names)):
            raise ValueError("Resource names must be unique!")

        # Check that the necessary time series data is available. Each port and
        # store carries its own envelope series now, so walk those rather than
        # component-level fields.
        time_series_errors = ""
        min_length = max(self.dispatch_window) + 1

        def _check(owner: str, label: str, data: object) -> str:
            if data is not None and len(data) > 0 and len(data) < min_length:  # type: ignore[arg-type]
                return (
                    f"\n{owner}: time series data for {label} is of insufficient length "
                    f"to cover the system's dispatch_window ({len(data)} < {min_length})."  # type: ignore[arg-type]
                )
            return ""

        for comp in self.components:
            for p in comp.ports:
                for label in ("capacity_factor", "min_capacity_factor", "profile", "min_profile"):
                    time_series_errors += _check(f"{comp.name}.{p.key}", label, getattr(p, label))
            for s in comp.stores:
                for label in ("capacity_factor", "min_capacity_factor"):
                    time_series_errors += _check(f"{comp.name}.{s.key}", label, getattr(s, label))
            for cf in comp.cashflows:
                time_series_errors += _check(comp.name, f"{cf.name} price_profile", cf.price_profile)

        if len(time_series_errors) > 0:
            raise ValueError(time_series_errors)

    def build(self, model_type: str = "price_taker") -> BaseModelBuilder:
        """
        Build the system model.

        Parameters
        ----------
        model_type : str, default="price_taker"
            The type of optimization model to use.

        Returns
        -------
        BaseModelBuilder
            The builder instance, holding the built model and ready to solve.

        Raises
        ------
        ValueError
            If the specified model_type is not registered.
        """
        self._validate()

        try:
            builder_cls = BUILDER_REGISTRY[model_type]
        except KeyError as err:
            raise ValueError(
                f"Unknown model type: '{model_type}'! Available: {list(BUILDER_REGISTRY)}"
            ) from err

        builder = builder_cls(self)
        self._built_model = cast("BaseModelBuilder", builder.build())
        return self._built_model

    def solve(self, model_type: str = "price_taker", **kw: dict[str, Any]) -> Any:
        """
        Validate the final system and solve the system optimization problem.

        Parameters
        ----------
        model_type : str, default="price_taker"
            The type of optimization model to use.
        **kw : dict[str, Any]
            Additional keyword arguments to pass to the solver.

        Returns
        -------
        Any
            The optimization results.

        Raises
        ------
        ValueError
            If the specified model_type is not registered.
        """
        built_model = self._built_model if self._built_model is not None else self.build(model_type)

        built_model.solve(**kw)
        return built_model.extract_results()
