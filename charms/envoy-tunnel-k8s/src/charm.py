#!/usr/bin/env python3

# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""A Juju charm running an Envoy HTTP/2 and HTTP/3 CONNECT tunnel gateway."""

import logging
from typing import Any, Dict, Optional, Tuple

import ops
import yaml
from charmlibs.interfaces.tls_certificates import (
    CertificateRequestAttributes,
    TLSCertificatesRequiresV4,
)
from charms.gateway_api_integrator.v0.gateway_route_l4 import (
    GATEWAY_ROUTE_TCP_RELATION_NAME,
    GATEWAY_ROUTE_UDP_RELATION_NAME,
    GatewayRouteL4Requirer,
    L4Protocol,
)
from ops.pebble import Layer

import envoy_config
from envoy_config import ConfigError, Settings

logger = logging.getLogger(__name__)

CONTAINER = "envoy"
SERVICE = "envoy"
CERTS_RELATION = "certificates"
LOG_LEVELS = ("trace", "debug", "info", "warning", "error", "critical", "off")
# The X.509 common name is limited to 64 characters.
MAX_CN_LENGTH = 64


class EnvoyTunnelCharm(ops.CharmBase):
    """Charm running Envoy as an HTTP CONNECT tunnel gateway."""

    def __init__(self, *args):
        super().__init__(*args)
        self.tls = TLSCertificatesRequiresV4(
            self,
            relationship_name=CERTS_RELATION,
            certificate_requests=[self._certificate_request],
        )

        self.gateway_route_tcp = GatewayRouteL4Requirer(
            self, GATEWAY_ROUTE_TCP_RELATION_NAME, L4Protocol.TCP
        )
        self.gateway_route_udp = GatewayRouteL4Requirer(
            self, GATEWAY_ROUTE_UDP_RELATION_NAME, L4Protocol.UDP
        )

        for event in (
            self.on.config_changed,
            self.on.start,
            self.on.upgrade_charm,
            self.on.update_status,
            self.on.envoy_pebble_ready,
            self.on.secret_changed,
            self.on[CERTS_RELATION].relation_changed,
            self.on[CERTS_RELATION].relation_broken,
            self.on[GATEWAY_ROUTE_TCP_RELATION_NAME].relation_joined,
            self.on[GATEWAY_ROUTE_UDP_RELATION_NAME].relation_joined,
            self.tls.on.certificate_available,
        ):
            self.framework.observe(event, self._reconcile)
        self.framework.observe(self.on.collect_unit_status, self._on_collect_status)

    @property
    def _sans(self) -> list:
        configured = [s.strip() for s in str(self.config.get("sans-dns", "")).split(",")]
        sans = [s for s in configured if s]
        return sans or [f"{self.app.name}.{self.model.name}.svc.cluster.local"]

    @property
    def _certificate_request(self) -> CertificateRequestAttributes:
        sans = self._sans
        common_name = sans[0] if len(sans[0]) <= MAX_CN_LENGTH else None
        return CertificateRequestAttributes(common_name=common_name, sans_dns=frozenset(sans))

    @property
    def _log_level(self) -> str:
        level = str(self.config.get("log-level", "info")).lower()
        return level if level in LOG_LEVELS else "info"

    def _settings(self) -> Settings:
        return envoy_config.parse_settings(dict(self.config))

    def _tls_secret_content(self) -> Optional[dict]:
        secret_id = self.config.get("tls-secret")
        if not secret_id:
            return None
        try:
            secret = self.model.get_secret(id=str(secret_id))
            return secret.get_content(refresh=True)
        except (ops.SecretNotFoundError, ops.ModelError) as e:
            raise ConfigError(f"cannot read tls-secret: {e}") from e

    def _certificate(self) -> Optional[Tuple[str, str]]:
        """Return the (certificate chain, private key) PEMs, or None if not available."""
        content = self._tls_secret_content()
        if content is not None:
            if "certificate" not in content or "private-key" not in content:
                raise ConfigError("tls-secret must have 'certificate' and 'private-key' keys")
            return content["certificate"], content["private-key"]
        if not self.model.get_relation(CERTS_RELATION):
            return None
        certs, key = self.tls.get_assigned_certificates()
        if not certs or key is None:
            return None
        provider_cert = certs[0]
        leaf = str(provider_cert.certificate)
        chain = [leaf] + [str(c) for c in provider_cert.chain if str(c) != leaf]
        return "\n".join(chain), str(key)

    def _reconcile(self, _event: ops.EventBase):
        """Push the certificate and Envoy configuration, then (re)start Envoy."""
        container = self.unit.get_container(CONTAINER)
        try:
            settings = self._settings()
        except ConfigError as e:
            logger.warning("Not reconciling: %s", e)
            return
        self._publish_gateway_requests(settings)
        if not container.can_connect():
            return
        try:
            certificate = self._certificate()
        except ValueError as e:
            logger.warning("Not reconciling: %s", e)
            return
        if certificate is None:
            return

        cert_pem, key_pem = certificate
        container.push(envoy_config.CERT_FILE, cert_pem, make_dirs=True, permissions=0o644)
        container.push(envoy_config.KEY_FILE, key_pem, make_dirs=True, permissions=0o600)
        container.push(envoy_config.SDS_FILE, yaml.safe_dump(envoy_config.render_sds()))
        config_changed = self._push_if_changed(
            container,
            envoy_config.CONFIG_FILE,
            yaml.safe_dump(envoy_config.render_envoy_config(settings), sort_keys=False),
        )

        container.add_layer(SERVICE, self._pebble_layer(), combine=True)
        container.replan()
        if config_changed and container.get_service(SERVICE).is_running():
            # Listeners and routes are static, so a new configuration needs a restart.
            container.restart(SERVICE)

        self.unit.set_ports(*self._ports(settings))

    def _publish_gateway_requests(self, settings: Settings):
        """Ask a related gateway-api-integrator for the tunnel port, one request per protocol."""
        if settings.http2:
            self.gateway_route_tcp.publish_requirer_data(port=settings.port)
        if settings.http3:
            self.gateway_route_udp.publish_requirer_data(port=settings.port)

    @staticmethod
    def _push_if_changed(container: ops.Container, path: str, content: str) -> bool:
        try:
            if container.pull(path).read() == content:
                return False
        except (ops.pebble.PathError, ops.pebble.APIError):
            pass
        container.push(path, content, make_dirs=True)
        return True

    @staticmethod
    def _ports(settings: Settings) -> list:
        ports = []
        if settings.http3:
            ports.append(ops.Port("udp", settings.port))
        if settings.http2:
            ports.append(ops.Port("tcp", settings.port))
        return ports

    def _pebble_layer(self) -> Layer:
        command = (
            f"envoy -c {envoy_config.CONFIG_FILE} --log-level {self._log_level} "
            "--disable-hot-restart"
        )
        check = {
            "override": "replace",
            "period": "10s",
            "timeout": "3s",
            "threshold": 3,
            "http": {"url": f"http://127.0.0.1:{envoy_config.ADMIN_PORT}/ready"},
        }
        layer: Dict[str, Any] = {
            "summary": "Envoy tunnel gateway",
            "services": {
                SERVICE: {
                    "override": "replace",
                    "summary": "Envoy tunnel gateway",
                    "command": command,
                    "startup": "enabled",
                    "on-check-failure": {"liveness": "restart"},
                }
            },
            "checks": {
                "liveness": {**check, "level": "alive"},
                "readiness": {**check, "level": "ready"},
            },
        }
        return Layer(yaml.safe_dump(layer))

    def _on_collect_status(self, event: ops.CollectStatusEvent):
        try:
            self._settings()
            certificate = self._certificate()
        except (ConfigError, ValueError) as e:
            event.add_status(ops.BlockedStatus(f"Invalid configuration: {e}"[:120]))
            return
        container = self.unit.get_container(CONTAINER)
        if not container.can_connect():
            event.add_status(ops.WaitingStatus("Waiting for the envoy container"))
            return
        if certificate is None:
            if self.model.get_relation(CERTS_RELATION):
                event.add_status(ops.WaitingStatus("Waiting for the certificate to be issued"))
            else:
                event.add_status(
                    ops.BlockedStatus(f"Relate {CERTS_RELATION} or set the tls-secret option")
                )
            return
        try:
            running = container.get_service(SERVICE).is_running()
            checks = container.get_checks(level=ops.pebble.CheckLevel.READY)
        except (ops.ModelError, ops.pebble.Error):
            event.add_status(ops.WaitingStatus("Waiting for Envoy to start"))
            return
        if not running or any(c.status != ops.pebble.CheckStatus.UP for c in checks.values()):
            event.add_status(ops.WaitingStatus("Waiting for Envoy to become ready"))
            return
        if not self._settings().routes:
            event.add_status(ops.ActiveStatus("No routes configured: every tunnel is denied"))
            return
        event.add_status(ops.ActiveStatus())


if __name__ == "__main__":
    ops.main(EnvoyTunnelCharm)
