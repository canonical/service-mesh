#!/usr/bin/env python3
# Copyright 2024 Canonical Ltd.
# See LICENSE file for licensing details.

"""Unit tests for control plane status checks."""

import logging
from unittest.mock import MagicMock, patch

import ops
from scenario import State


def _daemonset_mock(desired: int, ready: int) -> MagicMock:
    mock_ds = MagicMock()
    mock_ds.status.desiredNumberScheduled = desired
    mock_ds.status.numberReady = ready
    return mock_ds


def _deployment_mock(desired: int, ready: int) -> MagicMock:
    mock_deploy = MagicMock()
    mock_deploy.spec.replicas = desired
    mock_deploy.status.readyReplicas = ready
    return mock_deploy


def test_status_waiting_cni_not_ready(istio_core_context, caplog):
    """CNI not ready points to debug-log in status and warns with diagnostic hints."""
    ready_ds = _daemonset_mock(1, 1)
    unready_ds = _daemonset_mock(1, 0)
    ready_deploy = _deployment_mock(1, 1)

    def mock_get(resource_type, name, namespace):
        if name == "istio-cni-node":
            return unready_ds
        return ready_deploy if name == "istiod" else ready_ds

    with caplog.at_level(logging.WARNING, logger="src.charm"):
        with patch("src.charm.IstioCoreCharm.lightkube_client") as mock_client:
            mock_client.get.side_effect = mock_get
            state = istio_core_context.run(
                istio_core_context.on.collect_unit_status(), State(leader=True)
            )

    assert state.unit_status == ops.WaitingStatus("Istio CNI not ready; see debug-log")
    assert any(
        "istio-cni-node not ready (0/1 ready)" in record.message
        and "possible platform mismatch or image pull backoff" in record.message
        for record in caplog.records
    )


def test_status_waiting_ztunnel_and_istiod_log_warnings(istio_core_context, caplog):
    """Unready ztunnel and istiod emit waiting status and log readiness counts."""
    ready_ds = _daemonset_mock(1, 1)
    unready_ds = _daemonset_mock(2, 1)
    unready_deploy = _deployment_mock(1, 0)

    def mock_get(resource_type, name, namespace):
        if name == "ztunnel":
            return unready_ds
        if name == "istiod":
            return unready_deploy
        return ready_ds

    with caplog.at_level(logging.WARNING, logger="src.charm"):
        with patch("src.charm.IstioCoreCharm.lightkube_client") as mock_client:
            mock_client.get.side_effect = mock_get
            state = istio_core_context.run(
                istio_core_context.on.collect_unit_status(), State(leader=True)
            )

    assert state.unit_status == ops.WaitingStatus("Istio ztunnel not ready.")
    assert any("ztunnel not ready (1/2 ready)" in record.message for record in caplog.records)
    assert any("istiod not ready (0/1 ready)" in record.message for record in caplog.records)


def test_status_active_all_ready(istio_core_context):
    """All components ready shows active status."""
    mock_ds = _daemonset_mock(1, 1)
    mock_deploy = _deployment_mock(1, 1)

    def mock_get(resource_type, name, namespace):
        return mock_deploy if name == "istiod" else mock_ds

    with patch("src.charm.IstioCoreCharm.lightkube_client") as mock_client:
        mock_client.get.side_effect = mock_get
        state = istio_core_context.run(
            istio_core_context.on.collect_unit_status(), State(leader=True)
        )

    assert state.unit_status == ops.ActiveStatus()
