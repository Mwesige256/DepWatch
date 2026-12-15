# DepWatch Implementation Roadmap

Each milestone ends with its tests passing when run, not merely written. A milestone is complete only when:

1. Its acceptance criteria below are met.
2. The test suite passes locally and in CI.
3. The threat model and relevant design documents match the code.

## Decisions recorded

| Date | Decision |
|---|---|
| 2026-12-14 | Dependency analysis uses declared specs and lockfiles; lockfiles take priority for resolved versions. Unsupported formats are documented and reported, never ignored. |
| 2026-12-14 | Python 3.11 or newer is required. |
| 2026-12-14 | License: Apache License, Version 2.0. |
| 2026-12-14 | Flask, SQLAlchemy 2.x, and plain SQLite; no Flask-SQLAlchemy. |
| 2026-12-14 | API paths are versioned under `/api/v1`. |
| 2026-12-14 | Docker and Compose move from M0 to M9. M0 scope is the list in the project brief (scaffolding, factory, configuration, SQLite, health, tests, CI, README). |
| 2026-12-14 | M1 analyses are synchronous. Persisted analyses, opaque UUIDv7 identifiers, and the analyzed commit SHA are in M1. `202 Accepted` is reserved for M6 asynchronous processing. Reuse of a completed analysis returns `200` with `reused: true`, not `409`. |
| 2026-12-15 | M1 hardening, approved by the project owner. (1) Total cap of 13 s per network attempt, enforced by a monotonic timer that aborts the socket (N-1). (2) Admission control: 4 concurrent analyses per process by default, refusals return `503 analysis_capacity` and store nothing (N-4). (3) The M1 budget stays at 10 network attempts, because M1 needs at most 9. The approved 39-attempt budget applies to M2 (D1). (4) Fixture waiver accepted: 3 recorded and 7 labelled synthetic fixtures (`docs/reviews/m1-fixture-waiver.md`). |
| 2026-12-14 | M1 outbound limits: connect timeout 3 s, read timeout 10 s, at most 2 retries with backoff and jitter, 1 MiB metadata and 10 MiB tree size caps, at most 10 GitHub requests per analysis. Cache TTLs: repository metadata 5 min, tree 10 min. The cache holds at most 1,000 entries. |
| 2026-12-14 | M1 manifest parsing is not in M1. It stays in M2, as this roadmap already states. |

## M0: Scaffolding — complete when the tests pass

**Scope:** repository layout; `pyproject.toml`; Apache-2.0 license and NOTICE; application factory; typed configuration; SQLite connection management; health endpoint; uniform error responses; security headers; pytest suite; Ruff linting and formatting; GitHub Actions CI; README; design documents.

**Acceptance criteria:**

- `create_app()` builds the application from explicit or environment configuration and fails on invalid settings.
- `GET /api/v1/health` returns 200 with a reachable SQLite database and 503 without one, and never exposes driver errors.
- Errors on every route return the JSON error shape.
- Security headers are present on every response.
- Foreign-key enforcement is on for every SQLite connection.
- CI passes on Python 3.11, 3.12, and 3.13.

**Not in M0 (deliberately):** repository analysis, GitHub client, parsers, OSV, scoring, frontend, Docker, `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, and domain database tables.

## M1: Input validation and GitHub integration

- Strict GitHub URL validation and normalization (T-01, T-06).
- Outbound HTTP guard: fixed hosts, timeouts, size limits, no cross-host redirects (T-20 to T-22).
- GitHub client for repository metadata and default-branch file tree, with token from environment only (T-30).
- Cache layer for upstream responses with TTLs and ETags (T-23).
- `repositories`, `analyses` (M1 columns), and `cache_entries` tables; Alembic is deferred to M6.
- Analysis endpoints: `POST /api/v1/analyses` and `GET /api/v1/analyses/{id}`, executed synchronously. Analysis data from later milestones (summary, scores, manifests) is returned as `null` with coverage marked `not_implemented`.
- Truncated GitHub trees produce an `incomplete` analysis (T-15).
- **Out of M1:** manifest and lockfile parsing (M2), registry lookups (M3), OSV (M4), scoring (M5), background worker and 202 responses (M6).
- **Acceptance:** recorded fixtures for the GitHub client, sanitized from public responses; tests that reject SSRF attempts (hosts, schemes, credentials, redirects, IP literals, encoded characters); tests for timeouts, retry limits, response-size limits, the per-analysis request budget, truncated trees, and cache expiry and pruning; no code from the analyzed repository is executed.
- **Specification:** `docs/API.md` section 3, `docs/DATABASE_SCHEMA.md`, and `docs/ARCHITECTURE.md` section 6.1 are the contract for M1.

## M2: Manifest and lockfile parsers

- `package.json`, `requirements.txt`, `pyproject.toml` (PEP 621) declared-spec parsers.
- `package-lock.json` (v2 and v3) resolution parser; then `uv.lock` and `poetry.lock`.
- Unsupported-format detection and reporting (see `docs/MANIFESTS.md`).
- Size limits and malformed-input handling (T-11).
- **Acceptance:** parser tests over valid, malformed, oversized, and adversarial inputs; no parser imports `yaml` or uses `eval`.

## M3: Registry lookups

- npm and PyPI latest-version and release-date lookups with caching.
- Name normalization (PEP 503 for PyPI).
- `dependencies` table populated with update status and confidence.
- **Acceptance:** `update_status` is `unknown` (never `current`) whenever a lookup fails; recorded registry fixtures.

## M4: OSV advisories

- Batched OSV queries for resolved versions only.
- Advisory normalization: identifiers, aliases, severity as provided, affected ranges, fixed versions, sources.
- `advisories` table and endpoint; coverage note on every response (T-14).
- **Acceptance:** dependencies without resolved versions are reported as not checked, never as clean.

## M5: Scoring and license intelligence

- Health, security, and license scores with stored explanations and method version.
- License findings: missing license, unfamiliar or copyleft-looking expressions flagged for manual review. No legal conclusions.
- **Acceptance:** every score is reproducible from stored inputs; golden tests for scoring; the explanation text matches the implemented formula.

## M6: Analysis lifecycle, history, and rate limiting

- Analysis submission (202), background worker with concurrency cap, status transitions, recovery of interrupted analyses (T-60).
- Per-IP rate limiting (T-05); history endpoints; Alembic migrations introduced.
- Limits on manifests and dependencies per analysis (T-52).
- **Acceptance:** concurrent submissions for the same repository are handled; a restart leaves no analysis in `running`.

## M7: Frontend

- Static HTML, CSS, and ES modules: repository form, analysis view, dependency table, dependency relationship overview, history.
- Design direction as specified: warm neutral background, forest-green accents, graphite text, subtle borders, responsive tables.
- Strict CSP on HTML responses; `textContent` for all server data (T-43).
- JavaScript unit tests for scoring display and formatting logic.
- **Acceptance:** keyboard navigation and visible focus; tables usable on a 360 px wide viewport; no inline scripts.

Note on "dependency visualization": the first release shows counts, direct versus transitive, and outdated distribution as simple accessible charts (SVG). A full graph of transitive relationships requires lockfile graph data and is evaluated after M2.

## M8: Exports

- JSON, CSV, and Markdown exports with injection-safe CSV (T-07) and safe filenames.
- **Acceptance:** round-trip tests for JSON; CSV tests include formula-like cells.

## M9: Release readiness

- Dockerfile (non-root, slim base, WSGI server), `docker-compose.yml`, and a volume for the database.
- GitHub Actions: container build, secret scan, dependency audit, Dependabot configuration.
- `CONTRIBUTING.md`, `SECURITY.md` (private vulnerability reporting), `CODE_OF_CONDUCT.md`.
- Finalized API and architecture documentation; retention controls (T-50).
- **Acceptance:** `docker compose up` yields a healthy service on a clean machine; a full analysis of a sample repository works end to end with recorded upstream data.

## Review points

- After M2: reassess the dependency graph feature and the lockfile second wave.
- After M4: review the threat model for OSV-related risks.
- After M7: review the frontend CSP and the list of exposed endpoints.
