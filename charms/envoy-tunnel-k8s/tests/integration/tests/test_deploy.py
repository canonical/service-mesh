# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Deploy envoy-tunnel-k8s with a certificate provider and exercise its configuration."""

import jubilant

APP = "envoy-tunnel-k8s"
CERTS = "self-signed-certificates"
ROUTES = """
- name: echo
  match: {x-service: echo}
  backend: echo.example.svc.cluster.local:7
"""


def _app_status(juju: jubilant.Juju) -> str:
    return juju.status().apps[APP].app_status.current


def test_blocked_without_certificate(juju: jubilant.Juju, charm, resources):
    juju.deploy(charm, app=APP, resources=resources, trust=True, config={"routes": ROUTES})
    juju.wait(lambda status: jubilant.all_blocked(status, APP), timeout=600)


def test_active_with_certificate(juju: jubilant.Juju):
    juju.deploy(CERTS, channel="1/stable")
    juju.integrate(f"{APP}:certificates", CERTS)
    juju.wait(lambda status: jubilant.all_active(status, APP, CERTS), timeout=900)


def test_envoy_is_ready_on_the_tunnel_port(juju: jubilant.Juju):
    checks = juju.ssh(f"{APP}/0", "/charm/bin/pebble", "checks", container="envoy")
    assert "readiness" in checks and "up" in checks


def test_invalid_routes_block_the_unit_and_recover(juju: jubilant.Juju):
    juju.config(APP, {"routes": "not: a list"})
    juju.wait(lambda status: jubilant.all_blocked(status, APP), timeout=300)
    juju.config(APP, {"routes": ROUTES})
    juju.wait(lambda status: jubilant.all_active(status, APP), timeout=300)
