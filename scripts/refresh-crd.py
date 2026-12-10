#!/usr/bin/env python3
"""Refresh templates/crd/rabbitmqclusters.rabbitmq.com.yaml from the
rabbitmq/cluster-operator tag pinned by Chart.yaml appVersion.

The upstream manifest is kept verbatim; the only change is the added
helm.sh/resource-policy: keep annotation.

Usage: scripts/refresh-crd.py [--check]
"""
import difflib
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / "Chart.yaml"
CRD = ROOT / "templates" / "crd" / "rabbitmqclusters.rabbitmq.com.yaml"
CRD_NAME = "rabbitmqclusters.rabbitmq.com"
API_VERSION = "apiVersion: apiextensions.k8s.io/v1"
KIND = "kind: CustomResourceDefinition"
METADATA = "metadata:"
METADATA_NAME = f"  name: {CRD_NAME}"
ANNOTATIONS = "  annotations:"
KEEP = "    helm.sh/resource-policy: keep"
MIN_BYTES = 100_000
URL = ("https://raw.githubusercontent.com/rabbitmq/cluster-operator/"
       "v{version}/config/crd/bases/rabbitmq.com_rabbitmqclusters.yaml")
UA = "rabbitmq-crd-chart-refresh/1.0"


def die(message):
    print(f"refresh-crd: {message}", file=sys.stderr)
    raise SystemExit(2)


def read_text(path, label):
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        die(f"{label} not found: {path}")
    except (OSError, UnicodeDecodeError) as exc:
        die(f"cannot read {label}: {exc}")


def chart_pin():
    text = read_text(CHART, "Chart.yaml")
    match = re.search(r'^appVersion:\s*"?([^"\s#]+)"?', text, re.MULTILINE)
    if not match:
        die(f"appVersion missing from {CHART}")
    version = match.group(1)
    if version.startswith("v"):
        version = version[1:]
    if not version:
        die(f"appVersion in {CHART} is empty")
    return version


def fetch(version):
    url = URL.format(version=version)
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            status = getattr(response, "status", 200)
            body = response.read()
    except urllib.error.HTTPError as exc:
        die(f"HTTP {exc.code} for {url}")
    except Exception as exc:
        die(f"cannot fetch {url}: {exc}")
    if status != 200:
        die(f"HTTP {status} for {url}")
    if len(body) < MIN_BYTES:
        die(f"{url} returned {len(body)} B, expected >= {MIN_BYTES} B")
    return body


def decode(body):
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        die(f"upstream is not UTF-8: {exc}")
    if "\r" in text:
        if text.replace("\r\n", "").count("\r"):
            die("upstream contains a bare CR")
        text = text.replace("\r\n", "\n")
    return text


def transform(text):
    lines = text.splitlines()
    for expected in (API_VERSION, KIND, METADATA, ANNOTATIONS, METADATA_NAME):
        if lines.count(expected) != 1:
            die(f"upstream must contain exactly one '{expected}' line")
    order = [lines.index(line) for line in
             (API_VERSION, KIND, METADATA, ANNOTATIONS, METADATA_NAME)]
    if order != sorted(order):
        die("unexpected upstream metadata layout")
    if KEEP in lines:
        return text
    if any(line.strip().startswith("helm.sh/resource-policy:")
           for line in lines):
        die("upstream has an unexpected helm.sh/resource-policy annotation")
    return text.replace(f"{ANNOTATIONS}\n", f"{ANNOTATIONS}\n{KEEP}\n", 1)


def show_diff(old, new, old_label, new_label):
    diff = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=old_label,
        tofile=new_label,
    )
    print("".join(diff), end="")


def generate():
    version = chart_pin()
    upstream = decode(fetch(version))
    generated = transform(upstream)
    print(f"rabbitmq cluster-operator v{version}")
    show_diff(upstream, generated, "upstream", "generated")
    return generated


def regenerate():
    generated = generate()
    try:
        committed = CRD.read_text(encoding="utf-8")
    except FileNotFoundError:
        committed = None
    except (OSError, UnicodeDecodeError) as exc:
        die(f"cannot read {CRD}: {exc}")
    if committed == generated:
        print(f"up to date: {CRD.relative_to(ROOT).as_posix()}")
        return 0
    if committed is not None:
        show_diff(committed, generated, "committed", "generated")
    try:
        CRD.write_text(generated, encoding="utf-8")
    except OSError as exc:
        die(f"cannot write {CRD}: {exc}")
    print(f"updated {CRD.relative_to(ROOT).as_posix()}")
    return 0


def check():
    generated = generate()
    committed = read_text(CRD, "CRD")
    if committed == generated:
        print(f"ok: {CRD.relative_to(ROOT).as_posix()} matches Chart.yaml appVersion")
        return 0
    show_diff(committed, generated, "committed", "generated")
    print(f"refresh-crd: {CRD.relative_to(ROOT).as_posix()} does not match "
          f"Chart.yaml appVersion", file=sys.stderr)
    return 1


def main(argv):
    if not argv:
        return regenerate()
    if argv == ["--check"]:
        return check()
    die("usage: refresh-crd.py [--check]")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
