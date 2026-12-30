# DeepECheck Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run a private DeepInfra monitor on Daedalus.

**Architecture:** One FastAPI worker serves Greek UI and MCP from shared SQLite observations. A scheduler polls without browser activity and drains a signed webhook outbox.

**Tech Stack:** Python 3.13, FastAPI, official mcp SDK, SQLite, vanilla JS, pytest, Docker Compose.

**Spec:** docs/superpowers/specs/2026-12-30-deepecheck-design.md (read in full)

## Global Constraints
Read only public DeepInfra data, no inference or LiteLLM edits. Greek UI. No secrets in git. One worker, private loopback, no shared infrastructure edits. Implement all linked spec rules.

## Review Focus
- Missing rates vs real zero
- Expired discounts and changed mix
- Partial catalog vs removal
- Retry after restart without duplicate alerts
- Untrusted names safely rendered and serialized

---
### Task 1: Single-container application and integration suite
**Files:** `catalog.py` normalization, recommendations and YAML; `monitor.py` persistent schedule, observations, notifications; `app.py` auth, web API, SDK; `static/` UI; `tests/` pytest; `requirements.txt`, `Dockerfile`, `compose.yaml`, `.gitignore`, `.dockerignore`, `README.md`.

**Interfaces:** consumes GET https://api.deepinfra.com/models/list; produces app:app port 8000, GET /health, GET /api/state, GET /, POST /mcp (seven tools per spec). WEB_PASSWORD for Basic user admin, MCP_TOKEN separate, HERMES_URL and HERMES_SECRET optional. Host 127.0.0.1:18761, service app. SQLite in /data. Document API in README.

- [ ] Write failing pytest cases before each slice. test_rates: `assert mixed == Decimal('0.108')` at 80% with 9e-6/1.8e-5 cents; `assert unknown is None and free == 0`; test_expired: `assert effective == base`; test_mix: `assert not events`; test_partial: `assert snapshot == previous`; test_retry: `assert delivered_ids == [event_id]`; test_yaml: `assert parsed_id == 'openai/'+name`; test_auth: `assert anonymous.status_code == 401`. Cover timing, capabilities, SDK, CSRF, signed webhook and UI too.
- [ ] Run `python -m pytest -q` for each red case: expect missing behavior.
- [ ] Implement `catalog.normalize(raw:dict, now:int, mix:int)->dict` and shared queries, verify against live source. Use Decimal and safe serialization.
- [ ] Implement `monitor.Monitor.tick(now:int)->None` with atomic snapshots, persisted deadlines, recovery and idempotent delivery. Verify signature against Hermes source.
- [ ] Implement `app:app` and responsive UI with filters, history, comparison and one-click copy. Package as specified and document operation and rollback.
- [ ] Run `python -m pytest -q` expecting green; exercise UI in browser and real SDK against ephemeral local service.
- [ ] Commit scoped sources and tests with `git commit -m 'Build DeepECheck monitor, dashboard and MCP service'`.

## Release (controller)
- [ ] Review branch. Transfer git archive to /opt/deepecheck, provision local .env mode 600. Run `docker compose config -q && docker compose up -d --build --wait`; expect healthy, verify live baseline, restart, scheduled tick and authenticated MCP. Leave external delivery disabled until destination selected.
- [ ] Push feature/deepecheck to origin without force, compare remote and local SHA.
