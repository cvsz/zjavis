"""Validate the observed, version-only CPython 3.14 Linux dependency snapshot."""

from __future__ import annotations

import argparse
import platform
import re
import sys
from collections import deque
from importlib.metadata import distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

SNAPSHOT = "requirements-py314-linux-x86_64.lock.txt"
HASH_LOCK = "requirements-py314-linux-x86_64.hashes.txt"


def _requirements(path: Path) -> list[Requirement]:
    return [
        Requirement(line)
        for raw in path.read_text(encoding="utf-8").splitlines()
        if (line := raw.strip()) and not line.startswith("#")
    ]


def read_pins(path: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for req in _requirements(path):
        specs = list(req.specifier)
        name = str(canonicalize_name(req.name))
        if (
            req.url
            or req.extras
            or req.marker
            or len(specs) != 1
            or specs[0].operator != "=="
            or specs[0].version.endswith(".*")
            or name in pins
        ):
            raise ValueError(f"not a unique exact version pin: {name}")
        pins[name] = specs[0].version
    return pins


def read_hash_pins(path: Path) -> dict[str, tuple[str, str]]:
    pins: dict[str, tuple[str, str]] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(
            r"([A-Za-z0-9_.-]+)==([^\s*]+) --hash=sha256:([0-9a-f]{64})", line
        )
        if match is None:
            raise ValueError("each dependency requires one exact SHA256 wheel hash")
        name, version, digest = match.groups()
        key = str(canonicalize_name(name))
        if key in pins:
            raise ValueError(f"duplicate hashed dependency: {key}")
        pins[key] = (version, digest)
    return pins


def validate(root: Path) -> dict[str, str]:
    if (
        platform.python_implementation() != "CPython"
        or sys.version_info[:2] != (3, 14)
        or platform.system() != "Linux"
        or platform.machine() != "x86_64"
    ):
        raise ValueError("snapshot applies only to CPython 3.14/Linux x86_64")
    pins = read_pins(root / SNAPSHOT)
    if {
        name: value[0] for name, value in read_hash_pins(root / HASH_LOCK).items()
    } != pins:
        raise ValueError("hash lock does not match the version snapshot")
    queue = deque(
        req
        for name in ("requirements.txt", "requirements-dev.txt")
        for req in _requirements(root / name)
        if req.marker is None or req.marker.evaluate()
    )
    actual: dict[str, str] = {}
    visited: set[tuple[str, str]] = set()
    while queue:
        req = queue.popleft()
        name = str(canonicalize_name(req.name))
        installed = distribution(name)
        if (
            req.url
            or installed.read_text("direct_url.json")
            or installed.version not in req.specifier
            or pins.get(name) != installed.version
        ):
            raise ValueError(f"snapshot constraint or origin mismatch: {name}")
        actual[name] = installed.version
        for extra in {*req.extras, ""}:
            if (name, extra) in visited:
                continue
            visited.add((name, extra))
            for entry in installed.requires or []:
                dependency = Requirement(entry)
                if dependency.marker is None or dependency.marker.evaluate(
                    {"extra": extra}
                ):
                    queue.append(dependency)
    if actual != pins:
        raise ValueError("snapshot includes packages outside the declared closure")
    return actual


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    args = parser.parse_args()
    result = validate(args.root)
    print(f"Verified {len(result)} installed dependency versions and constraints")


if __name__ == "__main__":
    main()
