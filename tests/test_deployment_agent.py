"""Tests for the deployment stage.

Deployment is the one stage whose output can be checked almost completely
without running anything: the compose file and the CI workflow either parse as
YAML or they do not, the ports either match what the generated server listens
on or they do not, and the volume either covers the path the application
writes to or the data is silently lost. These tests check exactly those
things, because the failure they guard against -- a deployment that looks
correct and loses the database -- is invisible until it has already happened.
"""
import json
import textwrap
from pathlib import Path

import pytest
import yaml

from agents.deployment_agent import (BACKEND_PORT, FRONTEND_PORT, NODE_IMAGE,
                                     SUPPORTED_STACK, DeploymentAgent,
                                     generate_and_write, inspect_app)

DB_JS_MODERN = """const path = require("path");
const fs = require("fs");
const { DatabaseSync } = require("node:sqlite");
const DB_PATH = process.env.DB_PATH || path.join(__dirname, "app.db");
"""

DB_JS_HARDCODED = """const path = require("path");
const DB_PATH = path.join(__dirname, "app.db");
"""


def _app(tmp_path: Path, backend=True, frontend=True,
         db_js=DB_JS_MODERN, engine=">=22.5.0", name="app") -> Path:
    """A minimal stand-in for what the implementation stage writes.

    `name` lets one test build two applications; without it the second call
    reuses the first's directory and mkdir raises.
    """
    root = tmp_path / name
    if backend:
        (root / "backend").mkdir(parents=True)
        (root / "backend" / "server.js").write_text(
            f"const PORT = process.env.PORT || {BACKEND_PORT};\n")
        (root / "backend" / "package.json").write_text(json.dumps({
            "name": "demo-backend", "engines": {"node": engine},
            "scripts": {"start": "node server.js"}}))
        if db_js:
            (root / "backend" / "db.js").write_text(db_js)
    if frontend:
        (root / "frontend").mkdir(parents=True)
        (root / "frontend" / "package.json").write_text(json.dumps({
            "name": "demo-frontend", "scripts": {"build": "vite build"}}))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _files(artifact) -> dict:
    return {f["path"]: f["content"] for f in artifact["files"]}


# ---------------------------------------------------------------------------
# Reading the application
# ---------------------------------------------------------------------------

class TestInspect:

    def test_it_reads_the_application_not_the_requirements(self, tmp_path):
        """A project with no front end has no front end to serve."""
        found = inspect_app(_app(tmp_path, frontend=False))
        assert found["has_backend"] is True
        assert found["has_frontend"] is False

    def test_the_project_name_drops_the_service_suffix(self, tmp_path):
        """The volume belongs to the project, not to one of its services."""
        assert inspect_app(_app(tmp_path))["project_name"] == "demo"

    def test_it_detects_whether_db_path_is_honoured(self, tmp_path):
        assert inspect_app(_app(tmp_path))["honours_db_path"] is True
        assert inspect_app(_app(tmp_path, db_js=DB_JS_HARDCODED,
                                name="old"))["honours_db_path"] is False


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------

class TestRefusals:

    def test_an_unknown_stack_is_refused_not_guessed(self, tmp_path):
        """A guessed base image is worse than none: it looks deployable."""
        out = DeploymentAgent().generate(_app(tmp_path), stack="python-django")
        assert "error" in out
        assert "python-django" in out["error"]
        assert "files" not in out

    def test_an_empty_directory_is_refused(self, tmp_path):
        empty = tmp_path / "nothing"
        empty.mkdir()
        out = DeploymentAgent().generate(empty)
        assert "error" in out
        assert "neither a backend" in out["error"]

    def test_a_missing_directory_is_refused(self, tmp_path):
        out = DeploymentAgent().generate(tmp_path / "absent")
        assert "error" in out


# ---------------------------------------------------------------------------
# The compose file
# ---------------------------------------------------------------------------

class TestCompose:

    def test_it_parses_and_names_both_services(self, tmp_path):
        out = DeploymentAgent().generate(_app(tmp_path))
        compose = yaml.safe_load(_files(out)["docker-compose.yml"])
        assert sorted(compose["services"]) == ["backend", "frontend"]

    def test_the_ports_match_what_the_server_listens_on(self, tmp_path):
        """A mismatch here is invisible until the first request."""
        out = DeploymentAgent().generate(_app(tmp_path))
        compose = yaml.safe_load(_files(out)["docker-compose.yml"])
        assert compose["services"]["backend"]["ports"] == [
            f"{BACKEND_PORT}:{BACKEND_PORT}"]
        assert compose["services"]["frontend"]["ports"] == [
            f"{FRONTEND_PORT}:80"]

    def test_the_volume_covers_the_path_the_app_writes_to(self, tmp_path):
        """The whole point of the volume: survive `docker compose down`."""
        out = DeploymentAgent().generate(_app(tmp_path))
        compose = yaml.safe_load(_files(out)["docker-compose.yml"])
        mounts = compose["services"]["backend"]["volumes"]
        assert mounts == ["demo-data:/app/data"]
        assert "demo-data" in compose["volumes"]
        # and the container is told to put the database there
        assert compose["services"]["backend"]["environment"]["DB_PATH"] == \
            "/app/data/app.db"

    def test_the_front_end_waits_for_a_healthy_backend(self, tmp_path):
        """Starting nginx first gives a first page load that fails silently."""
        out = DeploymentAgent().generate(_app(tmp_path))
        compose = yaml.safe_load(_files(out)["docker-compose.yml"])
        assert compose["services"]["frontend"]["depends_on"] == {
            "backend": {"condition": "service_healthy"}}

    def test_the_healthcheck_hits_a_real_endpoint(self, tmp_path):
        out = DeploymentAgent().generate(_app(tmp_path))
        compose = yaml.safe_load(_files(out)["docker-compose.yml"])
        check = " ".join(compose["services"]["backend"]["healthcheck"]["test"])
        assert "/api/health" in check

    def test_a_backend_only_project_gets_no_frontend_service(self, tmp_path):
        """A service naming a directory that does not exist fails on build."""
        out = DeploymentAgent().generate(_app(tmp_path, frontend=False))
        compose = yaml.safe_load(_files(out)["docker-compose.yml"])
        assert list(compose["services"]) == ["backend"]
        assert "frontend/Dockerfile" not in _files(out)

    def test_a_frontend_only_project_gets_no_volume(self, tmp_path):
        out = DeploymentAgent().generate(_app(tmp_path, backend=False))
        compose = yaml.safe_load(_files(out)["docker-compose.yml"])
        assert list(compose["services"]) == ["frontend"]
        assert "volumes" not in compose
        assert out["services"] == ["frontend"]


# ---------------------------------------------------------------------------
# The data-loss warning
# ---------------------------------------------------------------------------

class TestPersistenceWarning:
    """The failure worth the most care: a volume that is never written to."""

    def test_an_app_that_ignores_db_path_is_warned_about_loudly(self, tmp_path):
        out = DeploymentAgent().generate(_app(tmp_path, db_js=DB_JS_HARDCODED))
        assert any(n.startswith("DATA LOSS") for n in out["notes"])
        # and the document must not promise persistence it does not have
        doc = _files(out)["DEPLOY.md"]
        assert "does not persist its data" in doc

    def test_an_app_that_honours_db_path_is_told_it_persists(self, tmp_path):
        out = DeploymentAgent().generate(_app(tmp_path))
        assert not any(n.startswith("DATA LOSS") for n in out["notes"])
        doc = " ".join(_files(out)["DEPLOY.md"].split())
        assert "survives `docker compose down`" in doc

    def test_a_node_engine_mismatch_is_stated_not_reconciled(self, tmp_path):
        """Passes every check, fails at boot -- so it is said out loud."""
        out = DeploymentAgent().generate(_app(tmp_path, engine=">=18.0.0"))
        assert any("18.0.0" in n and NODE_IMAGE in n for n in out["notes"])


# ---------------------------------------------------------------------------
# CI and the Dockerfiles
# ---------------------------------------------------------------------------

class TestCI:

    def test_the_workflow_parses(self, tmp_path):
        out = DeploymentAgent().generate(_app(tmp_path))
        flow = yaml.safe_load(_files(out)[".github/workflows/ci.yml"])
        names = [s.get("name", "") for s in flow["jobs"]["build"]["steps"]]
        assert "Backend syntax check" in names
        assert "Frontend build" in names

    def test_the_ci_node_version_matches_the_image(self, tmp_path):
        """Otherwise CI passes on a runtime the container does not have."""
        out = DeploymentAgent().generate(_app(tmp_path))
        flow = yaml.safe_load(_files(out)[".github/workflows/ci.yml"])
        setup = next(s for s in flow["jobs"]["build"]["steps"]
                     if "setup-node" in str(s.get("uses", "")))
        assert str(setup["with"]["node-version"]) == NODE_IMAGE.split(":")[1].split("-")[0]

    def test_ci_runs_the_generated_tests_and_fails_on_them(self, tmp_path):
        """They assert now, so a failure has to fail the build."""
        out = DeploymentAgent().generate(_app(tmp_path))
        workflow = _files(out)[".github/workflows/ci.yml"]
        assert "node --test" in workflow
        # The workflow no longer claims the suite proves nothing. (It still
        # mentions test.todo, in a comment explaining what it replaced, so
        # the check is on the claim rather than on the word.)
        assert "assert nothing" not in workflow
        assert "would prove nothing" not in workflow


class TestDockerfiles:

    def test_the_backend_image_floor_is_node_22(self, tmp_path):
        """node:sqlite is a built-in from 22.5; older fails at require()."""
        out = DeploymentAgent().generate(_app(tmp_path))
        froms = [line for line in _files(out)["backend/Dockerfile"].splitlines()
                 if line.startswith("FROM ")]
        assert froms == [f"FROM {NODE_IMAGE}"]

    def test_the_frontend_build_does_not_ship_the_toolchain(self, tmp_path):
        out = DeploymentAgent().generate(_app(tmp_path))
        dockerfile = _files(out)["frontend/Dockerfile"]
        assert dockerfile.count("FROM ") == 2
        assert "--from=build" in dockerfile

    def test_nginx_proxies_api_to_the_backend_service(self, tmp_path):
        """What vite.config.js does in development, by another route."""
        out = DeploymentAgent().generate(_app(tmp_path))
        conf = _files(out)["frontend/nginx.conf"]
        assert f"proxy_pass http://backend:{BACKEND_PORT}" in conf
        # a single-page build 404s on refresh without this
        assert "try_files $uri $uri/ /index.html" in conf

    def test_the_database_and_env_stay_out_of_the_image(self, tmp_path):
        out = DeploymentAgent().generate(_app(tmp_path))
        ignore = _files(out)["backend/.dockerignore"]
        assert "*.db" in ignore
        assert ".env" in ignore


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

class TestWriting:

    def test_every_file_lands_beside_the_application(self, tmp_path):
        root = _app(tmp_path)
        artifact, report = generate_and_write(root)
        assert report["skipped"] == []
        for relative in report["written"]:
            assert (root / relative).is_file()
        assert "docker-compose.yml" in report["written"]
        assert ".github/workflows/ci.yml" in report["written"]

    def test_a_refused_stack_writes_nothing(self, tmp_path):
        root = _app(tmp_path)
        artifact, report = generate_and_write(root, stack="rails")
        assert report is None
        assert not (root / "docker-compose.yml").exists()

    def test_an_escaping_path_is_refused(self, tmp_path):
        """Not model output today, but the guard costs nothing and the day
        this stage becomes model-driven it is already there."""
        from agents.deployment_agent import write_deployment
        root = _app(tmp_path)
        report = write_deployment(
            {"files": [{"path": "../escaped.txt", "content": "x"},
                       {"path": "ok.txt", "content": "y"}]}, root)
        assert report["written"] == ["ok.txt"]
        assert report["skipped"] == ["../escaped.txt"]
        assert not (tmp_path / "escaped.txt").exists()


# ---------------------------------------------------------------------------
# Against the real generator
# ---------------------------------------------------------------------------

class TestAgainstTheRealScaffold:
    """The templates are derived from facts about the generated code, so they
    are checked against the generator rather than only against a stand-in."""

    @pytest.fixture
    def scaffolded(self, tmp_path):
        from utils.code_scaffold import build_scaffold_files
        requirements = {
            "project_name": "Demo",
            "features": [{"id": "F1", "name": "List", "description": "d",
                          "priority": "high"}],
            "technical_requirements": {"platform": ["web"]},
            "database_schema": {"tables": [
                {"name": "items", "purpose": "p", "columns": [
                    {"name": "id", "type": "integer", "pk": True},
                    {"name": "title", "type": "varchar"}]}]},
        }
        design = {"screens": [{"name": "Home", "purpose": "p",
                               "key_components": []}]}
        files = build_scaffold_files(requirements, design,
                                     requirements["database_schema"])
        root = tmp_path / "app"
        for relative, content in files.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return root

    def test_the_generated_app_honours_db_path(self, scaffolded):
        """If this ever regresses, the volume stops protecting the data."""
        assert inspect_app(scaffolded)["honours_db_path"] is True

    def test_deployment_of_the_generated_app_claims_persistence(self, scaffolded):
        out = DeploymentAgent().generate(scaffolded)
        assert "error" not in out
        assert not any(n.startswith("DATA LOSS") for n in out["notes"])
        assert out["services"] == ["backend", "frontend"]

    def test_the_port_matches_the_generated_server(self, scaffolded):
        """Read from the generated file, not from our own constant."""
        server = (scaffolded / "backend" / "server.js").read_text()
        assert f"process.env.PORT || {BACKEND_PORT}" in server
