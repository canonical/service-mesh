# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Parsing of the charm options and rendering of the Envoy bootstrap configuration."""

import ipaddress
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import yaml

CERT_DIR = "/etc/envoy/tls"
CERT_FILE = f"{CERT_DIR}/tls.crt"
KEY_FILE = f"{CERT_DIR}/tls.key"
SDS_FILE = "/etc/envoy/sds.yaml"
CONFIG_FILE = "/etc/envoy/envoy.yaml"
ADMIN_PORT = 9901

_HEADER_RE = re.compile(r"^:?[a-z0-9][a-z0-9-]*$")
_TYPE = "@type"
_HCM = "type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3"
_RBAC = "type.googleapis.com/envoy.extensions.filters.http.rbac.v3.RBAC"
_ROUTER = "type.googleapis.com/envoy.extensions.filters.http.router.v3.Router"


class ConfigError(ValueError):
    """Raised when a charm option holds an invalid value."""


@dataclass(frozen=True)
class Route:
    """A single entry of the route table."""

    name: str
    match: Tuple[Tuple[str, str], ...]
    backend: Optional[str] = None

    @property
    def deny(self) -> bool:
        """Return True when the route rejects matching requests."""
        return self.backend is None


@dataclass(frozen=True)
class Settings:
    """Validated charm options."""

    port: int = 4433
    http3: bool = True
    http2: bool = True
    routes: List[Route] = field(default_factory=list)
    allowed_cidrs: List[str] = field(default_factory=list)
    strip_headers: List[str] = field(default_factory=list)
    log_headers: List[str] = field(default_factory=list)
    stream_idle_timeout: int = 3600


def _split(value: str) -> List[str]:
    return [item.strip() for item in re.split(r"[,\n]", value or "") if item.strip()]


def _header(name: str) -> str:
    name = str(name).strip().lower()
    if not _HEADER_RE.match(name):
        raise ConfigError(f"invalid header name {name!r}")
    return name


def parse_headers(value: str) -> List[str]:
    """Parse a comma separated list of header names."""
    return [_header(item) for item in _split(value)]


def parse_cidrs(value: str) -> List[str]:
    """Parse and normalise a comma or newline separated list of IPs / CIDRs."""
    cidrs = []
    for item in _split(value):
        try:
            cidrs.append(str(ipaddress.ip_network(item, strict=False)))
        except ValueError as e:
            raise ConfigError(f"invalid allowed-source-cidrs entry {item!r}") from e
    return cidrs


def split_backend(backend: str) -> Tuple[str, int]:
    """Split "host:port" (or "[v6]:port") into its parts."""
    host, sep, port = str(backend).strip().rpartition(":")
    host = host.strip("[]")
    if not sep or not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ConfigError(f"invalid backend {backend!r}, expected host:port")
    return host, int(port)


def _parse_route(index: int, entry: Any) -> Route:
    if not isinstance(entry, dict):
        raise ConfigError(f"routes[{index}] must be a map")
    unknown = set(entry) - {"name", "match", "backend", "action"}
    if unknown:
        raise ConfigError(f"routes[{index}] has unknown keys: {sorted(unknown)}")
    match = entry.get("match") or {}
    if not isinstance(match, dict):
        raise ConfigError(f"routes[{index}].match must be a map")
    has_backend, action = "backend" in entry, entry.get("action")
    if has_backend == (action is not None):
        raise ConfigError(f"routes[{index}] needs exactly one of backend or action: deny")
    if action is not None and action != "deny":
        raise ConfigError(f"routes[{index}].action must be 'deny'")
    if has_backend:
        split_backend(entry["backend"])
    return Route(
        name=str(entry.get("name") or f"route-{index}"),
        match=tuple(sorted((_header(k), str(v)) for k, v in match.items())),
        backend=str(entry["backend"]).strip() if has_backend else None,
    )


def parse_routes(value: str) -> List[Route]:
    """Parse the `routes` option."""
    try:
        data = yaml.safe_load(value or "[]")
    except yaml.YAMLError as e:
        raise ConfigError(f"routes is not valid YAML: {e}") from e
    if data is None:
        data = []
    if not isinstance(data, list):
        raise ConfigError("routes must be a list")
    return [_parse_route(index, entry) for index, entry in enumerate(data)]


def parse_settings(config: Dict[str, Any]) -> Settings:
    """Validate the charm options."""
    port = int(config.get("port", 4433))
    if not 0 < port < 65536:
        raise ConfigError(f"invalid port {port}")
    if port == ADMIN_PORT:
        raise ConfigError(f"port {port} is reserved")
    timeout = int(config.get("stream-idle-timeout", 3600))
    if timeout <= 0:
        raise ConfigError("stream-idle-timeout must be positive")
    return Settings(
        port=port,
        http3=bool(config.get("http3", True)),
        http2=bool(config.get("http2", True)),
        routes=parse_routes(config.get("routes", "[]")),
        allowed_cidrs=parse_cidrs(config.get("allowed-source-cidrs", "")),
        strip_headers=parse_headers(config.get("strip-headers", "")),
        log_headers=parse_headers(config.get("log-headers", "")),
        stream_idle_timeout=timeout,
    )


def _cluster_name(index: int) -> str:
    return f"backend-{index}"


def _clusters(settings: Settings) -> Tuple[List[dict], Dict[str, str]]:
    names: Dict[str, str] = {}
    clusters = []
    for route in settings.routes:
        if route.backend is None or route.backend in names:
            continue
        host, port = split_backend(route.backend)
        name = names[route.backend] = _cluster_name(len(names))
        try:
            ipaddress.ip_address(host)
            cluster_type = "STATIC"
        except ValueError:
            cluster_type = "STRICT_DNS"
        clusters.append(
            {
                "name": name,
                "type": cluster_type,
                "connect_timeout": "5s",
                "load_assignment": {
                    "cluster_name": name,
                    "endpoints": [
                        {
                            "lb_endpoints": [
                                {
                                    "endpoint": {
                                        "address": {
                                            "socket_address": {
                                                "address": host,
                                                "port_value": port,
                                            }
                                        }
                                    }
                                }
                            ]
                        }
                    ],
                },
            }
        )
    return clusters, names


def _route_config(settings: Settings, cluster_names: Dict[str, str]) -> dict:
    deny = {"status": 403, "body": {"inline_string": "denied\n"}}
    routes: List[dict] = []
    for route in settings.routes:
        match: Dict[str, Any] = {
            "connect_matcher": {},
            "headers": [
                {"name": name, "string_match": {"exact": value}} for name, value in route.match
            ],
        }
        if not match["headers"]:
            del match["headers"]
        entry: Dict[str, Any] = {"name": route.name, "match": match}
        if route.backend is None:
            entry["direct_response"] = deny
        else:
            entry["route"] = {
                "cluster": cluster_names[route.backend],
                "timeout": "0s",
                "upgrade_configs": [{"upgrade_type": "CONNECT", "connect_config": {}}],
            }
        routes.append(entry)
    routes.append({"name": "deny-connect", "match": {"connect_matcher": {}}, "direct_response": deny})
    routes.append({"name": "deny", "match": {"prefix": ""}, "direct_response": deny})
    config: Dict[str, Any] = {
        "name": "tunnel",
        "virtual_hosts": [{"name": "tunnel", "domains": ["*"], "routes": routes}],
    }
    if settings.strip_headers:
        config["request_headers_to_remove"] = settings.strip_headers
    return config


def _access_log(settings: Settings) -> List[dict]:
    fields = {
        "ts": "%START_TIME%",
        "log": "tunnel",
        "listener": "%DOWNSTREAM_LOCAL_ADDRESS%",
        "tunnel_proto": "%PROTOCOL%",
        "remote": "%DOWNSTREAM_REMOTE_ADDRESS_WITHOUT_PORT%",
        "authority": "%REQ(:AUTHORITY)%",
        "method": "%REQ(:METHOD)%",
        "status": "%RESPONSE_CODE%",
        "status_details": "%RESPONSE_CODE_DETAILS%",
        "flags": "%RESPONSE_FLAGS%",
        "bytes_rx": "%BYTES_RECEIVED%",
        "bytes_tx": "%BYTES_SENT%",
        "duration_ms": "%DURATION%",
        "route": "%ROUTE_NAME%",
        "upstream": "%UPSTREAM_HOST%",
    }
    for header in settings.log_headers:
        fields["hdr_" + header.lstrip(":").replace("-", "_")] = f"%REQ({header})%"
    return [
        {
            "name": "envoy.access_loggers.stdout",
            "typed_config": {
                _TYPE: "type.googleapis.com/envoy.extensions.access_loggers.stream.v3.StdoutAccessLog",
                "log_format": {"json_format": fields},
            },
        }
    ]


def _http_filters(settings: Settings) -> List[dict]:
    filters: List[dict] = []
    if settings.allowed_cidrs:
        principals = []
        for cidr in settings.allowed_cidrs:
            network = ipaddress.ip_network(cidr)
            principals.append(
                {
                    "direct_remote_ip": {
                        "address_prefix": str(network.network_address),
                        "prefix_len": network.prefixlen,
                    }
                }
            )
        filters.append(
            {
                "name": "envoy.filters.http.rbac",
                "typed_config": {
                    _TYPE: _RBAC,
                    "rules": {
                        "action": "ALLOW",
                        "policies": {
                            "allowed-sources": {
                                "permissions": [{"any": True}],
                                "principals": principals,
                            }
                        },
                    },
                    "rules_stat_prefix": "acl_src_",
                },
            }
        )
    filters.append({"name": "envoy.filters.http.router", "typed_config": {_TYPE: _ROUTER}})
    return filters


def _connection_manager(
    settings: Settings, stat_prefix: str, codec: str, cluster_names: Dict[str, str]
) -> dict:
    manager: Dict[str, Any] = {
        _TYPE: f"{_HCM}.HttpConnectionManager",
        "stat_prefix": stat_prefix,
        "codec_type": codec,
        "upgrade_configs": [{"upgrade_type": "CONNECT"}],
        "stream_idle_timeout": f"{settings.stream_idle_timeout}s",
        "route_config": _route_config(settings, cluster_names),
        "access_log": _access_log(settings),
        "http_filters": _http_filters(settings),
    }
    if codec == "HTTP3":
        manager["http3_protocol_options"] = {"allow_extended_connect": True}
    else:
        manager["http2_protocol_options"] = {
            "allow_connect": True,
            "max_concurrent_streams": 200,
            "connection_keepalive": {"interval": "10s", "timeout": "20s"},
        }
    return {"name": "envoy.filters.network.http_connection_manager", "typed_config": manager}


def _sds_config() -> dict:
    return {
        "name": "tunnel_cert",
        "sds_config": {
            "path_config_source": {"path": SDS_FILE},
            "resource_api_version": "V3",
        },
    }


def render_envoy_config(settings: Settings) -> dict:
    """Render the Envoy bootstrap configuration for the given settings."""
    clusters, cluster_names = _clusters(settings)
    listeners: List[dict] = []
    if settings.http3:
        listeners.append(
            {
                "name": "tunnel_quic",
                "address": {
                    "socket_address": {
                        "protocol": "UDP",
                        "address": "0.0.0.0",
                        "port_value": settings.port,
                    }
                },
                "udp_listener_config": {
                    "quic_options": {
                        "quic_protocol_options": {
                            "max_concurrent_streams": 200,
                            "idle_network_timeout": "60s",
                        }
                    },
                    "downstream_socket_config": {"prefer_gro": True},
                },
                "filter_chains": [
                    {
                        "transport_socket": {
                            "name": "envoy.transport_sockets.quic",
                            "typed_config": {
                                _TYPE: "type.googleapis.com/envoy.extensions.transport_sockets.quic.v3.QuicDownstreamTransport",
                                "downstream_tls_context": {
                                    "common_tls_context": {
                                        "alpn_protocols": ["h3"],
                                        "tls_certificate_sds_secret_configs": [_sds_config()],
                                    }
                                },
                            },
                        },
                        "filters": [
                            _connection_manager(settings, "tunnel_quic", "HTTP3", cluster_names)
                        ],
                    }
                ],
            }
        )
    if settings.http2:
        listeners.append(
            {
                "name": "tunnel_tcp",
                "address": {"socket_address": {"address": "0.0.0.0", "port_value": settings.port}},
                "filter_chains": [
                    {
                        "transport_socket": {
                            "name": "envoy.transport_sockets.tls",
                            "typed_config": {
                                _TYPE: "type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.DownstreamTlsContext",
                                "common_tls_context": {
                                    "alpn_protocols": ["h2"],
                                    "tls_params": {"tls_minimum_protocol_version": "TLSv1_3"},
                                    "tls_certificate_sds_secret_configs": [_sds_config()],
                                },
                            },
                        },
                        "filters": [
                            _connection_manager(settings, "tunnel_tcp", "HTTP2", cluster_names)
                        ],
                    }
                ],
            }
        )
    return {
        "node": {"id": "envoy-tunnel", "cluster": "envoy-tunnel"},
        "admin": {"address": {"socket_address": {"address": "127.0.0.1", "port_value": ADMIN_PORT}}},
        "static_resources": {"listeners": listeners, "clusters": clusters},
    }


def render_sds() -> dict:
    """Render the SDS resource pointing at the certificate files (hot reloaded)."""
    return {
        "resources": [
            {
                _TYPE: "type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.Secret",
                "name": "tunnel_cert",
                "tls_certificate": {
                    "certificate_chain": {"filename": CERT_FILE},
                    "private_key": {"filename": KEY_FILE},
                    "watched_directory": {"path": CERT_DIR},
                },
            }
        ]
    }
