"""The deployment stage: a generated application made runnable by someone else.

Why this exists
---------------
The objective names nine organizational functions. Eight had something behind
them; deployment had nothing -- not an agent, not a template, not a line. The
implementation stage wrote an application to disk and stopped there, so the
work ended at "here are some files" and never reached "here is how this runs
on a machine that is not yours".

Why it makes no model call
--------------------------
Deploying a KNOWN stack is a template problem, not a reasoning problem. The
implementation stage emits one stack (``node-express-sqlite``: Express over
``node:sqlite``, a Vite/React front end), and the correct Dockerfile for it is
determined by facts this module can read rather than guess:

  * ``backend/package.json`` declares ``engines.node >= 22.5.0``, because
    ``node:sqlite`` is a built-in module from 22.5 -- so the base image floor
    is fixed, not a choice;
  * ``server.js`` reads ``process.env.PORT`` with a default of 4000, so the
    exposed port and the proxy target are fixed;
  * ``db.js`` opens ``app.db`` beside the code and replays ``schema.sql`` on
    every boot, so the data needs a named volume or it dies with the container;
  * ``server.js`` already serves ``/api/health``, so the healthcheck has a
    real endpoint rather than an invented one;
  * ``vite.config.js`` proxies ``/api`` to port 4000 in development, so the
    production reverse proxy has to do the same thing by another route.

A model asked to produce these would sometimes get them right and sometimes
invent a port, a base image or a volume path, at a cost per run, and nothing
in the output would say which had happened. Templates derived from the files
themselves are free, repeatable, and verifiable. Where that reasoning stops
being true -- an unknown stack -- this module says so instead of guessing: see
``UNSUPPORTED_NOTE``.

What it is NOT
--------------
It is not a seventh evaluation artifact. ``STEP_KEYS`` is deliberately
untouched: adding a key there would change the artifact set every stored run
was measured on, and would make the CREWAI/NOCREW comparison incomparable with
everything already collected. Deployment is a stage of the application the
organization builds, not one of the six specifications the study measures.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# The stack the implementation stage emits. Kept as a constant rather than
# imported, so a change there surfaces here as an explicit mismatch rather
# than silently producing a Dockerfile for the wrong runtime.
SUPPORTED_STACK = "node-express-sqlite"

# `node:sqlite` is a built-in from Node 22.5, and the generated
# backend/package.json says so in `engines`. The image floor follows from
# that; it is not a preference.
NODE_IMAGE = "node:22-alpine"
NGINX_IMAGE = "nginx:1.27-alpine"

BACKEND_PORT = 4000          # server.js: process.env.PORT || 4000
FRONTEND_PORT = 8080         # nginx inside the container listens on 80

UNSUPPORTED_NOTE = (
    "The deployment templates are written for the {supported} stack. This "
    "application reports stack {found!r}, so no Dockerfile was generated: a "
    "guessed base image or port is worse than none, because it looks "
    "deployable and is not."
)


# ---------------------------------------------------------------------------
# What the written application actually contains
# ---------------------------------------------------------------------------
def inspect_app(root: Path) -> Dict[str, Any]:
    """Read the generated application and report what can be deployed.

    Deployment is derived from the files on disk rather than from the
    requirements, because the requirements say what was wanted and the files
    say what was built. A project whose design had no screens has no front end
    to serve, and a compose file naming a service that does not exist fails at
    the worst possible moment -- on someone else's machine.
    """
    backend = root / "backend"
    frontend = root / "frontend"
    found: Dict[str, Any] = {
        "has_backend": (backend / "server.js").is_file(),
        "has_frontend": (frontend / "package.json").is_file(),
        "has_sqlite": (backend / "db.js").is_file(),
        # Whether the database path can be moved out of the image. This is
        # read, not assumed: an application generated before db.js honoured
        # DB_PATH hardcodes `path.join(__dirname, "app.db")`, so a volume
        # mounted at /app/data would be mounted and never written to, and the
        # data would vanish on every rebuild while the compose file looked
        # like it was protecting it. That is the failure this check exists to
        # refuse to paper over.
        "honours_db_path": False,
        "node_engine": "",
        "backend_port": BACKEND_PORT,
        "project_name": "",
    }
    try:
        found["honours_db_path"] = "process.env.DB_PATH" in (
            backend / "db.js").read_text(encoding="utf-8")
    except OSError:
        pass
    try:
        manifest = json.loads((backend / "package.json").read_text(encoding="utf-8"))
        found["node_engine"] = (manifest.get("engines") or {}).get("node", "")
        found["project_name"] = str(manifest.get("name") or "")
    except (OSError, ValueError):
        pass
    if not found["project_name"]:
        try:
            manifest = json.loads((frontend / "package.json").read_text(encoding="utf-8"))
            found["project_name"] = str(manifest.get("name") or "")
        except (OSError, ValueError):
            found["project_name"] = "app"
    # The manifests are named "<project>-backend" / "<project>-frontend", and
    # the volume belongs to the project rather than to one of its services.
    for suffix in ("-backend", "-frontend"):
        if found["project_name"].endswith(suffix):
            found["project_name"] = found["project_name"][: -len(suffix)]
    found["project_name"] = found["project_name"] or "app"
    return found


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------
def _backend_dockerfile() -> str:
    return f"""# Backend: Express over node:sqlite.
# The base image floor is Node 22 because `node:sqlite` is a built-in from
# 22.5 and backend/package.json declares engines.node >= 22.5.0. An older
# image fails at require("node:sqlite"), at boot, with a confusing message.
FROM {NODE_IMAGE}

WORKDIR /app

# Manifests first, so a code change does not invalidate the dependency layer.
COPY package*.json ./
# `npm ci` when there is a lockfile, `npm install` when there is not. The
# generated project has one; a hand-edited copy may not.
RUN if [ -f package-lock.json ]; then npm ci --omit=dev; \\
    else npm install --omit=dev; fi

COPY . .

# app.db lives beside the code and is recreated from schema.sql on boot, so
# without a volume every restart silently discards the data. The volume is
# declared in docker-compose.yml; this marks the path it has to cover.
VOLUME ["/app/data"]
ENV PORT={BACKEND_PORT} \\
    DB_PATH=/app/data/app.db

EXPOSE {BACKEND_PORT}
CMD ["node", "server.js"]
"""


def _frontend_dockerfile() -> str:
    return f"""# Front end: built with Node, served by nginx.
# Two stages on purpose -- the build toolchain is large and has no business
# being in the image that faces the network.
FROM {NODE_IMAGE} AS build
WORKDIR /app
COPY package*.json ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY . .
RUN npm run build

FROM {NGINX_IMAGE}
# vite.config.js proxies /api to the backend in development. In production
# the dev server is gone, so nginx has to do the same job; nginx.conf does it.
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
"""


def _nginx_conf() -> str:
    return f"""server {{
    listen 80;
    server_name _;

    root /usr/share/nginx/html;
    index index.html;

    # The app is a single-page React router build, so any path that is not a
    # real file has to fall back to index.html or a page refresh 404s.
    location / {{
        try_files $uri $uri/ /index.html;
    }}

    # The same proxy vite.config.js provides in development, by the hostname
    # docker-compose gives the backend service.
    location /api/ {{
        proxy_pass http://backend:{BACKEND_PORT};
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }}
}}
"""


def _compose(found: Dict[str, Any]) -> str:
    name = found.get("project_name") or "app"
    services: List[str] = []
    if found["has_backend"]:
        services.append(f"""  backend:
    build: ./backend
    environment:
      PORT: "{BACKEND_PORT}"
      DB_PATH: /app/data/app.db
    volumes:
      # Named, not a bind mount: the database has to survive `down` and `up`
      # without depending on a path that exists on one developer's machine.
      - {name}-data:/app/data
    ports:
      - "{BACKEND_PORT}:{BACKEND_PORT}"
    healthcheck:
      # server.js already serves /api/health, so this checks the application
      # rather than merely whether the process is alive.
      test: ["CMD", "node", "-e", "fetch('http://localhost:{BACKEND_PORT}/api/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]
      interval: 10s
      timeout: 3s
      retries: 5
      start_period: 10s
    restart: unless-stopped""")
    if found["has_frontend"]:
        depends = ""
        if found["has_backend"]:
            # Waiting for healthy, not merely started: nginx starting before
            # the API is up gives a first page load that fails for no visible
            # reason.
            depends = """
    depends_on:
      backend:
        condition: service_healthy"""
        services.append(f"""  frontend:
    build: ./frontend
    ports:
      - "{FRONTEND_PORT}:80"{depends}
    restart: unless-stopped""")

    volumes = f"\nvolumes:\n  {name}-data:\n" if found["has_backend"] else ""
    return ("# Generated by the deployment stage. One command brings the whole\n"
            "# application up: `docker compose up --build`.\n"
            "services:\n" + "\n\n".join(services) + "\n" + volumes)


def _dockerignore() -> str:
    return """node_modules
npm-debug.log
*.db
dist
.env
.git
.DS_Store
"""


def _env_example(found: Dict[str, Any]) -> str:
    lines = ["# Copy to .env and adjust. Nothing here is a secret yet; keep it",
             "# that way -- .env is in .dockerignore and must stay out of git."]
    if found["has_backend"]:
        lines += [f"PORT={BACKEND_PORT}",
                  "DB_PATH=/app/data/app.db"]
    if found["has_frontend"]:
        lines += [f"# The browser reaches the API through nginx on the same",
                  f"# origin, so no API base URL is needed in production.",
                  f"FRONTEND_PORT={FRONTEND_PORT}"]
    return "\n".join(lines) + "\n"


def _ci_workflow(found: Dict[str, Any]) -> str:
    steps = []
    if found["has_backend"]:
        steps.append("""      - name: Backend install
        working-directory: backend
        run: npm ci || npm install

      - name: Backend syntax check
        working-directory: backend
        # `node --check` parses every file without running it. Cheaper than
        # the test run below and it covers every file, including the ones no
        # test imports.
        run: |
          find . -name '*.js' -not -path './node_modules/*' -print0 \\
            | xargs -0 -n1 node --check

      - name: Backend tests
        working-directory: backend
        # These assert: the implementation stage generates a round trip per
        # table against the real app on an ephemeral port. A failure here
        # fails the build, which is the point -- the suite used to be
        # `test.todo()` lines that passed unconditionally.
        run: |
          if ls *.test.js >/dev/null 2>&1 || ls test/*.js >/dev/null 2>&1; then
            node --test
          else
            echo "no test files in this application"
          fi""")
    if found["has_frontend"]:
        steps.append("""      - name: Frontend install
        working-directory: frontend
        run: npm ci || npm install

      - name: Frontend build
        working-directory: frontend
        # A build is the front end's real check: a broken import or a missing
        # component fails here rather than in a user's browser.
        run: npm run build""")

    body = "\n\n".join(steps) or "      - run: echo \"nothing to build\""
    node_major = NODE_IMAGE.split(":")[1].split("-")[0]
    return f"""# Generated by the deployment stage.
name: CI

on:
  push:
  pull_request:

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-node@v4
        with:
          # Must match the Dockerfile. node:sqlite is a built-in from 22.5, so
          # an older runtime would pass CI and fail in the container.
          node-version: "{node_major}"

{body}
"""


def _deploy_doc(found: Dict[str, Any], services: List[str]) -> str:
    urls = []
    if found["has_frontend"]:
        urls.append(f"- Application: http://localhost:{FRONTEND_PORT}")
    if found["has_backend"]:
        urls.append(f"- API health:  http://localhost:{BACKEND_PORT}/api/health")
    persistence = ("""`backend/db.js` opens the path in `DB_PATH` and replays `schema.sql` on
every boot, which `CREATE TABLE IF NOT EXISTS` makes idempotent. The compose
file mounts a **named volume** at `/app/data`, so data survives
`docker compose down`. Without that volume every restart would quietly start
from an empty database -- the kind of failure that is only noticed later."""
                   if found.get("honours_db_path") else
                   """**This application does not persist its data.** `backend/db.js` hardcodes
its database path instead of reading `DB_PATH`, so the named volume this
compose file mounts at `/app/data` is never written to, and every rebuild
starts from an empty database. The volume is left in place because it is
correct for the fix, which is one line in `db.js`:

```js
const DB_PATH = process.env.DB_PATH || path.join(__dirname, "app.db");
```""")
    return f"""# Deployment

Generated by the deployment stage from the application on disk, not from the
requirements: what is deployed here is what was actually built.

## Run it

```bash
docker compose up --build
```

{chr(10).join(urls)}

## Services

{chr(10).join(f"- `{s}`" for s in services)}

## What each file is for

| File | Why |
|---|---|
| `backend/Dockerfile` | Node {NODE_IMAGE.split(':')[1]}, because `node:sqlite` is a built-in from 22.5 and `backend/package.json` requires it |
| `frontend/Dockerfile` | Two stages: build with Node, serve with nginx, so the toolchain is not exposed |
| `frontend/nginx.conf` | Does in production what `vite.config.js` does in development: serve the SPA and proxy `/api` |
| `docker-compose.yml` | Both services, a named volume for the database, and a healthcheck on `/api/health` |
| `.env.example` | The variables the containers read. Copy to `.env`; never commit `.env` |
| `.github/workflows/ci.yml` | Install, parse every backend file, build the front end |

## The database

{persistence}

## Stopping and rolling back

```bash
docker compose down            # stop, keep the data
docker compose down -v         # stop and DELETE the database volume
```

## What this does not do

No TLS, no domain, no secret store, no horizontal scaling, no managed
database. It makes the application runnable on one host with one command,
which is the step that was missing; it is not a production platform.
"""


# ---------------------------------------------------------------------------
# The agent
# ---------------------------------------------------------------------------
class DeploymentAgent:
    """Turns a written application into something another machine can run.

    Deterministic: no model call, no API key needed. The constructor still
    takes one so the stage has the same shape as every other agent and the UI
    can treat them alike.
    """

    # Role framing, kept even though nothing sends it to a model, so that this
    # stage can join a crew later without the role being invented on the spot.
    role_spec = {
        "role": "Deployment Engineer Agent",
        "goal": ("Make a generated application runnable on a machine other "
                 "than the one that built it, with one command."),
        "backstory": ("You package applications for deployment. You derive "
                      "images, ports, volumes and health checks from what the "
                      "code actually does, never from assumption."),
    }

    def __init__(self, api_key: str = "") -> None:
        self.api_key = api_key

    # ------------------------------------------------------------------
    def generate(self, app_root: Path, stack: str = SUPPORTED_STACK) -> Dict[str, Any]:
        """Deployment files for the application at ``app_root``.

        Returns a dict shaped like ``DeploymentOutputModel``, or an ``error``
        key -- the same contract every other agent in this project uses.
        """
        app_root = Path(app_root)
        if not app_root.is_dir():
            return {"error": f"no application at {app_root}"}
        if stack and stack != SUPPORTED_STACK:
            return {"error": UNSUPPORTED_NOTE.format(supported=SUPPORTED_STACK,
                                                     found=stack)}

        found = inspect_app(app_root)
        if not (found["has_backend"] or found["has_frontend"]):
            return {"error": (f"{app_root} holds neither a backend "
                              f"(backend/server.js) nor a front end "
                              f"(frontend/package.json), so there is nothing "
                              f"to deploy")}

        files: List[Dict[str, str]] = []
        services: List[str] = []
        notes: List[str] = []

        if found["has_backend"]:
            services.append("backend")
            files += [
                {"path": "backend/Dockerfile", "content": _backend_dockerfile(),
                 "purpose": "Build and run the API"},
                {"path": "backend/.dockerignore", "content": _dockerignore(),
                 "purpose": "Keep node_modules, the database and .env out of the image"},
            ]
            engine = found.get("node_engine") or ""
            if engine and "22" not in engine:
                # Stated, not silently reconciled: a mismatch here is the kind
                # of thing that passes every check and fails at boot.
                notes.append(
                    f"backend/package.json requires node {engine} but the "
                    f"image is {NODE_IMAGE}. Check the base image before "
                    f"deploying.")

        if found["has_frontend"]:
            services.append("frontend")
            files += [
                {"path": "frontend/Dockerfile", "content": _frontend_dockerfile(),
                 "purpose": "Build the SPA and serve it with nginx"},
                {"path": "frontend/nginx.conf", "content": _nginx_conf(),
                 "purpose": "Serve the SPA and proxy /api to the backend"},
                {"path": "frontend/.dockerignore", "content": _dockerignore(),
                 "purpose": "Keep node_modules and dist out of the build context"},
            ]

        files += [
            {"path": "docker-compose.yml", "content": _compose(found),
             "purpose": "Bring the whole application up with one command"},
            {"path": ".env.example", "content": _env_example(found),
             "purpose": "The variables the containers read"},
            {"path": ".github/workflows/ci.yml", "content": _ci_workflow(found),
             "purpose": "Install, parse the backend, build the front end"},
            {"path": "DEPLOY.md", "content": _deploy_doc(found, services),
             "purpose": "How to run it, and what each file is for"},
        ]

        if found["has_sqlite"] and found["honours_db_path"]:
            notes.append(
                "The database is a SQLite file recreated from schema.sql on "
                "boot. db.js reads DB_PATH, so the named volume at /app/data "
                "holds it and it survives `docker compose down`; `down -v` "
                "deletes it.")
        elif found["has_sqlite"]:
            notes.append(
                "DATA LOSS: backend/db.js hardcodes its database path instead "
                "of reading DB_PATH, so the mounted volume would never be "
                "written to and every rebuild would start from an empty "
                "database. Regenerate the application, or change db.js to "
                "`process.env.DB_PATH || path.join(__dirname, \"app.db\")`.")
        notes.append("No TLS, no domain and no secret store: one host, one "
                     "command. That is the gap this stage closes, not more.")

        urls: Dict[str, str] = {}
        if found["has_frontend"]:
            urls["app"] = f"http://localhost:{FRONTEND_PORT}"
        if found["has_backend"]:
            urls["health"] = f"http://localhost:{BACKEND_PORT}/api/health"

        return {
            "target": "docker-compose",
            "files": files,
            "services": services,
            "run_instructions": [
                "cd into the application directory",
                "cp .env.example .env",
                "docker compose up --build",
            ],
            "urls": urls,
            "notes": notes,
        }


# ---------------------------------------------------------------------------
def write_deployment(artifact: Dict[str, Any], app_root: Path) -> Dict[str, Any]:
    """Write the deployment files beside the application.

    Paths are validated the same way the implementation stage validates its
    own, even though these are not model-produced: the check costs nothing and
    the day someone makes this stage model-driven, the guard is already there.
    """
    from agents.implementation_agent import safe_relative_path

    app_root = Path(app_root)
    written: List[str] = []
    skipped: List[str] = []
    for entry in artifact.get("files") or []:
        if not isinstance(entry, dict):
            continue
        relative = safe_relative_path(str(entry.get("path") or ""))
        if relative is None:
            skipped.append(str(entry.get("path")))
            continue
        target = app_root / relative
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(entry.get("content") or ""), encoding="utf-8")
            written.append(str(relative))
        except OSError as exc:
            skipped.append(f"{relative}: {exc}")
    return {"written": written, "skipped": skipped, "root": str(app_root)}


def generate_and_write(app_root: Path, stack: str = SUPPORTED_STACK,
                       api_key: str = "") -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Generate and write in one call. Returns (artifact, write_report)."""
    artifact = DeploymentAgent(api_key).generate(Path(app_root), stack=stack)
    if "error" in artifact:
        return artifact, None
    return artifact, write_deployment(artifact, Path(app_root))
