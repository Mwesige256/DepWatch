# M2 Design: Manifest and Lockfile Parsing

**Status:** Proposal. Not approved. No M2 code has been written.
**Depends on:** `docs/reviews/m1-acceptance.md` (M1 review, defects D-1 and D-2 open).
**Governing docs:** `docs/ROADMAP.md` (M2 scope), `docs/MANIFESTS.md` (support matrix), `docs/API.md`, `docs/DATABASE_SCHEMA.md`, `docs/ARCHITECTURE.md`, `docs/THREAT_MODEL.md`.

Items marked **[DECISION]** need explicit human approval before implementation. Items marked **[CONFLICT]** are contradictions between existing documents.

---

## 1. Architecture assessment

### 1.1 Can the current architecture support M2?

| Requirement | Assessment | Evidence |
|---|---|---|
| Multiple ecosystems | Yes, with a small addition. The `ecosystem` column already exists in the planned tables. Parsers can be pure functions keyed by exact file name. No plugin framework is needed. | `ARCHITECTURE.md` section 5 (`depwatch.parsers` planned). |
| Manifest discovery | Yes. The M1 tree listing already contains every path and blob SHA. No extra request is needed to find manifests. | Verified: the tree endpoint returned `pyproject.toml` and `uv.lock` with SHAs and sizes for DepWatch. |
| Dependency parsing | Yes. Parsing is pure text work, using only the standard library (`json`, `tomllib`) unless a PEP 508 library is approved (D3 below). | Section 5. |
| Vulnerability intelligence (M4) | Yes, later. Advisories hang off `dependencies`, not off manifests. | `DATABASE_SCHEMA.md` section 3. |
| Version and maintenance analysis (M3) | Yes. Registry clients should follow the GitHub client's pattern: fixed host, timeouts, byte caps, budget. | `integrations/github.py`. |
| License analysis (M5) | Yes. Stored as registry-provided text. No normalization. | `MANIFESTS.md` section 5. |
| Reproducibility | **Partial.** Stored: commit SHA, blob SHA (planned), content SHA-256 (planned). Not stored: parser version. Without it, a later parser change can make the same stored input produce a different result with no record. | Section 8. |
| Future asynchronous analysis (M6) | Yes, with a risk. The synchronous pipeline already has a worst case of several minutes (section 10). M2 makes it worse. | Section 10. |
| Additional analysis providers | Yes. Clients live in `integrations/`. Services orchestrate them. No change is needed for M2. | Section 2. |

**Conclusion.** The architecture can support M2 without a new framework, queue or ORM layer. Three things must change before or during M2: the budget, the schema migration path, and the reuse key. These are the bottlenecks below.

### 1.2 Bottlenecks and risks

| ID | Bottleneck | Why it matters | Mitigation in this design |
|---|---|---|---|
| B-1 | GitHub request budget of 10 per analysis (`ROADMAP.md` M1 decisions). | Fetching up to 10 manifest blobs on top of the 3 core requests exceeds the budget with no room for retries. | **[DECISION] D1**: raise the budget (section 4.3). |
| B-2 | No migration path (`create_all` never alters existing tables). | An M2 column added to an M1 table is silently missing on existing databases. | **[DECISION] D2**: schema versioning (section 8.3). |
| B-3 | Reuse key is `(repository, commit)` only. | A reused M1 analysis has no manifest rows after M2 ships. The response would look complete and be empty. | Add `analyses.pipeline_version` and key reuse on it (section 8.2). |
| B-4 | Synchronous worst-case latency. | Each request has a 3 s connect and 10 s read timeout with up to 3 attempts, so one fully timed-out request can take about 40 s. Ten sequential blobs could take several minutes. | **[DECISION] D4**: a wall-clock limit for the M2 manifest phase (section 10). |
| B-5 | SQLite single writer. | A 20,000-row dependency insert in one transaction holds the write lock for its duration. | Acceptable for single-process M2. Use one transaction per analysis and measure (section 12). |
| B-6 | Process-local state. | The cache and budget are per request; there is no shared state beyond SQLite. This is fine for single-process M2. | No change. |

### 1.3 What not to add in M2

- No task queue, no thread pool, no async. Those belong to M6 (`ROADMAP.md`).
- No ORM migration tool. Alembic is deferred to M6 (`ROADMAP.md` M1). D2 gives a narrower guard for now.
- No YAML library. `pnpm-lock.yaml` and `Pipfile` remain unsupported.
- No dependency-resolution engine. Resolution comes only from lockfiles and exact pins.

---

## 2. Scope

### 2.1 Intended M2 scope (from `ROADMAP.md`)

- `package.json`, `requirements.txt`, `pyproject.toml` (PEP 621): declared-spec parsers.
- `package-lock.json` (v2 and v3): resolution parser.
- Then `uv.lock` and `poetry.lock`.
- Unsupported-format detection and reporting (`MANIFESTS.md`).
- Size limits and malformed-input handling (T-11).
- Acceptance: parser tests over valid, malformed, oversized and adversarial inputs; no `yaml` import; no `eval`.

### 2.2 Contradictions and proposals

**[CONFLICT] C-1: Are `uv.lock` and `poetry.lock` in M2?**
- `ROADMAP.md` M2 lists them as part of M2.
- `MANIFESTS.md` labels them "M2 (second wave)".

*Options:*
- A. Keep both in M2 as the last PR (PR-D). Larger milestone; higher risk of M2 slipping.
- B. Split M2 into M2a (npm and Python declared specs, `package-lock.json`) and M2b (`uv.lock`, `poetry.lock`).
- C. Defer both to M2b without a separate milestone.

*Recommendation:* **B**. It keeps each review small and does not change the roadmap's M2 acceptance criteria. **[DECISION] D5.**

**[CONFLICT] C-2: Poetry-only `pyproject.toml`.**
`MANIFESTS.md` says a `pyproject.toml` without `[project]` is unsupported, but if `poetry.lock` exists its entries are still reported "for matching declared names where possible." Without a `[project]` table there are no declared names to match, so the rule is undefined. The sentence is marked second-wave.

*Recommendation:* Report Poetry-only `pyproject.toml` as unsupported. Report `poetry.lock` entries only with M2b, and only as resolutions for names that appear in a supported manifest. **[DECISION] D6.**

**[CONFLICT] C-3: Nested manifests.**
`MANIFESTS.md` section 1 says root-level files only, and nested files are listed as unsupported. `DATABASE_SCHEMA.md` gives `frontend/package.json` as the example `manifests.path`.

*Recommendation:* Root-level only in M2. Nested files get a `manifests` row with `parse_status: unsupported` and the reason "nested manifests not analyzed in this release." Change the example in `DATABASE_SCHEMA.md` to a nested path shown as unsupported. **[DECISION] D7** (confirmation only; this follows the written policy).

**[CONFLICT] C-4: Budget versus manifest limit.**
`MANIFESTS.md` section 4 allows 10 manifests per analysis. `ROADMAP.md` M1 allows 10 GitHub requests per analysis. The budget cannot cover both. See section 4.3.

**[CONFLICT] C-5: Transitive dependencies.**
`DATABASE_SCHEMA.md` defines `is_direct` as "false: present only in the lockfile," which implies lockfile transitive entries are stored. `MANIFESTS.md` says 20,000 dependency entries per analysis. Nothing says whether transitive entries count against that limit.

*Recommendation:* Store lockfile entries as well as declared dependencies, and count both against the 20,000 limit. **[DECISION] D8.**

**[CONFLICT] C-6: M2 fields that are M3 or M4.**
The `dependencies` schema and the API example (`API.md` 3.4) contain M3 and M4 fields (`latest_version`, `update_status`, `license`, `advisories_count`, `confidence`). The `update_status` and `confidence` columns are `NOT NULL`.

*Recommendation:* In M2 write `update_status = 'unknown'` for every row, which the M3 rule permits. Leave `latest_version`, `latest_release_date`, `license_*` and `registry_url` null. Return `advisories_count` as null, not 0. Define `confidence` (section 6.3). **[DECISION] D9.**

### 2.3 Proposed M2 scope (for approval)

**In:**
- Root-level `package.json`, `package-lock.json` (v2, v3), `requirements.txt`, `pyproject.toml` (PEP 621).
- M2b, if approved: root-level `uv.lock` and `poetry.lock`.
- Manifest discovery from the existing tree listing.
- Blob fetch for manifests only, with size checks before the request.
- `manifests` and `dependencies` tables. `analyses.pipeline_version`. Schema versioning guard.
- `GET /api/v1/analyses/{id}/dependencies` with the filters that M2 data supports.
- `coverage.manifests`.

**Out:** registry lookups (M3), advisories (M4), scores (M5), async processing (M6), nested manifests, `yarn.lock`, `pnpm-lock.yaml`, `Pipfile`, `pdm.lock`, `setup.py`, `setup.cfg`, any filter that needs M3 or M4 data (`update_status` other than `unknown`, `license_status`, `sort=severity`).

---

## 3. System boundaries

```mermaid
flowchart LR
  Client[Browser or API client] -->|POST, GET| API[api/analyses]
  API --> Svc[services/analysis]
  Svc --> GH[integrations/github]
  Svc --> Disc[discovery: select manifests]
  Svc --> Parse[parsers: pure functions]
  Svc --> DB[(SQLite)]
  GH --> Out[security/outbound]
  Out -->|HTTPS, fixed host| GitHubAPI[(api.github.com)]
  GH --> Cache[(cache_entries)]
```

The parsers do no I/O. They receive text and return records or a structured error. This is the boundary that keeps the security review small.

---

## 4. Data flow

### 4.1 Sequence

```mermaid
sequenceDiagram
  participant C as Client
  participant A as API
  participant S as AnalysisService
  participant G as GitHubClient
  participant P as Parsers
  participant D as SQLite
  C->>A: POST /api/v1/analyses
  A->>S: create(url)
  S->>G: metadata, head commit (M1)
  S->>D: read-only reuse check (M1, pipeline_version)
  alt reused
    S-->>A: stored analysis, reused: true
  else new
    S->>G: tree at commit (M1, cached)
    S->>S: select root manifests (tree only)
    loop each selected manifest, budget and wall-clock limited
      S->>G: blob by SHA (size checked first)
      G-->>S: bytes or classified error
      S->>P: parse(bytes) pure
      P-->>S: dependencies or structured error
    end
    S->>D: one transaction: analysis, manifests, dependencies
    S-->>A: analysis, reused: false
  end
  A-->>C: 200
```

### 4.2 Manifest selection

1. Walk the tree listing from M1. Keep entries where `type == "blob"` and `mode` is `100644` or `100755`. Symlinks (`120000`) and submodules (`160000`) are excluded and not reported as manifests.
2. Match the exact path at the root against: `package.json`, `package-lock.json`, `npm-shrinkwrap.json`, `requirements.txt`, `pyproject.toml`, and (M2b) `uv.lock`, `poetry.lock`. Matching is case-sensitive and exact.
3. Any other file whose basename matches a known name in a subdirectory gets `parse_status: unsupported`, reason "nested manifests not analyzed in this release."
4. Any root file on the unsupported list in `MANIFESTS.md` section 3 gets `parse_status: unsupported`.
5. If more than 10 supported files are found, keep the first 10 in path order and record the rest as `unsupported` with reason "manifest limit reached." **[DECISION]** D10: the order.
6. If the tree was truncated, record `coverage.manifests` as `incomplete`.

### 4.3 Request budget

The M1 budget of 10 cannot cover 3 core requests plus up to 10 blob fetches.

| Option | Description | Trade-off |
|---|---|---|
| A (recommended) | Core 3, plus up to 10 blobs, with headroom for retries. Set the budget to 39 (corrected from 25; see `m2-decision-register.md` D1). Keep the manifest limit at 10 and enforce it before any blob request. | Worst case is 39 attempts (core 3 × 3, plus 10 blobs × 3), and a worst-case analysis takes longer (section 10). |
| B | Keep the budget at 10. Limit manifests to 7. | Changes a user-visible limit in `MANIFESTS.md`. Real projects may have more than 7 root manifests (rare). |
| C | Fetch manifests in a single request. | Not available: the GitHub REST API has no multi-blob endpoint. |

**[DECISION] D1:** Option A. This changes an approved M1 decision and must be recorded in `ROADMAP.md`.

### 4.4 Blob fetch

- Endpoint: `GET https://api.github.com/repos/{owner}/{name}/git/blobs/{sha}`.
- The host and path are fixed by code. The SHA must be 40 or 64 lowercase hex characters.
- Before the request: `size` from the tree entry must be at most 1 MiB, or the manifest is `too_large` with no request made.
- Response: JSON with `encoding: "base64"`, `content`, `size` and `sha`. Verify `encoding == "base64"`, `sha` equals the requested SHA, and `size` equals the tree size. Decode with `base64.b64decode(validate=True)`. Verify the decoded length equals `size`.
- Verified against DepWatch: `pyproject.toml` returned `encoding: base64`, `size: 1304`, and a matching `sha`. Only the metadata was inspected; the content was not stored.
- Redirects are not followed (same rule as M1).

---

## 5. Parsing rules

All parsers are pure functions: `parse(text: str) -> ParseResult`. Input is decoded UTF-8 text. Inputs containing NUL bytes or invalid UTF-8 are `malformed`.

| Format | Parser | Rules |
|---|---|---|
| `package.json` | `json` | `dependencies` (scope `runtime`), `devDependencies` (`development`), `optionalDependencies` (`optional`), `peerDependencies` (`peer`, not counted as installed). Values are declared specs as text. A `workspaces` key makes the file report "workspaces not analyzed" as a warning and analyze only the root. Git, file and tarball specs are `unresolved`. |
| `package-lock.json` v2, v3 | `json` | Read `packages`. The key `""` is the root and is skipped. Keys of the form `node_modules/<name>` are top-level or nested entries. Use `version`. v1 (`lockfileVersion: 1`) is `unsupported`. Entries with a `link` or `resolved` that is not a registry URL are `unresolved`. |
| `requirements.txt` | Own parser over the PEP 508 subset in section 5.1 (or `packaging`, see D3). | One requirement per line. Comments and blanks are skipped. Lines beginning with `-r`, `-c`, `-e`, `--index-url`, `--extra-index-url` are unsupported lines. `name @ url` and VCS URLs are `unresolved`. `==` pins are `exact_pin`. Other operators have a null `resolved_version`. Markers are recorded as text. |
| `pyproject.toml` (PEP 621) | `tomllib` (stdlib) | `[project].dependencies` (runtime), `[project].optional-dependencies` (optional). Without a `[project]` table: unsupported (D6). |
| `uv.lock` (M2b) | `tomllib` | `[[package]]` entries: `name`, `version`. Source `editable` or `virtual` is `unresolved`. |
| `poetry.lock` (M2b) | `tomllib` | `[[package]]` entries: `name`, `version`. Only for names in a supported manifest (D6). |

### 5.1 PEP 508 subset (if no library)

Accept: `name`, optional `[extras]`, one of `==`, `!=`, `~=`, `>=`, `<=`, `>`, `<`, `===`, or a version list, optional `; marker`. Reject everything else as `malformed` for that line. Name validation follows PEP 508 (letters, digits, `.`, `-`, `_`; must start and end with a letter or digit).

**[DECISION] D3:** Own strict subset (no new dependency), or add `packaging` (PyPA, BSD/Apache-2.0). Recommendation: `packaging`. It is the reference for version and marker parsing, and a self-written parser is a larger security surface. Its addition must pass the dependency audit gate (implementation plan section 3).

### 5.2 Limits

| Limit | Value | Source |
|---|---|---|
| Manifest size | 1 MiB | `MANIFESTS.md` section 4 |
| Manifests per analysis | 10 | `MANIFESTS.md` section 4 |
| Dependency entries per analysis | 20,000, counting declared and lockfile entries | D8 |
| JSON nesting depth | 64 (checked before parse) or `RecursionError` mapped to `malformed` | Proposed; T-11 |
| TOML nesting | `RecursionError` mapped to `malformed` | Proposed; `tomllib` has no documented depth limit. Verify. |
| Name length | npm 214, PyPI 214 | Proposed; PEP 508 and npm rules |
| Specifier length | 256 characters | Proposed |
| Time budget per parse | Enforced by the file size limit; no per-parse timer | `MANIFESTS.md` says "parsing has a time budget" (T-11). The time budget is not implemented by a timer. **[CONFLICT] C-7**: T-11 says time budget; the design uses size limits only. Recommend size limits only, and correcting T-11. |

### 5.3 Parse status values

`parsed`, `unsupported`, `too_large`, `malformed` (in `DATABASE_SCHEMA.md`). Proposed addition: `unavailable` for a manifest whose blob fetch failed or was skipped by the budget or time limit. **[DECISION] D11.** Without it, a failed fetch would have to be recorded as `malformed`, which is false.

---

## 6. Database changes

### 6.1 New tables

`manifests` and `dependencies` as specified in `DATABASE_SCHEMA.md` sections 3 (M2 tables). Additions proposed:

| Table | Column | Type | Reason |
|---|---|---|---|
| `manifests` | `blob_sha` | TEXT, null | Reproducibility: which blob was analyzed. |
| `manifests` | `parser_version` | TEXT, not null | Reproducibility (section 8.1). |
| `manifests` | `warnings_json` | TEXT, null | Unsupported lines and other non-fatal findings. Not in the schema today. Needed because `parse_message` is one text value. |
| `dependencies` | `resolved_version` | (already planned) | Also part of the uniqueness fix below. |

**Constraint defect (new finding, D-N1).** `UNIQUE(manifest_id, ecosystem, name, scope, declared_spec)` does not prevent duplicates for lockfile-only entries, because `declared_spec` is null for them and SQLite treats NULLs as distinct. npm lockfiles also contain several versions of one package at different paths. The planned constraint therefore neither prevents duplicates nor distinguishes versions.

*Proposal:* add `lock_path` (the `packages` key, or `NULL` for manifest entries) to the key, and use `UNIQUE(manifest_id, ecosystem, name, scope, COALESCE(declared_spec, ''), COALESCE(lock_path, ''))`. SQLite supports expression indexes, so this can be a unique index rather than a table constraint. **[DECISION] D12.**

### 6.2 `analyses` changes

| Column | Type | Null | Notes |
|---|---|---|---|
| `pipeline_version` | TEXT | no | e.g. `m1`, `m2`. Set on insert. Reuse requires equality. |

Existing M1 analyses are `m1`. After M2, they are not reused for new requests; a new analysis is created and stored with `m2` (section 8.2).

### 6.3 Confidence values (undefined today)

`dependencies.confidence` is `NOT NULL` with values `high`, `medium`, `low`, and the schema refers to `ARCHITECTURE.md` section 8 for the meaning. Section 8 covers scoring and does not define confidence.

*Proposal:* `high` for a lockfile resolution; `medium` for an exact pin in a manifest; `low` for an unresolved declared range. **[DECISION] D13.** Update `ARCHITECTURE.md` section 8 to match.

---

## 7. Package ecosystem support

- Ecosystem registry: a single module maps exact file names to parser functions and the ecosystem label. Adding an ecosystem means adding entries there and fixtures. There is no plugin system.
- Ecosystem labels are the only values stored in `ecosystem`: `npm` or `pypi`. Anything else is a bug.
- Name normalization: npm names are stored as published. PyPI names are lowercased with `-` for `_` and `.` (PEP 503). The normalized form is used for matching and uniqueness; the declared name is kept in `warnings_json` only if different.

---

## 8. Reproducibility and schema evolution

### 8.1 Reproducibility

A result is reproducible from stored facts when the stored inputs and the code version that produced them are known. M2 stores:

- `analyses.commit_sha`, the tree, and each manifest's `blob_sha` (proposed) and `content_sha256` (planned).
- `manifests.parser_version` (proposed), so a later parser change is visible.
- `analyses.pipeline_version` (proposed).

Not stored: the raw manifest text (by design, `DATABASE_SCHEMA.md` section 4). A later parser fix therefore cannot be replayed from the database alone. It must be re-run against GitHub at the same commit. This is an accepted limitation (section 11, R-M2-7).

### 8.2 Reuse rule

Reuse keys on `(repository_id, commit_sha, pipeline_version)`. The partial unique index is updated to include `pipeline_version`, so M1 and M2 analyses for the same commit can coexist. M2 requests never reuse an M1 analysis.

### 8.3 Schema versioning (D2)

`create_all` cannot add columns to an existing table. Options:

| Option | Description | Trade-off |
|---|---|---|
| A (superseded) | Add a `schema_meta` table and a manual SQL script per version bump. | Superseded by D2 in `m2-decision-register.md`: a versioned additive migration runner with a pre-migration backup, validated on a copy of an M1 database. |
| B | Introduce Alembic now. | Larger than M2 needs. ROADMAP defers it to M6. |
| C | Drop and recreate on mismatch. | Destroys data. Not acceptable once analyses are stored. |

**[DECISION] D2:** Option A.

---

## 9. API changes

All changes are additive, which `API.md` section 1.1 permits without a new version prefix.

### 9.1 `POST` and `GET /api/v1/analyses/{id}`

- `manifests`: from `null` to a list of manifest summaries: `path`, `kind`, `ecosystem`, `format`, `parse_status`, `parse_message`, `dependency_count`.
- `coverage.manifests`: new key. Statuses: `complete` (all selected root manifests parsed), `partial` (some `unavailable`, `unsupported`, or skipped by a limit; `note` says which), `incomplete` (tree truncated), `failed` (none parsed; `note` required). **[DECISION] D14** (new coverage key).
- `summary`: remains `null` in M2.

### 9.2 `GET /api/v1/analyses/{id}/dependencies`

Specified in `API.md` 3.4. M2 behaviour:

- Filters supported in M2: `ecosystem`, `scope`, `direct`, `q`, `limit`, `cursor`.
- Filters not supported in M2: `update_status` values other than `unknown`, `license_status`, `sort=severity`. These return `400 invalid_request` with a message saying the filter needs a later milestone. **[DECISION] D15.**
- `sort`: `name` only in M2. (`update_status` sorting is meaningless when every value is `unknown`.)
- `cursor`: an opaque keyset cursor over `(name, id)`. Not yet defined in the contract. **[DECISION] D16.**
- Response fields M2 fills: `name`, `ecosystem`, `manifest_path`, `scope`, `is_direct`, `declared_spec`, `resolved_version`, `resolution_source`, `update_status` (`unknown`), `confidence`. All other fields are `null`.
- `resolved_version` is `null` when `resolution_source` is `unresolved`.

### 9.3 Error codes (new)

| Status | Code | When |
|---|---|---|
| 400 | `invalid_request` | Unsupported filter for this milestone; invalid `cursor`. |
| 404 | `analysis_not_found` | Unchanged. |

No new upstream error codes are needed. A failed blob fetch is a manifest status, not a request failure, because the analysis itself succeeded.

---

## 10. Failure handling and worst-case latency

### 10.1 Failure matrix

| Situation | Analysis result | Coverage | Manifest rows |
|---|---|---|---|
| Tree truncated | Stored as `incomplete` (M1 rule) | `manifests: incomplete` | Rows for manifests found in the returned entries |
| Blob fetch fails permanently (`404`, `403`, malformed JSON) | Stored | `manifests: partial` | `parse_status: unavailable`, reason in `parse_message` |
| Blob fetch rate-limited (`429`, or rate-limit `403`) | **Not stored.** The request fails with `503 github_rate_limited` (M1 rule). Failed requests are not persisted. | n/a | none |
| Blob fetch times out after retries | Stored | `manifests: partial` | `unavailable` |
| Budget exhausted before all blobs fetched | Stored | `manifests: partial`, note names skipped files | `unavailable` for the rest |
| Wall-clock limit (D4) reached | Stored | `manifests: partial` | `unavailable` for the rest |
| Manifest malformed | Stored | `manifests: partial` only if others also failed; otherwise `complete` | `malformed` with a safe message |
| Dependency limit reached | Stored with the first entries in deterministic order | `manifests: partial`, note says how many were skipped | `warnings_json` on the affected manifest |

Whole-request failures (not stored) and partial results (stored) must stay separate. Only rate limiting fails the whole request, so the user can retry after the reset, consistent with the M1 rule that failed requests are not persisted. Permanent blob failures, timeouts, budget exhaustion and the wall-clock limit produce stored partial results. **[DECISION] D17:** confirm this split. The alternative, storing partial results for rate limiting too, would make reuse return a result that a retry after the reset could improve. Rate limiting is the one case where reuse would lock in the loss, which is why it fails the request instead.

### 10.2 Worst-case duration (B-4)

With M1 timeouts: one request that times out on every attempt takes roughly 3 attempts × (3 s connect + 10 s read) plus at most about 1.5 s of backoff, so about 40 s. The M2 manifest phase can make up to 10 blob requests sequentially, so the theoretical worst case is several minutes for a single HTTP request.

**[DECISION] D4:** Set a wall-clock limit for the manifest phase, for example 30 s, after which remaining manifests are `unavailable`. The limit is checked between requests, so it can overrun by one request's timeout. Document that the limit is approximate. Alternatively, keep the limit and accept longer requests until M6.

---

## 11. Security considerations

| ID | Threat | Mitigation | Test |
|---|---|---|---|
| S-M2-1 | Blob SHA or path injection | SHA validated as 40 or 64 lowercase hex before use. Path matched exactly against a fixed list; never used to build a URL. | Invalid SHA rejected; `../package.json` not matched; `Package.json` not matched. |
| S-M2-2 | Symlink or submodule treated as a manifest (could point outside the repo) | Only modes `100644` and `100755` with type `blob`. | Symlink entry with a manifest name is excluded. |
| S-M2-3 | Oversized blob | Size from the tree checked before the request, and decoded length checked after. | Declared size over 1 MiB makes no request. Mismatched size is `malformed`. |
| S-M2-4 | Base64 abuse (non-canonical or padded input) | `b64decode(validate=True)`. | Invalid base64 is `malformed`. |
| S-M2-5 | Parser exhaustion (deep nesting, huge arrays, long strings) | Size limit, nesting limit, `RecursionError` mapped to `malformed`, name and specifier length caps. | Adversarial corpus (implementation plan PR-B). |
| S-M2-6 | Code execution via parsers | No `eval`, no `yaml`, no import of repository code. `setup.py` is never read. | Static gate: grep for `eval(`, `exec(`, `yaml`, `pickle`, `importlib`, `setup.py` reads in `src/depwatch/parsers`. |
| S-M2-7 | Manifest text reflected to clients | Names and specifiers are stored as text and returned in JSON. The frontend (M7) must use `textContent`. | Unit test that stored text is returned verbatim in JSON, never rendered as HTML by the API. |
| S-M2-8 | Overlong or control-character names | Names validated against PEP 508 or npm rules; control characters rejected. | Parametrized invalid names. |
| S-M2-9 | Name confusion (`requests` versus `Requests`) | PEP 503 normalization for PyPI matching. | Normalization tests. |
| S-M2-10 | Credentials in fetched content | Not applicable (no credentials are sent to blob requests beyond the GitHub token already defined). | Token tests from M1 still pass. |

**Non-goals.** DepWatch does not verify that a package name belongs to its registry owner (dependency confusion). That is M3 and is out of scope for M2.

---

## 12. Testing strategy

| Level | What | Where |
|---|---|---|
| Unit: parsers | Valid, malformed, oversized and adversarial text per format | `tests/parsers/` |
| Golden | Real-world files from DepWatch (`pyproject.toml`, `uv.lock` in M2b) with recorded expected output | `tests/fixtures/manifests/captured/` |
| Synthetic | Documented edge cases (npm v1 lockfile, `workspaces`, Poetry-only `pyproject.toml`) labelled with `_provenance` | `tests/fixtures/manifests/synthetic/` |
| Integration | Pipeline with the fake transport: discovery, blob fetch, budget, wall-clock limit, partial results, reuse across `pipeline_version` | `tests/test_analysis_m2.py` |
| API contract | Response shapes for the analysis view and dependencies endpoint; unsupported filters return 400 | `tests/test_api_contract.py` |
| Security | Section 11 cases | `tests/security/` |
| Migration | Startup refuses an M1 database; the documented script upgrades a copy | `tests/test_schema_version.py` |

**Fixture provenance.** Real fixtures for npm and PyPI formats other than DepWatch's own files cannot be recorded from this environment (section 13, B-1). Until they are, npm fixtures are synthetic and labelled. This is a documented limitation.

**Performance check.** A synthetic lockfile with 20,000 entries should parse within a documented bound and insert within one transaction. Record the measured time in the PR, not as a hard test threshold.

---

## 13. Blockers and unverifiable inputs

| ID | Blocker | Affects | Resolution |
|---|---|---|---|
| B-1 | Public npm and PyPI sample repositories are not reachable with the current session's access. | Real npm and requirements fixtures. | Attach repositories with `add_repo` (read access may not include the REST API; this was observed for `joyent/node`), or accept synthetic fixtures with labels, or the human provides files. |
| B-2 | `uv.lock` and `poetry.lock` real samples. | M2b. | DepWatch has `uv.lock` (79 KB), usable as a golden fixture. A Poetry sample is not available. |
| B-3 | M1 defects D-1 and D-2 open. | M2 start. | Fix D-1 and resolve D-2 before M2 starts (roadmap completion rule). |

---

## 14. Documentation changes

| File | Change |
|---|---|
| `docs/ROADMAP.md` | Record decisions D1, D2, D4, D5, D6, D8, D9 and the M2a/M2b split. |
| `docs/MANIFESTS.md` | Resolve C-2 and C-3; add `unavailable` parse status; clarify the budget and manifest limit; replace the time-budget claim (C-7). Set status to "implemented in M2a/M2b" as each lands. |
| `docs/API.md` | Section 3.1 manifests shape and `coverage.manifests`; section 3.4 M2 filters, `cursor`, and 400 cases; section 4 reuse by `pipeline_version`. |
| `docs/DATABASE_SCHEMA.md` | Add `blob_sha`, `parser_version`, `warnings_json`, `pipeline_version`, `lock_path`; replace the `manifests.path` example (C-3); fix the uniqueness constraint (D-N1); document `schema_meta`. |
| `docs/ARCHITECTURE.md` | Section 6.1: correct the redirect statement (D-1); add M2 pipeline details; section 8: define confidence (D13). |
| `docs/THREAT_MODEL.md` | T-11: replace "parsing has a time budget" with the size and nesting limits; T-13 and T-14: link to the M2 mitigations; add S-M2-1 to S-M2-9 as new threats; R-7 and R-8 remain. |

---

## 15. Acceptance criteria

M2 is complete when all of the following are true:

1. Each supported root manifest and lockfile in scope is parsed, stored with its `parse_status`, and reported in the analysis view.
2. Every unsupported file in the tree is reported as `unsupported` with its reason. None is silently ignored.
3. No parser imports `yaml`, calls `eval` or `exec`, or reads `setup.py`. A static check enforces this.
4. Every blob request goes to `api.github.com` at a fixed path, with a validated SHA and a size check before the request.
5. Symlinks and submodules are never parsed as manifests.
6. Partial results are reported as `partial` with a note; no missing manifest is reported as clean.
7. Reuse never returns an M1 analysis for an M2 request.
8. A database created by M1 is refused by the M2 code with a message naming the upgrade step, and the documented step upgrades it.
9. All tests pass on Python 3.11, 3.12 and 3.13; Ruff passes.
10. The documentation in section 14 matches the code, and the decisions in section 2 are recorded in `ROADMAP.md`.
11. The API contract tests pass, and the response shapes match `API.md`.

---

## 16. Risk register

| ID | Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|---|
| R-M2-1 | Budget change (D1) is not approved, so manifests cannot be fetched. | Medium | High | Option B (limit to 7) as fallback. | Human |
| R-M2-2 | Synchronous requests exceed client timeouts. | Medium | Medium | D4 wall-clock limit; measure in PR-F. | Team |
| R-M2-3 | Reuse returns M1 analyses with no manifests. | High without D2 and pipeline_version | High | Section 8.2. | Team |
| R-M2-4 | Parser CVEs or parser bugs in `packaging`, `tomllib` or `json`. | Low | High | Pin versions; audit gate; adversarial corpus. | Team |
| R-M2-5 | Base64 or size mismatch produces wrong content silently. | Low | High | Section 4.4 checks. | Team |
| R-M2-6 | Lockfile transitive entries exceed storage or time limits. | Medium | Medium | D8 limit of 20,000 counted together; measure. | Team |
| R-M2-7 | Parser fixes cannot be replayed from storage (raw text not kept). | Certain | Medium | Accepted; parser_version recorded; re-run at same commit. | Human (accept) |
| R-M2-8 | SQLite write lock held during large inserts. | Low (single process) | Medium | One transaction per analysis; measure. | Team |
| R-M2-9 | Uniqueness constraint allows duplicates for lockfile entries (D-N1). | Certain without the fix | Medium | D12. | Team |
| R-M2-10 | Synthetic npm fixtures do not match real npm output. | Medium | High | Record real fixtures when repositories are available (B-1). | Human |
| R-M2-11 | Scope creep into M3 (registry) or M4 (advisories) fields. | Medium | Medium | D9 and D15: those fields stay null and filters return 400. | Team |
| R-M2-12 | Adding `packaging` brings transitive dependencies. | Low | Low | Audit gate; or own parser (D3). | Human |

---

## 17. Human approval checklist

Each item needs an explicit answer before M2 implementation starts.

- [ ] **D1.** Raise the per-analysis GitHub request budget to 39 attempts (corrected; decision register D1), with the manifest limit of 10 enforced before any blob request.
- [ ] **D2.** Versioned additive migration runner with `schema_migrations` and a pre-migration backup (`m2-decision-register.md` D2). Replaces the manual script.
- [ ] **D3.** PEP 508 parsing with the `packaging` library, or an own strict subset.
- [ ] **D4.** A wall-clock limit for the manifest phase (proposed 30 s), or accept longer requests until M6.
- [ ] **D5.** Split M2 into M2a (npm and Python declared specs, `package-lock.json`) and M2b (`uv.lock`, `poetry.lock`).
- [ ] **D6.** Poetry-only `pyproject.toml` is unsupported. Poetry lock entries are reported only with M2b and only for names in a supported manifest.
- [ ] **D7.** Nested manifests are reported as unsupported, as `MANIFESTS.md` already says.
- [ ] **D8.** Store lockfile entries as well as declared dependencies, counted together against the 20,000 limit.
- [ ] **D9.** M3 and M4 fields are null in M2, `update_status` is `unknown`, and `advisories_count` is null.
- [ ] **D10.** When more than 10 root manifests exist, keep the first 10 in path order.
- [ ] **D11.** Add `unavailable` as a manifest parse status.
- [ ] **D12.** Fix the dependency uniqueness constraint with `lock_path` (D-N1).
- [ ] **D13.** Define confidence: `high` for lockfile, `medium` for exact pin, `low` for unresolved range.
- [ ] **D14.** Add the `coverage.manifests` key with the four statuses in section 9.1.
- [ ] **D15.** M2 returns `400` for filters that need M3 or M4 data.
- [ ] **D16.** Define the dependencies endpoint cursor as an opaque keyset cursor over `(name, id)`.
- [ ] **D17.** Failed blob fetches that are rate-limited fail the whole request. Other blob failures are stored as partial results.
- [ ] **C-7.** Replace the T-11 time-budget claim with size and nesting limits.
- [ ] **B-1.** Decide how to obtain real npm and requirements fixtures: attach repositories, provide files, or accept labelled synthetic fixtures.
- [ ] **D-1 and D-2.** M1 defects are fixed or waived before M2 starts.
