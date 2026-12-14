#!/usr/bin/env python3
"""Run the rendered file_log/containerd receiver and the logs/containerd processors of
the audit-logs chart in the collector image, on synthetic pod logs, and check that
only voight's audit entries leave the pipeline.

voight (a malware scanning proxy) writes one JSON audit entry per scan verdict,
marked "audit":"OCIImageScan" (container voight) or "audit":"RepoFileScan" (container
worker of voight-files), next to its operational log lines. The chart reads those two
containers, drops every voight line that is not an audit entry (filter/voight_drop) and
tags the rest with sap.cc.audit.source=voight (transform/voight_attributes).

The input is the rendered OpenTelemetryCollector manifest (JSON): the collector image
is read from .spec.image and the receiver and processors from .spec.config, so the
test always runs against what the chart ships. The synthetic logs are mounted at
/var/log/pods, so the chart's own include globs decide which files are read. Render it
with:

    helm template audit-logs . -f ci/test-values.yaml \\
        --api-versions monitoring.coreos.com/v1 \\
        --set 'auditLogs.logsCollector.selflogging.include={/var/log/pods/*/*/*.log}' \\
        | yq -o=json 'select(.kind == "OpenTelemetryCollector")' > otelcol.json

k8s_attributes needs the Kubernetes API and is left out; the container operator of the
receiver already sets k8s.namespace.name, k8s.pod.name and k8s.container.name from the
log path, and those are the only attributes the voight processors read.

Usage: test_voight_audit.py <rendered OpenTelemetryCollector as JSON> <work dir>
"""

import copy
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


STAMP = "2026-01-01T12:00:00.000000000Z"
SOURCE = "sap.cc.audit.source"
# Processors that need the cluster (Kubernetes API, node env) or only batch.
SKIP_PROCESSORS = {"k8s_attributes", "attributes/cluster", "batch"}
UID = "00000000-0000-0000-0000-000000000000"


def image_entry(case):
    return {"level": "info", "ts": "2026-01-01T12:00:00Z", "msg": "audit of an image scan",
            "audit": "OCIImageScan", "case": case,
            "digest": "sha256:" + "a" * 64, "repository": "library/synthetic", "verdict": "Clean",
            "scanner": "meles", "signatureVersion": "27500"}


def file_entry(case):
    return {"level": "info", "ts": "2026-01-01T12:00:00Z", "logger": "worker", "msg": "audit of a Repo File scan",
            "audit": "RepoFileScan", "case": case, "paths": ["/repo/synthetic.tgz"],
            "sha256": "b" * 64, "verdict": "Clean", "scannerVersion": "ClamAV 1.4.3/27500", "reusedResult": False}


def operational(case, **extra):
    return {"level": "info", "ts": "2026-01-01T12:00:00Z", "msg": "reconciled", "case": case, **extra}


def fixtures():
    """(namespace, pod, container, lines, kept source or None) per case. A line is a
    JSON dict or a raw string; a case is kept when its record must reach the exporter."""
    cases = []

    def add(case, ns, pod, container, line, source):
        cases.append({"case": case, "ns": ns, "pod": pod, "container": container, "line": line, "source": source})

    proxy = ("voight", "voight-5d8c9b7f6-x2k4p", "voight")
    files = ("voight", "voight-files-0", "worker")
    # --- kept: audit entries ---
    add("image-audit", *proxy, image_entry("image-audit"), "voight")
    add("image-audit-error", *proxy, {**image_entry("image-audit-error"), "level": "error", "verdict": "Error",
                                     "scannerMessage": "clamd: connection refused"}, "voight")
    add("file-audit", *files, file_entry("file-audit"), "voight")
    add("file-audit-reused", *files, {**file_entry("file-audit-reused"), "reusedResult": True}, "voight")
    # --- dropped: voight operational lines ---
    add("proxy-operational", *proxy, operational("proxy-operational"), None)
    add("proxy-error", *proxy, operational("proxy-error", level="error", msg="scan attempt failed",
                                           error="upstream timeout"), None)
    add("proxy-mentions-audit", *proxy, operational("proxy-mentions-audit", msg="wrote audit entry"), None)
    add("proxy-audit-prefix-key", *proxy, operational("proxy-audit-prefix-key", auditID="x"), None)
    add("proxy-audit-not-string", *proxy, operational("proxy-audit-not-string", audit=True), None)
    add("proxy-plain-text", *proxy, "I1201 12:00:00.000000 1 main.go:42] starting proxy-plain-text", None)
    add("files-operational", *files, operational("files-operational", msg="cycle done"), None)
    # --- not read: same namespace, containers outside the include globs ---
    add("meles-proxy", "voight", "voight-meles-clamd-6b7c8d9e5-q7r8s", "proxy",
        image_entry("meles-proxy"), None)
    add("files-promoter", "voight", "voight-files-0", "promoter", file_entry("files-promoter"), None)
    # --- control: another source in the same pipeline keeps its records and tag ---
    add("keystone-control", "monsoon3", "keystone-api-7d9f8b6c4-abcde", "keystone-api",
        "2026-01-01 12:00:00.000 1 INFO keystone.common.wsgi [-] GET /v3/auth/tokens keystone-control", "keystone-api")
    add("keystone-mentions-voight", "monsoon3", "keystone-api-7d9f8b6c4-abcde", "keystone-api",
        "2026-01-01 12:00:00.000 1 INFO keystone.common.wsgi [-] voight operational keystone-mentions-voight",
        "keystone-api")
    return cases


def body_of(case):
    line = case["line"]
    return line if isinstance(line, str) else json.dumps(line, separators=(",", ":"))


def write_logs(root, cases):
    """containerd (CRI) log files under root/<ns>_<pod>_<uid>/<container>/0.log. One audit
    entry is written as two partial (P) chunks plus a final (F) one, as containerd does for
    long lines, so the receiver must rebuild it."""
    files = {}
    for c in cases:
        path = root / f"{c['ns']}_{c['pod']}_{UID}" / c["container"] / "0.log"
        body = body_of(c)
        stream = "stdout" if c["case"].startswith("keystone") else "stderr"
        if c["case"] == "file-audit-reused":
            third = len(body) // 3
            chunks = [("P", body[:third]), ("P", body[third:2 * third]), ("F", body[2 * third:])]
        else:
            chunks = [("F", body)]
        files.setdefault(path, []).extend(f"{STAMP} {stream} {tag} {chunk}\n" for tag, chunk in chunks)
    for path, lines in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(lines))
        path.chmod(0o644)
        for d in (path.parent, path.parent.parent):
            d.chmod(0o755)
    return files


def read_by_receiver(include, ns, pod, container):
    """Whether one of the chart's include globs matches the file of this pod/container."""
    path = f"/var/log/pods/{ns}_{pod}_{UID}/{container}/0.log"
    for glob in include:
        pattern = "^" + re.escape(glob).replace(r"\*", "[^/]*") + "$"
        if re.match(pattern, path):
            return True
    return False


def build_config(config):
    cfg = copy.deepcopy(config)
    receiver = copy.deepcopy(cfg["receivers"]["file_log/containerd"])
    receiver["start_at"] = "beginning"
    chain = cfg["service"]["pipelines"]["logs/containerd"]["processors"]
    processors = [p for p in chain if p not in SKIP_PROCESSORS]
    return processors, {
        "receivers": {"file_log/containerd": receiver},
        "processors": {p: cfg["processors"][p] for p in processors},
        "exporters": {"debug/out": {"verbosity": "detailed", "use_internal_logger": False}},
        "service": {
            "telemetry": {
                "logs": {"level": "warn", "output_paths": ["stderr"], "error_output_paths": ["stderr"]},
                "metrics": {"level": "detailed", "readers": [{"pull": {"exporter": {"prometheus": {
                    "host": "0.0.0.0", "port": 8888, "without_type_suffix": False}}}}]},
            },
            "pipelines": {"logs/containerd": {"receivers": ["file_log/containerd"], "processors": processors,
                                              "exporters": ["debug/out"]}},
        },
    }


ATTR = re.compile(r"^\s+-> (\S+?): (Str|Bool|Int|Double|Map|Slice|Bytes|Empty)\((.*)\)$")
BODY = re.compile(r"^Body: (?:Str|Map)\((.*)\)$")


def parse_debug(text):
    """LogRecords from the debug exporter's detailed output: body plus the resource and
    log attributes, in one dict per record."""
    records, resource, current = [], {}, None
    for line in text.splitlines():
        if line.startswith("ResourceLog #"):
            resource, current = {}, None
            continue
        if line.startswith("LogRecord #"):
            current = dict(resource)
            records.append(current)
            continue
        m = BODY.match(line)
        if m and current is not None:
            current["body"] = m.group(1)
            continue
        m = ATTR.match(line)
        if not m:
            continue
        key, _, raw = m.groups()
        (current if current is not None else resource)[key] = raw
    return records


def metric(text, name, **labels):
    total, found = 0.0, False
    for line in text.splitlines():
        if not line.startswith(name + "{"):
            continue
        if all(f'{k}="{v}"' in line for k, v in labels.items()):
            total += float(line.rsplit(" ", 1)[1])
            found = True
    return total if found else None


def case_of(record):
    m = re.search(r'"case":"([^"]+)"', record.get("body", "")) or re.search(r"(\S+)$", record.get("body", ""))
    return m.group(1) if m else None


def main():
    rendered, work = sys.argv[1], Path(sys.argv[2]).resolve()
    manifest = json.loads(Path(rendered).read_text())
    image = manifest["spec"]["image"]
    config = manifest["spec"]["config"]
    include = config["receivers"]["file_log/containerd"]["include"]
    work.mkdir(parents=True, exist_ok=True)
    work.chmod(0o755)
    pods = work / "pods"
    pods.mkdir(exist_ok=True)
    pods.chmod(0o755)
    cases = fixtures()
    write_logs(pods, cases)
    processors, test_config = build_config(config)
    (work / "config.yaml").write_text(json.dumps(test_config, indent=1))
    (work / "config.yaml").chmod(0o644)
    read = [c for c in cases if read_by_receiver(include, c["ns"], c["pod"], c["container"])]
    kept = [c for c in cases if c["source"] is not None]
    print(f"collector image: {image}")
    print(f"processors: {', '.join(processors)}")
    name = f"voight-audit-test-{int(time.time())}"
    subprocess.run(["docker", "run", "-d", "--name", name, "--platform", "linux/amd64", "--cap-drop", "ALL",
                    "-p", "127.0.0.1:18889:8888", "-v", f"{pods}:/var/log/pods:ro",
                    "-v", f"{work / 'config.yaml'}:/review/config.yaml:ro", image,
                    "--config=/review/config.yaml"], check=True, capture_output=True)
    metrics = ""
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            time.sleep(2)
            try:
                metrics = urllib.request.urlopen("http://127.0.0.1:18889/metrics", timeout=5).read().decode()
            except OSError:
                continue
            accepted = metric(metrics, "otelcol_receiver_accepted_log_records_total", receiver="file_log/containerd")
            if accepted is not None and accepted >= len(read):
                time.sleep(3)
                metrics = urllib.request.urlopen("http://127.0.0.1:18889/metrics", timeout=5).read().decode()
                break
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    (work / "stdout.txt").write_text(logs.stdout)
    (work / "stderr.txt").write_text(logs.stderr)
    (work / "metrics.txt").write_text(metrics)

    failures = []
    expected_read = {c["case"] for c in cases if c["case"] not in ("meles-proxy", "files-promoter")}
    if {c["case"] for c in read} != expected_read:
        failures.append(f"include globs read {sorted(c['case'] for c in read)}, expected {sorted(expected_read)}")
    records = parse_debug(logs.stdout)
    by_case = {}
    for r in records:
        by_case.setdefault(case_of(r), []).append(r)
    for c in cases:
        got = by_case.get(c["case"], [])
        if c["source"] is None:
            if got:
                failures.append(f"{c['case']}: expected dropped or not read, got {len(got)} record(s)")
            continue
        if len(got) != 1:
            failures.append(f"{c['case']}: expected 1 record, got {len(got)}")
            continue
        r = got[0]
        if r.get(SOURCE) != c["source"]:
            failures.append(f"{c['case']}: {SOURCE} = {r.get(SOURCE)!r}, expected {c['source']!r}")
        if r.get("body") != body_of(c):
            failures.append(f"{c['case']}: body changed: {r.get('body', '')[:120]}")
        for key, want in (("k8s.namespace.name", c["ns"]), ("k8s.container.name", c["container"])):
            if r.get(key) != want:
                failures.append(f"{c['case']}: {key} = {r.get(key)!r}, expected {want!r}")
    unknown = [k for k in by_case if k not in {c["case"] for c in cases}]
    if unknown:
        failures.append(f"unexpected records: {unknown}")

    accepted = metric(metrics, "otelcol_receiver_accepted_log_records_total", receiver="file_log/containerd")
    sent = metric(metrics, "otelcol_exporter_sent_log_records_total", exporter="debug/out")
    if accepted != len(read):
        failures.append(f"receiver accepted {accepted}, expected {len(read)}")
    if sent != len(kept):
        failures.append(f"exporter sent {sent}, expected {len(kept)}")
    warns = [l for l in logs.stderr.splitlines() if "warn" in l.lower() or "error" in l.lower()]
    failures.extend(f"collector: {w}" for w in warns)
    print(f"cases: {len(cases)}, read by the include globs: {len(read)}, received: {accepted}, "
          f"sent: {sent} (expected {len(kept)})")
    print(f"collector warnings/errors: {len(warns)}")
    if failures:
        print(f"FAILED: {len(failures)} check(s)")
        for f in failures:
            print("   ", f)
        sys.exit(1)
    print(f"PASSED: {len(kept)} of {len(cases)} cases kept; voight audit entries tagged {SOURCE}=voight, "
          "voight operational lines dropped, other containers not read, keystone unchanged")


if __name__ == "__main__":
    main()
