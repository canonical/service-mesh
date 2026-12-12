# Charmed Istio ambient

A service mesh manages communication between microservices, offering traffic control, security, and observability without changing application code. However, it can be complex to operate.

Charmed Service Mesh uses Juju to automate and simplify service mesh setup and management. By leveraging charms and relations, it streamlines tasks like authorization, on-boarding Kubernetes apps, and traffic routing, making service mesh technology more accessible and reducing operational overhead.

For Platform Engineers and DevOps teams, Charmed Service Mesh provides a turn-key, out-of-the-box solution for improved microservice communication, security, and observability.

Charmed Istio ambient is an opinionated deployment of Istio's [Ambient Mode](https://istio.io/latest/docs/ambient/overview/) using [Juju](http://juju.is/). It gives you mutual TLS, fine-grained authorization, and traffic observability across your microservices without modifying your applications.

```{toctree}
:hidden:
:maxdepth: 2

Tutorial <tutorial/index>
How-to guides <how-to/index>
Explanation <explanation/index>
Reference <reference/index>
```

## In this section

````{grid} 1 1 2 2

  ```{grid-item-card} Tutorial
      :link: tutorial/index
      :link-type: doc
  **Get started** - a hands-on introduction to Charmed Istio ambient.
  ```

  ```{grid-item-card} How-to guides
      :link: how-to/index
      :link-type: doc
  **Step-by-step guides** - learn key operations and customization.
  ```

````

````{grid} 1 1 2 2

   ```{grid-item-card} Explanation
      :link: explanation/index
      :link-type: doc

   **Discussion and clarification** of key topics and concepts
   ```

   ```{grid-item-card} Reference
      :link: reference/index
      :link-type: doc

      **Technical information** - specifications, APIs, architecture
   ```
````

## Project and community

The Charmed Service Mesh is a member of the Canonical family. It's an open source project
that warmly welcomes community projects, contributions, suggestions, fixes
and constructive feedback.

* [Join the Discourse community forum](https://discourse.charmhub.io/c/charm/)
* [Join the Matrix community chat](https://matrix.to/#/#cos:ubuntu.com)
* [Contribute on GitHub](https://github.com/canonical/service-mesh)

* [Code of conduct](https://ubuntu.com/community/ethos/code-of-conduct)
* [Canonical contributor license agreement](https://canonical.com/legal/contributors)
