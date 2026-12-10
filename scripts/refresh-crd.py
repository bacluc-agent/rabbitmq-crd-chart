#!/usr/bin/env python3
"""Refresh templates/crd/rabbitmqclusters.rabbitmq.com.yaml from the
rabbitmq/cluster-operator tag pinned by Chart.yaml appVersion.

Usage: scripts/refresh-crd.py [--check]
"""
import difflib
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / "Chart.yaml"
CRD = ROOT / "templates" / "crd" / "rabbitmqclusters.rabbitmq.com.yaml"
RESOURCE_POLICY = "helm.sh/resource-policy"
CRD_NAME = "rabbitmqclusters.rabbitmq.com"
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


def indent(line):
    return len(line) - len(line.lstrip(" "))


def ignorable(line):
    return not line.strip() or line.lstrip().startswith("#")


def scalar(raw, where):
    raw = raw.strip()
    if not raw:
        die(f"{where} is empty")
    if raw[0] in "'\"":
        quote = raw[0]
        out = []
        index = 1
        while index < len(raw):
            char = raw[index]
            if quote == "'" and char == "'":
                if raw[index + 1:index + 2] == "'":
                    out.append("'")
                    index += 2
                    continue
                index += 1
                break
            if quote == '"' and char == "\\":
                if index + 1 >= len(raw):
                    die(f"{where} has an unterminated escape")
                out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(
                    raw[index + 1], raw[index + 1]))
                index += 2
                continue
            if quote == '"' and char == '"':
                index += 1
                break
            out.append(char)
            index += 1
        else:
            die(f"{where} has an unterminated quoted scalar")
        tail = raw[index:].strip()
        if tail and not tail.startswith("#"):
            die(f"{where} has trailing content after the quoted scalar")
        value = "".join(out)
    else:
        value = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
        if not value or value.startswith("#"):
            die(f"{where} is empty")
        if value[0] in "[{|>&*!?" or value.startswith("- ") or value in (
                "~", "null", "Null", "NULL"):
            die(f"{where} is not a scalar: {raw!r}")
    if not value:
        die(f"{where} is empty")
    return value


def split_entry(line, at):
    key, separator, rest = line[at:].partition(":")
    if not separator:
        return None, None
    key = key.strip()
    if key[:1] in "'\"":
        key = scalar(key, "mapping key")
    return key, rest.strip()


def find(lines, key, at, start=0, end=None):
    end = len(lines) if end is None else end
    for index in range(start, end):
        line = lines[index]
        if ignorable(line) or indent(line) != at:
            continue
        found, rest = split_entry(line, at)
        if found == key:
            return index, rest
    return None, None


def block_end(lines, header, at):
    end = header + 1
    for index in range(header + 1, len(lines)):
        line = lines[index]
        if ignorable(line):
            continue
        if indent(line) <= at:
            break
        end = index + 1
    return end


def child_indent(lines, start, end, fallback):
    for index in range(start, end):
        if not ignorable(lines[index]):
            return indent(lines[index])
    return fallback


def normalise(raw, where):
    version = raw[1:] if raw.startswith("v") else raw
    if not version:
        die(f"{where} is empty after stripping a leading v")
    return version


def chart_pin():
    lines = read_text(CHART, "Chart.yaml").split("\n")
    header, raw = find(lines, "appVersion", 0)
    if header is None:
        die(f"appVersion missing from {CHART}")
    return normalise(scalar(raw, f"appVersion in {CHART}"), f"appVersion in {CHART}")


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


def replace_header(lines, header, key, at):
    _found, rest = split_entry(lines[header], at)
    if rest and rest not in ("{}", "~", "null", "Null", "NULL"):
        die(f"{key} is not a block mapping")
    lines[header] = " " * at + f"{key}:"


def upsert(lines, header, at, wanted):
    end = block_end(lines, header, at)
    children = child_indent(lines, header + 1, end, at + 2)
    seen = set()
    body = []
    for index in range(header + 1, end):
        line = lines[index]
        if not ignorable(line) and indent(line) == children:
            key, _rest = split_entry(line, children)
            if key in wanted:
                if key in seen:
                    continue
                seen.add(key)
                body.append(" " * children + f"{key}: {wanted[key]}")
                continue
        body.append(line)
    missing = [" " * children + f"{key}: {value}"
               for key, value in wanted.items() if key not in seen]
    if missing:
        position = len(body)
        while position and not body[position - 1].strip():
            position -= 1
        body[position:position] = missing
    return lines[:header + 1] + body + lines[end:]


def insert_block(lines, at, level, key, wanted):
    block = [" " * level + f"{key}:"] + [
        " " * (level + 2) + f"{name}: {value}" for name, value in wanted.items()]
    return lines[:at] + block + lines[at:]


def transform(text):
    lines = text.split("\n")
    try:
        start = lines.index("apiVersion: apiextensions.k8s.io/v1")
    except ValueError:
        die("upstream has no top-level apiVersion: apiextensions.k8s.io/v1")

    kind, kind_rest = find(lines, "kind", 0, start)
    if kind is None or scalar(kind_rest, "upstream kind") != "CustomResourceDefinition":
        die(f"upstream kind is {kind_rest!r}, not a CustomResourceDefinition")

    metadata, metadata_rest = find(lines, "metadata", 0, start)
    if metadata is None or metadata_rest:
        die("upstream has no top-level metadata mapping")
    metadata_end = block_end(lines, metadata, 0)
    children = child_indent(lines, metadata + 1, metadata_end, 2)
    name, name_rest = find(lines, "name", children, metadata + 1, metadata_end)
    if name is None or scalar(name_rest, "upstream metadata.name") != CRD_NAME:
        die(f"upstream metadata.name is not {CRD_NAME}")

    annotations = {RESOURCE_POLICY: "keep"}
    header, _ = find(lines, "annotations", children, metadata + 1, metadata_end)
    if header is None:
        lines = insert_block(lines, metadata + 1, children, "annotations", annotations)
    else:
        replace_header(lines, header, "annotations", children)
        lines = upsert(lines, header, children, annotations)

    result = "\n".join(lines)
    return result if result.endswith("\n") else result + "\n"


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
    write_atomic(generated.encode("utf-8"))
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


def write_atomic(data):
    try:
        descriptor, temporary = tempfile.mkstemp(
            prefix=".refresh-crd-", suffix=".tmp", dir=CRD.parent)
    except OSError as exc:
        die(f"cannot create a temp file next to {CRD}: {exc}")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, CRD)
    except OSError as exc:
        die(f"cannot write {CRD}: {exc}")
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def main(argv):
    if not argv:
        return regenerate()
    if argv == ["--check"]:
        return check()
    die("usage: refresh-crd.py [--check]")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
