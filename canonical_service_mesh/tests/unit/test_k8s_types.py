# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

from typing import List, Optional

from lightkube.generic_resource import GenericGlobalResource, GenericNamespacedResource

from canonical_service_mesh.k8s.types.envoy import Backend, EnvoyProxy, SecurityPolicy
from canonical_service_mesh.k8s.types.gateway_api import (
    Gateway,
    GatewayClass,
    GRPCRoute,
    HTTPRoute,
    ReferenceGrant,
)
from canonical_service_mesh.k8s.types.istio import AuthorizationPolicy


def test_crd_types_are_valid_type_expressions_and_runtime_classes():
    namespaced = (
        AuthorizationPolicy,
        Backend,
        EnvoyProxy,
        Gateway,
        GRPCRoute,
        HTTPRoute,
        ReferenceGrant,
        SecurityPolicy,
    )
    for cls in namespaced:
        assert isinstance(cls, type)
        assert issubclass(cls, GenericNamespacedResource)

    assert isinstance(GatewayClass, type)
    assert issubclass(GatewayClass, GenericGlobalResource)


def test_crd_types_work_in_static_annotations():
    def _accept_policy(policy: Optional[AuthorizationPolicy]) -> List[AuthorizationPolicy]:
        return [policy] if policy is not None else []

    def _accept_gateway(
        gateway: Optional[Gateway],
        gateway_class: Optional[GatewayClass],
        envoy_proxy: Optional[EnvoyProxy],
    ) -> List[Gateway]:
        _ = (gateway_class, envoy_proxy)
        return [gateway] if gateway is not None else []

    assert _accept_policy(None) == []
    assert _accept_gateway(None, None, None) == []
