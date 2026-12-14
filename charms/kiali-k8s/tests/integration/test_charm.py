#!/usr/bin/env python3
# Copyright 2024 Canonical Ltd.
# See LICENSE file for licensing details.

import logging

import jubilant
import pytest
import requests
from helpers import (
    ISTIO_INGRESS_K8S,
    ISTIO_K8S,
    KIALI_NAME,
    PROMETHEUS_K8S,
    deploy,
    get_k8s_service_ip,
    kiali_resources,
)

logger = logging.getLogger(__name__)


@pytest.mark.setup
@pytest.mark.juju_setup
def test_build_and_deploy(juju: jubilant.Juju, charm_under_test):
    """Build the charm_under_test and deploy it."""
    juju.deploy(charm_under_test, app=KIALI_NAME, resources=kiali_resources, trust=True)

    # Charm will be blocked because it needs prometheus
    juju.wait(
        lambda status: jubilant.all_blocked(status, KIALI_NAME),
        error=lambda status: jubilant.any_error(status, KIALI_NAME),
        timeout=1000,
    )


@pytest.mark.setup
@pytest.mark.dependency
@pytest.mark.juju_setup
def test_deploy_required_dependencies(juju: jubilant.Juju):
    """Deploy the integration test dependencies."""
    deploy(juju, ISTIO_K8S)
    deploy(juju, PROMETHEUS_K8S)
    deploy(juju, ISTIO_INGRESS_K8S)

    juju.integrate(ISTIO_K8S.application_name, PROMETHEUS_K8S.application_name)

    # raise_on_error=False, raise_on_blocked=True: an error status is not fatal here,
    # but a blocked status is.
    juju.wait(
        lambda status: jubilant.all_active(
            status, ISTIO_K8S.application_name, PROMETHEUS_K8S.application_name
        ),
        error=lambda status: jubilant.any_blocked(
            status, ISTIO_K8S.application_name, PROMETHEUS_K8S.application_name
        ),
        timeout=1000,
    )


@pytest.mark.setup
@pytest.mark.juju_setup
def test_add_relations_to_required_dependencies(juju: jubilant.Juju):
    """Relate the charm_under_test to prometheus and istio-k8s."""
    juju.integrate(
        f"{KIALI_NAME}:prometheus-api", f"{PROMETHEUS_K8S.application_name}:prometheus-api"
    )
    juju.integrate(f"{KIALI_NAME}:istio-metadata", ISTIO_K8S.application_name)

    juju.wait(
        lambda status: jubilant.all_active(status, KIALI_NAME),
        error=lambda status: jubilant.any_error(status, KIALI_NAME),
        timeout=60,
    )


def test_kiali_is_available(juju: jubilant.Juju):
    """Assert that Kiali is up and available inside the cluster."""
    # Arrange - get the Kiali service IP
    kiali_service_ip = get_k8s_service_ip(juju.model, KIALI_NAME)

    # Assert that Kiali is available via the charm's service
    assert kiali_service_ip is not None, "Kiali service IP not found"
    resp = requests.get(url=f"http://{kiali_service_ip}:20001/")
    assert resp.status_code == 200, "Kiali is not available"


@pytest.mark.setup
@pytest.mark.juju_setup
def test_ingress_relation(juju: jubilant.Juju):
    """Relate kiali to istio-ingress."""
    juju.integrate(f"{ISTIO_INGRESS_K8S.application_name}:ingress", KIALI_NAME)

    juju.wait(
        lambda status: jubilant.all_active(
            status, ISTIO_INGRESS_K8S.application_name, KIALI_NAME
        ),
        error=lambda status: jubilant.any_error(
            status, ISTIO_INGRESS_K8S.application_name, KIALI_NAME
        )
        or jubilant.any_blocked(status, ISTIO_INGRESS_K8S.application_name, KIALI_NAME),
        timeout=1000,
    )


def test_ingress_is_available(juju: jubilant.Juju):
    """Assert that Kiali is exposed correctly and available via the ingress url."""
    # Arrange - get the Ingress IP
    ingress_ip = get_k8s_service_ip(juju.model, f"{ISTIO_INGRESS_K8S.application_name}-istio")

    # Assert that Kiali is available via the ingress service
    assert ingress_ip is not None, "Ingress IP not found"
    resp = requests.get(url=f"http://{ingress_ip}/{juju.model}-{KIALI_NAME}")
    assert resp.status_code == 200, "Kiali is not available"


@pytest.mark.teardown
def test_remove_relation_prometheus(juju: jubilant.Juju):
    """Assert charm is blocked when we remove the prometheus relation."""
    juju.remove_relation(
        f"{KIALI_NAME}:prometheus-api", PROMETHEUS_K8S.application_name
    )
    juju.wait(
        lambda status: jubilant.all_blocked(status, KIALI_NAME),
        error=lambda status: jubilant.any_error(status, KIALI_NAME),
        timeout=1000,
    )
