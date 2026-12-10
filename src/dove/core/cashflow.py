# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""
``dove.core.cashflow``
======================

Module containing cash flow classes for financial modeling in DOVE.

This module defines classes for representing financial cash flows in energy system models,
including both costs and revenues. These cash flows can vary over time and have
configurable scaling factors.

Classes
--------
    CashFlow: Abstract base class for all cash flows
    Cost: Represents expenses or negative cash flows
    Revenue: Represents income or positive cash flows
"""

from __future__ import annotations

from abc import ABC
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, TypeAlias, get_args

import numpy as np
from numpy.typing import NDArray

if TYPE_CHECKING:
    from .resource import Resource

TimeDependent: TypeAlias = list[float] | NDArray[np.float64]

# What side of a component a cashflow is driven by: a port's flow ("in"/"out")
# or a store's level ("level"). Paired with the resource it refers to.
DriverSide: TypeAlias = Literal["in", "out", "level"]


@dataclass
class CashFlow(ABC):
    """
    Abstract base class representing a financial cash flow.

    This class serves as the foundation for different types of cash flows in the system.
    Cash flows have associated pricing profiles that can vary over time. If a price profile
    is not provided, it will default to using alpha as the fixed recurring value for the
    length of the simulation.

    Parameters
    ----------
    name : str
        Identifier for the cash flow.
    price_profile : TimeDependent, optional
        Time-dependent pricing data, defaults to empty list.
    alpha : float, optional
        Scaling factor for the cash flow magnitude, defaults to 1.0.
    dprime : float, optional
        Adjustment factor for price calculations, defaults to 1.0.
    scalex : float, optional
        Horizontal scaling factor for time-dependent functions, defaults to 1.0.
    price_is_levelized : bool, optional
        Flag indicating if the price is levelized, defaults to False. (Not Implemented)
    sign : int, optional
        Direction of the cash flow (positive or negative), defaults to 0.
    driver : tuple[DriverSide, Resource] | None, optional
        The flow or level that drives this cashflow's dispatch quantity, as
        ``(side, resource)`` where side is "in", "out", or "level". Defaults to
        None: if the owning component has exactly one flow, that flow is used; if
        it has several, resolution raises, naming the available flows (a silent
        guess on an ambiguous component is the bug class the old ``driver_var``
        enum produced).
    """

    name: str
    price_profile: TimeDependent = field(default_factory=list)
    alpha: float = 1.0
    dprime: float = 1.0
    scalex: float = 1.0
    price_is_levelized: bool = False
    sign: int = 0
    driver: tuple[DriverSide, "Resource"] | None = None

    def __setattr__(self, name: str, value: object) -> None:
        """
        Set an attribute, normalizing/validating the fields that need it on EVERY
        assignment (construction and later), so neither can go stale if reassigned.

        Unlike ``Subcomponent``, a cashflow coerces in place -- ``price_profile`` is both
        the input field and the working array that ``evaluate`` reads -- so there is no
        separate ``_``-prefixed cache here.

          - ``price_profile`` is coerced to a 1-D float array via ``np.asarray(...).ravel()``.
          - ``driver`` has its side checked against ``DriverSide``; an invalid side raises.

        Previously both ran once in ``__post_init__``, so e.g. ``cf.price_profile = [...]``
        left a raw list behind and ``cf.driver = ("bogus", r)`` was accepted unchecked.
        """
        if name == "price_profile":
            value = np.asarray(value, float).ravel()
        elif name == "driver" and value is not None:
            side, _res = value  # type: ignore[misc]
            allowed_sides = get_args(DriverSide)
            if side not in allowed_sides:
                raise ValueError(
                    f"{self.name}: driver side '{side}' is not one of {allowed_sides}."
                )
        super().__setattr__(name, value)

    def evaluate(self, t: int, dispatch: float) -> float:
        """
        Returns the cashflow's dollar value at the given timestep t, provided a dispatch quantity.
        Recall that a positive value indicates a revenue and a negative value indicates a cost.
        """
        value: float = self.sign * self.alpha * ((dispatch / self.dprime) ** self.scalex)
        if len(self.price_profile) > 0:
            if t > len(self.price_profile) - 1:
                available = (
                    "[0]" if len(self.price_profile) == 1 else f"[0, {len(self.price_profile) - 1}]"
                )
                raise IndexError(
                    f"{self.name}: timestep {t} is outside of range for provided price_profile "
                    f"data (available range is {available})"
                )

            value *= self.price_profile[t]
        return value


@dataclass
class Cost(CashFlow):
    """
    Represents a negative cash flow or cost.

    This class is a subclass of the `CashFlow` abstract base class that specifically
    represents costs or expenses. A `Cost` instance always has a negative sign,
    which is enforced by setting the `sign` class attribute to -1.

    Attributes
    ----------
    sign : int
        Fixed value of -1 to indicate that this cash flow represents a cost.

    Examples
    --------
    A recurring cost of $1,000.00 per time period:

    >>> cost = Cost(name="Recurring Cost", alpha=1000.0)

    Note that not specifying a `price_profile` will default to using `alpha` as
    the fixed value for the length of the simulation.

    A time-dependent cost with a specific price profile:

    >>> cost = Cost(
    ...     name="Time-Dependent Cost",
    ...     price_profile=[0.5, 1.0, 1.5],
    ...     alpha=1000.0)
    """

    sign: int = -1


@dataclass
class Revenue(CashFlow):
    """
    A class representing revenue in a financial context.

    Revenue is a subclass of CashFlow with a positive sign (+1), indicating
    incoming cash flow. It represents income generated from the sale of goods,
    services, or other business activities.

    Attributes
    ----------
    sign : int
        The sign of the cash flow, set to +1 for revenue (incoming cash).
    """

    sign: int = +1


__all__ = [
    "CashFlow",
    "Cost",
    "Revenue",
    "DriverSide",
    "TimeDependent",
]
