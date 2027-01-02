"""Version snapshot must cover all declared roots without ambiguous pins."""

from pathlib import Path

import pytest
from packaging.requirements import Requirement

from scripts.verify_dependency_snapshot import read_hash_pins, read_pins

ROOT = Path(__file__).resolve().parents[2]


def test_snapshot_covers_all_declared_requirements() -> None:
    pins = read_pins(ROOT / "requirements-py314-linux-x86_64.lock.txt")
    assert len(pins) >= 20
    for filename in ("requirements.txt", "requirements-dev.txt"):
        for line in (ROOT / filename).read_text().splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                req = Requirement(line)
                assert pins[req.name.lower()] in req.specifier


def test_snapshot_rejects_duplicate_or_unpinned_dependencies(tmp_path: Path) -> None:
    snapshot = tmp_path / "requirements.txt"
    for text in (
        "a>=1.0\n",
        "a==1\na==2\n",
        "a==1.*\n",
        "a @ https://example.invalid/a\n",
    ):
        snapshot.write_text(text)
        with pytest.raises(ValueError):
            read_pins(snapshot)


def test_hash_lock_matches_version_snapshot() -> None:
    pins = read_pins(ROOT / "requirements-py314-linux-x86_64.lock.txt")
    locked = read_hash_pins(ROOT / "requirements-py314-linux-x86_64.hashes.txt")
    assert {name: entry[0] for name, entry in locked.items()} == pins
    assert all(len(entry[1]) == 64 for entry in locked.values())


def test_hash_lock_rejects_missing_or_duplicate_hash(tmp_path: Path) -> None:
    snapshot = tmp_path / "requirements.txt"
    digest = "a" * 64
    for text in (
        "a==1\n",
        "a==1 --hash=sha256:abcd\n",
        f"a==1 --hash=sha256:{digest}\na==1 --hash=sha256:{digest}\n",
    ):
        snapshot.write_text(text)
        with pytest.raises(ValueError):
            read_hash_pins(snapshot)
