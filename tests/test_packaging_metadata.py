# Copyright 2026 Capstone MCP contributors.
"""Packaging metadata and MCP Registry server.json conformance checks."""

from __future__ import annotations

import json
import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAX_REGISTRY_DESCRIPTION_LEN = 100


def test_pyproject_and_server_json_are_synchronized() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]
    version = project["version"]
    assert project["name"] == "capstone-mcp"
    assert project["urls"]["Homepage"].startswith("https://github.com/ji5zi5/pasco-capstone-mcp")

    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert server["version"] == version
    assert re.fullmatch(r"^[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+$", server["name"])
    assert 1 <= len(server["description"]) <= MAX_REGISTRY_DESCRIPTION_LEN
    assert server["repository"]["source"] == "github"
    assert server["repository"]["url"] == "https://github.com/ji5zi5/pasco-capstone-mcp"

    pypi_pkg = server["packages"][0]
    assert pypi_pkg["registryType"] == "pypi"
    assert pypi_pkg["identifier"] == "capstone-mcp"
    assert pypi_pkg["version"] == version
    assert pypi_pkg["transport"]["type"] == "stdio"


def test_readme_declares_mcp_name_ownership_marker() -> None:
    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    expected_marker = f"mcp-name: {server['name']}"
    readme_ko = (ROOT / "README.md").read_text(encoding="utf-8")
    readme_en = (ROOT / "README.en.md").read_text(encoding="utf-8")
    assert expected_marker in readme_ko
    assert expected_marker in readme_en
