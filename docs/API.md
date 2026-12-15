# DepWatch API Specification

Base path: `/api/v1`
Format: JSON (`application/json; charset=utf-8`) for all responses. Request bodies must be JSON with `Content-Type: application/json`.

Status: `GET /api/v1/health` is implemented in M0. `POST /api/v1/analyses` and `GET /api/v1/analyses/{id}` are specified for M1 (section 3). All other endpoints are planned, with the milestone in which each arrives.

## 1. Conventions

### 1.1 Versioning

The path prefix carries the major version. Breaking changes require a new prefix. Additive changes (new fields, new endpoints, new coverage statuses) do not.

### 1.2 Identifiers

Analysis IDs are opaque strings in canonical lowercase UUIDv7 form (RFC 9562), for example `0198f2c4-7d1e-7b2a-9c4f-3e5a6b7c8d9e`. Clients must not parse them. The server must treat any other string as not found.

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

`code` is stable and machine-readable. `message` is safe for display. Stack traces, upstream response bodies, tokens, and internal identifiers are never included.

| HTTP status | Code | When |
|---|---|---|
| 400 | `invalid_request` | Body is not a JSON object, has unknown or missing fields, or a field has the wrong type |
| 400 | `invalid_repo_url` | The repository URL fails validation (section 3.1) |
| 404 | `not_found` | Unknown route |
| 404 | `repo_not_found` | GitHub reports the repository as not found. Private repositories are reported the same way. |
| 404 | `analysis_not_found` | No analysis with this ID exists, or the ID is malformed |
| 405 | `method_not_allowed` | Method not allowed on the route |
| 413 | `request_entity_too_large` | Request body larger than `DEPWATCH_MAX_CONTENT_LENGTH` |
| 409 | `repository_identity_conflict` | A stored repository record already uses the requested name for a different GitHub repository ID. Nothing is overwritten. |
| 409 | `analysis_in_progress` | Reserved for asynchronous processing (M6). Not returned in M1. |
| 422 | `validation_failed` | Reserved. Not used in M1; invalid input returns 400. |
| 500 | `internal_error` | Unexpected server error |
| 502 | `github_credentials_invalid` | GitHub rejected the server's credentials (HTTP 401). Not a rate limit. |
| 502 | `github_access_restricted` | GitHub refused access to the repository for the server's credentials (HTTP 403 without a rate-limit signal). Not a rate limit. |
| 502 | `github_service_error` | GitHub returned a server error, or the connection failed after retries |
| 502 | `github_unsupported_response` | GitHub's response was not valid JSON of the expected shape, a redirect was not allowed, or the repository has no commits |
| 502 | `github_response_too_large` | GitHub's response exceeded the size limit (section 3.1.2) |
| 503 | `github_rate_limited` | GitHub's rate limit was reached (HTTP 429, or HTTP 403 with a rate-limit signal). Includes `Retry-After` when GitHub provides a reset time. |
| 503 | `github_request_budget_exceeded` | The analysis needed more GitHub requests than the per-analysis limit (section 3.1.2) |
| 503 | `analysis_capacity` | Too many analyses are in progress on this server. Includes `Retry-After: 1`. Nothing was stored and GitHub was not contacted (section 3.1.2). |
| 503 | `service_unavailable` | The database is unavailable |
| 504 | `github_timeout` | GitHub did not finish a response within the per-attempt time cap (section 3.1.2) after retries |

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

## 3. Analysis endpoints (M1)

### 3.1 `POST /api/v1/analyses`

Analyzes a public GitHub repository. In M1 the analysis runs synchronously: the response is returned only after the analysis is complete or has failed. The `202 Accepted` status is reserved for asynchronous processing in M6.

**Request**

```json
{ "repo_url": "https://github.com/owner/name" }
```

The body must be a JSON object with exactly one field, `repo_url`, a string of at most 200 characters. Any other field returns `400 invalid_request`.

#### 3.1.1 URL validation

Validation runs before any network request. A URL is rejected with `400 invalid_repo_url` if any of the following is true:

1. It contains a character outside printable ASCII (including whitespace and control characters), a `%`, or a `\`. Percent-encoded path components are rejected in M1.
2. The scheme is not `https`. The scheme is matched case-insensitively.
3. It contains user information (`user@` or `user:password@`) or a port.
4. It contains a query (`?`) or a fragment (`#`), even an empty one.
5. The host, compared case-insensitively, is not exactly `github.com`. Subdomains such as `www.github.com` and `api.github.com`, IP literals, and all other hosts are rejected.
6. The path is not `/{owner}/{repo}`, optionally followed by one `/` or by `.git`. Accepted: `/owner/repo`, `/owner/repo/`, `/owner/repo.git`. Rejected: `/owner/repo.git/`, `/owner/repo//`, and any additional path segment.
7. The owner is 1 to 39 characters: ASCII letters and digits, with single hyphens only between them. It cannot begin or end with a hyphen.
8. The repository name is 1 to 100 characters: ASCII letters, digits, `-`, `_`, and `.`. The name `.` and the name `..` are rejected. The rules apply after a `.git` suffix is removed.

**Normalization.** The scheme and host are lowercased. The result is `https://github.com/{owner}/{repo}`, with no trailing slash and no `.git` suffix. The stored repository uses the canonical owner and name returned by GitHub.

#### 3.1.2 Processing and limits

1. Validate the URL (section 3.1.1).
2. Fetch repository metadata: `GET https://api.github.com/repos/{owner}/{repo}`. Cached for 5 minutes.
3. Resolve the default branch's head commit: `GET https://api.github.com/repos/{owner}/{repo}/commits/{default_branch}`. Not cached, so that reuse decisions are based on the current commit.
4. If a `complete` or `incomplete` analysis already exists for this repository and commit, return it with `reused: true` and make no tree request.
5. Fetch the file tree at that commit: `GET https://api.github.com/repos/{owner}/{repo}/git/trees/{commit_sha}?recursive=1`. Cached for 10 minutes, keyed by commit SHA.
6. Store the repository, the analysis, and its coverage in one transaction. Return the analysis.

**Limits (applied to every GitHub request):**

| Limit | Value |
|---|---|
| Connect timeout | 3 seconds |
| Read timeout | 10 seconds, per socket read |
| Total time per network attempt | 13 seconds, from the start of connecting until the body is fully read. Enforced by a monotonic timer that aborts the socket, so a slow response cannot extend an attempt past it. |
| Retries for transient failures | Maximum 2. Transient failures: timeouts, connection errors, and HTTP 500, 502, 503, and 504. Backoff is exponential with full jitter, starting at 0.5 seconds and capped at 4 seconds. |
| Metadata response size | 1 MiB |
| Tree response size | 10 MiB |
| Network attempts per analysis | 10, counting every retry. Redirects are never followed, so they add no attempts. The M1 worst case is 9: three core requests with three attempts each. |

GitHub responses are not followed automatically across redirects. The approved design follows one redirect to `https://api.github.com/repos/{owner}/{name}` (the repository was renamed). **M1 implementation status:** that redirect is not followed yet. No real rename response has been validated, so every 3xx returns `502 github_unsupported_response` until one is recorded and reviewed. Credentials are sent only to `api.github.com`.

**Response size, commit lookup.** The head-commit response is limited to 1 MiB. This limit was not in the approved table above and is listed here for review.

**Length rule.** A `repo_url` longer than 200 characters returns `400 invalid_repo_url`, the same code as other URL validation failures.

GitHub's `429` responses, and `403` responses that indicate a rate limit, return `503 github_rate_limited` without retry in M1.

**Worst-case time.** M1 makes at most three GitHub requests in sequence. Each request takes at most 40.5 seconds (three attempts of at most 13 seconds, plus at most 1.5 seconds of backoff). The worst case is therefore about 2 minutes and 1 second, before local storage. Clients should allow at least that long.

**Admission control.** At most `DEPWATCH_MAX_CONCURRENT_ANALYSES` analysis requests (default 4, range 1 to 64) run at once in each server process. A request beyond that limit returns `503 analysis_capacity` with `Retry-After: 1` before any database write or GitHub request, so nothing is stored. The limit is checked after the request body is validated, so an invalid request does not use a slot. `GET` requests are not limited. Each process has its own limit, so a deployment with several processes allows several times the number shown.

**Truncated trees.** GitHub may report `truncated: true` for very large trees. The analysis is then stored with status `incomplete`, and `coverage.tree` says what is missing. It is never reported as `complete`.

**Failed requests.** A request that fails validation or upstream lookup creates no analysis record in M1. The error response is returned directly.

#### 3.1.3 Response

**Response 200 OK**: the analysis is complete or incomplete. Whether it was just created or reused, the body has the same shape:

```json
{
  "id": "0198f2c4-7d1e-7b2a-9c4f-3e5a6b7c8d9e",
  "status": "complete",
  "reused": false,
  "created_at": "2026-12-14T04:21:38Z",
  "finished_at": "2026-12-14T04:21:40Z",
  "repository": {
    "owner": "Owner",
    "name": "Name",
    "html_url": "https://github.com/Owner/Name",
    "default_branch": "main",
    "stars": 120,
    "archived": false,
    "last_pushed_at": "2026-11-30T10:00:00Z"
  },
  "commit_sha": "3f2a9c1d0e4b5a6978f1e2d3c4b5a69788776655",
  "summary": {
    "manifests": null,
    "dependencies_total": null,
    "dependencies_direct": null,
    "dependencies_with_resolved_version": null,
    "outdated": null,
    "advisories_matched": null,
    "licenses_missing": null,
    "licenses_for_review": null
  },
  "scores": {
    "health": { "value": null, "explanation_url": null },
    "security": { "value": null, "explanation_url": null },
    "license": { "value": null, "explanation_url": null }
  },
  "coverage": {
    "github": { "status": "complete" },
    "tree": { "status": "complete" },
    "osv": { "status": "not_implemented", "note": "Planned for M4." },
    "npm": { "status": "not_implemented", "note": "Planned for M3." },
    "pypi": { "status": "not_implemented", "note": "Planned for M3." }
  },
  "links": { "self": "/api/v1/analyses/0198f2c4-7d1e-7b2a-9c4f-3e5a6b7c8d9e" },
  "error": null
}
```

**Fields not yet available.** In M1, every field under `summary` and `scores` is `null`, because the data that fills it comes from later milestones (manifests in M2, registries in M3, advisories in M4, scores in M5). Null is never zero. The `reused` field appears only in `POST` responses.

**Coverage statuses** are `complete`, `partial`, `incomplete`, `failed`, and `not_implemented`. `failed` and `incomplete` always come with a `note`. `not_implemented` means the data source is not part of this version of DepWatch, so its absence says nothing about the repository.

**Response 200 with `status: "incomplete"`** is used when GitHub's tree was truncated. `coverage.tree` is then `{ "status": "incomplete", "note": "GitHub truncated the file tree. Files beyond the returned entries were not inspected." }`.

**Response 400, 404, 413, 500, 502, 503, 504**: error responses as listed in section 1.4.

### 3.2 `GET /api/v1/analyses/{id}`

Returns a stored analysis. It has the same shape as the `POST` response, without the `reused` field.

Reads never make upstream requests. An unknown or malformed `id` returns `404 analysis_not_found`.

Analyses stored in M1 are `complete` or `incomplete`. The `queued`, `running`, and `failed` statuses are used from M6 onward. From M6, `error` is non-null only when `status` is `failed`, and is then `{ "code", "message" }`.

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

`coverage_note` is always present. The absence of advisories never implies that a dependency is secure.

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
    { "id": "0198f2c4-7d1e-7b2a-9c4f-3e5a6b7c8d9e", "created_at": "2026-12-14T04:21:38Z", "status": "complete", "commit_sha": "3f2a9c1d0e4b5a6978f1e2d3c4b5a69788776655", "scores": { "health": null, "security": null, "license": null } }
  ],
  "next_cursor": null
}
```

`owner` and `name` are validated against the rules in section 3.1.1, applied to the path segments.

### 3.8 `GET /api/v1/analyses` (M6)

List recent analyses across repositories, newest first, with the same pagination rules.

## 4. Behaviour requirements

- **M1 is synchronous.** `POST /api/v1/analyses` returns once the analysis is stored. There is no `queued` or `running` state in M1.
- **M6 is asynchronous.** Submission returns `202 Accepted` with `status: "queued"`. Clients then poll `GET /api/v1/analyses/{id}` until `status` is `complete`, `incomplete`, or `failed`. Polling intervals of at least 2 seconds are recommended, and the server may respond with `Retry-After` when it is busy. The 409 `analysis_in_progress` response is also introduced in M6.
- **Reuse is not a conflict.** A completed analysis for the same repository and commit returns `200` with `reused: true`. It never returns `409`.
- **Concurrent identical submissions (M1).** Two simultaneous requests for the same repository and commit may both run upstream lookups. The database enforces at most one stored analysis per repository and commit (`complete` or `incomplete`). The request that loses the insert returns the stored analysis with `reused: true`.
- **Reads never trigger upstream calls.** Only `POST /api/v1/analyses` causes outbound requests.
- **Responses from stored analyses are immutable.** A new analysis for the same commit is not created; the stored one is returned.
- **Upstream failures never produce fabricated data.** A failed lookup is returned as an error or recorded in `coverage`, and the affected data is never shown as clean, current, or complete.
- **Retry-After.** When GitHub provides a rate-limit reset time, `github_rate_limited` responses include `Retry-After` in seconds.

## 5. Changes from earlier drafts

- The base path is `/api/v1`, not `/api`, so that the version is explicit from the start.
- Health moved from `/api/health` to `/api/v1/health` for consistency.
- M1 analysis is synchronous. Earlier drafts returned `202 Accepted` for new analyses. That response is now reserved for M6 asynchronous processing.
- Reuse of a completed analysis returns `200` with `reused: true`. Earlier drafts returned `200` for reuse and `409` for in-progress work; in M1 the `409` response is not returned.
- Analysis IDs are UUIDv7 strings. Earlier drafts showed an `an_` prefix with a ULID-like value.
- The response carries `commit_sha`, and the `summary` and `scores` fields are `null` until the milestone that provides them.
- The `incomplete` analysis status and the coverage statuses `partial`, `incomplete`, `failed`, and `not_implemented` are defined in M1.
- The generic `upstream_error` code is replaced by the specific GitHub codes in section 1.4.
