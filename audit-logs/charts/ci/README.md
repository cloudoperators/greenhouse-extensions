# Audit-logs kube-audit credential filter test

`test_kube_audit.py` runs the chart's `transform/kube_audit` credential filter in the
real collector image and checks that credential request/response bodies are removed
from kube-apiserver audit events while ordinary bodies and audit metadata are kept.

## Run it

Render the collector manifest and pass it to the test:

```sh
helm dependency build .
helm template audit-logs . \
    -f ci/test-values.yaml \
    --api-versions monitoring.coreos.com/v1 \
    --set 'auditLogs.logsCollector.selflogging.include={/var/log/pods/*/*/*.log}' \
  | yq -o=json 'select(.kind == "OpenTelemetryCollector")' > /tmp/otelcol.json

python3 ci/test_kube_audit.py /tmp/otelcol.json /tmp/kube-audit-work
```

Requires Docker, Helm and yq v4. The collector image is read from the rendered
manifest's `.spec.image`, so the test always runs against the image the chart ships;
no image is hardcoded. The container runs with `--cap-drop ALL`, no network beyond a
localhost metrics port, and mounts only a temporary work directory read-only.

## What it checks

The test feeds 33 synthetic audit events (the 27 of
[sapcc/helm-charts#13008](https://github.com/sapcc/helm-charts/pull/13008)'s shipper
suite plus runtime extras) through `file_log/kube_audit` →
`transform/kube_audit` → `routing/credential_body_removed`, and asserts for each:

- **No credential appears** in the collector output.
- **Credential bodies are removed and marked** `sap.cc.audit.credential_body_removed`:
  for Secrets, InternalSecrets and BMCSecrets the response and the request (except a
  delete's `DeleteOptions`); for TokenReviews both bodies; for the `token`,
  `adminkubeconfig` and `viewerkubeconfig` subresources the response.
- **No-credential bodies are kept** (unmarked): a delete's `DeleteOptions`, and the
  request of a token or kubeconfig request.
- **`patch.webhook.admission.k8s.io/*` and `mutation.webhook.admission.k8s.io/*`
  annotations are removed**, without setting the marker on ordinary objects.
- **Kept bodies are flattened** to `requestObject_string` / `responseObject_string`
  with `.data` removed, matching the chart's post-processing since
  [#2166](https://github.com/cloudoperators/greenhouse-extensions/pull/2166).
- **The credential-removal counter** behind the `KubeAuditCredentialBodyRemoved` alert
  (`otelcol_exporter_sent_log_records_total{exporter="debug/credential_body_removed"}`)
  equals the number of marked events.
- **The collector logs no warning or error.** An OTTL statement that fails on some
  body is only logged (`failed to execute statement`) and the event still passes, so
  the event checks alone miss it. For example, without the `IsMap` guard the
  `delete_key(..., "data")` statements fail on a JSON-patch array body
  (`unable to resolve an integer index in slice`), which the `rbac-json-patch`
  fixture triggers.

It exits non-zero and lists the failures if any check fails.

# Audit-logs voight audit entry test

`test_voight_audit.py` runs the chart's `file_log/containerd` receiver and the
`logs/containerd` processors in the real collector image on synthetic pod logs, and
checks that only voight's audit entries leave the pipeline.

voight (a malware scanning proxy for container images) writes one JSON audit entry per
scan verdict, marked `"audit":"OCIImageScan"` (container `voight`) or
`"audit":"RepoFileScan"` (container `worker` of `voight-files`), next to its
operational log lines.

## Run it

Render the collector manifest as above, then:

```sh
python3 ci/test_voight_audit.py /tmp/otelcol.json /tmp/voight-audit-work
```

Same requirements as the kube-audit test. The synthetic logs are mounted read-only at
`/var/log/pods`, so the chart's own include globs decide which files are read.
`k8s_attributes`, `attributes/cluster` and `batch` are left out: the first two need a
cluster, and the container operator already sets `k8s.namespace.name` and
`k8s.container.name` from the log path.

## What it checks

15 synthetic log lines in containerd format, one audit entry split into partial
chunks as containerd writes long lines:

- **Audit entries are kept and tagged** `sap.cc.audit.source=voight`, body unchanged,
  for both markers, including an `Error` verdict.
- **voight operational lines are dropped**, including ones that mention "audit" in the
  message, have a key starting with `audit`, have a non-string `audit` field, or are
  plain text.
- **Other containers in the `voight` namespace are not read** (meles, the files
  `promoter`).
- **Other sources in the shared pipeline are unchanged**: keystone lines, including one
  mentioning voight, are kept with `sap.cc.audit.source=keystone-api`.
- **Receiver and exporter counters** match, and **the collector logs no warning or error**.

It exits non-zero and lists the failures if any check fails.
