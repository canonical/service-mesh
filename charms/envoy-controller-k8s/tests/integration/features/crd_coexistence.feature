Feature: Gateway API CRD coexistence
  With experimental-manage-gateway-api-crds=false the charm leaves the Gateway API CRDs to
  an external provider — here the istio-k8s charm, which ships a newer bundle
  behind a safe-upgrades admission policy that rejects the charm's own bundle.
  The charm defers controller startup until that provider's CRDs are
  Established, and both meshes then serve traffic side by side on one cluster.

  Background:
    Given a Juju Kubernetes model

  Scenario: Controller defers startup while the Gateway API CRDs are absent
    When the envoy-controller-k8s charm is deployed with trust and experimental-manage-gateway-api-crds disabled
    Then the charm is in maintenance status with message "Setting up Envoy Gateway control plane"
    And the envoy-gateway Pebble service is not running

  Scenario: Controller starts once istio-k8s provides the Gateway API CRDs
    Given istio-k8s is deployed with trust and reaches active status
    Then the charm reaches active status
    And the Gateway API CRDs exist on the cluster
    And the Gateway API CRDs are not managed by the charm
    And the envoy-gateway Pebble service is running

  Scenario: Envoy and Istio ingresses serve traffic side by side
    Given istio-ingress-k8s is deployed and integrated with istio-k8s
    And envoy-ingress-k8s is deployed with trust
    And bookinfo is deployed and routed through both ingresses
    Then every application reaches active status
    And traffic through the envoy ingress returns 200
    And traffic through the istio ingress returns 200
