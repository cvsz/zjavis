"""Static production deployment boundaries; no service is launched."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def services(filename):
    return yaml.safe_load((ROOT / filename).read_text())["services"]


def test_pg18_mounts_parent_not_obsolete_version_path():
    for filename in ("docker-compose.yml", "docker-compose.prod.yml"):
        assert services(filename)["postgres"]["volumes"][0].endswith(
            ":/var/lib/postgresql"
        )


def test_production_requires_secret_and_database_and_health():
    prod = services("docker-compose.prod.yml")
    api = prod["jarvis"]
    assert api["build"]["context"] == "."
    assert api["environment"]["JARVIS_APP_ENV"] == "production"
    assert ":?" in api["environment"]["JARVIS_APP_SECRET"]
    assert ":?" in api["environment"]["JARVIS_DATABASE_URL"]
    assert api["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert api["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert api["healthcheck"]["test"][1] == "python3"
    assert api["ports"][0].startswith("127.0.0.1:")
    assert "env_file" not in api
    assert "ports" not in prod["postgres"]


def test_production_addons_are_explicit_and_local():
    prod = services("docker-compose.prod.yml")
    assert "nginx" not in prod
    assert "certbot" not in prod
    assert prod["ollama"]["profiles"] == ["ollama"]
    assert prod["ollama"]["network_mode"] == "service:jarvis"
    assert "ports" not in prod["ollama"]
    assert prod["jarvis"]["environment"]["JARVIS_CLOUD_FALLBACK_ENABLED"] == "false"


def test_production_opt_in_model_and_trace_settings_are_forwarded():
    env = services("docker-compose.prod.yml")["jarvis"]["environment"]
    assert env["JARVIS_DEFAULT_PROVIDER"] == "${JARVIS_DEFAULT_PROVIDER:-local}"
    assert env["JARVIS_DEFAULT_MODEL"] == "${JARVIS_DEFAULT_MODEL:-local-model}"
    assert env["JARVIS_TRACING_ENABLED"] == "${JARVIS_TRACING_ENABLED:-false}"
    assert env["JARVIS_OTLP_ENDPOINT"] == "${JARVIS_OTLP_ENDPOINT:-}"
    assert (
        env["JARVIS_MODEL_GATEWAY_ENABLED"] == "${JARVIS_MODEL_GATEWAY_ENABLED:-false}"
    )
    assert env["JARVIS_CLOUD_FALLBACK_ENABLED"] == "false"
