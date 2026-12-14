# Copyright 2024 Canonical Ltd.
# See LICENSE file for licensing details.

from unittest.mock import MagicMock, patch

import ops
import pytest
import scenario
from canonical_service_mesh.k8s.types.istio import AuthorizationPolicy
from lightkube.core.exceptions import ApiError
from lightkube.resources.autoscaling_v2 import HorizontalPodAutoscaler
from ops import ActiveStatus, WaitingStatus, pebble

from charm import (
    STANDBY_STATUS_MESSAGE,
    WAITING_AUTHORIZATION_POLICIES_STATUS_MESSAGE,
    WAITING_METRICS_PROXY_STATUS_MESSAGE,
    WAITING_WAYPOINT_STATUS_MESSAGE,
    IstioBeaconCharm,
)


def test_relation_changed_status():
    ctx = scenario.Context(IstioBeaconCharm)
    out = ctx.run(ctx.on.start(), scenario.State())
    # Non-leader: ops emits collect-status at the end of every hook, and the charm
    # reports the standby status from there.
    assert out.unit_status == ActiveStatus(STANDBY_STATUS_MESSAGE)


@pytest.mark.parametrize("planned_units", [1, 3, 5])
@patch.object(IstioBeaconCharm, "_is_waypoint_deployment_ready")
@patch.object(IstioBeaconCharm, "_put_charm_on_mesh")
@patch.object(IstioBeaconCharm, "_get_waypoint_resource_manager")
@patch.object(IstioBeaconCharm, "_setup_proxy_pebble_service")
def test_sync_all_triggers_hpa_reconcile(
    mock_setup_proxy_pebble_service,
    mock_get_waypoint_resource_manager,
    mock_put_charm_on_mesh,
    mock_is_waypoint_deployment_ready,
    istio_beacon_context,
    planned_units,
):
    """Assert that HPA reconciliation is invoked in _sync_waypoint_resources.

    Also check if the HPA spec contains the right number of replicas.
    """
    state = scenario.State(
        relations=[],
        leader=True,
        planned_units=planned_units,
        containers=[scenario.Container("metrics-proxy", can_connect=True)],
    )
    mock_waypoint_resource_manager = mock_get_waypoint_resource_manager.return_value
    _ = istio_beacon_context.run(istio_beacon_context.on.config_changed(), state)

    mock_get_waypoint_resource_manager.assert_called_once()
    mock_waypoint_resource_manager.reconcile.assert_called_once()
    resources = mock_waypoint_resource_manager.reconcile.call_args.args[0]

    # we expect exactly two resources: the Waypoint and the HPA
    assert len(resources) == 2

    # filter out only the HPA object
    hpas = [r for r in resources if isinstance(r, HorizontalPodAutoscaler)]
    assert len(hpas) == 1

    hpa = hpas[0]
    assert hpa.spec.minReplicas == planned_units  # pyright: ignore[reportOptionalMemberAccess]
    assert hpa.spec.maxReplicas == planned_units  # pyright: ignore[reportOptionalMemberAccess]



@pytest.mark.parametrize(
    "planned_units, call_count",
    [
        (0, 1),  # last unit → we should clean up
        (1, 0),  # still 1 (scale-down to 1) → skip
        (2, 0),  # >1 (scale-down to >1) → skip
    ],
)
@patch.object(IstioBeaconCharm, "_get_waypoint_resource_manager")
@patch.object(IstioBeaconCharm, "_get_authorization_policy_resource_manager")
def test_on_remove_deletes_hpa_only_when_last_unit(
    mock_get_authorization_policy_resource_manager,
    mock_get_waypoint_resource_manager,
    istio_beacon_context,
    planned_units,
    call_count,
):
    """Assert that the KRM's (waypoint and authorization policy) delete method is called only when the last unit is about to be removed.

    Also test the vice-versa is true, that the delete methods from KRM is not called when scaling down to non-zero units.
    """
    state = scenario.State(
        relations=[],
        leader=False,
        planned_units=planned_units,
    )

    istio_beacon_context.run(istio_beacon_context.on.remove(), state)

    mock_waypoint_resource_manager = mock_get_waypoint_resource_manager.return_value
    assert mock_waypoint_resource_manager.delete.call_count == call_count

    mock_authorization_policy_resource_manager = mock_get_authorization_policy_resource_manager.return_value
    assert mock_authorization_policy_resource_manager.delete.call_count == call_count

@patch.object(IstioBeaconCharm, "_on_collect_status", lambda self, event: None)
@patch.object(IstioBeaconCharm, "_is_waypoint_deployment_ready", return_value=False)
@patch.object(IstioBeaconCharm, "_put_charm_on_mesh")
@patch.object(IstioBeaconCharm, "_get_waypoint_resource_manager")
@patch.object(IstioBeaconCharm, "_setup_proxy_pebble_service")
def test_sync_skips_reconciliation_when_waypoint_not_ready(
    mock_setup_proxy_pebble_service,
    mock_get_waypoint_resource_manager,
    mock_put_charm_on_mesh,
    _mock_is_waypoint_deployment_ready,
    istio_beacon_context,
):
    """Reconciliation stops before mesh enrollment when the waypoint is not ready, setting no status."""
    state = scenario.State(relations=[], leader=True, planned_units=1)
    result = istio_beacon_context.run(istio_beacon_context.on.config_changed(), state)
    mock_put_charm_on_mesh.assert_not_called()
    # sync sets no unit status
    assert result.unit_status.name == "unknown"


@patch.object(IstioBeaconCharm, "_on_collect_status", lambda self, event: None)
@patch.object(IstioBeaconCharm, "_put_charm_on_mesh")
@patch.object(IstioBeaconCharm, "_get_waypoint_resource_manager")
def test_sync_skips_reconciliation_when_gateway_crd_missing(
    mock_get_waypoint_resource_manager,
    mock_put_charm_on_mesh,
    istio_beacon_context,
):
    """A 404 applying waypoint resources (Istio CRDs absent) skips reconciliation instead of erroring."""
    mock_get_waypoint_resource_manager.return_value.reconcile.side_effect = ApiError(
        status={"code": 404, "message": "the server could not find the requested resource"}
    )
    state = scenario.State(relations=[], leader=True, planned_units=1)
    result = istio_beacon_context.run(istio_beacon_context.on.config_changed(), state)
    mock_put_charm_on_mesh.assert_not_called()
    # sync sets no unit status
    assert result.unit_status.name == "unknown"


@patch.object(IstioBeaconCharm, "_is_waypoint_deployment_ready", return_value=False)
def test_collect_status_reports_waiting_when_waypoint_not_ready(
    _mock_is_waypoint_deployment_ready,
    istio_beacon_context,
):
    """collect-status reports waiting while the waypoint deployment is not ready."""
    state = scenario.State(relations=[], leader=True, planned_units=1)
    result = istio_beacon_context.run(istio_beacon_context.on.collect_unit_status(), state)
    assert result.unit_status == WaitingStatus(WAITING_WAYPOINT_STATUS_MESSAGE)


@patch.object(IstioBeaconCharm, "_is_waypoint_deployment_ready", return_value=True)
@patch.object(IstioBeaconCharm, "_is_metrics_proxy_ready", return_value=False)
def test_collect_status_reports_waiting_when_metrics_proxy_missing(
    _mock_is_metrics_proxy_ready,
    _mock_is_waypoint_deployment_ready,
    istio_beacon_context,
):
    """collect-status reports waiting when the metrics proxy Pebble service is not set up."""
    state = scenario.State(relations=[], leader=True, planned_units=1)
    result = istio_beacon_context.run(istio_beacon_context.on.collect_unit_status(), state)
    assert result.unit_status == WaitingStatus(WAITING_METRICS_PROXY_STATUS_MESSAGE)


@patch.object(IstioBeaconCharm, "_is_waypoint_deployment_ready", return_value=True)
@patch.object(IstioBeaconCharm, "_is_metrics_proxy_ready", return_value=True)
@patch.object(IstioBeaconCharm, "_are_authorization_policies_reconciled", return_value=False)
def test_collect_status_reports_waiting_when_policies_not_reconciled(
    _mock_are_authorization_policies_reconciled,
    _mock_is_metrics_proxy_ready,
    _mock_is_waypoint_deployment_ready,
    istio_beacon_context,
):
    """collect-status reports waiting when the AuthorizationPolicies are not reconciled."""
    state = scenario.State(relations=[], leader=True, planned_units=1)
    result = istio_beacon_context.run(istio_beacon_context.on.collect_unit_status(), state)
    assert result.unit_status == WaitingStatus(WAITING_AUTHORIZATION_POLICIES_STATUS_MESSAGE)


@patch.object(IstioBeaconCharm, "_is_waypoint_deployment_ready", return_value=True)
@patch.object(IstioBeaconCharm, "_is_metrics_proxy_ready", return_value=True)
@patch.object(IstioBeaconCharm, "_are_authorization_policies_reconciled", return_value=True)
def test_collect_status_reports_active_when_fully_reconciled(
    _mock_are_authorization_policies_reconciled,
    _mock_is_metrics_proxy_ready,
    _mock_is_waypoint_deployment_ready,
    istio_beacon_context,
):
    """collect-status reports active only when waypoint, metrics proxy and policies are all ready."""
    state = scenario.State(relations=[], leader=True, planned_units=1)
    result = istio_beacon_context.run(istio_beacon_context.on.collect_unit_status(), state)
    assert result.unit_status == ActiveStatus()


@patch.object(IstioBeaconCharm, "_is_waypoint_deployment_ready", return_value=True)
def test_collect_status_non_leader_standby(
    _mock_is_waypoint_deployment_ready,
    istio_beacon_context,
):
    """collect-status reports the standby message on non-leader units."""
    state = scenario.State(relations=[], leader=False, planned_units=1)
    result = istio_beacon_context.run(istio_beacon_context.on.collect_unit_status(), state)
    assert result.unit_status == ActiveStatus(STANDBY_STATUS_MESSAGE)


@patch.object(IstioBeaconCharm, "_is_waypoint_deployment_ready", return_value=True)
@patch.object(IstioBeaconCharm, "_put_charm_on_mesh")
@patch.object(IstioBeaconCharm, "_get_waypoint_resource_manager")
@patch.object(IstioBeaconCharm, "_setup_proxy_pebble_service")
@patch.object(IstioBeaconCharm, "_is_metrics_proxy_ready", return_value=True)
@patch.object(IstioBeaconCharm, "_are_authorization_policies_reconciled", return_value=True)
def test_update_status_reconciles_then_collect_reports_active(
    mock_are_authorization_policies_reconciled,
    mock_is_metrics_proxy_ready,
    mock_setup_proxy_pebble_service,
    mock_get_waypoint_resource_manager,
    mock_put_charm_on_mesh,
    _mock_is_waypoint_deployment_ready,
    istio_beacon_context,
):
    """update-status enrolls the charm on the mesh, and the following collect-status reports active."""
    state = scenario.State(relations=[], leader=True, planned_units=1)
    state = istio_beacon_context.run(istio_beacon_context.on.update_status(), state)
    mock_put_charm_on_mesh.assert_called_once()
    result = istio_beacon_context.run(istio_beacon_context.on.collect_unit_status(), state)
    assert result.unit_status == ActiveStatus()


def _fake_policy(name):
    fake = MagicMock(spec=AuthorizationPolicy)
    fake.metadata.name = name
    return fake


@patch.object(IstioBeaconCharm, "_sync_all_resources")
@patch("charm.build_policy_resources_istio")
@patch.object(IstioBeaconCharm, "_collect_mesh_policies")
def test_authorization_policy_readiness_compares_deployed_to_expected_names(
    mock_collect_mesh_policies,
    mock_build_policy_resources_istio,
    mock_sync_all_resources,
    istio_beacon_context,
):
    """Authorization policy readiness is True only when deployed names equal the expected names."""
    with istio_beacon_context(
        istio_beacon_context.on.update_status(),
        scenario.State(relations=[], leader=True, planned_units=1),
    ) as manager:
        charm = manager.charm
        charm._lightkube_client = MagicMock()  # documented injection point (see lightkube_client property)
        mock_collect_mesh_policies.return_value = ["a-mesh-policy"]
        mock_build_policy_resources_istio.return_value = [_fake_policy("policy-a")]

        charm._lightkube_client.list.return_value = [_fake_policy("policy-a"), _fake_policy("policy-a")]
        assert charm._are_authorization_policies_reconciled()

        charm._lightkube_client.list.return_value = [_fake_policy("policy-b"), _fake_policy("policy-b")]
        assert not charm._are_authorization_policies_reconciled()


@patch.object(IstioBeaconCharm, "_sync_all_resources")
def test_metrics_proxy_readiness_checks_pebble_plan(
    mock_sync_all_resources,
    istio_beacon_context,
):
    """Metrics proxy readiness is False without a connectable container and True with the service planned."""
    proxy_layer: pebble.LayerDict = {
        "services": {
            "metrics-proxy": {"override": "replace", "command": "metrics-proxy", "startup": "enabled"}
        }
    }

    def state_with(container):
        return scenario.State(
            relations=[], leader=True, planned_units=1, containers=[container]
        )

    with istio_beacon_context(
        istio_beacon_context.on.update_status(),
        state_with(
            scenario.Container(
                "metrics-proxy", can_connect=True, layers={"metrics-proxy": pebble.Layer(proxy_layer)}
            )
        ),
    ) as manager:
        assert manager.charm._is_metrics_proxy_ready() is True
    with istio_beacon_context(
        istio_beacon_context.on.update_status(),
        state_with(scenario.Container("metrics-proxy", can_connect=True)),
    ) as manager:
        assert manager.charm._is_metrics_proxy_ready() is False
    with istio_beacon_context(
        istio_beacon_context.on.update_status(),
        state_with(scenario.Container("metrics-proxy", can_connect=False)),
    ) as manager:
        assert manager.charm._is_metrics_proxy_ready() is False


@patch.object(IstioBeaconCharm, "_sync_all_resources")
def test_metrics_proxy_readiness_false_if_pebble_drops_after_can_connect(
    mock_sync_all_resources,
    istio_beacon_context,
):
    """Readiness is False, not a raised error, if Pebble drops between can_connect() and get_plan()."""
    with istio_beacon_context(
        istio_beacon_context.on.update_status(),
        scenario.State(
            relations=[],
            leader=True,
            planned_units=1,
            containers=[scenario.Container("metrics-proxy", can_connect=True)],
        ),
    ) as manager, patch.object(
        ops.Container, "get_plan", side_effect=pebble.ConnectionError("connection dropped")
    ):
        assert manager.charm._is_metrics_proxy_ready() is False


@patch.object(IstioBeaconCharm, "_sync_all_resources")
def test_authorization_policy_readiness_true_when_disabled_and_model_on_mesh(
    mock_sync_all_resources,
    istio_beacon_context,
):
    """With policy management disabled but model-on-mesh enabled, an empty cluster counts as reconciled."""
    with istio_beacon_context(
        istio_beacon_context.on.update_status(),
        scenario.State(
            relations=[],
            leader=True,
            planned_units=1,
            config={"manage-authorization-policies": False, "model-on-mesh": True},
        ),
    ) as manager:
        charm = manager.charm
        charm._lightkube_client = MagicMock()  # documented injection point (see lightkube_client property)
        charm._lightkube_client.list.return_value = []
        assert charm._are_authorization_policies_reconciled()
