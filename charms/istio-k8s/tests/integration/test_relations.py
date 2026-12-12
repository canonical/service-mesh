#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.
"""Integration tests ensuring every provides/requires relation is exercised except for tracing.

Provides:
  * grafana-dashboard   -> covered HERE (test_grafana_dashboard)
  * istio-metadata      -> covered HERE (test_istio_metadata)
  * metrics-endpoint    -> covered HERE (test_metrics_endpoint)

Requires:
  * charm-tracing        -> intentionally skipped
  * workload-tracing     -> intentionally skipped
  * istio-ingress-config -> covered HERE (test_istio_ingress_config)
  * jwks-ca-cert         -> covered HERE (test_jwks_ca_cert)
"""

import logging
from pathlib import Path

import jubilant
import pytest
import yaml

logger = logging.getLogger(__name__)

METADATA = yaml.safe_load(Path("./charmcraft.yaml").read_text())
APP_NAME = METADATA["name"]
resources = {
    "metrics-proxy-image": METADATA["resources"]["metrics-proxy-image"]["upstream-source"],
}

# Real charms used as relation counterparts.
PROMETHEUS = "prometheus-k8s"
GRAFANA = "grafana-k8s"
SELF_SIGNED_CERTIFICATES = "self-signed-certificates"
KIALI = "kiali-k8s"
ISTIO_INGRESS = "istio-ingress-k8s"


@pytest.mark.juju_setup
def test_build_and_deploy(juju: jubilant.Juju, istio_core_charm):
    """Build the charm-under-test and deploy it."""
    juju.deploy(istio_core_charm, app=APP_NAME, resources=resources, trust=True)
    juju.wait(
        lambda status: jubilant.all_active(status, APP_NAME),
        error=lambda status: jubilant.any_error(status, APP_NAME)
        or jubilant.any_blocked(status, APP_NAME),
        timeout=1000,
    )


def test_metrics_endpoint(juju: jubilant.Juju):
    """Exercise the `metrics-endpoint` (prometheus_scrape) provides relation with prometheus-k8s."""
    juju.deploy(PROMETHEUS, channel="2/edge", trust=True)
    juju.integrate(f"{APP_NAME}:metrics-endpoint", PROMETHEUS)
    juju.wait(
        lambda status: jubilant.all_active(status, APP_NAME, PROMETHEUS),
        error=lambda status: jubilant.any_error(status, APP_NAME, PROMETHEUS),
        timeout=1000,
    )


def test_grafana_dashboard(juju: jubilant.Juju):
    """Exercise the `grafana-dashboard` (grafana_dashboard) provides relation with grafana-k8s."""
    juju.deploy(GRAFANA, channel="2/edge", trust=True)
    juju.integrate(f"{APP_NAME}:grafana-dashboard", GRAFANA)
    juju.wait(
        lambda status: jubilant.all_active(status, APP_NAME, GRAFANA),
        error=lambda status: jubilant.any_error(status, APP_NAME, GRAFANA),
        timeout=1000,
    )


def test_jwks_ca_cert(juju: jubilant.Juju):
    """Exercise the `jwks-ca-cert` (certificate_transfer) requires relation with self-signed-certificates."""
    # self-signed-certificates no longer publishes the "latest" track
    juju.deploy(SELF_SIGNED_CERTIFICATES, channel="1/stable")
    juju.integrate(
        f"{APP_NAME}:jwks-ca-cert", f"{SELF_SIGNED_CERTIFICATES}:send-ca-cert"
    )
    juju.wait(
        lambda status: jubilant.all_active(status, APP_NAME, SELF_SIGNED_CERTIFICATES),
        error=lambda status: jubilant.any_error(status, APP_NAME, SELF_SIGNED_CERTIFICATES),
        timeout=1000,
    )


def test_istio_metadata(juju: jubilant.Juju):
    """Exercise the `istio-metadata` (istio_metadata) provides relation with kiali-k8s.

    kiali-k8s requires `prometheus-api` and `istio-metadata` to reach active, so we relate
    it to the already-deployed prometheus-k8s in addition to istio-k8s.
    """
    juju.deploy(KIALI, channel="2/edge", trust=True)
    juju.integrate(f"{KIALI}:prometheus-api", f"{PROMETHEUS}:prometheus-api")
    juju.integrate(f"{KIALI}:istio-metadata", f"{APP_NAME}:istio-metadata")
    juju.wait(
        lambda status: jubilant.all_active(status, APP_NAME, PROMETHEUS, KIALI),
        error=lambda status: jubilant.any_error(status, APP_NAME, PROMETHEUS, KIALI),
        timeout=1000,
    )


def test_istio_ingress_config(juju: jubilant.Juju):
    """Exercise the `istio-ingress-config` (istio_ingress_config) requires relation with istio-ingress-k8s."""
    juju.deploy(
        ISTIO_INGRESS,
        channel="2/edge",
        trust=True,
    )
    juju.integrate(
        f"{APP_NAME}:istio-ingress-config", f"{ISTIO_INGRESS}:istio-ingress-config"
    )
    juju.wait(
        lambda status: jubilant.all_active(status, APP_NAME, ISTIO_INGRESS),
        error=lambda status: jubilant.any_error(status, APP_NAME, ISTIO_INGRESS),
        timeout=1000,
    )
