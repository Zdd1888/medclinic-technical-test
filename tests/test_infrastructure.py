"""Checks the Docker and nginx files against the rules of the test (no Docker needed)."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def networks_of(compose, service: str) -> set[str]:
    return set(compose["services"][service]["networks"])


def test_three_services_with_postgres_16(compose):
    assert set(compose["services"]) == {"api", "db", "nginx"}
    assert compose["services"]["db"]["image"] == "postgres:16"


def test_only_nginx_publishes_a_port(compose):
    assert compose["services"]["nginx"]["ports"] == ["8080:80"]
    assert "ports" not in compose["services"]["api"]
    assert "ports" not in compose["services"]["db"]


def test_two_networks_and_nginx_cannot_reach_the_database(compose):
    assert set(compose["networks"]) == {"frontend", "backend"}
    assert networks_of(compose, "nginx") == {"frontend"}
    assert networks_of(compose, "api") == {"frontend", "backend"}
    assert networks_of(compose, "db") == {"backend"}
    # nginx and db share no network, so nginx has no way to reach db.
    assert not networks_of(compose, "nginx") & networks_of(compose, "db")


def test_no_credentials_are_written_in_compose(compose):
    for name in ("db", "api"):
        env = compose["services"][name]["environment"]
        for key in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
            assert str(env[key]).startswith("${"), f"{name}.{key} must come from .env"


def test_health_checks_and_start_order(compose):
    services = compose["services"]
    assert "healthcheck" in services["db"]
    assert "healthcheck" in services["api"]
    assert services["api"]["depends_on"]["db"]["condition"] == "service_healthy"
    assert services["nginx"]["depends_on"]["api"]["condition"] == "service_healthy"


def test_database_uses_a_named_volume(compose):
    assert "pgdata" in compose["volumes"]
    assert any(v.startswith("pgdata:/var/lib/postgresql/data") for v in compose["services"]["db"]["volumes"])


def test_trained_model_is_kept_in_a_named_volume(compose):
    assert "models" in compose["volumes"]
    assert "models:/app/models" in compose["services"]["api"]["volumes"]


def test_nginx_forwards_api_and_the_three_headers():
    conf = (ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    assert "location /api/" in conf
    assert "proxy_pass http://api:8000/;" in conf
    for header in ("Host", "X-Real-IP", "X-Forwarded-For"):
        assert f"proxy_set_header {header} " in conf


def test_dockerfile_is_slim_cached_and_not_root():
    lines = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
    text = "\n".join(lines)
    assert lines[0].startswith("FROM python:") and lines[0].endswith("-slim")
    assert "USER appuser" in text
    # requirements are installed BEFORE the code is copied, so the layer is cached.
    assert text.index("pip install") < text.index("COPY app")


def test_dockerignore_keeps_secrets_tests_and_git_out():
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for item in (".git", ".env", "tests", "models", "exports"):
        assert item in ignored
    # The loader runs inside the container, so these must NOT be ignored.
    assert "scripts" not in ignored and "sql" not in ignored


def test_env_example_has_every_variable_used_by_compose(compose):
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
        assert f"{key}=" in example
