# M2 Decision Register

**Status:** Proposal. Nothing here is approved. No M2 implementation may start until the decisions marked **Blocks implementation** are approved, and the approver's name and date are recorded in `docs/ROADMAP.md`.

**Labels used in this document**

- **VERIFIED:** checked by running code, a test, a live GitHub request, or a database experiment. The evidence is named.
- **PROPOSED:** a recommendation. It is not in force.
- **UNRESOLVED:** no recommendation is safe yet, or the evidence is missing.
- **REQUIRES HUMAN APPROVAL:** changes an approved decision, a contract, or the scope of a milestone.

**Corrections to the design (this revision)**

- Design section 4.3 proposed a budget of 25. That is **wrong**. The worst case is 39 attempts, shown in D1. The design is corrected by this register.
- Design section 8.3 proposed a manual upgrade script. D2 replaces it with a versioned migration runner, after a database experiment showed that the M1 unique index must be dropped.
- Design section 12 and the implementation plan list a time-budget check for parsers. D-P (below) replaces it with size and count bounds, since a Python parser cannot be interrupted safely.

---

## 1. Verified facts used by this register

| ID | Fact | Evidence |
|---|---|---|
| F-1 | The retry budget counts each **attempt**, including retries. | `RequestBudget.consume()` is called per attempt; test `test_request_budget_is_enforced_across_retries`. |
| F-2 | Per attempt: connect timeout 3 s, read timeout 10 s, up to 3 attempts, backoff bounds 0.5 s then 1.0 s (full jitter). | `src/depwatch/security/outbound.py` constants and `_backoff`. |
| F-3 | Worst case for one GitHub request: 3 × (3 s + 10 s) + 1.5 s = **40.5 s**. | Derived from F-2. |
| F-4 | The read timeout applies to each socket operation, **not** to the whole response. A server that trickles bytes can keep a response open longer than 10 s. | Experiment: 24 bytes sent one per 0.5 s with a 2.0 s per-operation timeout took 12.0 s and raised no timeout. Scratch script, not committed. |
| F-5 | An M1 unique index `(repository_id, commit_sha)` on stored analyses blocks a second analysis of the same commit under a new pipeline. It must be dropped. | Experiment on a copy of an M1 database: an M2 row was rejected until the index was dropped. |
| F-6 | Adding a column with `NOT NULL DEFAULT 'm1'` to an existing table works, and existing rows are backfilled. | Same experiment. SQLite 3.53.1. |
| F-7 | A timestamped SQLite backup taken with the backup API preserves the pre-migration schema. | Same experiment. |
| F-8 | `packaging` has no runtime dependencies. It is already installed here because pytest requires it. | `importlib.metadata`: `packaging requires: None`. |
| F-9 | `main` has no branch protection and no rulesets. CI success is not enforced before merge. | `gh api .../branches/main/protection` returns 404 "Branch not protected". |
| F-10 | Blob endpoint shape: base64 `content`, `encoding`, `size`, `sha`. | Live `GET /repos/Mwesige256/DepWatch/git/blobs/{sha}` for `pyproject.toml` (size 1304). Content not stored. |
| F-11 | No path-name collision exists between `docs/ROADMAP.md` and `docs/roadmap/`. The earlier warning was wrong. | Sibling-name check per directory on `main` and the planning branch: no case-colliding names. |

---

## 2. The 17 decisions

### D1. GitHub request budget

- **Current proposal (design 4.3):** budget 25. **Incorrect; see below.**
- **Worst case (F-1, F-2):** core requests metadata, commit and tree, 3 attempts each = 9. Up to 10 manifest blobs at 3 attempts each = 30. **Total 39 attempts.** A reuse request needs at most 6 (metadata and commit).
- **Recommended choice:** budget **39**, counting attempts (`MAX_REQUESTS_PER_ANALYSIS = 39`). The manifest limit of 10 is enforced before any blob request is made. The budget then covers every request the pipeline can make, including retries.
- **Alternatives:**
  - A. Budget 25. Rejected. A retry-heavy analysis can run out during blob fetches. The result would be partial, which is safe, but the budget would not account for all requests as the brief requires.
  - B. Keep 10 and cap manifests at 7. Changes a user-visible limit in `docs/MANIFESTS.md`. Real projects can have more than 7 root manifests.
  - C. Batch blob fetches. Not available: GitHub's REST API has no multi-blob endpoint.
- **Consequences:** an analysis can make up to 39 GitHub attempts. This changes an approved M1 decision in `docs/ROADMAP.md` and `docs/API.md` section 3.1.2.
- **Security:** caps amplification per analysis at 39 requests. Each attempt is still host-fixed and size-capped.
- **Performance:** worst-case time is governed by D4, not by the budget.
- **Blocks implementation:** **Yes** (PR-E). **REQUIRES HUMAN APPROVAL.**

### D2. Database migration strategy

- **Current proposal (design 8.3):** `schema_meta` row plus a documented manual SQL script.
- **Recommended choice:** a **versioned additive migration runner**, without Alembic and without table recreation in M2.
  1. Table `schema_migrations(version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)`.
  2. Each migration is an ordered Python function in `src/depwatch/migrations/`, run inside `BEGIN IMMEDIATE` … `COMMIT`. A failure rolls back and leaves the version unchanged.
  3. Before the first migration, the file is copied with the SQLite backup API to `<name>.pre-v<N>-<UTC timestamp>.db`. Backup files are created with mode `0600`.
  4. Startup refuses a database whose recorded version is **newer** than the code, and refuses a database whose schema does not match the recorded version.
  5. A database with an `analyses` table and no `schema_migrations` table is treated as version 1 (M1). It is accepted only if its columns match the M1 set exactly.
  6. Migration 2 (M2a): `ALTER TABLE analyses ADD COLUMN pipeline_version TEXT NOT NULL DEFAULT 'm1'`; `DROP INDEX ux_analyses_repository_commit_stored` (F-5); `CREATE UNIQUE INDEX ux_analyses_pipeline_stored ON analyses(repository_id, commit_sha, pipeline_version) WHERE status IN ('complete','incomplete')`. The new `manifests` and `dependencies` tables are created by `create_all`, which is additive.
- **Validated:** steps 3, 6 and the index change were executed on a copy of an M1 database (F-5, F-6, F-7). Duplicate M2 rows for one commit are rejected; an M2 row beside an M1 row is allowed.
- **Alternatives:**
  - A. Manual SQL script (design). Rejected: an operator must remember to run it, and nothing enforces it.
  - B. Alembic now. Deferred to M6 by the roadmap. Larger than M2 needs.
  - C. Drop and recreate. Rejected: destroys stored analyses.
- **Consequences:** a new internal module of roughly 150 lines plus tests. Operators upgrading from M1 run the migration at startup. A failed migration leaves the backup in place.
- **Security:** the backup contains repository metadata and analysis results, but no tokens (F-10 and `DATABASE_SCHEMA.md` section 4). Mode `0600` is required. The migration must not log file contents.
- **Limitations:** SQLite `ALTER TABLE` cannot add `UNIQUE` or table-level `CHECK` constraints to existing tables. Those are created as indexes, or left to the ORM until a future migration recreates the table with explicit approval.
- **Blocks implementation:** **Yes** (PR-A). **REQUIRES HUMAN APPROVAL.**

### D3. PEP 508 dependency parsing library

- **Current proposal (design 5.1):** own strict subset, or `packaging`. Recommendation was `packaging`.
- **Recommended choice:** add **`packaging`** as a runtime dependency, pinned by `uv.lock` with a lower bound. Verified (F-8) that it adds no transitive dependencies.
- **Alternatives:** an own PEP 508 subset. Rejected as the default: more code in a security-relevant parser, and it would have to reproduce marker evaluation and name normalization correctly. Kept as a fallback if the human rejects the dependency.
- **Consequences:** one runtime dependency. `uv.lock` changes. Dependency audit (gate G-7) is cheap with no transitive dependencies.
- **Security:** `packaging.requirements.Requirement` rejects invalid input with an exception, which the parser maps to `malformed` for that line. Its own parsing is the reference behaviour, not a new surface.
- **Blocks implementation:** **Yes** (PR-C). **REQUIRES HUMAN APPROVAL.**

### D4. End-to-end latency budget

- **Current proposal (design 10):** 30 s wall-clock for the manifest phase, approximate.
- **Recommended choice:**
  - A **per-analysis deadline of 60 s** from the start of the request. No new GitHub attempt starts after the deadline.
  - Per attempt: keep connect 3 s and read 10 s (F-2). **N-1 (below) adds a per-attempt total-time cap, which is needed for this bound to hold.**
  - With N-1 adopted (per-attempt cap 13 s, the sum of connect and read), a request that starts an attempt just before the deadline ends within 13 s + backoff 1.5 s. **Worst-case total ≈ 75 s.**
  - If the deadline passes during metadata, commit or tree lookups, the request fails with `504 github_timeout` and is **not stored** (consistent with the M1 rule that failed requests are not persisted).
  - If the deadline passes during blob fetches, the analysis is stored as partial (D17).
- **Alternatives:**
  - 30 s. Shorter, but more analyses end partial and some fail in core lookups.
  - No deadline. Rejected: the worst case grows with the number of manifests, and without N-1 the read timeout does not bound it at all (F-4).
  - Async processing now. Deferred to M6 by the roadmap.
- **Consequences:** a synchronous request can take up to about 75 s. Clients and proxies with shorter timeouts will see failures. This must be documented in `docs/API.md`.
- **Security and availability:** bounds how long a worker thread is held per request. Does not by itself bound the number of concurrent requests (see N-4).
- **Blocks implementation:** **Yes** (PR-E and PR-F). **REQUIRES HUMAN APPROVAL** of the 60 s value.

### D5. M2a and M2b milestone split

- **Current proposal (design 2.2 C-1):** split into M2a (npm and Python declared specs, `package-lock.json`) and M2b (`uv.lock`, `poetry.lock`).
- **Conflict:** `docs/ROADMAP.md` M2 lists `uv.lock` and `poetry.lock` as part of M2. `docs/MANIFESTS.md` labels them "M2 (second wave)". Both documents are internally consistent only if "second wave" means a later PR inside M2. This register resolves it that way: **M2 keeps both formats in scope, delivered in two stages**, with M2b being an optional final PR that can be dropped without blocking M2a.
- **Recommended choice:** keep one milestone, M2, with M2a and M2b as **delivery stages**. Record in `docs/ROADMAP.md` that M2a is the acceptance gate, and M2b is accepted separately.
- **Alternatives:**
  - Two roadmap milestones M2 and M2b. Renumbers the roadmap, which is more churn.
  - Defer `uv.lock` and `poetry.lock` to M3. Changes the roadmap.
- **Consequences:** a small roadmap wording change. M2b can slip without holding M2a.
- **Blocks implementation:** Only PR-D. **REQUIRES HUMAN APPROVAL** because it changes how roadmap scope is read.

### D6. Poetry-only `pyproject.toml` and `poetry.lock`

- **Recommended choice:**
  - A `pyproject.toml` with no `[project]` table is `unsupported` with the reason "Poetry-only metadata is not analyzed in this release."
  - `poetry.lock` is parsed (M2b) only for names declared in a **supported** manifest. If no supported manifest declares any name it contains, the file is `unsupported` for the whole analysis.
  - This resolves the contradiction in `docs/MANIFESTS.md` section 2.2, which left the rule undefined.
- **Alternatives:** parse Poetry dependencies from `[tool.poetry]`. Rejected for M2: it is a different schema with its own semantics and a larger test surface.
- **Consequences:** Poetry-only projects get less information, reported honestly.
- **Blocks implementation:** Yes (PR-C) for the `unsupported` rule. **REQUIRES HUMAN APPROVAL.**

### D7. Nested manifest policy

- **Recommended choice:** root level only, as `docs/MANIFESTS.md` section 1 states. Each nested file that matches a known name gets a `manifests` row with `parse_status: unsupported` and the reason "nested manifests not analyzed in this release." **Nested rows do not count toward the 10-manifest limit.** They are reported so nothing is silently ignored.
- **Correction:** `docs/DATABASE_SCHEMA.md` gives `frontend/package.json` as an example of a stored *parsed* path. That example must be changed to show an unsupported nested row.
- **Alternatives:** parse nested manifests. Rejected for M2: monorepo semantics are a separate design.
- **Consequences:** discovery must walk the whole tree to report nested names. No extra requests.
- **Blocks implementation:** Yes (PR-E). Confirmation only, since it follows the written policy.

### D8. Lockfile entries stored as dependency rows

- **Recommended choice:**
  - Each lockfile entry that matches a **top-level declared name** of the same ecosystem is attached to that declared row (its `resolved_version` and `lock_path`). It is **not** stored a second time.
  - Every other lockfile entry is stored as its own row with `origin = lockfile` and `is_direct = false`.
  - All rows count toward the 20,000-entry limit in `docs/MANIFESTS.md` section 4.
  - Scope for lockfile-only rows comes from the npm entry flags: `dev: true` → `development`; `optional: true` → `optional`; otherwise `runtime`. Peer-only entries use `peer`. **UNRESOLVED:** these flag names come from the npm lockfile format as documented by npm; no real `package-lock.json` has been recorded here to confirm them (B-1 in the design).
- **Alternatives:** store only declared dependencies. Simpler, but `docs/DATABASE_SCHEMA.md` already defines `is_direct` as "present only in the lockfile," so the design has committed to lockfile rows.
- **Consequences:** lockfile-heavy analyses approach the 20,000 limit. Limit reached → partial with a note (D10 applies).
- **Security and performance:** bounded by the count limit and the 1 MiB file limit. Insert in one transaction (measured in PR-F).
- **Blocks implementation:** Yes (PR-F). **REQUIRES HUMAN APPROVAL.**

### D9. M3 and M4 fields in M2

- **Recommended choice:** in M2, `update_status = 'unknown'` for every row (the only value the M3 rule permits when no lookup has run). `latest_version`, `latest_release_date`, `license_*`, `registry_url`, `advisories_count` are `null`. `repository_url` is `null` (it comes from the registry).
- **Correction:** the `API.md` section 3.4 example shows `advisories_count: 0`. In M2 that must be `null`, because `0` would claim "clean" without a lookup. The example must be updated.
- **Alternatives:** leave `update_status` null. Rejected: the column is `NOT NULL` in the schema, and changing it would be a schema change for no gain.
- **Blocks implementation:** Yes (PR-A for the `NOT NULL` value; PR-G for the response). **REQUIRES HUMAN APPROVAL.**

### D10. Manifest limit order

- **Recommended choice:** when more than 10 supported root manifests exist (possible only if the tree has more than 10 root names of supported types, which is rare), keep the first 10 in **bytewise path order**. Record the rest as `unsupported` with "manifest limit reached." Nested files do not count (D7).
- **Alternatives:** prioritise by ecosystem or by lockfile presence. Rejected for M2: adds a ranking rule that needs its own justification.
- **Blocks implementation:** Yes (PR-E). Recommended for approval.

### D11. `unavailable` manifest parse status

- **Recommended choice:** add `unavailable` to the parse status set, for a manifest whose blob could not be fetched, was skipped by budget or deadline, or was refused by the size check before fetching.
- **Why:** without it, a failed fetch would have to be recorded as `malformed`, which is false (the file was never read). The brief requires that failures never produce fabricated results.
- **Blocks implementation:** Yes (PR-A, since the value is part of a `CHECK` constraint). **REQUIRES HUMAN APPROVAL.**

### D12. Duplicate dependency identity

- **Problem:** `UNIQUE(manifest_id, ecosystem, name, scope, declared_spec)` does not prevent duplicates when `declared_spec` is null (SQLite treats NULLs as distinct), and it cannot tell apart two versions of one package in a nested npm lockfile.
- **Recommended identity** (see section 4 for the full semantics): a stored `identity_key`, the SHA-256 of this canonical tuple, with missing parts written as empty strings:
  `origin | ecosystem | normalized_name | scope | declared_spec | marker | lock_path | resolved_version`
  Unique index: `(manifest_id, identity_key)`.
- **Why `marker` is included:** `requests; python_version<"3"` and `requests; python_version>="3"` are two different declarations that share a name and an empty spec. Without the marker in the identity, the second would be wrongly dropped as a duplicate.
- **Alternatives:** the composite unique index from the design, with `COALESCE`. Works, but makes the rule invisible to readers and does not include `marker`.
- **Consequences:** two new columns (`identity_key`, `origin`), plus `marker`. The `dependencies` schema in `docs/DATABASE_SCHEMA.md` changes.
- **Blocks implementation:** Yes (PR-A). **REQUIRES HUMAN APPROVAL.**

### D13. Confidence values

- **Recommended choice:**
  - `high`: a lockfile version is attached **and** the declared spec is an exact pin equal to that version.
  - `medium`: a lockfile version is attached and the declared spec is a range. The range is **not verified** against the version (see N-2).
  - `medium`: a declared exact pin with no lockfile.
  - `low`: a declared range with no lockfile, or unresolved (git, file, URL).
- **Correction:** this is more precise than the design's "lockfile high, exact pin medium" rule, which would have labelled an unverified range match as `high`.
- **Blocks implementation:** Yes (PR-F). **REQUIRES HUMAN APPROVAL.** Also update `docs/ARCHITECTURE.md` section 8, which currently does not define confidence.

### D14. `coverage.manifests` statuses

- **Recommended choice:** `complete`, `partial`, `incomplete`, `failed`, as in the design, with these rules:
  - `complete`: tree not truncated; every selected supported root manifest parsed; no limit skipped anything; no `unavailable`. **A repository with no supported root manifests is `complete`**, with the note "no supported root manifests were found." This means "none exist at the root," not "no dependencies."
  - `incomplete`: tree truncated.
  - `partial`: at least one parsed, and at least one `unavailable`, `unsupported` by limit, or skipped by deadline.
  - `failed`: at least one supported manifest selected, and none parsed.
- **Blocks implementation:** Yes (PR-G). **REQUIRES HUMAN APPROVAL.**

### D15. Unsupported filters return 400

- **Recommended choice:** `update_status` values other than `unknown`, `license_status`, `sort=severity` return `400 invalid_request` with a message naming the milestone that adds them. An unknown filter name also returns 400.
- **Why not silently ignore:** a silently ignored filter returns unfiltered results that look filtered.
- **Blocks implementation:** Only PR-G. **REQUIRES HUMAN APPROVAL.**

### D16. Dependencies endpoint cursor

- **Recommended choice:** an opaque keyset cursor over `(name, id)`, encoded as URL-safe base64 of a fixed JSON object. Tampered or undecodable cursors return `400 invalid_request`. The cursor is not signed, because it reveals only database row identifiers and tampering only changes which page is returned.
- **Why `(name, id)`:** `id` is unique, so the ordering is total and stable across pages.
- **Alternatives:** offset pagination. Rejected: unstable when rows are added between pages (rows are only added by new analyses, but the contract should not depend on that).
- **Blocks implementation:** Only PR-G. **REQUIRES HUMAN APPROVAL.**

### D17. Failure handling: whole-request versus partial

- **Recommended choice:**
  - **Whole request fails, nothing stored:** rate limiting (`github_rate_limited`, 503 with `Retry-After`), the deadline passing during core lookups (`github_timeout`, 504), and any core-lookup error from M1.
  - **Stored as partial:** permanent blob failures, blob timeouts after retries, budget exhausted during blobs, deadline passed during blobs, and dependency-limit overflow.
- **Why rate limiting fails the request:** a retry after the reset can produce a complete result. Storing a partial result for it would make reuse lock in the loss.
- **Alternatives:** store partial results for everything. Rejected for the reason above.
- **Blocks implementation:** Yes (PR-E and PR-F). **REQUIRES HUMAN APPROVAL.**

---

## 3. Explicit resolutions requested

### 3.1 Pipeline versioning and analysis reuse

**Problem:** after M2, a reused analysis created by M1 has no manifest rows. The response would look complete and be empty.

**Resolution (PROPOSED, REQUIRES HUMAN APPROVAL):**

1. A constant `PIPELINE_VERSION` in code (`m1` today; `m2` on the first M2 release). It is stored in `analyses.pipeline_version` on every new analysis (migration in D2).
2. **Reuse condition:** the stored analysis has the same `commit_sha`, the same `repository_id`, the **same `pipeline_version`**, and status `complete` or `incomplete`. Anything else is not reused.
3. **Changing the pipeline:** any change to parser output, normalization, manifest selection, or limits requires a new `PIPELINE_VERSION`. This is enforced by a **golden-output fingerprint test**: the parsers' outputs over the golden corpus are hashed and compared with a committed value. A change in output without a version bump fails the test. A bump updates the hash in the same commit.
4. **Old analyses:** M1 analyses remain readable and keep their M1 shape. For them, `manifests: null` means "analysed by pipeline m1, before manifests existed." An empty list means "analysed by a pipeline that looked for manifests and found none." The two must not be confused.
5. **Index:** `UNIQUE(repository_id, commit_sha, pipeline_version)` on stored statuses (F-5, D2).

**Result:** a reused analysis can never report manifest completeness that its pipeline did not compute.

### 3.2 Manifest completeness semantics

Defined in D14. The rule behind it: **`complete` means every condition that could hide a manifest was ruled out.** Truncated tree, budget, deadline, dependency limit, and unavailable blobs each force a lower status.

### 3.3 Lockfile handling

**Precedence (PROPOSED):**

- npm: `npm-shrinkwrap.json` takes precedence over `package-lock.json`, as npm itself does. If both exist, both are parsed. Only the shrinkwrap is used for resolutions. `package-lock.json` gets a warning: "ignored: npm-shrinkwrap.json takes precedence."
- PyPI (M2b): `uv.lock` takes precedence over `poetry.lock`, with the same warning pattern.
- A lockfile is used only for names declared in a supported manifest of the same ecosystem, except for the transitive rows in D8.

**Not verified (UNRESOLVED, N-2):** whether a lockfile version **satisfies** the declared range. This needs a semver implementation for npm and a PEP 440 specifier check for Python. `packaging` (D3) handles PEP 440. npm semver has no equivalent dependency approved. Until resolved, a range match is labelled `medium` confidence, never `high` (D13).

### 3.4 Duplicate dependency identity

Defined in D12. Summary of the semantics:

- **Same name, same declaration, same manifest, twice:** one row. The first occurrence in file order is kept; the duplicate is a warning.
- **Same name, different specs, or different markers, in one manifest:** separate rows. Both are kept and a warning says they conflict.
- **Same name, several versions in one npm lockfile at different paths:** separate lockfile rows, distinguished by `lock_path` and `resolved_version`.
- **Same name, same version, different ecosystems:** separate rows, because `ecosystem` is part of the identity.
- **Declared name matching a lockfile top-level entry:** one row (D8), carrying the lockfile version.

### 3.5 Nested manifest policy

D7.

### 3.6 Parsing time budgets (replaces design C-7)

**Recommended choice (PROPOSED):** **no runtime timer.** A Python parser runs on a worker thread and cannot be interrupted safely; a signal-based alarm works only on the main thread. Bounds are enforced by **size and count**:

- 1 MiB per file (checked before parsing);
- JSON and TOML nesting limit (a `RecursionError` or a depth check is mapped to `malformed`);
- name length 214, specifier length 256;
- 20,000 dependency entries per analysis, and 10 manifests.

**Testing:** the adversarial corpus runs in CI with a **generous** per-file time limit (for example 10 s), recorded in the PR. It catches hangs, not slowness. A hard performance threshold in CI is not recommended because shared runners vary.

**Correction:** `docs/THREAT_MODEL.md` T-11 currently says "parsing has a time budget." That sentence must be replaced.

### 3.7 Request timeout behaviour

- **Per attempt, as built (VERIFIED, F-2):** connect 3 s; read 10 s **per socket operation**.
- **Per attempt, total (N-1, PROPOSED):** a total cap of 13 s per attempt (connect and read together), enforced in the body read loop by shrinking the socket timeout to the time remaining. Without it, F-4 shows the read timeout does not bound the response.
- **Per analysis (D4):** 60 s deadline; no new attempt after it.
- **Retries:** unchanged. Only timeouts, connection failures, and 500, 502, 503, 504 are retried, with the backoff in F-2. Rate limits and TLS failures are not retried.

**Status:** N-1 is a **defect against the intent of T-20**, not against the literal M1 contract text, which says "read timeout 10 s." It is raised for a decision: fix in M1 (before PR #8 merges), or fix in M2 PR-E.

### 3.8 Backward compatibility

- **API:** additive only (`API.md` section 1.1). `manifests` changes from `null` to a list **only for pipeline m2 analyses** (3.1). M1 responses keep their shape.
- **Stored data:** M1 analyses stay readable. They are not reused for M2 requests (3.1), so a new M2 analysis is created for the same commit. Two analyses for one commit is correct: they come from different pipelines.
- **Database:** migration 2 is additive, and the backup is taken first (D2).
- **Clients:** an M1 client ignores unknown fields. An M2 client must treat `manifests: null` as "not analysed," not as "none found."

---

## 4. New findings requiring decisions

| ID | Finding | Evidence | Options | Recommendation | Blocks | Approval |
|---|---|---|---|---|---|---|
| N-1 | Read timeout is per socket operation; total response time is unbounded. | F-4 experiment. | (a) Fix in M1 before PR #8 merges. (b) Fix in M2 PR-E. (c) Accept and document. | (a). It is small, it is in the guard that PR #8 already ships, and T-20 claims it is mitigated. | D4 | **REQUIRES HUMAN APPROVAL** |
| N-2 | Lockfile version satisfaction is not verified (npm semver, PEP 440 via `packaging`). | Design section 5, which assumed "matches." | (a) Label range matches `medium` and document (D13). (b) Add an npm semver library. | (a). Avoids a new dependency for a non-critical label. | D13 | **REQUIRES HUMAN APPROVAL** |
| N-3 | Migration backup files hold analysis data. | D2 step 3. | (a) Mode `0600`. (b) Keep in a configured directory. | (a) and (b) together. | D2 | Approve with D2 |
| N-4 | Synchronous requests have no process-wide concurrency cap. With a 60 s worst case, many concurrent requests can hold every worker thread. | D4 worst case; design section 10. | (a) Bounded semaphore of 4 in-flight analyses, excess requests get `503` with `Retry-After`. Needs a new error code. (b) Nothing until M6. | (a) for M2. | D4 | **REQUIRES HUMAN APPROVAL** (new error code `analysis_capacity`) |
| N-5 | Identity needs `origin`, `marker`, `identity_key` columns and lockfile scope flags. | D8, D12. | Accept as designed. | Accept. | PR-A | Approve with D12 |
| N-6 | Golden-output fingerprint test (3.1) is new and must be maintained. | 3.1. | (a) Adopt. (b) Rely on review alone. | (a). Cheap, and it is the only automatic guard for pipeline versioning. | PR-B onward | Approve with 3.1 |
| N-7 | Branch protection is not enabled on `main` (F-9). CI success is not enforced. | Live API. | (a) Enable required status checks for CI on `main`. (b) Keep by convention. | (a). Owner action on GitHub; this session has no permission to change repository settings. | Every merge | **Owner action** |

---

## 5. Blocking summary

| Blocks | Decisions |
|---|---|
| PR-0 (close M1) | N-1 (fix or accept), D-2 waiver |
| PR-A (schema and migration) | D2, D9 (NOT NULL value), D11, D12, N-3, N-5 |
| PR-C (Python parsers) | D3, D6 |
| PR-D (M2b formats) | D5 |
| PR-E (discovery, blobs, budget) | D1, D4, D7, D10, D17, N-1, N-4 |
| PR-F (wiring, persistence) | D8, D13, D17, N-2, N-6 |
| PR-G (API) | D9 (response), D14, D15, D16 |
| Every merge | N-7 |
