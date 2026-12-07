# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Fixtures for the envoy-tunnel-k8s integration tests."""

import os
from pathlib import Path

import pytest
from pytest_jubilant import get_resources, pack


@pytest.fixture(scope="session")
def charm() -> Path:
    """The packed charm; from CHARM_PATH in CI, else packed locally."""
    if charm_file := os.environ.get("CHARM_PATH"):
        return Path(charm_file)
    return pack()


@pytest.fixture(scope="session")
def resources() -> dict:
    """OCI-image resources resolved from charmcraft.yaml upstream-source."""
    return get_resources() or {}
