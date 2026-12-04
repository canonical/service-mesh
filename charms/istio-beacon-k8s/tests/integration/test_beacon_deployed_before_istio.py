#!/usr/bin/env python3

# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Reproduction test for the lost beacon when Istio is deployed after istio-beacon-k8s.

Deploying the beacon into a model without Istio enrolls its own pod on the mesh before
the Istio control plane exists. Once Istio arrives, the beacon should recover to
active/idle; the bug is that its agent ends up lost instead. Run this module before any
other integration module so that Istio is not already installed on the cluster.
"""

import pytest
from helpers import APP_NAME
from jubilant import Juju, all_active, all_agents_idle
from lightkube import Client
from lightkube.resources.apps_v1 import StatefulSet

UNIT = f"{APP_NAME}/0"


@pytest.mark.setup
@pytest.mark.abort_on_fail
def test_deploy_beacon_without_istio(juju: Juju, istio_beacon_charm, istio_beacon_resources):
    """Deploy the beacon without Istio: it must settle in error without enrolling itself on the mesh."""
    juju.deploy(
        istio_beacon_charm,
        app=APP_NAME,
        resources=istio_beacon_resources,
        trust=True,
    )
    juju.wait(
        lambda s: s.apps[APP_NAME].units[UNIT].workload_status.current == "error",
        timeout=15 * 60,
        delay=10,
        successes=1,
    )
    unit = juju.status().apps[APP_NAME].units[UNIT]
    assert unit.juju_status.current != "lost", "beacon agent lost before Istio is deployed"

    sts = Client().get(StatefulSet, name=APP_NAME, namespace=juju.model)
    assert sts.spec is not None and sts.spec.template.metadata is not None, (
        "beacon StatefulSet is missing its pod template metadata"
    )
    labels = sts.spec.template.metadata.labels or {}
    assert "istio.io/dataplane-mode" not in labels, (
        "beacon enrolled itself on the mesh before the waypoint exists"
    )


@pytest.mark.setup
@pytest.mark.abort_on_fail
def test_beacon_recovers_after_istio_deployed(juju: Juju, istio_juju: Juju):
    """Deploy Istio after the beacon and wait for the beacon to recover to active/idle."""
    # Requesting the istio_juju fixture deploys istio-k8s now, after the beacon has
    # settled; the fixture itself waits for istio-k8s to reach active/idle.
    # Recovery relies on Juju's automatic retry of the failed config-changed hook (backoff
    # tops out at 5 minutes), so this requires automatically-retry-hooks=true — Juju's
    # default, but concierge presets disable it.
    juju.wait(
        lambda s: all_active(s, APP_NAME) and all_agents_idle(s, APP_NAME),
        timeout=15 * 60,
        delay=15,
        successes=3,
    )
