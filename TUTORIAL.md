# Expose Bookinfo through Gateway API, with Envoy behind the scenes

## Introduction

The Gateway API is the Kubernetes-native successor to the Ingress API: applications describe *what* they need (`Gateway`, `HTTPRoute` resources) and a controller of your choice makes it happen.

Charmed Envoy supports two ways to use it:

* **Native**: deploy `envoy-ingress-k8s`, which manages the Gateway API resources for the Envoy control plane and provides an `ingress` endpoint directly.
* **Gateway API**: deploy [`gateway-api-integrator`](https://charmhub.io/gateway-api-integrator), which creates the `Gateway` resource for *any* Gateway API controller, and route to it with [`ingress-configurator`](https://charmhub.io/ingress-configurator), a translation layer between the `ingress` and `gateway-route` interfaces.

This tutorial walks through the second approach: we expose the [Bookinfo](https://istio.io/latest/docs/examples/bookinfo/) sample application via `gateway-api-integrator` and `ingress-configurator`, while the Envoy Gateway control plane (`envoy-controller-k8s`) reconciles the resulting resources behind the scenes.

This combination is useful when you want the standard `ingress` relation interface for your workloads, but Envoy as the data plane.

```{note}
For a simpler setup where the Envoy charm manages the Gateway API resources natively, deploy `envoy-ingress-k8s` instead. Do not mix the two approaches in the same cluster for the same application.
```

### Architecture

```{mermaid}
flowchart LR
    subgraph Mesh["model: envoy-system"]
        EC["envoy-controller-k8s<br/>Envoy Gateway control plane"]
        DP["Envoy proxy data plane<br/>(created by the controller)"]
    end

    subgraph App["model: bookinfo"]
        subgraph GAI["gateway-api-integrator"]
            GW["K8s: Gateway"]
        end
        subgraph IC["ingress-configurator"]
            HR["K8s: HTTPRoute"]
        end
        subgraph Workload["bookinfo-productpage"]
            WS["K8s: Service"]
        end
    end

    GW --> HR
    HR --> WS
    EC -- "GatewayClass 'envoy'" --> GW
    DP --> WS
    Workload -- "ingress relation" --> IC
    IC -- "gateway-route relation" --> GAI
```

Traffic flows: client → Envoy proxy (data plane) → `Gateway` → `HTTPRoute` → the Bookinfo productpage `Service`.

* `gateway-api-integrator` creates the `Gateway`; with `enforce-https=false` and no `external-hostname` configured, it exposes a plain HTTP listener reachable directly by IP.
* `ingress-configurator` receives the `ingress` request from the workload and translates it into `HTTPRoute` resources attached to that `Gateway`.
* `envoy-controller-k8s` deploys the Envoy Gateway control plane, the Gateway API CRDs, and the shared `GatewayClass` named `envoy`. It accepts the `Gateway` and spins up the Envoy proxy data plane that actually serves the traffic.

## Prerequisites

This tutorial assumes you have a [Juju](https://juju.is) controller bootstrapped on a Kubernetes cloud (MicroK8s or Canonical K8s) that is ready to use, on a 4 CPU, 8 GB node or better, with at least 40 GB disk space. It also assumes basic knowledge of Juju.

You will need `kubectl` configured with admin access to the cluster.

## Step 1: deploy the Envoy Gateway control plane

The Envoy control plane manages cluster-wide resources (`CustomResourceDefinition`s and a `GatewayClass`), so we deploy it in its own model:

```bash
juju add-model envoy-system
juju deploy envoy-controller-k8s --trust --channel edge
```

```{note}
`envoy-controller-k8s` is a charm from this repository, published to Charmhub's `edge` channel. `--trust` is required because the charm creates cluster-scoped Gateway API CRDs and the shared `GatewayClass`.
```

Wait for the charm to settle, then check that the shared `GatewayClass` has been created and accepted by the controller:

```bash
kubectl get gatewayclass envoy -o jsonpath='{.status.conditions[?(@.type=="Accepted")].status}'
```

The output should be:

```console
True
```

## Step 2: deploy the Bookinfo application

Create a model for the application:

```bash
juju add-model bookinfo
```

Bookinfo consists of a product page that calls details, reviews, and ratings services. We deploy each microservice as a charm:

```bash
juju deploy bookinfo-productpage-k8s --channel stable
juju deploy bookinfo-details-k8s --channel stable
juju deploy bookinfo-reviews-k8s --channel stable
juju deploy bookinfo-ratings-k8s --channel stable
```

Then wire the backend relations:

```bash
juju integrate bookinfo-productpage-k8s:details bookinfo-details-k8s
juju integrate bookinfo-productpage-k8s:reviews bookinfo-reviews-k8s
juju integrate bookinfo-reviews-k8s:ratings bookinfo-ratings-k8s
```

## Step 3: deploy and configure Gateway API

Deploy `gateway-api-integrator` in the same model as the application:

```bash
juju deploy gateway-api-integrator --trust --channel 1/edge
```

```{note}
`--trust` is required because the charm creates `Gateway` and `HTTPRoute` resources in Kubernetes.
```

Configure it to use the `GatewayClass` owned by the Envoy controller. We disable HTTPS enforcement so the charm serves plain HTTP and requires neither a TLS certificate nor an `external-hostname` — the gateway is then reachable directly by its IP address:

```bash
juju config gateway-api-integrator gateway-class=envoy enforce-https=false
```

```{note}
For a production deployment, keep `enforce-https=true`, configure `external-hostname`, and integrate a TLS provider (for example `self-signed-certificates`) over the `certificates` relation. This tutorial keeps things simple and uses plain HTTP over IP addresses.
```

## Step 4: deploy and configure Ingress Configurator

`ingress-configurator` translates the workload's `ingress` request into Gateway API resources:

```bash
juju deploy ingress-configurator --trust
```

No hostname configuration is needed: with no `hostname` set, `ingress-configurator` creates a hostname-less `HTTPRoute` attached to the Gateway's hostname-less HTTP listener, which matches requests addressed directly to the gateway IP.

Then connect both sides:

```bash
juju integrate bookinfo-productpage-k8s:ingress ingress-configurator
juju integrate ingress-configurator:gateway-route gateway-api-integrator:gateway-route
```

The chain is now: Bookinfo → (`ingress`) → `ingress-configurator` → (`gateway-route`) → `gateway-api-integrator` → `Gateway` → (Gateway API) → Envoy.

## Step 5: verify

Check that everything is up:

```bash
juju status --relations
```

Verify the `Gateway` was created and its listeners have addresses:

```bash
kubectl get gateway -n bookinfo
```

Verify `ingress-configurator` created `HTTPRoute` resources attached to it:

```bash
kubectl get httproute -n bookinfo
```

Finally, check that the Envoy proxy data plane was spun up in the `envoy-system` model:

```bash
kubectl get deployments -n envoy-system
```

You should see the `envoy-gateway` controller pod and an Envoy proxy deployment serving the Gateway.

## Step 6: access the application

Fetch the gateway address — the load balancer IP of the Envoy proxy service:

```bash
kubectl get gateway -n bookinfo -o jsonpath='{.items[0].status.addresses[0].value}'
```

Or ask `gateway-api-integrator` directly:

```bash
juju run gateway-api-integrator/0 get-proxied-endpoints
```

The workload charm also learns its external URL over the `ingress` relation:

```bash
juju run bookinfo-productpage-k8s/0 get-url
```

Then access the application by IP — no DNS entries or `/etc/hosts` changes needed:

```bash
curl http://<GATEWAY_ADDRESS>/
```

You should see the Bookinfo product page HTML.

## Cleanup

Remove the models created in this tutorial:

```bash
juju destroy-model bookinfo
juju destroy-model envoy-system
```

## Next steps

* Explore the routing options exposed by `ingress-configurator` (`paths`, `additional-hostnames`) and `gateway-api-integrator` (`hsts-max-age`).
* Try the native approach with `envoy-ingress-k8s` for comparison.
* Learn more about the [Gateway API](https://gateway-api.sigs.k8s.io/) and [Envoy Gateway](https://gateway.envoyproxy.io/).