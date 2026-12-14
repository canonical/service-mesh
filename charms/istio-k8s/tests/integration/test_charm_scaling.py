import logging
import time
from pathlib import Path

import jubilant
import pytest
import yaml
from helpers import get_hpa

logger = logging.getLogger(__name__)


METADATA = yaml.safe_load(Path("./charmcraft.yaml").read_text())
APP_NAME = METADATA["name"]
resources = {
    "metrics-proxy-image": METADATA["resources"]["metrics-proxy-image"]["upstream-source"],
}


@pytest.mark.juju_setup
def test_build_and_deploy(juju: jubilant.Juju, istio_core_charm):
    """Build the charm-under-test and deploy it."""
    # Deploy the charm and wait for active/idle status
    juju.deploy(istio_core_charm, app=APP_NAME, resources=resources, trust=True)
    juju.wait(
        lambda status: jubilant.all_active(status, APP_NAME),
        error=lambda status: jubilant.any_error(status, APP_NAME)
        or jubilant.any_blocked(status, APP_NAME),
        timeout=1000,
    )


@pytest.mark.parametrize(
    "n_units",
    (
        # Scale up from 1 to 3
        3,
        # Scale down to 2
        2,
    ),
)
def test_istiod_scaling(juju: jubilant.Juju, n_units):
    """Tests that, when the application is scaled, the HPA managing istiod Deployment is scaled too.

    Note: This test is stateful and will leave the deployment at a scale of 2.
    """
    juju.cli("scale-application", APP_NAME, str(n_units))
    juju.wait(
        lambda status: jubilant.all_active(status, APP_NAME),
        timeout=2000,
    )

    istiod_hpa = get_hpa(juju.model, "istiod")
    assert istiod_hpa is not None
    assert istiod_hpa.spec.minReplicas == n_units  # pyright: ignore
    assert istiod_hpa.spec.maxReplicas == n_units  # pyright: ignore

    assert wait_for_hpa_current_replicas(
        juju.model, "istiod", n_units
    ), f"Expected currentReplicas to be {n_units}, got {istiod_hpa.status.currentReplicas}"  # pyright: ignore


def wait_for_hpa_current_replicas(namespace, hpa_name, expected_replicas, retries=10, delay=10):
    for _ in range(retries):
        # freshly grab the hpa, but no need to assert its existence as that should be
        # checked by the caller of this method
        istiod_hpa = get_hpa(namespace, hpa_name)
        if istiod_hpa.status.currentReplicas == expected_replicas:  # pyright: ignore
            return True
        time.sleep(delay)
    return False
