# DepWatch Architecture

Status: M0 implemented; M1 specified (sections 6 and 6.1) and not yet implemented. Later sections describe planned structure and are marked as such.

## 1. Purpose and constraints

DepWatch analyzes public GitHub repositories and reports on dependency health, advisories, licenses, and update recommendations. Four constraints shape the design:

1. **Analyzed code is never executed.** Manifests and lockfiles are read as text. Nothing is cloned, installed, built, or imported from the analyzed repository.
2. **Outbound requests go only to fixed upstream hosts.** Users supply a repository URL; they never supply a host, so the server cannot be pointed at arbitrary addresses.
3. **Reports must be reproducible and honest.** Every score stores its inputs and its explanation. Missing data is reported as missing, not filled in.
4. **Self-hostable with minimal moving parts.** SQLite, a single Python process, no external queue or cache service in the first release.

## 2. Technology decisions

| Concern | Choice | Rationale |
|---|---|---|
| Language | Python 3.11+ | Standard library `tomllib` (3.11+) parses `pyproject.toml` without a third-party dependency. |
| Web framework | Flask 3 | Small, well understood, easy to self-host, and adequate for a REST API with modest traffic. |
| Persistence | SQLite via SQLAlchemy 2.x (core and ORM) | Zero-configuration persistence for self-hosting. SQLAlchemy keeps the door open to other engines without a rewrite, although only SQLite is supported now. |
| ORM wiring | Plain SQLAlchemy, not Flask-SQLAlchemy | The `Database` class in `depwatch.database` owns the engine, so tests can construct isolated databases without global state. |
| Frontend | Vanilla HTML, CSS, and ES modules (M7) | No build step, no framework churn, and a small attack surface. |
| Testing | pytest; Ruff for lint and format; JavaScript tests added in M7 | Conventional tooling with minimal configuration. |
| CI | GitHub Actions, matrix on Python 3.11, 3.12, and 3.13 | Verifies the stated minimum version and the current release. |

## 3. Layering

Dependencies point downward only. A layer may import from the layers below it, never from above.

```
            +---------------------------+
            |  Frontend (M7)            |  static HTML/CSS/JS, calls the REST API
            +-------------+-------------+
                          | HTTP (JSON)
            +-------------v-------------+
            |  api/  (Flask blueprints) |  parse request, call service, shape response
            +-------------+-------------+
                          |
            +-------------v-------------+
            |  services/ (M1+)          |  orchestration, scoring, license policy, export
            +---+----------+--------+---+
                |          |        |
     +----------v--+  +----v----+ +-v------------------+
     | parsers/    |  | models/ | | integrations/      |
     | (M2)        |  | ORM     | | GitHub, OSV, npm,  |
     | pure text   |  | (M1+)   | | PyPI (M1-M4)       |
     +-------------+  +----+----+ +--------------------+
                           |
                    +------v------+       +-------------------+
                    | database.py |       | security/         |
                    | SQLite      |       | URL validation,   |
                    +-------------+       | outbound guard    |
                                          +-------------------+
```

| Package | Responsibility | Status |
|---|---|---|
| `depwatch.config` | Typed settings from `DEPWATCH_*` variables; validation at startup | M0 |
| `depwatch.database` | SQLite engine, pragmas, session factory, connectivity check | M0 |
| `depwatch.app` | Application factory; wires configuration, database, errors, headers, and routes | M0 |
| `depwatch.api` | Blueprints and error handling; no business logic | M0 (health only) |
| `depwatch.security` | Security headers (M0); URL validation and outbound guard (M1) | M0 partial; M1 adds `urls.py` and `outbound.py` |
| `depwatch.errors` | `ApiError`, the expected-failure type that carries a stable code and status | M1 |
| `depwatch.cache` | Response cache with TTL, ETag revalidation, entry-count and byte limits | M1 |
| `depwatch.ids` | UUIDv7 analysis identifiers | M1 |
| `depwatch.clock` | Injectable UTC clock and timestamp format | M1 |
| `depwatch.models` | SQLAlchemy declarative base; domain models | Base in M0; domain models in M1 and M6 |
| `depwatch.services` | Analysis orchestration, scoring, licensing, export | Planned M1 onward |
| `depwatch.parsers` | Pure functions from manifest text to dependency records | Planned M2 |
| `depwatch.integrations` | Clients for GitHub, OSV, npm, and PyPI with timeouts and retries | GitHub in M1 (`integrations/github.py`); npm and PyPI in M3; OSV in M4 |

**Rules enforced by review:**

- Route handlers contain no business logic and no direct SQL.
- Parsers and scoring are pure: no I/O, no clock access except through an injected value. This makes them testable without a network or database.
- Integrations are the only code that talks to external services. Services depend on integration interfaces so tests can substitute recorded fixtures.

## 4. Application lifecycle (M0)

```
create_app(config=None)
  |- Config.from_env()            validate settings; fail fast on bad values
  |- configure logging
  |- Flask(...)                   MAX_CONTENT_LENGTH from config
  |- app.extensions[...] = Config, Database(url)
  |- register JSON error handlers (HTTPException and catch-all)
  |- register security headers    HSTS only when DEPWATCH_ENV=production
  '- register blueprints          /api/v1/health
```

Every application instance owns its own `Database`. Tests call `create_app(Config(...))` with a temporary database file, so tests never share state and never touch `instance/`.

## 5. Request flow

Example: `GET /api/v1/health`

1. Werkzeug parses the request. Oversized bodies are rejected with 413 before any route runs.
2. The route calls `Database.ping()`, which executes `SELECT 1` on a pooled connection with foreign keys on.
3. The route returns JSON with status 200, or 503 with a generic body if the ping fails. Driver details go to the server log only.
4. The after-request hook adds security headers.
5. Any unhandled exception is caught by the catch-all handler, logged with its traceback, and returned as a generic 500 body.

## 6. Analysis pipeline (planned, M1 to M6)

```
submit URL --> validate (strict github.com/{owner}/{repo})         M1
           --> fetch repo metadata (GitHub REST, cached)            M1
           --> resolve default-branch head commit (GitHub REST)     M1
           --> reuse stored analysis for this commit, if any        M1
           --> list default-branch tree at that commit (cached)     M1
           --> select manifests and lockfiles (see docs/MANIFESTS.md)  M2
           --> fetch file contents (size-capped, timed out)         M2
           --> parse declared specs and lockfile resolutions (pure) M2
           --> resolve latest versions and release dates (npm, PyPI; cached)  M3
           --> query OSV in batches (cached; advisories normalized) M4
           --> compute scores and license findings (pure, with explanations)  M5
           --> persist analysis (complete or incomplete in M1; queued, running, complete, failed from M6)
```

In M1 the pipeline runs synchronously inside the request. The API returns once the analysis is stored. In M6 analyses run in a background worker, so that the API can return 202 immediately and clients can poll. The worker runs in a thread pool with a concurrency cap; no external task queue is introduced.

### 6.1 M1 execution details

These rules apply to the GitHub client and the outbound guard. The API contract is in `docs/API.md` section 3.1; storage is in `docs/DATABASE_SCHEMA.md`.

- **Outbound guard (`depwatch.security`).** The only permitted host is `api.github.com`, set in code and not configurable. Connections use `http.client` with TLS certificate verification enabled. Redirects are never followed automatically, and this is the M1 behaviour. Any `3xx` response is returned to the caller as a response, never turned into a second request. The guard does not inspect the `Location` header, and the header is discarded.

  - **HTTP status handling.** A `3xx` from GitHub becomes `502 github_unsupported_response` with the message "Redirects are not followed in this release." It is checked after the `404`, `409` and `403` mappings and before the generic `5xx` mapping. It is never retried, because it is not in the retryable set (`500`, `502`, `503`, `504`). A `304` is treated as a cache refresh only when a cached entry exists. Otherwise it falls through to the same `3xx` mapping. The client sends `If-None-Match` only when it holds a cached ETag, so a `304` normally follows a conditional request, but an unexpected `304` is handled safely rather than assumed away.
  - **Security rationale.** Following a `Location` would send the request, including the `Authorization` header when a token is configured, to a host or path chosen by the response. Each hop would then need its own host, path and credential checks. Refusing redirects keeps the fixed-host rule simple and means a token never leaves `api.github.com`.
  - **Deferred rename-redirect support.** The approved design follows one rename redirect to `https://api.github.com/repos/{owner}/{name}`. That behaviour is deferred and is not implemented. It must not be added until a real rename response has been recorded, reviewed and added to `tests/fixtures/github/captured/`. Any future version must re-validate the host, path and SHA on the hop, count the hop against the request budget, and allow at most one hop. Renamed repositories return `502 github_unsupported_response` until then. The guard enforces the connect timeout (3 s), read timeout (10 s, per socket read), a total cap of 13 s per network attempt (enforced by a monotonic timer that aborts the socket, covering the connect, TLS handshake, headers and body), and streamed response size limits (1 MiB metadata, 10 MiB tree). A response that exceeds a limit is abandoned without reading further.
- **Budget.** Each analysis may make at most 10 GitHub network attempts, counting retries. Redirects are never followed, so they add no attempts. Transient failures are retried at most twice, with exponential backoff and full jitter starting at 0.5 s and capped at 4 s. Rate-limit responses are not retried.
- **Credentials.** `DEPWATCH_GITHUB_TOKEN` is optional and is read only from the environment. It is sent only to `api.github.com`, never stored, never logged, and never included in cache entries or error messages.
- **Caching.** Repository metadata is cached for 5 minutes, and the tree for 10 minutes, keyed by commit SHA. Expired entries with an ETag are revalidated with a conditional request. Error responses are never cached. Pruning follows `docs/DATABASE_SCHEMA.md` section 3.
- **Reuse.** The analysis for a repository and commit is stored once. A later request for the same commit returns the stored analysis with `reused: true` and does not refetch the tree.
- **Truncation.** When GitHub reports a truncated tree, the analysis is stored with status `incomplete` and says so in its coverage. It is never reported as `complete`.
- **Failures.** Failures map to stable error codes (`docs/API.md` section 1.4). Upstream response bodies are not returned to clients and are not logged in full.

## 7. Version resolution

Dependency specs in manifests are often ranges (`^4.18.0`, `>=2.0`). DepWatch distinguishes:

- **Declared spec**: the text in the manifest. Always recorded.
- **Resolved version**: the exact version from a lockfile when one exists and matches the declared spec. Otherwise `null`, and the report says the installed version is unknown.

Lockfiles take priority. The report labels each resolution's source (`lockfile` or `declared`), so an installed version is never presented as known when it is only inferred.

## 8. Scoring model

Scores are computed in `services/` from stored facts and are never stored without their explanation. Each analysis records the score weights and the inputs used, so a report can be explained later and reproduced from its stored facts. The weights live in a single configuration module and are shown beside each score in the dashboard.

Principles:

- A stale release is shown as a fact ("last release 14 months ago"). It is not, by itself, evidence that a package is abandoned.
- "No known advisories" is reported as "none found in OSV for the resolved version, with coverage stated." It is never reported as "secure."
- Missing data lowers the confidence of a score and is listed in the report. It is never imputed.

## 9. Error handling and observability

- Every error response uses `{"error": {"code", "message"}}`. Stack traces and exception text never reach clients.
- Logs go to standard error at the configured level. Logs never include secret values; configuration errors name the setting but do not echo its value.
- Health reports database status. Metrics beyond health are out of scope for the first release.

## 10. Deployment (planned, M9)

Docker image based on a slim Python image, running as a non-root user, with the SQLite database on a named volume. `docker-compose.yml` runs the application behind no proxy by default and documents placing a TLS-terminating reverse proxy in front. Docker is not part of M0; see the roadmap.

## 11. Frontend (planned, M7)

Static files served by Flask from `frontend/`, with no build step. Modules are ES modules loaded with `type="module"`. All server data is inserted with `textContent`, never `innerHTML`. A strict Content-Security-Policy is set on HTML responses; it allows only same-origin scripts and styles, with no inline scripts.

## 12. Repository layout

```
depwatch/
  .github/workflows/ci.yml
  docs/                       design documents (this folder)
  src/depwatch/
    __init__.py               version
    app.py                    application factory
    config.py                 settings
    database.py               SQLite connection management
    api/                      routes and error responses
    models/                   ORM base and models
    security/                 headers (M0); URL validation and outbound guard (M1)
    services/                 (M1+)
    parsers/                  (M2)
    integrations/             (M1+)
  tests/                      pytest suite
  frontend/                   (M7)
  LICENSE, NOTICE, README.md, pyproject.toml, .env.example, .gitignore
```

## 13. Testing strategy

| Level | What it covers | Where |
|---|---|---|
| Unit | Config validation, pure helpers, later parsers and scoring | `tests/test_config.py`; `tests/parsers/` (M2) |
| Integration | Application against real SQLite files, HTTP via the Flask test client | `tests/test_app_factory.py`, `tests/test_health.py`, `tests/test_database.py` |
| Contract | Recorded GitHub, OSV, npm, and PyPI responses replayed in tests; no live calls in CI | `tests/fixtures/` (M1+) |
| Security | Input rejection, SSRF cases, oversized and malformed manifests | `tests/security/` (M1+) |
| Frontend | Pure JavaScript modules tested with Node's test runner (M7) | `frontend/tests/` |

Continuous integration runs linting and the Python test suite on every push and pull request. No test is marked as passing unless it has been executed.
