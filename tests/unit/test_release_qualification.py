"""Regression tests for release and supply-chain qualification boundaries."""

import hashlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_release_workflow_is_prepublication_read_only() -> None:
    content = (ROOT / ".github/workflows/release-signing.yml").read_text()
    assert "workflow_dispatch:" in content
    assert "types: [published]" not in content
    assert "contents: write" not in content
    assert "id-token: write" not in content
    assert "gh release" not in content
    assert "persist-credentials: false" in content
    assert "scripts/qualify_release_candidate.py" in content


def test_sbom_workflow_uses_immutable_action_without_release_upload() -> None:
    content = (ROOT / ".github/workflows/sbom-provenance.yml").read_text()
    assert "raw.githubusercontent.com/anchore/syft/main" not in content
    assert "anchore/sbom-action@dfcb83b97731532d72be422cbc51ee64adb6fd56" in content
    assert 'upload-release-assets: "false"' in content
    assert "packages: write" not in content
    assert "security-events: write" not in content


def test_codeql_preserves_required_actions_check_and_adds_python() -> None:
    content = (ROOT / ".github/workflows/codeql.yml").read_text()
    assert "name: Analyze GitHub Actions" in content
    assert "name: Analyze Python" in content
    assert "languages: python" in content


def _candidate_module():
    path = ROOT / "scripts/qualify_release_candidate.py"
    spec = importlib.util.spec_from_file_location("qualify_release_candidate", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _repo(path: Path, monkeypatch: pytest.MonkeyPatch, module) -> str:
    path.mkdir()
    sha = "1" * 40

    def git(repo: Path, *args: str) -> bytes:
        assert repo == path
        if args == ("rev-parse", "HEAD"):
            return sha.encode() + b"\n"
        if args == ("status", "--porcelain=v1"):
            return b" M example.txt\n" if (path / "dirty").exists() else b""
        if args == ("archive", "--format=tar", sha):
            return b"synthetic tar bytes for integrity test"
        raise AssertionError(args)

    monkeypatch.setattr(module, "_git", git)
    return sha


def test_candidate_hashes_actual_bytes_and_detects_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _candidate_module()
    repo = tmp_path / "repo"
    sha = _repo(repo, monkeypatch, module)
    output = tmp_path / "out"
    manifest = module.build_candidate(repo, sha, output)
    artifact = output / manifest["artifact"]["name"]
    assert manifest["source_commit"] == sha
    assert (
        manifest["artifact"]["sha256"]
        == hashlib.sha256(artifact.read_bytes()).hexdigest()
    )
    assert manifest["signature_status"] == "NOT_SIGNED"
    assert module.verify_candidate(output, manifest)
    artifact.write_bytes(b"tampered")
    assert not module.verify_candidate(output, manifest)


def test_candidate_rejects_dirty_or_mismatched_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _candidate_module()
    repo = tmp_path / "repo"
    sha = _repo(repo, monkeypatch, module)
    with pytest.raises(ValueError, match="revision"):
        module.build_candidate(repo, "0" * 40, tmp_path / "out")
    (repo / "dirty").touch()
    with pytest.raises(ValueError, match="clean"):
        module.build_candidate(repo, sha, tmp_path / "out")


@pytest.mark.parametrize(
    "workflow",
    [
        "ci.yml",
        "codeql.yml",
        "dependency-review.yml",
        "sbom-provenance.yml",
        "request-independent-review.yml",
    ],
)
def test_pr_checks_requalify_when_base_changes_or_draft_becomes_ready(
    workflow: str,
) -> None:
    content = (ROOT / ".github/workflows" / workflow).read_text()
    types = "types: [opened, reopened, synchronize, edited, ready_for_review]"
    assert types in content
