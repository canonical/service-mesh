# Envoy Tunnel Gateway

`envoy-tunnel-k8s` runs a standalone [Envoy](https://www.envoyproxy.io/) proxy that exposes **one port** for tunnelled TCP traffic:

- **HTTP/3** (QUIC) on UDP `port`
- **HTTP/2** over TLS 1.3 on TCP `port`

A client opens a single connection to the gateway and sends one `CONNECT` request per tunnelled connection. The client never names the destination. Envoy chooses the backend from request **header values**, using an ordered route table you configure, and rejects (403) everything that doesn't match.

The charm is protocol agnostic and has no built-in header names, backends or hostnames. Everything is configuration.

```
client ──(one QUIC or TLS connection)──► envoy-tunnel-k8s :4433
                                           │  CONNECT, headers
                                           ├─ match {x-service: db}  ──► db.example.svc:5432
                                           ├─ match {x-service: mqtt} ─► broker.example.svc:1883
                                           └─ anything else ───────────► 403
```

## Deploy

```shell
juju deploy envoy-tunnel-k8s --trust
juju integrate envoy-tunnel-k8s:certificates <tls-certificates provider>
```

The server certificate comes from either:

- the `certificates` relation (any `tls-certificates` provider; set `sans-dns` to the names clients dial), or
- the `tls-secret` option, a Juju user secret with the keys `certificate` (PEM chain) and `private-key`:

  ```shell
  juju add-secret tunnel-cert certificate#file=tls.crt private-key#file=tls.key
  juju grant-secret tunnel-cert envoy-tunnel-k8s
  juju config envoy-tunnel-k8s tls-secret=secret:<id>
  ```

Until a certificate is available the unit is `blocked` or `waiting`.

## Routes

`routes` is an ordered YAML list. The first matching route wins; no match means 403.

```shell
juju config envoy-tunnel-k8s routes='
- name: blocked-client
  match: {x-client: abc}
  action: deny
- name: database
  match: {x-service: db}
  backend: db.example.svc.cluster.local:5432
- name: broker
  match: {x-service: mqtt}
  backend: broker.example.svc.cluster.local:1883
'
```

- `match` is a map of header name to exact value; all listed headers must match. Header names are whatever your clients send, including pseudo-headers such as `:authority`.
- Use `backend: host:port` to tunnel, or `action: deny` to reject, e.g. for a per-client override placed before the general routes.

Changing options re-renders the Envoy configuration and restarts Envoy, which drops open tunnels. Certificate renewals are hot-reloaded.

## Options

| Option | Default | Purpose |
|---|---|---|
| `port` | `4433` | Port for both the UDP (HTTP/3) and TCP (HTTP/2) listeners |
| `http3`, `http2` | `true` | Enable each listener |
| `routes` | `[]` | Route table (see above) |
| `allowed-source-cidrs` | empty | Restrict who may connect; empty allows any source |
| `strip-headers` | empty | Request headers removed before forwarding (e.g. credentials used for routing) |
| `log-headers` | empty | Request headers added to the JSON access log as `hdr_<name>` |
| `sans-dns` | app Service name | DNS names requested via the `certificates` relation |
| `tls-secret` | unset | Juju secret holding the certificate, instead of the relation |
| `stream-idle-timeout` | `3600` | Seconds before an idle tunnel is closed |
| `log-level` | `info` | Envoy log level |

## Exposing the gateway

The charm creates the Juju application Service with the listener ports. To expose it on a Gateway API `Gateway`, integrate it with a charm that provides the `gateway-route-tcp` and `gateway-route-udp` interfaces, such as `gateway-api-integrator`. The charm then requests `port` on the Gateway for HTTP/2 (TCP) and for HTTP/3 (UDP):

```shell
juju integrate envoy-tunnel-k8s:gateway-route-tcp gateway-api-integrator:gateway-route-tcp
juju integrate envoy-tunnel-k8s:gateway-route-udp gateway-api-integrator:gateway-route-udp
```

TLS is not terminated at the Gateway: it forwards the TCP and UDP traffic as is. You can also use a `LoadBalancer` or your own `TCPRoute` and `UDPRoute` targeting the Service.

The client address seen by `allowed-source-cidrs` is only the real one when no proxy in front of the gateway hides it. Behind such a proxy, authenticate with a header (matched in `routes` and listed in `strip-headers`) instead.

## Access log

Envoy logs one JSON line per tunnel to stdout (`juju ssh --container envoy envoy-tunnel-k8s/0 pebble logs envoy`): listener, client address, route name, status, bytes and duration, plus any `log-headers`.

## Development

```shell
cd charms/envoy-tunnel-k8s
tox -e lint,static,unit
```
