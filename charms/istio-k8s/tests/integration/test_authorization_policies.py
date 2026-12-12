#!/usr/bin/env python3
# Copyright 2024 Canonical Ltd.
# See LICENSE file for licensing details.
import logging
from pathlib import Path

import jubilant
import pytest
import pytest_jubilant
import yaml
from helpers import (
    assert_request_returns_http_code,
    deploy,
    istio_beacon_k8s,
)

logger = logging.getLogger(__name__)

METADATA = yaml.safe_load(Path("./charmcraft.yaml").read_text())
APP_NAME = METADATA["name"]
resources = {
    "metrics-proxy-image": METADATA["resources"]["metrics-proxy-image"]["upstream-source"],
}


@pytest.fixture(scope="module")
def istio_system_model(juju_factory: pytest_jubilant.JujuFactory) -> jubilant.Juju:
    """Return the Juju model for the istio control plane, an "istio-system" sibling of this module's model."""
    return juju_factory.get_juju("istio-system")


@pytest.mark.juju_setup
def test_build_and_deploy(istio_core_charm, istio_system_model: jubilant.Juju):
    """Build the charm-under-test and deploy it."""
    istio_system_model.deploy(istio_core_charm, app=APP_NAME, resources=resources, trust=True)
    istio_system_model.wait(
        lambda status: jubilant.all_active(status, APP_NAME),
        error=lambda status: jubilant.any_error(status, APP_NAME)
        or jubilant.any_blocked(status, APP_NAME),
        timeout=1000,
    )


@pytest.mark.juju_setup
def test_deploy_dependencies(juju: jubilant.Juju, service_mesh_tester):
    """Deploy the required dependencies to test the auth policies from istio-k8s charm."""
    # deploy the dependency charms
    resources = {"echo-server-image": "jmalloc/echo-server:v0.3.7"}

    deploy(juju, istio_beacon_k8s)
    juju.deploy(
        service_mesh_tester,
        app="receiver",
        resources=resources,
        trust=True,
    )
    juju.deploy(
        service_mesh_tester,
        app="sender",
        resources=resources,
        trust=True,
    )

    # let beacon and the testers settle on their default config before flipping
    # model-on-mesh, so the config-changed for that doesn't race with install /
    # first config-changed against a still-stabilising cluster.
    juju.wait(
        lambda status: jubilant.all_agents_idle(
            status, istio_beacon_k8s.application_name, "sender", "receiver"
        ),
        timeout=1000,
    )

    # put the dependency charms on the mesh
    juju.config(istio_beacon_k8s.application_name, {"model-on-mesh": "true"})
    juju.wait(
        lambda status: jubilant.all_active(
            status, istio_beacon_k8s.application_name, "sender", "receiver"
        ),
        timeout=1000,
    )


@pytest.mark.parametrize("hardened_mode", [True, False])
def test_hardened_mode(juju: jubilant.Juju, istio_system_model: jubilant.Juju, hardened_mode):
    """Test if the hardened-mode is applied correctly.

    Currently this tests the following, when the `hardened-mode=true`, the charms on the mesh wont be able to talk to each other unless there is an explicit ALLOW policy.
    """
    # toggle hardened mode
    istio_system_model.config(APP_NAME, {"hardened-mode": str(hardened_mode).lower()})
    istio_system_model.wait(
        lambda status: jubilant.all_agents_idle(status, APP_NAME),
        timeout=1000,
    )

    # check if traffic restriction have been applied
    assert_request_returns_http_code(
        juju.model,
        "sender/0",
        f"http://receiver.{juju.model}.svc.cluster.local:8080/foo",
        code=403 if hardened_mode else 200,  # connection to service forbidden in hardened-mode
    )


@pytest.mark.parametrize("auto_allow_waypoint_policy", [True, False])
def test_auto_allow_waypoint_policy(
    juju: jubilant.Juju, istio_system_model: jubilant.Juju, auto_allow_waypoint_policy
):
    """Test if the auto-allow-waypoint-policy is applied correctly.

    Tests that, when `auto-allow-waypoint-policy=False` tests the charms on the mesh wont be able to talk to each other via the waypoint even with the existence of explicit ALLOW policies.
    """
    # explicitly disable hardened-mode as this test would not pass under hardened-mode without additional policies
    istio_system_model.config(APP_NAME, {"hardened-mode": "false"})

    # toggle auto-allow-waypoint-policy
    istio_system_model.config(
        APP_NAME, {"auto-allow-waypoint-policy": str(auto_allow_waypoint_policy).lower()}
    )
    istio_system_model.wait(
        lambda status: jubilant.all_agents_idle(status, APP_NAME),
        timeout=1000,
    )

    assert_request_returns_http_code(
        juju.model,
        "sender/0",
        f"http://receiver-0.receiver-endpoints.{juju.model}.svc.cluster.local:8080/foo",
        code=1 if auto_allow_waypoint_policy else 200,  # when the synthetic allow waypoint policy is in place, other workload connections will be rejected wihtout explicit allow policies
    )
