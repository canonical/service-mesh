# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Coexistence steps: the charm alongside istio-k8s, each mesh serving traffic."""

from pathlib import Path

from jubilant import Juju, all_active, all_maintenance
from pytest_bdd import given, parsers, then, when

from tests.integration.helpers import (
    APP_NAME,
    BOOKINFO_CHANNEL,
    DETAILS_CHARM,
    ENVOY_CRD_SCOPE,
    ENVOY_INGRESS_APP,
    ENVOY_INGRESS_CHANNEL,
    GATEWAY_API_CRDS,
    GATEWAY_CONTAINER,
    GATEWAY_SERVICE,
    ISTIO_APP,
    ISTIO_INGRESS_APP,
    PRODUCTPAGE_CHARM,
    crd_labels,
    http_get_ok,
    pebble_services,
    published_ingress_url,
    wait_until,
)

# bookinfo productpage/details pairs routed through each ingress (tutorial names).
WEB1, DETAILS1 = "web1", "details1"
WEB2, DETAILS2 = "web2", "details2"

MANAGE_GATEWAY_API_CRDS = "experimental-manage-gateway-api-crds"


def _related(juju: Juju, app: str, endpoint: str, other: str) -> bool:
    """Return True if ``app``'s ``endpoint`` relation already points at ``other``."""
    info = juju.status().apps.get(app)
    relations = info.relations.get(endpoint, []) if info else []
    return any(relation.related_app == other for relation in relations)


@when(
    "the envoy-controller-k8s charm is deployed with trust and "
    "experimental-manage-gateway-api-crds disabled"
)
def deployed_with_manage_crds_disabled(juju: Juju, charm: Path, resources: dict) -> None:
    """Deploy the charm with trust and experimental-manage-gateway-api-crds=false.

    The shorter update-status interval matters for the next scenario: once an
    external provider installs the Gateway API CRDs, nothing else pokes this
    charm, so it converges on update-status hooks.
    """
    juju.model_config({"update-status-hook-interval": "1m"})
    if APP_NAME in juju.status().apps:
        juju.config(APP_NAME, {MANAGE_GATEWAY_API_CRDS: False})
        juju.trust(APP_NAME, scope="cluster")
        return
    juju.deploy(
        charm,
        resources=resources,
        app=APP_NAME,
        trust=True,
        config={MANAGE_GATEWAY_API_CRDS: False},
    )


@then(parsers.parse('the charm is in maintenance status with message "{message}"'))
def charm_is_in_maintenance_with_message(juju: Juju, message: str) -> None:
    """Wait until the charm settles into maintenance status with the expected message."""
    juju.wait(
        lambda s: all_maintenance(s, APP_NAME)
        and s.apps[APP_NAME].app_status.message == message,
        timeout=1000,
        delay=5,
        successes=3,
    )


@then("the envoy-gateway Pebble service is not running")
def pebble_service_not_running(juju: Juju) -> None:
    """Assert the controller service was never added to the workload's Pebble plan."""
    services = pebble_services(juju, f"{APP_NAME}/0", GATEWAY_CONTAINER)
    assert GATEWAY_SERVICE not in services


@given("istio-k8s is deployed with trust and reaches active status")
def istio_deployed_and_active(juju: Juju) -> None:
    """Deploy istio-k8s from Charmhub with trust; it installs the Gateway API CRDs."""
    if ISTIO_APP in juju.status().apps:
        juju.trust(ISTIO_APP, scope="cluster")
    else:
        juju.deploy(ISTIO_APP, trust=True)
    juju.wait(lambda s: all_active(s, ISTIO_APP), timeout=1800, delay=10, successes=3)


@then("the Gateway API CRDs are not managed by the charm")
def gateway_api_crds_not_managed_by_charm() -> None:
    """Assert no Gateway API CRD carries the charm's CRD-management scope label."""
    for name in GATEWAY_API_CRDS:
        labels = crd_labels(name)
        assert labels.get("kubernetes-resource-handler-scope") != ENVOY_CRD_SCOPE, (
            f"expected {name} to be managed externally, found charm labels {labels}"
        )


@given("istio-ingress-k8s is deployed and integrated with istio-k8s")
def istio_ingress_deployed_and_integrated(juju: Juju) -> None:
    """Deploy istio-ingress-k8s with trust and wire its config relation to istio-k8s."""
    if ISTIO_INGRESS_APP not in juju.status().apps:
        juju.deploy(ISTIO_INGRESS_APP, trust=True)
    if not _related(juju, ISTIO_INGRESS_APP, "istio-ingress-config", ISTIO_APP):
        juju.integrate(
            f"{ISTIO_INGRESS_APP}:istio-ingress-config",
            f"{ISTIO_APP}:istio-ingress-config",
        )


@given("envoy-ingress-k8s is deployed with trust")
def envoy_ingress_deployed(juju: Juju) -> None:
    """Deploy envoy-ingress-k8s from Charmhub; it uses this controller's GatewayClass."""
    if ENVOY_INGRESS_APP not in juju.status().apps:
        juju.deploy(ENVOY_INGRESS_APP, channel=ENVOY_INGRESS_CHANNEL, trust=True)


@given("bookinfo is deployed and routed through both ingresses")
def bookinfo_deployed_and_routed(juju: Juju) -> None:
    """Deploy a bookinfo pair per mesh: web1 through envoy, web2 through istio."""
    for web, details in ((WEB1, DETAILS1), (WEB2, DETAILS2)):
        if web not in juju.status().apps:
            juju.deploy(PRODUCTPAGE_CHARM, app=web, channel=BOOKINFO_CHANNEL, trust=True)
            juju.deploy(DETAILS_CHARM, app=details, channel=BOOKINFO_CHANNEL, trust=True)
            juju.integrate(f"{web}:details", f"{details}:details")
    if not _related(juju, WEB1, "ingress", ENVOY_INGRESS_APP):
        juju.integrate(f"{WEB1}:ingress", f"{ENVOY_INGRESS_APP}:ingress")
    if not _related(juju, WEB2, "ingress", ISTIO_INGRESS_APP):
        juju.integrate(f"{WEB2}:ingress", f"{ISTIO_INGRESS_APP}:ingress")


@then("every application reaches active status")
def every_application_reaches_active(juju: Juju) -> None:
    """Wait until every application deployed across the two meshes is active."""
    apps = (
        APP_NAME,
        ISTIO_APP,
        ISTIO_INGRESS_APP,
        ENVOY_INGRESS_APP,
        WEB1,
        DETAILS1,
        WEB2,
        DETAILS2,
    )
    juju.wait(lambda s: all_active(s, *apps), timeout=1800, delay=10, successes=3)


@then("traffic through the envoy ingress returns 200")
def envoy_ingress_traffic_returns_200(juju: Juju) -> None:
    """Assert the envoy ingress eventually serves web1's page with HTTP 200."""
    _assert_ingress_traffic(juju, ENVOY_INGRESS_APP, WEB1)


@then("traffic through the istio ingress returns 200")
def istio_ingress_traffic_returns_200(juju: Juju) -> None:
    """Assert the istio ingress eventually serves web2's page with HTTP 200."""
    _assert_ingress_traffic(juju, ISTIO_INGRESS_APP, WEB2)


def _assert_ingress_traffic(juju: Juju, provider: str, requirer: str) -> None:
    """Wait for ``provider`` to publish an ingress URL to ``requirer``, then for HTTP 200."""
    url = wait_until(
        lambda: published_ingress_url(juju, provider, requirer),
        timeout=600,
        description=f"{provider} to publish an ingress URL to {requirer}",
    )
    wait_until(
        lambda: http_get_ok(url),
        timeout=600,
        description=f"HTTP 200 from {url}",
    )
