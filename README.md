# Charmed Service Mesh

The Charmed Service Mesh project consists of a set of charms that provide a low-ops 
service mesh deployed and operated using Juju.

See the full documentation: https://canonical-service-mesh-documentation.readthedocs-hosted.com/latest/

## Structure

This section outlines the structure of this repository, and some key files.

### `charms/`

The charms that make up Charmed Service Mesh (Istio, Envoy, Kiali, Tailscale and supporting charms), one per subdirectory.

### `rocks/`

The OCI images (rocks) used by the charms.

### `canonical_service_mesh/`

A shared Python library used by the charms and their interface libraries.

### `tests/`

Cross-charm integration tests.

### `docs/`

The Charmed Service Mesh documentation, built with [Sphinx].

To view it in your browser, navigate to this directory and type `make run`.

### `.github/workflows/`

The GitHub Actions workflows for this repository, grouped by prefix:

- `charms-*`: pull request checks, quality gates, library updates, releases and promotions for the charms.
- `rocks-*`: building, updating and publishing the rocks.
- `package-*`: CI and releases for the `canonical_service_mesh` package.
- `tests-*`: integration test suites, run on pull requests and on a schedule.
- `docs-ci.yaml`: documentation build and checks.

<!--Links-->

[Sphinx]: https://www.sphinx-doc.org/
