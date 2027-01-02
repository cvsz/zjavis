"""Scheduled/dispatch advisory jobs must never execute selected PR code."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "name", ["auto-fix-open-prs", "automated-audit-review-approve"]
)
def test_advisory_checks_only_trusted_main(name: str) -> None:
    content = (ROOT / f".github/workflows/{name}.yml").read_text()
    assert "if: github.ref == 'refs/heads/main'" in content
    assert "ref: refs/heads/main" in content
    assert "ref: ${{ inputs." not in content
    assert "refs/pull/" not in content
    assert "pull-requests: read" in content
    assert "pull-requests: write" not in content
    assert "persist-credentials: false" in content
    assert "scripts/report-pr-metadata.sh" in content
    assert "PR_NUMBER: ${{ inputs.pr_number }}" in content
    assert "Metadata only" in content
