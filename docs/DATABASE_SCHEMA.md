# DepWatch Database Schema

Status: M1 adds `repositories`, `analyses` (M1 columns only), and `cache_entries`. Other tables are planned, with the milestone that introduces each.

## 1. Conventions

- **Engine:** SQLite only, through Python's bundled `sqlite3` module. No minimum SQLite version is enforced in M0. A version floor will be set in the first milestone that depends on a specific SQLite feature, and it will be enforced at startup. M1 uses partial unique indexes, which require SQLite 3.8.0 or later; the floor is set when M1 is implemented.
- **Connection settings,** applied to every connection by `depwatch/database.py`:
  - `PRAGMA foreign_keys = ON` (SQLite leaves this off by default).
  - `PRAGMA busy_timeout = 5000`.
  - `PRAGMA journal_mode = WAL` for file databases, so readers are not blocked by a writer.
- **Keys:** integer primary keys named `id`, except `analyses.id`, which is a TEXT UUIDv7 (canonical lowercase form) so that identifiers are opaque to clients. Foreign keys are named `<table singular>_id`.
- **Timestamps:** stored as ISO 8601 UTC text, e.g. `2026-12-14T04:21:38Z`.
- **Commit identifiers:** `commit_sha` is stored as lowercase hexadecimal text, 40 characters for SHA-1 repositories or 64 for SHA-256 repositories. Its length is validated on write.
- **Structured data:** stored as JSON text in columns suffixed `_json`. Queries never depend on fields inside these columns.
- **Migrations:** Alembic, introduced in M6 when the first domain tables are added. Before M6, the schema is created by the application and changes are made only by replacing the database.

## 2. Entity overview

```
repositories 1 --- * analyses 1 --- * manifests 1 --- * dependencies 1 --- * advisories
                        |
                        '-- * analysis_scores (one row per score kind)

cache_entries (independent key-value store with expiry)
```

## 3. Tables

### `repositories` (M1)

One row per GitHub repository. Written only by a successful request: when a new analysis is stored, or when a request reuses a stored analysis (which refreshes the row, for example after a rename). A request that fails upstream writes no repository row.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | INTEGER PK | no | |
| `github_repo_id` | INTEGER | yes | GitHub's stable numeric ID; survives renames |
| `owner` | TEXT | no | Canonical casing from GitHub |
| `name` | TEXT | no | Canonical casing from GitHub |
| `html_url` | TEXT | no | `https://github.com/{owner}/{name}` using canonical casing |
| `default_branch` | TEXT | yes | |
| `description` | TEXT | yes | Truncated to 500 characters. Stored as text only; never interpreted. |
| `stars` | INTEGER | yes | |
| `archived` | BOOLEAN | no | Default 0 |
| `last_pushed_at` | TEXT | yes | |
| `metadata_fetched_at` | TEXT | no | |

Constraints:

- `UNIQUE(owner COLLATE NOCASE, name COLLATE NOCASE)`.
- Partial unique index on `github_repo_id` `WHERE github_repo_id IS NOT NULL`.

**Rename handling.** When GitHub returns a `github_repo_id` that already exists under another name, the existing row is updated with the new owner, name, and URL. A new row is not created.

### `analyses` (M1 columns; others added in M5 and M6)

One row per completed analysis. Columns marked M5 or M6 are created with the table in M1 and stay null until those milestones.

| Column | Type | Null | Milestone | Notes |
|---|---|---|---|---|
| `id` | TEXT PK | no | M1 | UUIDv7, canonical lowercase. Opaque to clients. |
| `repository_id` | INTEGER FK → repositories.id | no | M1 | `ON DELETE CASCADE` |
| `status` | TEXT | no | M1 | M1 stores `complete` or `incomplete`. `queued`, `running`, and `failed` are used from M6. |
| `commit_sha` | TEXT | no | M1 | Head commit of the default branch that was analyzed |
| `repository_json` | TEXT | no | M1 | Snapshot of the repository fields when the analysis ran. Keeps stored analyses immutable after a later rename or metadata change. Added to the design in M1. |
| `coverage_json` | TEXT | no | M1 | Per-source coverage statuses and notes (API section 3.1.3) |
| `created_at` | TEXT | no | M1 | |
| `finished_at` | TEXT | no | M1 | Set when the row is written. In M1 rows are written only when finished. |
| `started_at` | TEXT | yes | M6 | |
| `error_code` | TEXT | yes | M6 | Stable code; never a stack trace |
| `error_message` | TEXT | yes | M6 | Safe, user-facing text |
| `health_score` | INTEGER | yes | M5 | 0 to 100; null until scored |
| `security_score` | INTEGER | yes | M5 | 0 to 100 |
| `license_score` | INTEGER | yes | M5 | 0 to 100 |
| `score_explanation_json` | TEXT | yes | M5 | Weights, inputs, and each term's contribution |

Constraints:

- `CHECK (status IN ('queued', 'running', 'complete', 'incomplete', 'failed'))`.
- `CHECK (length(commit_sha) IN (40, 64))`.
- Partial unique index `UNIQUE(repository_id, commit_sha) WHERE status IN ('complete', 'incomplete')`. This makes reuse of a stored analysis for the same commit correct under concurrent requests.

Indexes: `(repository_id, created_at DESC)` for history (M6); `(status)` for the worker (M6).

**Failed analyses in M1.** A request that fails before a row is written creates no `analyses` row. The error is returned to the caller only. Failed rows and their 7-day retention start in M6, when the worker needs to record status transitions.

### `manifests` (M2)

One row per manifest or lockfile found in an analysis.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | INTEGER PK | no | |
| `analysis_id` | TEXT FK → analyses.id | no | `ON DELETE CASCADE` |
| `path` | TEXT | no | Repository-relative path, e.g. `frontend/package.json` |
| `kind` | TEXT | no | `manifest` or `lockfile` |
| `ecosystem` | TEXT | yes | `npm` or `pypi`; null when unsupported |
| `format` | TEXT | no | e.g. `package.json`, `requirements.txt`, `pyproject.toml`, `package-lock.json` |
| `parse_status` | TEXT | no | `parsed`, `unsupported`, `too_large`, `malformed` |
| `parse_message` | TEXT | yes | Safe explanation |
| `content_sha256` | TEXT | yes | Hash of the bytes analyzed |
| `source_url` | TEXT | yes | Link to the file on GitHub at the analyzed commit |

Constraint: `UNIQUE(analysis_id, path)`.

### `dependencies` (M2, extended M3)

One row per dependency per manifest.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | INTEGER PK | no | |
| `analysis_id` | TEXT FK → analyses.id | no | Denormalized for fast listing |
| `manifest_id` | INTEGER FK → manifests.id | no | `ON DELETE CASCADE` |
| `name` | TEXT | no | Normalized name (PyPI names lowercased with `-`; npm names as published) |
| `ecosystem` | TEXT | no | `npm` or `pypi` |
| `scope` | TEXT | no | `runtime`, `development`, `optional`, `peer` |
| `is_direct` | BOOLEAN | no | Declared in the manifest (true) or present only in the lockfile (false) |
| `declared_spec` | TEXT | yes | Range or pin as written |
| `resolved_version` | TEXT | yes | Exact version from a lockfile; null when unknown |
| `resolution_source` | TEXT | no | `lockfile`, `exact_pin`, or `unresolved` |
| `latest_version` | TEXT | yes | From the registry; null when not fetched or not found |
| `latest_release_date` | TEXT | yes | |
| `update_status` | TEXT | no | `current`, `update_available`, `unknown` |
| `license_expression` | TEXT | yes | As reported by the registry, unmodified |
| `license_source` | TEXT | yes | Registry name, e.g. `npm`, `pypi` |
| `registry_url` | TEXT | yes | |
| `repository_url` | TEXT | yes | Upstream repository of the package, when the registry provides one |
| `confidence` | TEXT | no | `high`, `medium`, `low`; see ARCHITECTURE section 8 |

Indexes: `(analysis_id)`, `(manifest_id)`, `(ecosystem, name)`.

Constraint: `UNIQUE(manifest_id, ecosystem, name, scope, declared_spec)`.

### `advisories` (M4)

Security findings linked to a dependency.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | INTEGER PK | no | |
| `dependency_id` | INTEGER FK → dependencies.id | no | `ON DELETE CASCADE` |
| `osv_id` | TEXT | no | e.g. `GHSA-xxxx-xxxx-xxxx`, `PYSEC-2024-1` |
| `aliases_json` | TEXT | no | JSON array of other identifiers (CVE, GHSA) |
| `summary` | TEXT | yes | Truncated to 500 characters |
| `severity_label` | TEXT | yes | As provided: `CRITICAL`, `HIGH`, `MODERATE`, `LOW`, or null |
| `severity_score` | TEXT | yes | CVSS vector string, as provided |
| `affected_range_json` | TEXT | yes | Normalized ranges and explicit versions |
| `fixed_version` | TEXT | yes | Lowest fixed version in the matched range, when known |
| `source_url` | TEXT | yes | OSV or advisory-database URL |
| `matched` | BOOLEAN | no | Whether the resolved version falls in the affected range |

Constraint: `UNIQUE(dependency_id, osv_id)`.

### `cache_entries` (M1)

Response cache for upstream calls. Stores only normalized payloads, never raw headers, tokens, or full response bodies.

| Column | Type | Null | Notes |
|---|---|---|---|
| `cache_key` | TEXT PK | no | Namespaced key (see below) |
| `payload_json` | TEXT | no | Normalized response body (see below) |
| `size_bytes` | INTEGER | no | UTF-8 byte length of `payload_json`, so byte limits need no measurement per row. Added in M1. |
| `etag` | TEXT | yes | `ETag` header value, for conditional requests |
| `fetched_at` | TEXT | no | When the upstream response was received |
| `expires_at` | TEXT | no | `fetched_at` plus the TTL for the namespace |

**Keys and TTLs (M1):**

| Namespace | Key format | TTL | Payload |
|---|---|---|---|
| Repository metadata | `github:repo:{owner_lower}/{name_lower}` | 5 minutes | Fields needed by the `repositories` row and the API response: canonical owner and name, `github_repo_id`, `default_branch`, `description` (truncated), `stars`, `archived`, `pushed_at` |
| Repository tree | `github:tree:{commit_sha}` | 10 minutes | `truncated` flag and entries as `{path, type, size, sha}`. Keyed by commit SHA, so content is immutable for its key. |

The head-commit lookup is not cached. Reuse decisions depend on the current commit.

**Known limits of the cache (M1).**

- A normalized payload over 8 MiB is not stored. The request still succeeds, and the next request fetches upstream again. This can happen for very large trees.
- Metadata is cached by the name the request used. After a rename, a request under the old name can return cached metadata for up to 5 minutes. The stored analysis is keyed by GitHub's repository ID, so it is not affected.

**Expiry and pruning.**

- An entry whose `expires_at` is in the past is never served as fresh. If it has an `etag`, the next request is conditional (`If-None-Match`). A `304` response refreshes `fetched_at` and `expires_at` and keeps the payload.
- On each write, rows with `expires_at` in the past are deleted.
- If more than 1,000 rows remain, the oldest rows by `fetched_at` are deleted until 1,000 remain.

Index: `(expires_at)`.

**Limit.** The cache holds at most 1,000 rows and at most 128 MiB of payload in total. A single payload over 8 MiB is not stored, so a tree between 8 MiB and the 10 MiB response limit is fetched on every request. These values are provisional (`docs/THREAT_MODEL.md`, R-5).

### `analysis_scores` (M5)

Optional normalized storage of score components, so history charts do not parse JSON.

| Column | Type | Null | Notes |
|---|---|---|---|
| `analysis_id` | TEXT FK → analyses.id | no | `ON DELETE CASCADE` |
| `kind` | TEXT | no | `health`, `security`, `license` |
| `value` | INTEGER | no | 0 to 100 |
| `explanation_json` | TEXT | no | |

Primary key: `(analysis_id, kind)`.

## 4. What is stored and what is not

Stored: repository metadata that GitHub returns for a public repository; manifest and lockfile hashes; declared specs; resolved versions; registry and advisory data with source URLs and fetch times; the analyzed commit SHA; normalized tree entries (paths, types, sizes, blob SHAs) for cached trees.

Not stored: source code from the analyzed repository beyond manifest and lockfile text needed for parsing; GitHub tokens or any credential; raw HTTP headers; client IP addresses (used only transiently for rate limiting, in memory).

Manifest contents are kept only for the duration of an analysis unless a later milestone adds an explicit retention setting. Stored analyses keep parsed results and hashes, not full file text.

## 5. Retention

- Analyses are kept until the operator deletes them. A retention setting is planned for M9.
- `cache_entries` expire by TTL and are pruned as described in section 3.
- Failed analyses are kept for 7 days for troubleshooting, then pruned. This applies from M6; M1 stores no failed analyses.

## 6. Status

- M0 created no tables.
- M1 creates `repositories`, `analyses` (M1 columns), and `cache_entries`.
- `depwatch.models.Base` provides the shared metadata for all models.
- The health check executes `SELECT 1` and does not require any table.
