# Copyright 2025 Canonical Ltd.
# See LICENSE file for licensing details.

"""Istio custom resource type definitions."""

from typing import TYPE_CHECKING, Type

if TYPE_CHECKING:
    # Pyright treats Type[...] module variables as non-type-form in annotations; alias the
    # real lightkube base class statically while keeping the dynamic factory class at runtime.
    from lightkube.generic_resource import GenericNamespacedResource as AuthorizationPolicy
else:
    from lightkube.generic_resource import GenericNamespacedResource, create_namespaced_resource

    AuthorizationPolicy: Type[GenericNamespacedResource] = create_namespaced_resource(
        "security.istio.io",
        "v1",
        "AuthorizationPolicy",
        "authorizationpolicies",
    )
