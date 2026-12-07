# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

import pytest
import yaml

import envoy_config
from envoy_config import ConfigError

ROUTES = """
- name: blocked
  match: {X-Client: abc}
  action: deny
- name: db
  match: {x-service: db, x-tenant: t1}
  backend: db.example.svc.cluster.local:5432
- name: db-again
  match: {x-service: db2}
  backend: db.example.svc.cluster.local:5432
- name: literal
  match: {x-service: lit}
  backend: "10.0.0.5:80"
"""


def _settings(**overrides):
    config = {"routes": ROUTES}
    config.update(overrides)
    return envoy_config.parse_settings(config)


def _routes(rendered):
    listener = rendered["static_resources"]["listeners"][0]
    manager = listener["filter_chains"][0]["filters"][0]["typed_config"]
    return manager["route_config"]["virtual_hosts"][0]["routes"]


def test_header_names_come_only_from_configuration():
    # GIVEN a config that uses arbitrary header names
    rendered = envoy_config.render_envoy_config(_settings(**{"log-headers": "X-Foo"}))
    text = yaml.safe_dump(rendered)
    # THEN the routes match exactly those headers, lower-cased
    routes = _routes(rendered)
    assert routes[0]["match"]["headers"] == [
        {"name": "x-client", "string_match": {"exact": "abc"}}
    ]
    assert routes[0]["direct_response"]["status"] == 403
    # AND nothing else mentions a header
    assert "x-proto" not in text and "x-snap" not in text and "x-tunnel" not in text


def test_routes_are_ordered_and_default_deny():
    routes = _routes(envoy_config.render_envoy_config(_settings()))
    assert [r["name"] for r in routes] == [
        "blocked",
        "db",
        "db-again",
        "literal",
        "deny-connect",
        "deny",
    ]
    assert routes[-1]["direct_response"]["status"] == 403
    assert routes[-2]["match"] == {"connect_matcher": {}}


def test_backends_are_deduplicated_and_typed():
    rendered = envoy_config.render_envoy_config(_settings())
    clusters = rendered["static_resources"]["clusters"]
    assert [(c["name"], c["type"]) for c in clusters] == [
        ("backend-0", "STRICT_DNS"),
        ("backend-1", "STATIC"),
    ]
    routes = _routes(rendered)
    assert routes[1]["route"]["cluster"] == routes[2]["route"]["cluster"] == "backend-0"


def test_listeners_follow_protocol_switches():
    both = envoy_config.render_envoy_config(_settings(port=8443))
    listeners = both["static_resources"]["listeners"]
    assert [item["name"] for item in listeners] == ["tunnel_quic", "tunnel_tcp"]
    assert {item["address"]["socket_address"]["port_value"] for item in listeners} == {8443}

    only_h2 = envoy_config.render_envoy_config(_settings(http3=False))
    assert [item["name"] for item in only_h2["static_resources"]["listeners"]] == ["tunnel_tcp"]


def test_source_acl_filter_only_when_configured():
    def filters(rendered):
        listener = rendered["static_resources"]["listeners"][0]
        manager = listener["filter_chains"][0]["filters"][0]["typed_config"]
        return [f["name"] for f in manager["http_filters"]]

    assert filters(envoy_config.render_envoy_config(_settings())) == [
        "envoy.filters.http.router"
    ]
    rendered = envoy_config.render_envoy_config(
        _settings(**{"allowed-source-cidrs": "203.0.113.0/24, 198.51.100.7"})
    )
    assert filters(rendered)[0] == "envoy.filters.http.rbac"
    listener = rendered["static_resources"]["listeners"][0]
    manager = listener["filter_chains"][0]["filters"][0]["typed_config"]
    principals = manager["http_filters"][0]["typed_config"]["rules"]["policies"][
        "allowed-sources"
    ]["principals"]
    assert [p["direct_remote_ip"]["prefix_len"] for p in principals] == [24, 32]


def test_strip_and_log_headers():
    rendered = envoy_config.render_envoy_config(
        _settings(**{"strip-headers": "x-secret", "log-headers": "x-a-b, :authority"})
    )
    listener = rendered["static_resources"]["listeners"][0]
    manager = listener["filter_chains"][0]["filters"][0]["typed_config"]
    assert manager["route_config"]["request_headers_to_remove"] == ["x-secret"]
    log = manager["access_log"][0]["typed_config"]["log_format"]["json_format"]
    assert log["hdr_x_a_b"] == "%REQ(x-a-b)%"
    assert log["hdr_authority"] == "%REQ(:authority)%"


@pytest.mark.parametrize(
    "routes",
    [
        "not: a list",
        "- {backend: 'host'}",
        "- {backend: 'host:99999'}",
        "- {match: {x: y}}",
        "- {backend: 'h:1', action: deny}",
        "- {action: allow}",
        "- {match: {'bad header': y}, action: deny}",
        "- {backend: 'h:1', extra: 1}",
        "[unterminated",
    ],
)
def test_invalid_routes_are_rejected(routes):
    with pytest.raises(ConfigError):
        envoy_config.parse_settings({"routes": routes})


@pytest.mark.parametrize(
    "config",
    [
        {"allowed-source-cidrs": "not-an-ip"},
        {"port": 0},
        {"port": envoy_config.ADMIN_PORT},
        {"strip-headers": "bad header"},
        {"stream-idle-timeout": 0},
    ],
)
def test_invalid_options_are_rejected(config):
    with pytest.raises(ConfigError):
        envoy_config.parse_settings(config)
