# DepWatch Database Schema

Status: M0 creates no domain tables. The schema below is the planned design, with the milestone that introduces each table.

## 1. Conventions

- **Engine:** SQLite only, through Python's bundled `sqlite3` module. No minimum SQLite version is enforced in M0. A version floor will be set in the first milestone that depends on a specific SQLite feature, and it will be enforced at startup.
- **Connection settings,** applied to every connection by `depwatch/database.py`:
  - `PRAGMA foreign_keys = ON` (SQLite leaves this off by default).
  - `PRAGMA busy_timeout = 5000`.
  - `PRAGMA journal_mode = WAL` for file databases, so readers are not blocked by a writer.
- **Keys:** integer primary keys named `id`. Foreign keys are named `<table singular>_id`.
- **Timestamps:** stored as ISO 8601 UTC text, e.g. `2026-12-14T04:21:38Z`.
- **Structured data:** stored as JSON text in columns suffixed `_json`. Queries never depend on fields inside these columns.
- **Migrations:** Alembic, introduced in M6 when the first domain tables are added. Before M6, the schema is created by the application and changes are made only by replacing the database.

## 2. Entity overview

```
repositories 1 --- * analyses 1 --- * manifests 1 --- * dependencies 1 --- * advisories
                        |
                        '-- * analysis_scores (one row per score kind)

cache_entries (independent key-value store with expiry)
```

## 3. Tables (planned)

### `repositories` (M1)

One row per GitHub repository, updated on each analysis.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | INTEGER PK | no | |
| `github_repo_id` | INTEGER | yes | GitHub's stable numeric ID; survives renames |
| `owner` | TEXT | no | Canonical casing from GitHub |
| `name` | TEXT | no | Canonical casing from GitHub |
| `html_url` | TEXT | no | `https://github.com/{owner}/{name}` |
| `default_branch` | TEXT | yes | |
| `description` | TEXT | yes | Truncated to 500 characters |
| `stars` | INTEGER | yes | |
| `archived` | BOOLEAN | no | Default 0 |
| `last_pushed_at` | TEXT | yes | |
| `metadata_fetched_at` | TEXT | no | |

Constraints: `UNIQUE(owner COLLATE NOCASE, name COLLATE NOCASE)`; index on `github_repo_id`.

### `analyses` (M1, extended M6)

One row per analysis request.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | INTEGER PK | no | Exposed in the API as a string-safe identifier |
| `repository_id` | INTEGER FK → repositories.id | no | `ON DELETE CASCADE` |
| `status` | TEXT | no | `queued`, `running`, `complete`, `failed` |
| `created_at` | TEXT | no | |
| `started_at` | TEXT | yes | |
| `finished_at` | TEXT | yes | |
| `error_code` | TEXT | yes | Stable code, e.g. `repo_not_found`; never a stack trace |
| `error_message` | TEXT | yes | Safe, user-facing text |
| `health_score` | INTEGER | yes | 0 to 100; null until complete |
| `security_score` | INTEGER | yes | 0 to 100 |
| `license_score` | INTEGER | yes | 0 to 100 |
| `score_explanation_json` | TEXT | yes | Weights, inputs, and each term's contribution |
| `coverage_json` | TEXT | yes | Which data sources succeeded, failed, or were skipped, and why |

Indexes: `(repository_id, created_at DESC)` for history; `(status)` for the worker.

Check constraint: `status IN ('queued', 'running', 'complete', 'failed')`.

### `manifests` (M2)

One row per manifest or lockfile found in an analysis.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | INTEGER PK | no | |
| `analysis_id` | INTEGER FK → analyses.id | no | `ON DELETE CASCADE` |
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
| `analysis_id` | INTEGER FK → analyses.id | no | Denormalized for fast listing |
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

Generic response cache for upstream calls.

| Column | Type | Null | Notes |
|---|---|---|---|
| `cache_key` | TEXT PK | no | Namespaced, e.g. `github:repo:owner/name`, `npm:pkg:lodash` |
| `payload_json` | TEXT | no | Normalized response body; never raw headers or tokens |
| `etag` | TEXT | yes | For conditional requests |
| `fetched_at` | TEXT | no | |
| `expires_at` | TEXT | no | |

Index: `(expires_at)` for pruning. Rows are pruned on write when more than 1,000 rows exist for the same namespace.

### `analysis_scores` (M5)

Optional normalized storage of score components, so history charts do not parse JSON.

| Column | Type | Null | Notes |
|---|---|---|---|
| `analysis_id` | INTEGER FK → analyses.id | no | `ON DELETE CASCADE` |
| `kind` | TEXT | no | `health`, `security`, `license` |
| `value` | INTEGER | no | 0 to 100 |
| `explanation_json` | TEXT | no | |

Primary key: `(analysis_id, kind)`.

## 4. What is stored and what is not

Stored: repository metadata that GitHub returns for a public repository; manifest and lockfile hashes; declared specs; resolved versions; registry and advisory data with source URLs and fetch times.

Not stored: source code from the analyzed repository beyond manifest and lockfile text needed for parsing; GitHub tokens or any credential; client IP addresses (used only transiently for rate limiting, in memory).

Manifest contents are kept only for the duration of an analysis unless a later milestone adds an explicit retention setting. Stored analyses keep parsed results and hashes, not full file text.

## 5. Retention

- Analyses are kept until the operator deletes them. A retention setting is planned for M9.
- `cache_entries` expire according to the TTL for each namespace (see ARCHITECTURE section 6 and the API document).
- Failed analyses are kept for 7 days for troubleshooting, then pruned.

## 6. M0 status

M0 creates no tables. `depwatch.models.Base` exists so that the first model in M1 uses the shared metadata. The health check executes `SELECT 1` and does not require any table.
