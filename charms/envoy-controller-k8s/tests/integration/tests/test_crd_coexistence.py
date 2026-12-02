# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Binds the Gateway API CRD coexistence feature to its step definitions."""

import pytest
from pytest_bdd import scenarios

from tests.integration.helpers import purge_gateway_api_crds, purge_istio_cni_claim

scenarios("../features/crd_coexistence.feature")


@pytest.fixture(autouse=True, scope="module")
def isolated_cluster_scoped_istio_resources():
    """Clear cluster-scoped Gateway API and istio-k8s leftovers around this module.

    Setup: earlier modules and previous runs leave Gateway API CRDs behind —
    the charm never deletes them and model teardown is forced — but the
    deferred-startup scenario needs them absent.

    Teardown: istio-k8s's newer CRD bundle and its safe-upgrades admission
    policy must not leak into sibling modules, which deploy the charm with its
    default (CRD-managing) config.

    This fixture deliberately does not depend on ``juju`` so pytest finalizes
    it after the module's model has been destroyed.
    """
    purge_gateway_api_crds()
    purge_istio_cni_claim()
    yield
    purge_gateway_api_crds()
    purge_istio_cni_claim()
