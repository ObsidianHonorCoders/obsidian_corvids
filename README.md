# Obsidian Corvids

[![CI](https://github.com/ObsidianHonorCoders/obsidian_corvids/actions/workflows/ci.yml/badge.svg)](https://github.com/ObsidianHonorCoders/obsidian_corvids/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![License](https://img.shields.io/github/license/ObsidianHonorCoders/obsidian_corvids)

A self-hosted, zero-trust LLM chat app: a local Ollama model answers executive questions by calling CFO, CISO, CMO and COO tools. Nothing is published on host ports, and Ollama runs on an internal-only network.

## Highlights

- **Defensive tool-calling:** model-requested tool calls are treated as untrusted. They are validated (known tool, no duplicates, no arguments) and must match the executive domains inferred from the query. Input, history, tool output, tool-call and token budgets are all capped ([orchestrator.py](orchestrator.py)).
- **Zero-trust access:** the Cloudflare Access JWT (signature, issuer, audience, claims) is validated on every Streamlit rerun, on top of Access protecting the hostname ([runtime.py](runtime.py)).
- **Abuse resistance:** SQLite-backed admission control with hashed identities, 10 requests/minute per identity and one concurrent inference per host.
- **Network-segmented deployment:** Docker Compose with separate ingress, backend and egress networks; Ollama is internal-only and signing keys are fetched via a Squid proxy allowing only TLS to `*.cloudflareaccess.com`.
- **Supply-chain hygiene:** hash-pinned lock files, image digest pinning, `pip-audit`, Ruff, and Dependabot.
- **Tested and gated in CI:** unit tests for orchestration, runtime and deployment policy, plus Compose policy validation and a Docker build on every push.

### Architecture

```mermaid
flowchart LR
    U([User]) --> CF[Cloudflare Access + Tunnel]
    CF -->|ingress network| APP[Streamlit app<br/>JWT check + rate limit]
    APP --> ORCH[Orchestrator<br/>routing + budgets]
    ORCH --> TOOLS[CFO / CISO / CMO / COO<br/>simulated tools]
    ORCH -->|backend network, internal only| OLL[(Ollama<br/>local model)]
    APP -->|egress network| SQ[Squid proxy<br/>CONNECT 443 to *.cloudflareaccess.com]
    SQ --> KEYS[Cloudflare signing keys]
    APP --> DB[(SQLite<br/>admission state)]
```

### Request Flow

```mermaid
sequenceDiagram
    participant U as User
    participant A as Streamlit app
    participant O as Orchestrator
    participant M as Ollama model
    participant T as Tools
    U->>A: Question (via Cloudflare Access)
    A->>A: Validate JWT, admit request (rate + concurrency)
    A->>O: run(query, history)
    O->>M: chat(messages, tools)
    M-->>O: tool_calls
    O->>O: Validate calls against query domains
    O->>T: Execute validated tools (bounded)
    T-->>O: Simulated JSON
    O->>M: chat(with tool results, no tools)
    M-->>O: Final answer
    O-->>A: Turn
    A-->>U: Answer, labelled as simulated
```

## Overview

Obsidian Corvids is a Python 3.12 Streamlit chat UI. An Ollama-hosted model orchestrates four deterministic demo-data tools (CFO, CISO, CMO, COO). It is not a multi-agent system, has no database for business data, and does not connect to live business or security systems. Treat all output as simulated; do not use it for business, security, audit, or compliance decisions.

## Architecture And Runtime

- Application: Python, Streamlit, Ollama Python client, and PyJWT with cryptography for Cloudflare Access JWT validation. There is no React/Node frontend or web API framework.
- Model: Ollama runs locally in Compose and pulls the configured model into a persistent named volume. Model inference capacity and hardware requirements depend on the chosen model and have not been load-tested.
- State: SQLite stores hashed identities and request admission records in the `admission_state` volume. Chat history remains in Streamlit session state. There is no PostgreSQL, MySQL, Redis, MongoDB, or application-data database.
- Networking: Compose publishes no host ports. `cloudflared` reaches only the app through the ingress network; Ollama is on a separate internal backend network. The app reaches Cloudflare Access signing keys through a Squid proxy restricted to TLS CONNECT on port 443 for `*.cloudflareaccess.com`.
- Authentication: Production is the default. The app validates Access JWT signature, issuer, audience, and required claims on every rerun. Cloudflare Access must also protect the public hostname. Development mode bypasses authentication and must never be exposed.
- Limits: Requests are limited to 10 per identity per minute and one concurrent inference per host. Inputs are capped at 1,500 characters; conversation history and model/tool outputs are bounded.
- Health: The container health check polls Streamlit's `/_stcore/health`; Compose starts the app only after Ollama is healthy and the configured model pull has completed. This is a container readiness check, not an externally exposed monitoring API.
- Storage/scaling: The named volumes are local-host storage. SQLite admission state coordinates processes sharing that host volume but is not a multi-host coordination service.

## Local Development

Requirements: Python 3.12, Ollama, and the `llama3.2` model.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.lock
ollama pull llama3.2
$env:APP_ENV = "development"
python -m streamlit run app.py
```

Local development mode has no authentication. Keep it bound to loopback and never publish it. Unset `APP_ENV` selects production mode, which requires `CF_ACCESS_TEAM` and `CF_ACCESS_AUD`. Locally, `OLLAMA_HOST` defaults to `http://127.0.0.1:11434`; Compose supplies its private service address.

## Tests And Dependency Updates

```powershell
python -m pip install --require-hashes -r requirements-dev.lock
python -m unittest discover -s tests -v
ruff check app.py orchestrator.py runtime.py tools.py deploy tests
pip-audit -r requirements.lock
```

The GitHub Actions workflow runs tests, lint, dependency auditing, Compose policy validation, and a Docker image build. `requirements.txt` and `requirements-dev.txt` are version-range inputs; deployment and CI install from hash-pinned lock files. Refresh locks deliberately with:

```powershell
python -m pip install --require-hashes -r requirements-dev.lock
pip-compile --allow-unsafe --generate-hashes --resolver=backtracking --output-file=requirements.lock requirements.txt
pip-compile --allow-unsafe --generate-hashes --resolver=backtracking --output-file=requirements-dev.lock requirements-dev.txt
```

## Ubuntu 24.04 Deployment

Prerequisites: Docker Engine with Compose v2, a Cloudflare account with Zero Trust enabled, a hostname in Cloudflare DNS, and the Cloudflare Access/tunnel values described below. Keep `.env` and the tunnel token readable only by deployment administrators. Do not expose port 8501 on the host.

### 1. Prepare Cloudflare

1. In Cloudflare Zero Trust, create a remotely managed Tunnel and copy its tunnel token from the connector setup screen. The Compose service uses token-file authentication; it does not need a local tunnel credentials JSON file.
2. Create a self-hosted Access application for the hostname and an explicit allow policy for the intended users. Confirm the policy is deny-by-default for everyone else. Record the team slug and this application's AUD tag.
3. Configure the tunnel public hostname to route to `http://app:8501`. Enable **Protect with Access** for the route where available. The app independently validates the forwarded Access JWT as defense in depth.

### 2. Pin Image Digests And Configure Secrets

Clone the repository and copy the template:

```bash
git clone <repository-url>
cd obsidian_corvids
cp .env.example .env
chmod 600 .env
```

Resolve the exact images from trusted registries, then set the four corresponding variables in `.env` to the returned `name@sha256:...` values. Use cloudflared 2025.4.0 or later for token-file support.

```bash
for image in python:3.12-slim ollama/ollama:latest cloudflare/cloudflared:latest ubuntu/squid:latest; do
  docker pull "$image"
  docker image inspect --format '{{index .RepoDigests 0}}' "$image"
done
```

Set `CF_ACCESS_TEAM` and `CF_ACCESS_AUD` in `.env`. Keep the model default or change `OLLAMA_MODEL` to a model available from Ollama. Then create the private tunnel token file; the shell prompt does not echo the token:

```bash
install -d -m 700 secrets
read -rsp 'Cloudflare Tunnel token: ' CLOUDFLARED_TOKEN
printf '%s' "$CLOUDFLARED_TOKEN" > secrets/cloudflared-token
unset CLOUDFLARED_TOKEN
chmod 600 secrets/cloudflared-token
```

The required image digests, Access identifiers, and tunnel token cannot be supplied safely as repository defaults: they are specific to the registries and Cloudflare account. The preflight rejects example values instead of silently launching an unauthenticated service.

### 3. Validate And Start

```bash
python3 deploy/check_compose.py
docker compose up --build -d
docker compose ps
docker compose logs -f app cloudflared
```

Compose pulls Ollama's model before starting the app, so the first start can take several minutes and requires sufficient disk/RAM (and compatible GPU configuration if desired). Confirm `app` and `cloudflared` are healthy, then open the hostname. Verify an unauthenticated browser is denied and an authorized user can chat. Also verify the origin has no published host port and Ollama is not reachable through the public hostname.

On future deployments, update the digest pins intentionally and use `docker compose up --build -d`; preserve or back up `ollama_models` and `admission_state` as required. `docker compose down` preserves named volumes; `docker compose down -v` deletes them.

## Locally Managed Tunnel Configuration

[deploy/cloudflared-config.example.yml](deploy/cloudflared-config.example.yml) shows the equivalent ingress mapping for a locally managed tunnel. It is an example, not wired into the default Compose service: that service uses a remotely managed tunnel token stored in `secrets/cloudflared-token`. The supported deployment above starts `cloudflared tunnel --no-autoupdate run --token-file ...` automatically and avoids installing `cloudflared` on the host.

If you choose a locally managed tunnel, the connector must run on both the `obsidian-ingress` and `obsidian-egress` Docker networks so it can resolve `app:8501` and reach Cloudflare. Do not run a host-installed connector with the example `http://app:8501` target; Docker service names are not resolvable from the host. Create/authorize and route the tunnel with `cloudflared tunnel login`, `cloudflared tunnel create <NAME>`, and `cloudflared tunnel route dns <TUNNEL_ID> app.example.com`, then use `cloudflared tunnel run <TUNNEL_ID>` from a connector attached to those networks. Stop the default Compose `cloudflared` service first unless intentionally running multiple connectors for the same tunnel.

## Operations And Known Limits

- This is a single-host demo deployment, not a highly available service. There is no application data backup requirement today, but protect the Ollama model and SQLite state volumes according to your recovery policy.
- The SQLite limiter cannot coordinate replicas on separate hosts. Use a shared admission store such as Redis before multi-host scaling; Redis is not currently required or included.
- The app has no user/session database, external business API, object storage, or real-data integration. Chat history is browser-session state and is not durable.
- App logs avoid prompt/token content and expose generic errors; Docker uses bounded JSON log rotation. Configure host disk/GPU monitoring, alerts, backups, incident response, and an image update/rollback process before treating the service as production-critical.
- CORS and Streamlit XSRF protection remain enabled in `.streamlit/config.toml`. Authentication, request bounds, tool selection validation, and per-identity admission limits are implemented in the app. `pip-audit` runs in CI; image CVE scanning and live Cloudflare policy tests require deployment credentials/infrastructure and are not run by repository CI.
- Any future real-data integration needs per-user/tenant authorization, least-privilege connectors, provenance/freshness, audit and retention controls, and security testing. The current tools must remain demo-only.
