# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

import ops
import scenario
import yaml

import envoy_config
from charm import EnvoyTunnelCharm

ROUTES = "- {name: db, match: {x-service: db}, backend: 'db.example.svc:5432'}"


def _ctx():
    return scenario.Context(EnvoyTunnelCharm)


def _state(config=None, secrets=(), can_connect=True, **kwargs):
    container = scenario.Container("envoy", can_connect=can_connect)
    return scenario.State(
        containers=[container],
        config=config or {},
        secrets=list(secrets),
        leader=True,
        **kwargs,
    )


def _tls_secret():
    return scenario.Secret(
        tracked_content={"certificate": "CERT", "private-key": "KEY"},
        owner=None,
    )


def test_blocked_without_certificate_source():
    out = _ctx().run(_ctx().on.config_changed(), _state({"routes": ROUTES}))
    assert out.unit_status == ops.BlockedStatus(
        "Relate certificates or set the tls-secret option"
    )


def test_blocked_on_invalid_routes():
    out = _ctx().run(_ctx().on.config_changed(), _state({"routes": "not: a list"}))
    assert isinstance(out.unit_status, ops.BlockedStatus)
    assert "routes" in out.unit_status.message


def test_waiting_for_pebble():
    out = _ctx().run(_ctx().on.config_changed(), _state(can_connect=False))
    assert out.unit_status == ops.WaitingStatus("Waiting for the envoy container")


def test_secret_certificate_is_rendered_into_envoy():
    ctx = _ctx()
    secret = _tls_secret()
    state = _state({"routes": ROUTES, "tls-secret": secret.id}, secrets=[secret])
    out = ctx.run(ctx.on.config_changed(), state)

    root = out.get_container("envoy").get_filesystem(ctx)
    cert = root / envoy_config.CERT_FILE.lstrip("/")
    assert cert.read_text() == "CERT"
    rendered = yaml.safe_load(
        (root / envoy_config.CONFIG_FILE.lstrip("/")).read_text()
    )
    assert {item["name"] for item in rendered["static_resources"]["listeners"]} == {
        "tunnel_quic",
        "tunnel_tcp",
    }
    assert set(out.opened_ports) == {
        scenario.TCPPort(4433),
        scenario.UDPPort(4433),
    }
    plan = out.get_container("envoy").plan
    assert "--disable-hot-restart" in plan.services["envoy"].command


def test_ports_follow_protocol_options():
    ctx = _ctx()
    secret = _tls_secret()
    state = _state(
        {"routes": ROUTES, "tls-secret": secret.id, "http2": False, "port": 9000},
        secrets=[secret],
    )
    out = ctx.run(ctx.on.config_changed(), state)
    assert set(out.opened_ports) == {scenario.UDPPort(9000)}


def test_requests_tcp_and_udp_ports_from_the_gateway():
    ctx = _ctx()
    secret = _tls_secret()
    tcp = scenario.Relation("gateway-route-tcp")
    udp = scenario.Relation("gateway-route-udp")
    state = _state(
        {"routes": ROUTES, "tls-secret": secret.id, "port": 9000},
        secrets=[secret],
        relations=[tcp, udp],
    )
    out = ctx.run(ctx.on.relation_joined(tcp), state)
    assert out.get_relation(tcp.id).local_app_data["port"] == "9000"
    assert out.get_relation(udp.id).local_app_data["port"] == "9000"


def test_gateway_request_skips_disabled_protocol():
    ctx = _ctx()
    secret = _tls_secret()
    udp = scenario.Relation("gateway-route-udp")
    state = _state(
        {"routes": ROUTES, "tls-secret": secret.id, "http3": False},
        secrets=[secret],
        relations=[udp],
    )
    out = ctx.run(ctx.on.relation_joined(udp), state)
    assert not out.get_relation(udp.id).local_app_data
