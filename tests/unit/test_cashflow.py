# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""Unit tests for CashFlow (Cost/Revenue): defaults, evaluate, and the driver field."""

import numpy as np
import pytest

from dove.core import Cost, Resource, Revenue


@pytest.mark.unit()
@pytest.mark.parametrize("cf_type, cf_sign", [(Cost, -1), (Revenue, 1)])
def test_defaults(cf_type, cf_sign):
    cf = cf_type(name="cf")
    assert cf.alpha == 1.0
    assert cf.dprime == 1.0
    assert cf.scalex == 1.0
    assert cf.sign == cf_sign
    assert cf.driver is None  # defaults to None -> resolved against the owning component


@pytest.mark.unit()
@pytest.mark.parametrize("cf_type, cf_sign", [(Cost, -1), (Revenue, 1)])
def test_evaluate_with_price_profile(cf_type, cf_sign):
    cf = cf_type(name="cf", price_profile=[3.0], alpha=0.5, dprime=11.0, scalex=0.5)
    assert cf.evaluate(0, 44.0) == cf_sign * 3.0  # sign * 3 * 0.5 * (44/11)**0.5 == sign * 3


@pytest.mark.unit()
@pytest.mark.parametrize("cf_type, cf_sign", [(Cost, -1), (Revenue, 1)])
def test_evaluate_without_price_profile(cf_type, cf_sign):
    cf = cf_type(name="cf", alpha=2.0, dprime=11.0, scalex=0.5)
    assert cf.evaluate(0, 44.0) == cf_sign * 4.0  # sign * 2 * (44/11)**0.5 == sign * 4


@pytest.mark.unit()
def test_evaluate_bad_timestep():
    cf = Revenue(name="cf", price_profile=[3.0])
    with pytest.raises(IndexError) as exc:
        cf.evaluate(1, 3.0)
    assert "outside of range for provided price_profile data" in str(exc.value)


@pytest.mark.unit()
@pytest.mark.parametrize("side", ["in", "out", "level"])
def test_driver_accepts_valid_sides(side):
    res = Resource(name="e")
    cf = Revenue(name="cf", driver=(side, res))
    assert cf.driver == (side, res)


@pytest.mark.unit()
def test_driver_rejects_bad_side():
    res = Resource(name="e")
    with pytest.raises(ValueError, match="driver side 'sideways' is not one of"):
        Revenue(name="cf", driver=("sideways", res))


@pytest.mark.unit()
def test_price_profile_recoerced_on_reassignment():
    # Regression (PR #60 review, found while addressing the subcomponents cache bug):
    # price_profile must re-coerce to an array on reassignment too, not just at
    # construction. Previously it was coerced once in __post_init__, so a later
    # ``cf.price_profile = [...]`` left a raw list behind.
    cf = Revenue(name="cf", price_profile=[1.0, 2.0])
    assert isinstance(cf.price_profile, np.ndarray)

    cf.price_profile = [9.0, 8.0]
    assert isinstance(cf.price_profile, np.ndarray)
    assert cf.price_profile.tolist() == [9.0, 8.0]
    assert cf.evaluate(1, 1.0) == 8.0  # sign(+1) * alpha(1) * (1/1)**1 * price[1]


@pytest.mark.unit()
def test_driver_revalidated_on_reassignment():
    # Regression (PR #60 review): the driver side must be re-validated on reassignment,
    # not only at construction, so an invalid side cannot be slipped in afterward.
    res = Resource(name="e")
    cf = Revenue(name="cf", driver=("out", res))

    cf.driver = ("in", res)  # valid reassignment still works
    assert cf.driver == ("in", res)

    with pytest.raises(ValueError, match="driver side 'sideways' is not one of"):
        cf.driver = ("sideways", res)
