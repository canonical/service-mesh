# Copyright 2024 Canonical Ltd.
# See LICENSE file for licensing details.
import logging
import os
import pathlib
import subprocess

import pytest

logger = logging.getLogger(__name__)

CHARM_DIR = pathlib.Path(__file__).parents[2]  # The kiali-k8s charm root.


def _pack_charm() -> pathlib.Path:
    """Pack the charm under test and return the path of the built .charm file."""
    logger.info("Packing charm in %s", CHARM_DIR)
    subprocess.run(["charmcraft", "pack"], cwd=CHARM_DIR, check=True)
    charms = list(CHARM_DIR.glob("*.charm"))
    assert charms, f"No charm was packed in {CHARM_DIR}"
    assert len(charms) == 1, f"Found more than one charm {charms}"
    return charms[0].resolve()


@pytest.fixture(scope="session")
def charm_under_test() -> pathlib.Path:
    """Return the path of the charm under test.

    Uses the charm packed at ``CHARM_PATH`` if set (CI pre-packs the charm and exports
    it), else packs the kiali-k8s charm.
    """
    if charm_path := os.environ.get("CHARM_PATH"):
        return pathlib.Path(charm_path)

    return _pack_charm()
