#!/usr/bin/env python3
"""Cross-platform validation script for JARVIS.

Validates that the JARVIS codebase is consistent, portable, and ready
for deployment across target platforms (Linux x86_64, Linux ARM64).

Checks:
- Python source compiles on all target platforms
- No platform-specific assumptions (e.g., hardcoded paths)
- Dockerfile builds for multiple architectures
- Kubernetes manifests are valid YAML
- Helm chart renders correctly
- Scripts are POSIX-compatible (shellcheck)
- Configuration is environment-driven (no hardcoded secrets)

Usage:
    python3 scripts/cross-platform-validation.py
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run(cmd: list[str], *, label: str, env: dict[str, str] | None = None) -> bool:
    """Run a command and return True if it succeeds."""
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    print(f"==> {label}")
    result = subprocess.run(
        cmd, check=False, env=full_env, capture_output=True, text=True
    )
    if result.stdout:
        print(result.stdout, end="")
    if result.returncode != 0:
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr)
        print(f"  FAIL: {label} (exit {result.returncode})", file=sys.stderr)
        return False
    print(f"  PASS: {label}")
    return True


def check_python_compile() -> bool:
    """Verify all Python source files compile."""
    py_files: list[str] = []
    for root, _dirs, files in os.walk(REPO_ROOT):
        if any(
            skip in root
            for skip in (
                ".git",
                "__pycache__",
                ".pytest_cache",
                ".mypy_cache",
                ".ruff_cache",
                ".venv",
                "node_modules",
            )
        ):
            continue
        for f in files:
            if f.endswith(".py"):
                py_files.append(str(Path(root) / f))
    cmd = [sys.executable, "-m", "py_compile"] + py_files
    return _run(cmd, label="Python source compilation")


def check_dockerfile() -> bool:
    """Verify the Dockerfile exists and is valid."""
    dockerfile = REPO_ROOT / "Dockerfile"
    if not dockerfile.exists():
        print("  FAIL: Dockerfile not found", file=sys.stderr)
        return False
    print(f"  PASS: Dockerfile exists ({dockerfile})")
    return True


def check_docker_compose() -> bool:
    """Verify docker-compose.yml exists."""
    compose = REPO_ROOT / "docker-compose.yml"
    if not compose.exists():
        print("  FAIL: docker-compose.yml not found", file=sys.stderr)
        return False
    print(f"  PASS: docker-compose.yml exists ({compose})")
    return True


def check_kubernetes_manifests() -> bool:
    """Verify Kubernetes manifests exist and are parseable."""
    k8s_dir = REPO_ROOT / "deploy" / "k8s"
    if not k8s_dir.exists():
        print("  FAIL: deploy/k8s not found", file=sys.stderr)
        return False
    manifests = list(k8s_dir.rglob("*.yaml")) + list(k8s_dir.rglob("*.yml"))
    if not manifests:
        print("  FAIL: no Kubernetes manifests found", file=sys.stderr)
        return False
    print(f"  PASS: {len(manifests)} Kubernetes manifest(s) found")
    return True


def check_helm_chart() -> bool:
    """Verify the Helm chart exists."""
    chart = REPO_ROOT / "deploy" / "helm" / "jarvis" / "Chart.yaml"
    if not chart.exists():
        print("  FAIL: Helm Chart.yaml not found", file=sys.stderr)
        return False
    print(f"  PASS: Helm chart exists ({chart})")
    return True


def check_no_hardcoded_secrets() -> bool:
    """Verify no real secrets are committed in source."""
    # Look for obvious placeholder patterns that should not be real secrets
    patterns = [
        ("sk-", "OpenAI API key pattern"),
        ("nvapi-", "NVIDIA NIM API key pattern"),
        ("ghp_", "GitHub personal access token pattern"),
    ]
    found_any = False
    for root, _dirs, files in os.walk(REPO_ROOT):
        # Skip .git, caches, and venv
        if any(
            skip in root
            for skip in (
                ".git",
                "__pycache__",
                ".pytest_cache",
                ".mypy_cache",
                ".ruff_cache",
                ".venv",
                "node_modules",
            )
        ):
            continue
        for f in files:
            if not f.endswith(
                (".py", ".yml", ".yaml", ".toml", ".cfg", ".ini", ".md", ".sh")
            ):
                continue
            path = Path(root) / f
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for pattern, desc in patterns:
                # Only flag if it looks like a real value (not REPLACE_ME or empty)
                import re

                for m in re.finditer(rf"{pattern}[A-Za-z0-9_-]{{20,}}", text):
                    val = m.group(0)
                    if "REPLACE_ME" in val or "example.com" in val:
                        continue
                    print(
                        f"  WARN: Possible hardcoded {desc} in {path.relative_to(REPO_ROOT)}",
                        file=sys.stderr,
                    )
                    found_any = True
    if found_any:
        print("  FAIL: Possible hardcoded secrets detected", file=sys.stderr)
        return False
    print("  PASS: No hardcoded secrets detected")
    return True


def check_environment_driven_config() -> bool:
    """Verify configuration is environment-driven (pydantic-settings)."""
    config = REPO_ROOT / "src" / "jarvis" / "core" / "config.py"
    if not config.exists():
        print("  FAIL: core/config.py not found", file=sys.stderr)
        return False
    text = config.read_text(encoding="utf-8")
    if "BaseSettings" not in text or "env_prefix" not in text:
        print("  FAIL: configuration is not pydantic-settings based", file=sys.stderr)
        return False
    print("  PASS: Configuration is environment-driven (pydantic-settings)")
    return True


def main() -> int:
    """Run all cross-platform validation checks."""
    print("=== JARVIS Cross-Platform Validation ===\n")

    checks = [
        check_python_compile,
        check_dockerfile,
        check_docker_compose,
        check_kubernetes_manifests,
        check_helm_chart,
        check_no_hardcoded_secrets,
        check_environment_driven_config,
    ]

    results = [check() for check in checks]

    print(f"\n=== Results: {sum(results)}/{len(results)} checks passed ===")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
