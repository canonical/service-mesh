# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Live-cluster helpers for the envoy-controller-k8s integration tests."""

import logging
import time
from typing import Callable, Optional

import requests
import yaml
from jubilant import Juju
from lightkube import ApiError, Client
from lightkube.generic_resource import create_namespaced_resource
from lightkube.resources.admissionregistration_v1 import (
    ValidatingAdmissionPolicy,
    ValidatingAdmissionPolicyBinding,
)
from lightkube.resources.apiextensions_v1 import CustomResourceDefinition
from lightkube.resources.rbac_authorization_v1 import ClusterRoleBinding

logger = logging.getLogger(__name__)

APP_NAME = "envoy-controller-k8s"
GATEWAY_CONTAINER = "envoy-gateway"
GATEWAY_SERVICE = "envoy-gateway"
CONFIG_PATH = "/etc/envoy-gateway/config.yaml"

# Gateway API CRDs the controller installs (subset asserted across features).
GATEWAY_API_CRDS = (
    "gatewayclasses.gateway.networking.k8s.io",
    "gateways.gateway.networking.k8s.io",
    "httproutes.gateway.networking.k8s.io",
    "grpcroutes.gateway.networking.k8s.io",
    "referencegrants.gateway.networking.k8s.io",
    "backendtlspolicies.gateway.networking.k8s.io",
)

# Value of the "kubernetes-resource-handler-scope" label the charm stamps on the
# Gateway API CRDs it manages (GATEWAY_API_SCOPE in src/charm.py).
ENVOY_CRD_SCOPE = "gateway-api-crds"
# Every Gateway API CRD name ends with the API group; matches both this charm's
# bundle and istio-k8s's larger one.
GATEWAY_API_GROUP_SUFFIX = ".gateway.networking.k8s.io"
# ValidatingAdmissionPolicy (+Binding) istio-k8s installs alongside its Gateway
# API CRDs; it rejects CRD bundles older than v1.5.0, including the charm's.
SAFE_UPGRADES_POLICY = "safe-upgrades.gateway.networking.k8s.io"
# Scope label value istio-k8s stamps on the cluster-scoped resources it manages.
ISTIO_CONTROL_PLANE_SCOPE = "control-plane"

# External charms the coexistence scenario deploys from Charmhub.
ISTIO_APP = "istio-k8s"
ISTIO_INGRESS_APP = "istio-ingress-k8s"
ENVOY_INGRESS_APP = "envoy-ingress-k8s"
ENVOY_INGRESS_CHANNEL = "latest/edge"
PRODUCTPAGE_CHARM = "bookinfo-productpage-k8s"
DETAILS_CHARM = "bookinfo-details-k8s"
BOOKINFO_CHANNEL = "latest/stable"

EnvoyProxy = create_namespaced_resource(
    "gateway.envoyproxy.io", "v1alpha1", "EnvoyProxy", "envoyproxies"
)


def crd_exists(name: str) -> bool:
    """Return True if a CustomResourceDefinition with ``name`` exists on the cluster."""
    try:
        Client().get(CustomResourceDefinition, name=name)
        return True
    except ApiError as e:
        if e.status.code == 404:
            return False
        raise


def _pebble(container: str, *args: str) -> str:
    """Build a pebble invocation against a workload container's socket."""
    socket = f"/charm/containers/{container}/pebble.socket"
    return f"PEBBLE_SOCKET={socket} /charm/bin/pebble " + " ".join(args)


def pebble_service_active(juju: Juju, unit: str, container: str, service: str) -> bool:
    """Return True if ``service`` reports Current=active in the workload's pebble."""
    out = juju.cli("exec", "--unit", unit, "--", _pebble(container, "services", service))
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0] == service:
            return parts[2] == "active"
    return False


def read_workload_file(juju: Juju, unit: str, container: str, path: str) -> str:
    """Read a file from a (distroless) workload container via pebble pull."""
    tmp = "/tmp/_probe_pull"
    juju.cli("exec", "--unit", unit, "--", _pebble(container, "pull", path, tmp))
    return juju.cli("exec", "--unit", unit, "--", f"cat {tmp}")


def envoy_gateway_config(juju: Juju) -> dict:
    """Load the Envoy Gateway config.yaml the charm rendered into the workload."""
    raw = read_workload_file(juju, f"{APP_NAME}/0", GATEWAY_CONTAINER, CONFIG_PATH)
    return yaml.safe_load(raw)


def envoy_proxy_spec(juju: Juju) -> dict:
    """Return the spec of the default EnvoyProxy resource (named after the app)."""
    obj = Client().get(EnvoyProxy, name=APP_NAME, namespace=juju.model)
    return obj.spec  # type: ignore[attr-defined]


def published_app_data(juju: Juju, publisher: str, peer: str) -> dict:
    """Return the app databag ``publisher`` publishes, read from ``peer``'s unit.

    ``juju show-unit`` omits an application's own databag when you query that
    application's unit, so the publisher's data must be read from the peer on the
    other end of the relation (where it appears under ``application-data``).
    """
    raw = juju.cli("show-unit", f"{peer}/0", "--format", "yaml")
    data = yaml.safe_load(raw)
    for rel in data[f"{peer}/0"].get("relation-info", []):
        units = rel.get("related-units", {})
        if any(u.split("/")[0] == publisher for u in units):
            return rel.get("application-data", {})
    return {}


def crd_labels(name: str) -> dict:
    """Return the labels of CustomResourceDefinition ``name``."""
    crd = Client().get(CustomResourceDefinition, name=name)
    return crd.metadata.labels or {}


def pebble_services(juju: Juju, unit: str, container: str) -> list:
    """Return the service names defined in a workload container's Pebble plan."""
    out = juju.cli("exec", "--unit", unit, "--", _pebble(container, "services"))
    return [
        line.split()[0]
        for line in out.splitlines()
        if line.split() and not line.startswith("Service")
    ]


def _gateway_api_crds_present(client: Client) -> bool:
    """Return True if any gateway.networking.k8s.io CRD is still on the cluster."""
    return any(
        crd.metadata.name.endswith(GATEWAY_API_GROUP_SUFFIX)
        for crd in client.list(CustomResourceDefinition)
    )


def _safe_upgrades_policy_present(client: Client) -> bool:
    """Return True if istio-k8s's safe-upgrades admission policy is still installed."""
    for policy in (ValidatingAdmissionPolicy, ValidatingAdmissionPolicyBinding):
        try:
            client.get(policy, name=SAFE_UPGRADES_POLICY)
            return True
        except ApiError as e:
            if e.status.code != 404:
                raise
    return False


def purge_gateway_api_crds(timeout: int = 300) -> None:
    """Delete every Gateway API CRD and istio-k8s's safe-upgrades admission policy.

    Gateway API CRDs are cluster-scoped and survive the forced model teardown
    pytest-jubilant performs (remove hooks never run), and istio-k8s's admission
    policy rejects the older CRD bundle this charm ships. The coexistence module
    calls this before it runs — the deferred-startup scenario needs the CRDs
    absent — and after it runs, so sibling modules can deploy the charm with
    its default (CRD-managing) config.
    """
    client = Client()
    for crd in client.list(CustomResourceDefinition):
        if crd.metadata.name.endswith(GATEWAY_API_GROUP_SUFFIX):
            client.delete(CustomResourceDefinition, name=crd.metadata.name)
    for policy in (ValidatingAdmissionPolicy, ValidatingAdmissionPolicyBinding):
        try:
            client.delete(policy, name=SAFE_UPGRADES_POLICY)
        except ApiError as e:
            if e.status.code != 404:
                raise
    # CRD deletion is asynchronous — finalizers wait for custom resources to go.
    # Wait for full removal so a later bundle apply cannot race a deletion.
    deadline = time.monotonic() + timeout
    while True:
        if not _gateway_api_crds_present(client) and not _safe_upgrades_policy_present(client):
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("Gateway API CRDs or safe-upgrades policy still present")
        time.sleep(5)


def purge_istio_cni_claim() -> None:
    """Delete the istio-cni ClusterRoleBinding if it was created by an istio-k8s charm.

    The binding is cluster-scoped and survives the forced model teardown, and a
    later istio-k8s deployment in a fresh model refuses to adopt a claim
    labelled for another installation. Only bindings recognisably created by
    the charm (its resource-handler scope label) are removed; anything else is
    left untouched.
    """
    client = Client()
    try:
        binding = client.get(ClusterRoleBinding, name="istio-cni")
    except ApiError as e:
        if e.status.code == 404:
            return
        raise
    labels = binding.metadata.labels or {}
    if labels.get("kubernetes-resource-handler-scope") == ISTIO_CONTROL_PLANE_SCOPE:
        client.delete(ClusterRoleBinding, name="istio-cni")


def wait_until(
    predicate: Callable,
    timeout: float,
    interval: float = 5.0,
    description: str = "condition",
):
    """Poll ``predicate`` until it returns a truthy result and return that result.

    Raises TimeoutError if ``timeout`` seconds elapse first.
    """
    deadline = time.monotonic() + timeout
    while True:
        result = predicate()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise TimeoutError(f"timed out after {timeout}s waiting for {description}")
        time.sleep(interval)


def published_ingress_url(juju: Juju, provider: str, requirer: str) -> Optional[str]:
    """Return the URL ``provider`` published to ``requirer`` on the ingress relation."""
    data = published_app_data(juju, publisher=provider, peer=requirer)
    if "ingress" not in data:
        return None
    return yaml.safe_load(data["ingress"]).get("url")


def http_get_ok(url: str, timeout: int = 30) -> bool:
    """Return True if a GET to ``url`` returns HTTP 200."""
    try:
        return requests.get(url, timeout=timeout).status_code == 200
    except requests.RequestException as e:
        logger.warning("HTTP GET %s failed: %s", url, e)
        return False
