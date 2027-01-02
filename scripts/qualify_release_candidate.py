"""Build a local source candidate and record integrity, never sign or publish."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any


def _git(repository: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repository), *args],
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build_candidate(repository: Path, revision: str, output: Path) -> dict[str, Any]:
    """Produce a deterministic archive from exact clean HEAD; no tags or writes to Git."""
    repository, output = repository.resolve(), output.resolve()
    actual = _git(repository, "rev-parse", "HEAD").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or actual != revision:
        raise ValueError("revision must match the exact full HEAD commit")
    if _git(repository, "status", "--porcelain=v1"):
        raise ValueError("source checkout must be clean")
    if output == repository or repository in output.parents:
        raise ValueError("output directory must be outside source checkout")
    output.mkdir(parents=True, exist_ok=False)
    archive = output / f"zjarvis-source-{revision[:12]}.tar.gz"
    with (
        archive.open("xb") as stream,
        gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as zipped,
    ):
        zipped.write(_git(repository, "archive", "--format=tar", revision))
    manifest = {
        "schema": 1,
        "source_commit": revision,
        "artifact": {
            "name": archive.name,
            "sha256": _digest(archive),
            "size_bytes": archive.stat().st_size,
        },
        "artifact_type": "source_archive",
        "signature_status": "NOT_SIGNED",
        "attestation_status": "NOT_ATTESTED",
        "publication_status": "NOT_AUTHORIZED",
    }
    (output / "candidate.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    (output / "SHA256SUMS.txt").write_text(
        f"{manifest['artifact']['sha256']}  {archive.name}\n", encoding="utf-8"
    )
    if not verify_candidate(output, manifest):
        raise RuntimeError("candidate integrity verification failed")
    return manifest


def verify_candidate(output: Path, manifest: dict[str, Any]) -> bool:
    """Verify the declared artifact bytes; this is not signature verification."""
    try:
        revision = manifest["source_commit"]
        artifact = manifest["artifact"]
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            return False
        name = f"zjarvis-source-{revision[:12]}.tar.gz"
        if artifact["name"] != name:
            return False
        path = output / name
        return (
            not path.is_symlink()
            and path.is_file()
            and path.stat().st_size == artifact["size_bytes"]
            and _digest(path) == artifact["sha256"]
        )
    except (KeyError, TypeError, ValueError, OSError):
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    result = build_candidate(arguments.repository, arguments.revision, arguments.output)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
