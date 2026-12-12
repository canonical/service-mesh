#!/usr/bin/env python3
# Copyright 2024 Canonical Ltd.
# See LICENSE file for licensing details.

import dataclasses
import logging
from collections import namedtuple
from pathlib import Path
from typing import List

import jubilant
import pytest
import yaml
from lightkube import ApiError, Client
from lightkube.models.core_v1 import EnvVar
from lightkube.resources.apiextensions_v1 import CustomResourceDefinition
from lightkube.resources.apps_v1 import DaemonSet, Deployment
from lightkube.resources.core_v1 import ConfigMap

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


def test_istio_is_deployed(juju: jubilant.Juju):
    """Assert that the Istio control plane is deployed."""
    is_istiod_up_result = is_istiod_up(namespace=juju.model)
    assert is_istiod_up_result.success, is_istiod_up_result.message

    do_istio_crds_exist_result = do_istio_crds_exist()
    assert do_istio_crds_exist_result.success, do_istio_crds_exist_result.message


def test_ambient_mode_enabled(juju: jubilant.Juju):
    is_ambient_mode_enabled_result = is_ambient_mode_enabled(namespace=juju.model)
    assert is_ambient_mode_enabled_result.success, is_ambient_mode_enabled_result.message

    is_ztunnel_up_result = is_ztunnel_up(namespace=juju.model)
    assert is_ztunnel_up_result.success, is_ztunnel_up_result.message


def test_cni_iptables_reconciliation_enabled(juju: jubilant.Juju):
    """Assert that CNI is configured to reconcile iptables on startup.

    This setting ensures that when the CNI restarts, it will fix any corrupted or stale
    iptables rules in existing pods. Without this, pods could bypass the mesh security
    after a CNI restart if their iptables were corrupted.

    See: https://istio.io/latest/news/releases/1.25.x/announcing-1.25/upgrade-notes/
    """
    result = is_cni_iptables_reconciliation_enabled(namespace=juju.model)
    assert result.success, result.message


def test_gateway_api_crds():
    """Assert that the Gateway-API CRDs are deployed."""
    do_gateway_api_crds_exist_result = do_gateway_api_crds_exist()
    assert do_gateway_api_crds_exist_result.success, do_gateway_api_crds_exist_result.message


def test_workload_version_set(juju: jubilant.Juju):
    """Assert that the workload version has been set."""
    app = juju.status().apps[APP_NAME]
    assert app.version


def test_removal(juju: jubilant.Juju):
    """Test the istio-operators can be removed without errors."""
    # NOTE: the istio-gateway charm has to be removed before istio-pilot since
    # the latter contains all the CRDs that istio-gateway depends on.
    # juju remove-application returns before the removal is done, so wait for the
    # application to be gone from the model, like the old
    # remove_application(block_until_done=True) did.
    juju.remove_application(APP_NAME)
    juju.wait(lambda status: APP_NAME not in status.apps, timeout=600)

    is_istiod_up_result = is_istiod_up(namespace=juju.model)
    assert is_istiod_up_result.success is False, "istiod is still running"

    do_istio_crds_exist_result = do_istio_crds_exist()
    assert do_istio_crds_exist_result.success is False, "istio CRDs still exist"


@dataclasses.dataclass
class BoolTestResult:
    def __init__(self, success: bool, message: str = ""):
        self.success = success
        self.message = message

    def __bool__(self):
        """Bool of this object depends on the success of the test."""
        return self.success


def is_istiod_up(namespace: str) -> BoolTestResult:
    """Assert that the Istiod deployment is up and running."""
    lc = Client()
    try:
        istiod = lc.get(Deployment, namespace=namespace, name="istiod")
    except ApiError as e:
        if e.status.code == 404:
            return BoolTestResult(success=False, message="istiod deployment not found")
        raise e

    return is_deployment_ready(istiod)


def is_deployment_ready(resource: Deployment) -> BoolTestResult:
    """Return True if the StatefulSet is ready, else raises an Exception."""
    ready_replicas = resource.status.readyReplicas
    replicas_expected = resource.spec.replicas
    if ready_replicas == replicas_expected:
        return BoolTestResult(success=True)

    error_message = (
        f"Deployment {resource.metadata.name} in namespace "
        f"{resource.metadata.namespace} has {ready_replicas} readyReplicas, "
        f"expected {replicas_expected}"
    )
    return BoolTestResult(success=False, message=error_message)


def do_istio_crds_exist() -> BoolTestResult:
    """Assert that the Istio CRDs are deployed by confirming a sample exists."""
    return do_crds_exist(crd_names=["authorizationpolicies.security.istio.io"])


def do_gateway_api_crds_exist() -> BoolTestResult:
    """Assert that the Gateway-API CRDs are deployed by confirming a sample exists."""
    expected_crds = [
        "gateways.gateway.networking.k8s.io",
        "httproutes.gateway.networking.k8s.io",
    ]
    return do_crds_exist(crd_names=expected_crds)


def do_crds_exist(crd_names: List[str]) -> BoolTestResult:
    """Assert that all CRDs of the given names exist."""
    lc = Client()
    for name in crd_names:
        try:
            lc.get(CustomResourceDefinition, name=name)
        except ApiError as e:
            if e.status.code == 404:
                return BoolTestResult(success=False, message=f"CRD {name} not found")
            raise e
    return BoolTestResult(success=True)


def does_env_include_key_value(env: List[EnvVar], key: str, value: str) -> bool:
    """Return True if the envs list includes an env with the given key and value, else False."""
    return any(True for env in env if env.name == key and env.value == value)


def is_ambient_mode_enabled(namespace: str) -> BoolTestResult:
    """Assert that Istio's ambient mode is enabled."""
    lc = Client()

    case = namedtuple("ambient_test_case", ["name", "key", "value", "resource_type"])
    cases = [
        case(name="ztunnel", key="ISTIO_META_ENABLE_HBONE", value="true", resource_type=DaemonSet),
        case(name="istiod", key="PILOT_ENABLE_AMBIENT", value="true", resource_type=Deployment),
    ]

    for case in cases:
        component = lc.get(case.resource_type, namespace=namespace, name=case.name)
        if not does_env_include_key_value(
            component.spec.template.spec.containers[0].env, case.key, case.value
        ):
            return BoolTestResult(
                success=False,
                message=f"Ambient mode is not enabled - {case.name}'s {case.key} env var is not set to {case.value}",
            )

    # Assert istio-cni is configured for ambient mode
    cm = lc.get(ConfigMap, "istio-cni-config", namespace=namespace)
    cni_ambient_enabled = cm.data.get("AMBIENT_ENABLED")
    if cni_ambient_enabled != "true":
        return BoolTestResult(
            success=False,
            message=f"Ambient mode is not enabled - istio-cni-node's ConfigMap does not have AMBIENT_ENABLED=true, found 'AMBIENT_ENABLED={cni_ambient_enabled}",
        )

    return BoolTestResult(success=True)


def is_cni_iptables_reconciliation_enabled(namespace: str) -> BoolTestResult:
    """Assert that CNI is configured to reconcile iptables rules on startup.

    When enabled, CNI will fix corrupted/stale iptables rules in existing pods during restarts.
    This prevents mesh security bypass when pods have corrupted iptables rules.
    """
    lc = Client()
    cm = lc.get(ConfigMap, "istio-cni-config", namespace=namespace)
    reconcile_on_startup = cm.data.get("AMBIENT_RECONCILE_POD_RULES_ON_STARTUP")
    if reconcile_on_startup != "true":
        return BoolTestResult(
            success=False,
            message=(
                f"CNI iptables reconciliation is not enabled - istio-cni-config ConfigMap "
                f"does not have AMBIENT_RECONCILE_POD_RULES_ON_STARTUP=true, "
                f"found '{reconcile_on_startup}'"
            ),
        )
    return BoolTestResult(success=True)


def is_ztunnel_up(namespace: str) -> BoolTestResult:
    """Assert that Istio's ztunnel mode is enabled."""
    lc = Client()
    ds = lc.get(DaemonSet, namespace=namespace, name="ztunnel")
    return is_daemonset_ready(ds)


def is_daemonset_ready(ds: DaemonSet) -> BoolTestResult:
    """Return True if the DaemonSet is ready, else raises an Exception."""
    desired_scheduled = ds.status.desiredNumberScheduled
    number_ready = ds.status.numberReady
    if desired_scheduled == number_ready:
        return BoolTestResult(success=True)

    error_message = (
        f"DaemonSet {ds.metadata.name} in namespace "
        f"{ds.metadata.namespace} has {number_ready} ready, "
        f"expected {desired_scheduled}"
    )
    return BoolTestResult(success=False, message=error_message)
