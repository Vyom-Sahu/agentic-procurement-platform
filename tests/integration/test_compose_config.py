"""Assertions on the rendered compose file: published ports, volume modes, secret scoping."""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_database
MCP_SERVICES = ("mcp-erp-sql", "mcp-documents", "mcp-supplier")


def render(**env: str) -> dict[str, Any]:
    result = subprocess.run(
        ["docker", "compose", "config", "--format", "json"],
        cwd=ROOT,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=True,
    )
    services: dict[str, Any] = json.loads(result.stdout)["services"]
    return services


@pytest.fixture(scope="module")
def services() -> dict[str, Any]:
    return render()


def test_mcp_servers_publish_no_ports(services: dict[str, Any]) -> None:
    published = {name for name, service in services.items() if service.get("ports")}
    assert published == {"postgres", "api", "supplier-portal"}
    assert set(MCP_SERVICES) <= set(services)


def test_quotation_volume_is_writable_only_in_the_api(services: dict[str, Any]) -> None:
    mounts = {
        name: bool(volume.get("read_only", False))
        for name, service in services.items()
        for volume in service.get("volumes", [])
        if volume["source"] == "quotations"
    }
    assert mounts == {"api": False, "mcp-documents": True}


def test_anthropic_key_reaches_only_api_and_documents(services: dict[str, Any]) -> None:
    holders = {n for n, s in services.items() if "ANTHROPIC_API_KEY" in s.get("environment", {})}
    assert holders == {"api", "mcp-documents"}
    assert not any(service.get("env_file") for service in services.values())


def test_every_mcp_server_writes_its_own_audit_chain(services: dict[str, Any]) -> None:
    for name in MCP_SERVICES:
        assert services[name]["environment"]["AUDIT_WRITER_USER"] == "audit_writer"
        assert services[name]["environment"]["AUDIT_WRITER_PASSWORD"]
    supplier_env = services["mcp-supplier"]["environment"]
    supplier_credentials = {key for key in supplier_env if key.endswith(("_PASSWORD", "_DSN"))}
    assert supplier_credentials == {"AUDIT_WRITER_PASSWORD"}


def test_portal_failure_injection_is_passed_through() -> None:
    portal = render(PORTAL_FAIL_ENDPOINTS="/delivery-estimates:503")["supplier-portal"]
    assert portal["environment"]["PORTAL_FAIL_ENDPOINTS"] == "/delivery-estimates:503"


def test_every_service_has_a_healthcheck(services: dict[str, Any]) -> None:
    for name, service in services.items():
        probe = " ".join(service["healthcheck"]["test"])
        assert ("pg_isready -h 127.0.0.1" if name == "postgres" else "/health") in probe
