# ConnecTool

ConnecTool is a provider-neutral control contract for distributing AI tools
through OIDC, ToolHive MCP workloads, and cross-platform plugin marketplaces.
It turns the full chain into reviewable, values-controlled Kubernetes resources
without embedding one organization's endpoints, policies, identities, or registry.

Set `toolhive.tenantDiscovery.enabled=true` to deploy the tenant-aware catalog
gateway. It preserves the public OAuth bearer as the tenant authority, discovers
provider revisions from tenant-core, and hot-routes stable and tenant-prefixed
MCP tools without updating a static VirtualMCPServer workload list.

`tenant-core` names a configured interface role, not a requirement to use a
shared tenant-api process. Bind it to an independently owned Catalog runtime
with the adopter's identity and publication authority. The current gateway
also retains core-tool compatibility forwarding; see its exact behavior in
[the architecture boundary](docs/architecture.md#tenant-aware-hot-discovery).
Do not add or republish shared-core tools to repair a Catalog discovery gap.

## Install

```sh
helm install connectool \
  oci://ghcr.io/pillars-infra/charts/connectool \
  --version 0.6.17 \
  --namespace connectool \
  --create-namespace \
  --values my-values.yaml
```

Start with [`charts/connectool/examples/example-values.yaml`](charts/connectool/examples/example-values.yaml).

## What it standardizes

- public PKCE client contracts for an OIDC provider;
- ToolHive Registry sources and optional registry-server release settings;
- MCP groups, OIDC configuration, virtual MCP aggregation, and authorization;
- portable marketplace metadata, MCP ownership, and reusable skill-only plugins;
- release-state contracts for ChatGPT/Codex, Claude/Cowork, Cursor, WorkBuddy,
  Coze and other MCP-capable clients;
- validation that each publication has exactly one MCP-owning plugin.

ConnecTool stores no OAuth tokens or identity-provider secrets and installs no
desktop plugins. See [the architecture boundary](docs/architecture.md).

The platform matrix distinguishes self-service installation, official vendor
review, OAuth registration gates, and channels that are unavailable. Rendering
a channel never claims that a third-party directory has approved it.

For memory-backed vMCP replicas behind load-balancing gateways, ConnecTool can
also deploy an optional stateless `Mcp-Session-Id` router. It preserves session
ownership across router replicas without Redis and prefers same-node upstreams.


## Artifact Hub source maintenance

The canonical public chart source is
`oci://ghcr.io/pillars-infra/charts/connectool`. Historical chart manifests are
mirrored from the union of their already-public release locations; versions and
chart bytes are retained, never rebuilt under an existing version. The legacy
registry addresses remain available for pinned installations.

The `Restore public Artifact Hub source` workflow validates the reviewed
`scripts/public-oci-backfill.json` plan and reads every source anonymously. A
maintainer dispatches it from `main` with that exact file's `sha256:` digest.
Use `mode=metadata` to establish the package first, set its visibility public,
then dispatch `mode=mirror` to copy the historical versions.
The workflow first publishes the repository metadata tag to associate the package
with this product repository. That metadata operation is mutable and separate
from the historical-version mirror; the workflow is not an atomic transaction.
It then checks all destination version digests before copying any chart, skips
identical versions, rejects conflicts and permission errors, and checks each
copied digest. Sources use an empty registry credential config.

A first publication requires checking the GHCR package visibility. The mirror
command refuses version writes until repository metadata is anonymously readable. Verify
anonymous tag/manifest/chart-layer and `helm pull` access before enabling or
changing the Artifact Hub source. Do not mark tracking or scanning healthy from
a successful workflow alone. OCI repository metadata is published at the
`artifacthub.io` tag with Artifact Hub's documented config/layer media types.
This workflow does not deploy products, access private platform registries,
rebuild chart versions or move application credentials.


The independent chart history uses Artifact Hub repository `pillars-connectool`.
The earlier platform-integrated `connectool` entry is a separate legacy history:
its `0.1.0` chart has different bytes and application metadata. Keep its original
repository identity and version set separate rather than overwriting a same-name
version while moving distribution endpoints.


## Separate HTTP chart histories

The reviewed HTTP publication keeps two complete, separately identified indexes:

- Independent product: `https://pillars-infra.github.io/connectool`, Artifact Hub
  repository `pillars-connectool`.
- Earlier platform-integrated history:
  `https://pillars-infra.github.io/connectool/legacy`, original Artifact Hub
  repository `connectool`.

These histories have different bytes for version `0.1.0`; they must never be
collapsed into one index or silently replace one another. The frozen plan in
`scripts/http-helm-history.json` binds both paths, repository identities and every
already-public archive digest. `Publish separate Helm HTTP histories` validates
all archive content, preserves prior index entries/digests and requires the exact
plan digest for dispatch from `main`. An existing repository ID cannot be
reassigned. No chart is repackaged under an old version.

The owner configures this public repository's Pages source as `gh-pages` `/` once
that branch exists. Publication requires no change to GHCR visibility policies.
Confirm actual anonymous HTTP index/archive access and isolated `helm pull`
before switching either Artifact Hub repository. A workflow writing `gh-pages`
is not by itself proof that Pages or Artifact Hub has processed the result.
