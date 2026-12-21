# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Envoy Gateway custom resource type definitions."""

from typing import TYPE_CHECKING, Type

if TYPE_CHECKING:
    # Pyright treats Type[...] module variables as non-type-form in annotations; alias the
    # real lightkube base class statically while keeping dynamic factory classes at runtime.
    from lightkube.generic_resource import GenericNamespacedResource as Backend
    from lightkube.generic_resource import GenericNamespacedResource as EnvoyProxy
    from lightkube.generic_resource import GenericNamespacedResource as SecurityPolicy
else:
    from lightkube.generic_resource import GenericNamespacedResource, create_namespaced_resource

    EnvoyProxy: Type[GenericNamespacedResource] = create_namespaced_resource(
        "gateway.envoyproxy.io",
        "v1alpha1",
        "EnvoyProxy",
        "envoyproxies",
    )

    Backend: Type[GenericNamespacedResource] = create_namespaced_resource(
        "gateway.envoyproxy.io",
        "v1alpha1",
        "Backend",
        "backends",
    )

    SecurityPolicy: Type[GenericNamespacedResource] = create_namespaced_resource(
        "gateway.envoyproxy.io",
        "v1alpha1",
        "SecurityPolicy",
        "securitypolicies",
    )
