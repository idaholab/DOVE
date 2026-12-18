# Copyright 2024, Battelle Energy Alliance, LLC
# ALL RIGHTS RESERVED
"""Integration-test fixtures."""

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--update-gold",
        action="store_true",
        default=False,
        help="Rewrite the committed gold dispatch files instead of comparing against them.",
    )


@pytest.fixture
def update_gold(request):
    """Whether this run should rewrite gold files (``--update-gold``)."""
    return request.config.getoption("--update-gold")
