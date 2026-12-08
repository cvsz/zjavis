"""Phase 11 restore drill integration test.

Verifies that the backup → restore → validate cycle works end-to-end
against a real PostgreSQL database. Requires JARVIS_DATABASE_URL to point
at a PostgreSQL instance; skipped otherwise (no external service
dependency in CI).

This is the automated equivalent of the manual restore drill documented
in docs/backup-restore.md and orchestrated by scripts/drill_restore.py.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _database_url() -> str | None:
    """Return the database URL from env, or None if not configured."""
    return os.getenv("JARVIS_DATABASE_URL")


def _server_version() -> tuple[int, ...] | None:
    """Return the connected PostgreSQL server version tuple, best-effort.

    The restore drill runs ``pg_dump``/``pg_restore`` against a live server.
    Modern ``pg_restore`` (18+) emits ``SET transaction_timeout = 0`` at the
    start of a restore, which PostgreSQL < 18 does not recognize and rejects.
    When that version skew is present the drill cannot pass, so it is skipped.
    """
    url = _database_url()
    if url is None:
        return None
    try:
        import psycopg

        db_url = url.replace("postgresql+psycopg://", "postgresql://")
        with psycopg.connect(db_url) as conn, conn.cursor() as cur:
            cur.execute("SHOW server_version")
            row = cur.fetchone()
            if row is None:
                return None
            return tuple(int(part) for part in str(row[0]).split(".")[:3])
    except Exception:  # noqa: BLE001 — version detection is best-effort
        return None


_SERVER_VERSION = _server_version()

_MIN_PG_VERSION_FOR_RESTORE_DRILL = (18, 0, 0)

pytestmark = pytest.mark.skipif(
    not _database_url(),
    reason="JARVIS_DATABASE_URL not set (restore drill requires PostgreSQL)",
)

_restore_drill_version_skip = pytest.mark.skipif(
    _SERVER_VERSION is not None and _SERVER_VERSION < _MIN_PG_VERSION_FOR_RESTORE_DRILL,
    reason=(
        "Restore drill requires PostgreSQL >= "
        f"{'.'.join(map(str, _MIN_PG_VERSION_FOR_RESTORE_DRILL))}; "
        f"pg_restore emits SET transaction_timeout which older servers reject"
    ),
)


@_restore_drill_version_skip
class TestRestoreDrill:
    """End-to-end backup/restore drill verification."""

    def test_backup_script_runs(self) -> None:
        """scripts/backup_db.py must run and produce a valid dump file."""
        backup_dir = Path("/tmp/opencode/backups")
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_file = backup_dir / "jarvis-test-restore-drill.dump"

        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        env["JARVIS_DATABASE_URL"] = _database_url()

        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "backup_db.py"),
                "--output",
                str(backup_file),
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"backup_db.py failed: {result.stderr}"
        assert backup_file.exists(), "backup file was not created"
        assert backup_file.stat().st_size > 0, "backup file is empty"

        # Verify the backup is restorable (pg_restore --list dry-run)
        list_result = subprocess.run(
            ["pg_restore", "--list", str(backup_file)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert list_result.returncode == 0, (
            f"pg_restore --list verification failed: {list_result.stderr}"
        )

        backup_file.unlink(missing_ok=True)

    def test_restore_drill_orchestrator(self) -> None:
        """scripts/drill_restore.py must complete the full drill cycle."""
        backup_dir = Path("/tmp/opencode/backups")
        backup_dir.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        env["JARVIS_DATABASE_URL"] = _database_url()
        env["JARVIS_BACKUP_DIR"] = str(backup_dir)

        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "drill_restore.py"),
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"drill_restore.py failed: {result.stderr}"
        assert "Restore drill PASSED" in result.stdout, (
            f"drill did not report PASSED: {result.stdout}"
        )

    def test_restore_db_script_validates_row_counts(self) -> None:
        """scripts/restore_db.py must validate all 14 core tables after restore."""
        # The drill_restore test already exercises this end-to-end;
        # this test verifies the restore_db.py validation step independently
        # by checking that the script accepts a valid backup and validates rows.
        backup_dir = Path("/tmp/opencode/backups")
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_file = backup_dir / "jarvis-rowcount-test.dump"

        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        env["JARVIS_DATABASE_URL"] = _database_url()

        # First create a backup
        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "backup_db.py"),
                "--output",
                str(backup_file),
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"backup failed: {result.stderr}"

        # Then restore and validate
        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "restore_db.py"),
                "--backup",
                str(backup_file),
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"restore_db.py failed: {result.stderr}"
        assert "All 14 core tables present and non-empty" in result.stdout, (
            f"row count validation did not pass: {result.stdout}"
        )
        assert "Restore drill PASSED" in result.stdout, (
            f"restore did not report PASSED: {result.stdout}"
        )

        backup_file.unlink(missing_ok=True)
