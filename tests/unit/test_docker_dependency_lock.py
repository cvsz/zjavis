"""Production image dependencies must come from the verified wheel lock."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_dockerfile_requires_pinned_same_platform_base_and_hashes() -> None:
    source = (ROOT / "Dockerfile").read_text()
    stages = re.findall(r"^FROM (\S+) AS (\S+)$", source, flags=re.MULTILINE)
    assert len(stages) == 2
    bases = {base for base, _stage in stages}
    assert bases == {
        "python:3.14.11-slim-trixie@sha256:8548aabd3961a19911cca28aabb3791b9301a018a99af27e5105b49db1b15b12"
    }
    assert 'test "$TARGETOS" = linux' in source
    assert 'test "$TARGETARCH" = amd64' in source
    assert "--require-hashes" in source
    assert "--only-binary=:all:" in source
    assert "--no-deps" in source
    assert "requirements-py314-linux-x86_64.hashes.txt" in source
    assert "pip check" in source
    assert "version('pip') != '26.3'" in source
    assert "pip install --no-cache-dir --upgrade pip" not in source
    assert "apk add" not in source
    assert "apt-get install" not in source
    assert "USER appuser" in source
    assert "useradd" in source


def test_tracing_http_client_declared_at_verified_typed_version() -> None:
    """CI and local runs must not resolve an untyped transitive requests."""
    requirements = (ROOT / "requirements.txt").read_text().splitlines()
    locked = (
        (ROOT / "requirements-py314-linux-x86_64.lock.txt").read_text().splitlines()
    )
    assert "requests==2.34.2" in requirements
    assert "requests==2.34.2" in locked
