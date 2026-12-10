# rabbitmq-crd-chart

Helm chart for the RabbitMQ CRDs. Installs the RabbitMQ Cluster Operator CRD (`rabbitmqclusters.rabbitmq.com`).

CRDs live in `templates/crd/`, so they are installed on `helm install`, are idempotent on re-install, and are never deleted on `helm uninstall`.

## Usage

```bash
helm install crds oci://ghcr.io/vshn/rabbitmq-crd-chart/rabbitmq-crd --version 0.0.1
```

## CRD updates

`Chart.yaml` pins the RabbitMQ Cluster Operator tag in `appVersion`, which has a Renovate comment so Renovate updates it to the latest release. On a pull request, the `Refresh CRD` workflow regenerates `templates/crd/rabbitmqclusters.rabbitmq.com.yaml` from that tag and commits it into the same PR.

The refresh is textual: the generated CRD is identical to the upstream manifest except for the added `helm.sh/resource-policy: keep` annotation. The script prints the upstream-to-generated diff, so the pipeline output shows that only that annotation was added. When the committed CRD changes, it also prints the committed-to-generated diff.

Run `python3 scripts/refresh-crd.py` locally to refresh the CRD, and `python3 scripts/refresh-crd.py --check` to verify that the committed CRD exactly matches `appVersion`. Both need only Python 3 and its standard library, plus network access to fetch the upstream manifest.

## Release

Tag `v<version>` to publish the chart to GHCR. The chart version is derived from the tag.
