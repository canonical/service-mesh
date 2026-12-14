# Copyright 2024 Canonical Ltd.
# See LICENSE file for licensing details.
"""Fixtures for the istio-k8s integration tests.

The integration tests use the Jubilant library and the pytest-jubilant plugin, which
provides the module-scoped ``juju`` fixture managing a temporary model per test module.
"""

import logging
import os
import pathlib
import shutil
import subprocess

import jubilant
import pytest

logger = logging.getLogger(__name__)

CHARM_DIR = pathlib.Path(__file__).parents[2]  # The istio-k8s charm root.
TESTER_CHARM_DIR = pathlib.Path(__file__).parent / "testers" / "service-mesh-tester"

# Model configuration for the tests' Juju models, previously applied via
# pytest-operator's --model-config (tests/integration/model-config.yaml).
MODEL_CONFIG = {"update-status-hook-interval": "30s"}


def _pack(charm_dir: pathlib.Path) -> pathlib.Path:
    """Pack the charm in ``charm_dir`` and return the ``.charm`` file built."""
    logger.info("Packing charm in %s", charm_dir)
    subprocess.run(["charmcraft", "pack"], cwd=charm_dir, check=True)
    charms = list(charm_dir.glob("*.charm"))
    assert charms, f"No charm was packed in {charm_dir}"
    assert len(charms) == 1, f"Found more than one charm {charms}"
    return charms[0].resolve()


@pytest.fixture(autouse=True, scope="module")
def apply_model_config(juju: jubilant.Juju):
    """Apply the model configuration to the test module's Juju model."""
    juju.model_config(MODEL_CONFIG)


@pytest.fixture(scope="session")
def istio_core_charm() -> pathlib.Path:
    """Return the path of the charm under test.

    Uses the charm packed at ``CHARM_PATH`` if set, else packs the istio-k8s charm.
    """
    if charm_path := os.environ.get("CHARM_PATH"):
        return pathlib.Path(charm_path)
    return _pack(CHARM_DIR)


@pytest.fixture(scope="session")
def service_mesh_tester() -> pathlib.Path:
    """Return the path of the packed service-mesh-tester charm.

    Before packing, the istio-k8s charm's libraries are copied into the tester charm.
    """
    tester_lib_folder = TESTER_CHARM_DIR / "lib"

    if tester_lib_folder.exists():
        shutil.rmtree(tester_lib_folder)
    shutil.copytree(CHARM_DIR / "lib", tester_lib_folder)

    return _pack(TESTER_CHARM_DIR)
