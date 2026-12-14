# DepWatch API Specification

Base path: `/api/v1`
Format: JSON (`application/json; charset=utf-8`) for all responses. Request bodies must be JSON with `Content-Type: application/json`.

Status: `GET /api/v1/health` is implemented in M0. All other endpoints are planned, with the milestone in which each arrives.

## 1. Conventions

### 1.1 Versioning

The path prefix carries the major version. Breaking changes require a new prefix. Additive changes (new fields, new endpoints) do not.

### 1.2 Identifiers

Analysis IDs are opaque strings. Clients must not parse them.

### 1.3 Timestamps

ISO 8601 UTC, e.g. `2026-12-14T04:21:38Z`.

### 1.4 Errors

Every error response, on every route, has this shape:

```json
{
  "error": {
    "code": "repo_not_found",
    "message": "The repository was not found or is not public."
  }
}
```

`code` is stable and machine-readable. `message` is safe for display. Stack traces, upstream response bodies, and internal identifiers are never included.

| HTTP status | When | Example `code` |
|---|---|---|
| 400 | Malformed request, invalid JSON, invalid parameter | `invalid_request`, `invalid_repo_url` |
| 404 | Unknown route or resource | `not_found` |
| 405 | Method not allowed on the route | `method_not_allowed` |
| 409 | Conflict (e.g. analysis already running for the same repository) | `analysis_in_progress` |
| 413 | Request body larger than `DEPWATCH_MAX_CONTENT_LENGTH` | `request_entity_too_large` |
| 422 | Valid JSON that fails validation | `validation_failed` |
| 429 | Rate limit exceeded; includes `Retry-After` | `rate_limited` |
| 500 | Unexpected server error | `internal_error` |
| 502 | An upstream service (GitHub, OSV, registries) returned an error | `upstream_error` |
| 503 | Service degraded (e.g. database unavailable) | `service_unavailable` |

### 1.5 Security headers

All responses include `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, and `Cache-Control: no-store`. Production responses also include `Strict-Transport-Security: max-age=31536000`.

### 1.6 Pagination (planned)

List endpoints accept `limit` (default 50, maximum 200) and `cursor` (opaque). Responses include `next_cursor`, which is `null` on the last page.

### 1.7 Rate limiting (planned, M6)

Per client IP, configurable. Responses include `RateLimit-Limit`, `RateLimit-Remaining`, and `RateLimit-Reset`. Exceeding the limit returns 429 with `Retry-After`. Client IPs are taken from the connection address unless a trusted proxy is configured explicitly; `X-Forwarded-For` is ignored by default.

## 2. Implemented endpoints

### 2.1 `GET /api/v1/health` (M0)

Reports service status and database connectivity. Intended for container health checks and load balancers.

**Response 200 (database reachable)**

```json
{
  "status": "ok",
  "version": "0.1.0.dev0",
  "checks": { "database": "ok" }
}
```

**Response 503 (database unreachable)**

```json
{
  "status": "degraded",
  "version": "0.1.0.dev0",
  "checks": { "database": "unavailable" }
}
```

The 503 body never contains driver error text; details are logged on the server.

Unknown query parameters are ignored and not echoed.

## 3. Planned endpoints

Each endpoint below is planned. Field lists are the intended contract; they may gain fields before release but will not lose or rename them without a version change.

### 3.1 `POST /api/v1/analyses` (M1, persistence in M6)

Submit a public GitHub repository for analysis.

**Request**

```json
{ "repo_url": "https://github.com/owner/name" }
```

Validation (strict; see THREAT_MODEL.md, T-01):

- Scheme must be `https`.
- Host must be exactly `github.com`.
- Path must be exactly `/{owner}/{repo}`, optionally followed by a single trailing slash or `.git`.
- Owner and repo must match GitHub's character rules. Query strings, fragments, user information, and ports are rejected.
- The URL is normalized before storage.

**Response 202 Accepted** (new analysis queued)

```json
{
  "id": "an_01J...",
  "status": "queued",
  "repository": { "owner": "owner", "name": "name", "html_url": "https://github.com/owner/name" },
  "links": { "self": "/api/v1/analyses/an_01J..." }
}
```

**Response 200 OK**: an analysis for the same commit already exists and is complete. The existing analysis is returned, with `"reused": true`.

**Response 409**: an analysis for this repository is already queued or running.

### 3.2 `GET /api/v1/analyses/{id}` (M1)

Status, summary, and scores.

```json
{
  "id": "an_01J...",
  "status": "complete",
  "created_at": "2026-12-14T04:21:38Z",
  "finished_at": "2026-12-14T04:22:05Z",
  "repository": {
    "owner": "owner",
    "name": "name",
    "default_branch": "main",
    "stars": 120,
    "archived": false,
    "last_pushed_at": "2026-11-30T10:00:00Z"
  },
  "summary": {
    "manifests": 2,
    "dependencies_total": 84,
    "dependencies_direct": 31,
    "dependencies_with_resolved_version": 60,
    "outdated": 12,
    "advisories_matched": 3,
    "licenses_missing": 2,
    "licenses_for_review": 4
  },
  "scores": {
    "health": { "value": 72, "explanation_url": "/api/v1/analyses/an_01J.../scores" },
    "security": { "value": 60, "explanation_url": "/api/v1/analyses/an_01J.../scores" },
    "license": { "value": 85, "explanation_url": "/api/v1/analyses/an_01J.../scores" }
  },
  "coverage": {
    "osv": { "status": "complete", "note": "Queried for resolved versions only." },
    "npm": { "status": "partial", "note": "2 packages not found in registry." },
    "pypi": { "status": "complete" }
  },
  "error": null
}
```

`scores.*.value` is `null` while the analysis is running or when it failed. `error` is `null` unless `status` is `failed`, in which case it is `{ "code", "message" }`.

### 3.3 `GET /api/v1/analyses/{id}/scores` (M5)

Full explanation of every score: weights, input values, and each term's contribution. Each score carries a plain-language description of how it is calculated.

```json
{
  "health": {
    "value": 72,
    "method_version": "1",
    "terms": [
      { "name": "update_lag", "weight": 0.35, "input": "12 of 31 direct dependencies have a newer major or minor version", "contribution": -0.14 }
    ],
    "caveats": ["Release recency is shown as information and does not lower the score alone."]
  }
}
```

### 3.4 `GET /api/v1/analyses/{id}/dependencies` (M2)

Paginated dependency inventory.

Query parameters: `limit`, `cursor`, `ecosystem` (`npm` or `pypi`), `scope`, `direct` (`true` or `false`), `update_status`, `license_status` (`present`, `missing`, `review`), `sort` (`name`, `update_status`, `severity`), `q` (case-insensitive name prefix, max 100 characters).

```json
{
  "items": [
    {
      "name": "requests",
      "ecosystem": "pypi",
      "manifest_path": "requirements.txt",
      "scope": "runtime",
      "is_direct": true,
      "declared_spec": ">=2.31",
      "resolved_version": "2.32.3",
      "resolution_source": "lockfile",
      "latest_version": "2.34.2",
      "latest_release_date": "2026-11-18T00:00:00Z",
      "update_status": "update_available",
      "license": { "expression": "Apache-2.0", "source": "pypi", "status": "present" },
      "advisories_count": 0,
      "confidence": "high",
      "registry_url": "https://pypi.org/project/requests/",
      "repository_url": "https://github.com/psf/requests"
    }
  ],
  "next_cursor": null
}
```

`resolved_version` is `null` when no lockfile supplies it and the declared spec is a range. `resolution_source` is then `unresolved`.

### 3.5 `GET /api/v1/analyses/{id}/advisories` (M4)

Security findings for resolved versions.

```json
{
  "items": [
    {
      "osv_id": "GHSA-xxxx-xxxx-xxxx",
      "aliases": ["CVE-2024-00000"],
      "dependency": { "name": "example", "ecosystem": "npm", "resolved_version": "1.2.3" },
      "severity": { "label": "HIGH", "source_vector": "CVSS:3.1/AV:N/..." },
      "affected_range": "< 1.2.5",
      "fixed_version": "1.2.5",
      "summary": "Short summary from the advisory.",
      "source_url": "https://osv.dev/vulnerability/GHSA-xxxx-xxxx-xxxx",
      "remediation": "Upgrade example to 1.2.5 or later."
    }
  ],
  "coverage_note": "Advisories are matched against resolved versions only. Dependencies without a resolved version were not checked and are listed in the dependencies endpoint.",
  "next_cursor": null
}
```

`coverage_note` is always present. Its absence of advisories never implies that a dependency is secure.

### 3.6 `GET /api/v1/analyses/{id}/export` (M8)

Query parameter `format`: `json`, `csv`, or `md`.

- `json`: the full report, including scores, explanations, and coverage. Content type `application/json`.
- `csv`: one row per dependency, with the columns from section 3.4 flattened. Content type `text/csv; charset=utf-8`. Cells beginning with `=`, `+`, `-`, or `@` are prefixed with a single quote to prevent spreadsheet formula injection.
- `md`: a Markdown report. Content type `text/markdown; charset=utf-8`.

Each export sets `Content-Disposition: attachment; filename="depwatch-{owner}-{name}-{id}.{ext}"`, with the filename restricted to safe characters.

### 3.7 `GET /api/v1/repositories/{owner}/{name}/history` (M6)

Past analyses for one repository, newest first.

```json
{
  "items": [
    { "id": "an_01J...", "created_at": "2026-12-14T04:21:38Z", "status": "complete", "scores": { "health": 72, "security": 60, "license": 85 } }
  ],
  "next_cursor": null
}
```

`owner` and `name` are validated against the same rules as section 3.1.

### 3.8 `GET /api/v1/analyses` (M6)

List recent analyses across repositories, newest first, with the same pagination rules.

## 4. Behaviour requirements for planned endpoints

- Analysis is asynchronous. Clients poll `GET /api/v1/analyses/{id}` until `status` is `complete` or `failed`. Polling intervals of at least 2 seconds are recommended, and the server may respond with `Retry-After` when it is busy.
- Reads never trigger upstream calls. Only `POST /api/v1/analyses` causes outbound requests.
- Responses from completed analyses are immutable. A new analysis creates a new ID.
- Upstream failures never produce fabricated data. A failed registry lookup appears in `coverage`, and the affected dependencies show `unknown` status.

## 5. Changes from earlier drafts

- The base path is `/api/v1`, not `/api`, so that the version is explicit from the start.
- Health moved from `/api/health` to `/api/v1/health` for consistency.
