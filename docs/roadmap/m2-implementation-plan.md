# M2 Implementation Blueprint and PR Sequence

**Status:** Proposal. Not approved. Do not start until the approval checklist in `docs/roadmap/m2-design.md` section 17 is answered.
**Design:** `docs/roadmap/m2-design.md`. Section references below point there.
**M1 prerequisites:** defects D-1 and D-2 in `docs/reviews/m1-acceptance.md`.

Every PR below is independently reviewable and leaves `main` working. Each PR must pass the gates in section 3 before merge. None merges automatically.

---

## 1. PR sequence

```mermaid
flowchart TD
  P0[PR-0: M1 fixes D-1, D-2 and merge PR 8] --> PA[PR-A: schema version, pipeline_version, M2 models]
  PA --> PB[PR-B: npm parsers]
  PA --> PC[PR-C: Python declared-spec parsers]
  PA --> PE[PR-E: blob fetch, discovery, budget]
  PB --> PF[PR-F: service wiring and persistence]
  PC --> PF
  PE --> PF
  PF --> PG[PR-G: API: manifests and dependencies]
  PG --> PH[PR-H: documentation finalisation]
  PC -. M2b .-> PD[PR-D: uv.lock and poetry.lock]
  PD --> PF
```

| PR | Title | Depends on | Milestone |
|---|---|---|---|
| PR-0 | Resolve M1 defects and merge PR 8 | none | M1 close-out |
| PR-A | Schema version guard, `pipeline_version`, M2 ORM models | PR-0 | M2a |
| PR-B | npm parsers: `package.json`, `package-lock.json` v2 and v3 | PR-A | M2a |
| PR-C | Python parsers: `requirements.txt`, `pyproject.toml` (PEP 621) | PR-A | M2a |
| PR-E | Manifest discovery, blob fetch, budget change | PR-A | M2a |
| PR-F | Service wiring: persist manifests and dependencies, `coverage.manifests`, reuse by `pipeline_version` | PR-B, PR-C, PR-E | M2a |
| PR-G | API: manifests in analysis view; `GET /dependencies` | PR-F | M2a |
| PR-H | Documentation finalisation and roadmap status | PR-G | M2a |
| PR-D | `uv.lock` and `poetry.lock` parsers | PR-C, PR-F | M2b (optional, D5) |

PR-B, PR-C and PR-E are independent and can be reviewed in parallel.

---

## 2. PR details

### PR-0: Close M1

- **Objective.** Make M1 complete by the roadmap's own rule, so M2 starts from an accepted base.
- **Files.** `docs/ARCHITECTURE.md` (section 6.1, redirect statement); `docs/ROADMAP.md` (decision for the 1 MiB commit limit and the length code, D-4); fixtures README (waiver text if D-2 is waived).
- **Dependencies.** Human answers to D-2 (record captures or waive).
- **Acceptance.** Section 6.1 matches the code; roadmap decisions include the commit limit; M1 acceptance report verdict updated to "complete."
- **Unit / integration / security tests.** None new. Existing suite must still pass on 3.11, 3.12 and 3.13.
- **Risks.** Waiving D-2 leaves a documented gap in fixture coverage.
- **Rollback.** Revert the doc commit; PR 8 is unaffected.

### PR-A: Schema version guard and M2 models

- **Objective.** Add the migration guard (D2), the `pipeline_version` column (B-3), and the `manifests` and `dependencies` tables with the proposed columns (design section 6), without any parser.
- **Files.** `src/depwatch/models/manifest.py` (new); `src/depwatch/models/dependency.py` (new); `src/depwatch/models/schema_meta.py` (new); `src/depwatch/models/__init__.py`; `src/depwatch/models/analysis.py` (`pipeline_version`, reuse index including it); `src/depwatch/database.py` (version check at startup); `docs/DATABASE_SCHEMA.md`.
- **Dependencies.** PR-0.
- **Acceptance.** A fresh database is created at schema version 2. An M1 database (version 1, or no `schema_meta` table but an `analyses` table) makes startup fail with a message naming `docs/DATABASE_SCHEMA.md` section 7 (upgrade script). The migration runner, run on a copy of an M1 database, adds the columns, sets existing analyses to `pipeline_version = 'm1'`, and records version 2. `analyses.pipeline_version` is `NOT NULL` after the upgrade. Partial unique index on `(repository_id, commit_sha, pipeline_version)` for stored statuses.
- **Unit tests.** Model constraints (CHECK, unique, NOT NULL); the `lock_path` coalesced unique index (D12) rejects a duplicate npm lockfile entry for the same name, scope, and path.
- **Integration tests.** Create a real M1 database with the M1 code (from `f41a925`) in a fixture; run the migration runner; assert the new version starts and reads old analyses.
- **Security tests.** Startup refuses an unknown or future version rather than running against it.
- **Risks.** Operators with M1 databases are migrated at startup; a backup is written first and kept if a migration fails. Low risk at this stage (no production users are recorded in the docs).
- **Rollback.** Revert the commit. The new tables are additive; a database upgraded to version 2 would need the script reversed (drop the added columns and tables by hand). The rollback script is part of this PR.

### PR-B: npm parsers

- **Objective.** Pure parsers for `package.json` and `package-lock.json` (v2 and v3), per design section 5.
- **Files.** `src/depwatch/parsers/__init__.py` (ecosystem registry, design section 7); `src/depwatch/parsers/common.py` (`ParseResult`, error types, size and nesting limits); `src/depwatch/parsers/npm.py`; `tests/parsers/test_npm.py`; `tests/fixtures/manifests/synthetic/npm/*` (labelled).
- **Dependencies.** PR-A (for the registry shape only; the parsers themselves have no DB dependency).
- **Acceptance.** Scope mapping (`dependencies`, `devDependencies`, `optionalDependencies`, `peerDependencies` as `peer`). Lockfile v2 and v3 `packages` keys (skip `""`). v1 returns `unsupported` with the message "regenerate with npm 7 or later." `workspaces` produces a warning. Git, file and tarball specs are `unresolved`. No I/O.
- **Unit tests.** Each scope; each lockfile version; duplicate package at two paths produces two entries with distinct `lock_path`; `resolved` URL that is not the npm registry is `unresolved`; empty objects; non-object root; `null` values.
- **Integration tests.** None in this PR (wired in PR-F).
- **Security tests.** Adversarial corpus: deeply nested JSON (depth 1,000) returns `malformed` without crashing; 1 MiB object with 100,000 keys returns within a documented time; NUL byte and invalid UTF-8 are `malformed`; names over 214 characters are rejected; control characters in names rejected; static gate (section 3) passes for the module.
- **Risks.** Synthetic fixtures may not match real npm output (R-M2-10). Mitigation: real fixtures when B-1 is resolved.
- **Rollback.** No runtime wiring, so revert is safe.

### PR-C: Python parsers

- **Objective.** `requirements.txt` and `pyproject.toml` (PEP 621), per design section 5 and 5.1.
- **Files.** `src/depwatch/parsers/pypi_requirements.py`; `src/depwatch/parsers/pypi_pyproject.py`; `src/depwatch/parsers/pep508.py` (own subset, if D3 says no library); `pyproject.toml` (add `packaging` only if D3 says yes); `uv.lock` in `tests/fixtures/manifests/captured/` (real DepWatch file; check for personal data before commit, as with the M1 email); `tests/parsers/test_pypi.py`.
- **Dependencies.** PR-A. If D3 is `packaging`, the dependency audit gate (section 3) must pass first.
- **Acceptance.** `==` is `exact_pin`; other operators have null `resolved_version`; `-r`, `-c`, `-e`, `--index-url`, `--extra-index-url` are unsupported lines in `warnings_json`; `name @ url` and VCS are `unresolved`; markers recorded as text; PEP 503 normalization used for matching (declared name kept in warnings only if it differs); `pyproject.toml` without `[project]` is `unsupported` (D6); `tomllib` is the only TOML reader.
- **Unit tests.** Each operator; extras; markers; comment and blank handling; line continuation (`\`) behaviour decided and tested; `pyproject.toml` with optional dependencies; Poetry-only file; invalid TOML is `malformed`.
- **Integration tests.** Real DepWatch `pyproject.toml` parses to the expected dependency list (golden test; DepWatch's own declared dependencies).
- **Security tests.** Deep TOML nesting returns `malformed`; very long specifiers rejected (256); names with control characters rejected; no `eval` (static gate).
- **Risks.** PEP 508 edge cases; mitigated by the adversarial corpus and the library choice (D3). `tomllib` nesting behaviour must be verified, not assumed (design section 5.2).
- **Rollback.** No runtime wiring; revert is safe.

### PR-E: Discovery, blob fetch, and budget

- **Objective.** Select root manifests from the tree (design 4.2), fetch blobs with the size and SHA checks (4.4), and apply the D1 budget and the D4 wall-clock limit.
- **Files.** `src/depwatch/integrations/github.py` (`get_blob(owner, name, sha, budget)`, cached as `github:blob:{sha}`); `src/depwatch/services/discovery.py` (new, pure selection over tree entries); `src/depwatch/security/outbound.py` (`MAX_REQUESTS_PER_ANALYSIS` 10 → 39 per D1 (counts attempts); a `Deadline` helper for D4); `tests/test_discovery.py`; `tests/test_blob_fetch.py`; `tests/fixtures/github/captured/blob_depwatch_pyproject.json` (recorded; the content field is not needed; verify and sanitize before commit).
- **Dependencies.** PR-A (for the blob cache key convention only). Independent of parsers.
- **Acceptance.** Symlink (`120000`) and submodule (`160000`) entries are never selected. Only exact root names selected. Ten-manifest limit applied in path order (D10). Truncated tree marks discovery `incomplete`. Blob SHA validated as 40 or 64 lowercase hex. Declared size over 1 MiB makes no request. Decoded length and `sha` checked. The deadline stops new requests and marks the rest `unavailable`. Blob cache entries are immutable and stored under the existing byte limits.
- **Unit tests.** Discovery: each root name; nested names; case variants (`Package.json`); symlink with a manifest name; submodule; truncated flag; limit of 10 with order; empty tree.
- **Integration tests.** Fake transport: successful fetch; `404` on a blob (partial); `429` (whole request fails with `github_rate_limited`, nothing stored); timeout after retries (partial); budget exhaustion mid-list (partial, note names the skipped files); deadline (partial); corrupt base64 (`malformed`); `sha` mismatch (`malformed`); size mismatch (`malformed`).
- **Security tests.** Path traversal in tree entry names (`../x/package.json`) not selected; SHA injection (`../` and uppercase hex) refused before any request; redirect on blob request not followed; cache key cannot collide across SHAs.
- **Risks.** The D1 budget change alters an approved M1 limit (R-M2-1). Deadline overruns by one request timeout (R-M2-2). Blob response shape is verified only for DepWatch's `pyproject.toml` (small file); large-file behaviour is unverified and must be tested with a captured file near 1 MiB if one can be obtained.
- **Rollback.** Revert restores the budget of 10. Since PR-F is not merged yet, nothing depends on this PR at runtime.

### PR-F: Service wiring

- **Objective.** Run discovery and parsing in the analysis pipeline, persist manifests and dependencies in the same transaction as the analysis, and set `coverage.manifests`. Reuse by `pipeline_version`.
- **Files.** `src/depwatch/services/analysis.py` (pipeline steps after the tree; reuse keyed by `pipeline_version`; `_persist` writes manifests and dependencies); `src/depwatch/services/manifests.py` (new, orchestration only); `src/depwatch/parsers/__init__.py` (registry lookup); `tests/test_analysis_m2.py`.
- **Dependencies.** PR-B, PR-C, PR-E. PR-D if M2b is approved.
- **Acceptance.** One transaction stores analysis, manifests and dependencies. A failed transaction stores nothing. An M1 analysis for the same commit is not reused (`pipeline_version` differs). Every manifest in discovery gets exactly one row. Dependency rows respect the 20,000 limit (D8) and the uniqueness constraint (D12). `coverage.manifests` follows the rules in design section 9.1.
- **Unit tests.** Coverage computation for each combination (complete, partial, incomplete, failed).
- **Integration tests.** Full pipeline with fake GitHub transport and real parsers over DepWatch's own tree fixture (captured) and synthetic npm content; reuse across versions; concurrency: two concurrent first requests store one analysis (existing test pattern); partial result stored when one blob fails.
- **Security tests.** Parser exception of any type becomes `malformed` for that manifest, never a 500 (catch the broad parser error set and `RecursionError`, and assert with a deliberately broken parser that the response is still 200); no parse error text from the parser reaches the API unescaped (messages are fixed strings, not exception text).
- **Risks.** Transaction size for a 20,000-entry lockfile (R-M2-8); measured in the PR and recorded. Synchronous latency (R-M2-2).
- **Rollback.** Revert restores M1 behaviour. Stored M2 analyses remain in the database with `pipeline_version = 'm2'`; reading them after rollback would show the M1 view with extra rows that the M1 code ignores. This is safe but should be stated in the PR.

### PR-G: API

- **Objective.** Show manifests in the analysis view and add `GET /api/v1/analyses/{id}/dependencies` with the M2 filters (design 9).
- **Files.** `src/depwatch/api/analyses.py` (manifests in `_view` output; dependencies route); `src/depwatch/services/dependencies.py` (new, query and keyset pagination); `docs/API.md` (section 3.1, 3.4); `tests/test_api_contract.py` (new).
- **Dependencies.** PR-F.
- **Acceptance.** `manifests` is a list of summaries; `coverage.manifests` present; dependencies endpoint returns the fields M2 fills and `null` for the rest; M3/M4 filters and `sort=severity` return `400 invalid_request`; keyset cursor is opaque and stable across pages; invalid cursor returns 400; `limit` capped (default 50, maximum 200); an unknown analysis returns 404.
- **Unit tests.** Cursor encode and decode; limit bounds; filter validation.
- **Integration tests.** Pagination across a 500-dependency analysis with no duplicates or gaps; filter combinations; reused analysis returns the same pages.
- **Security tests.** Cursor tampering returns 400 and never a 500; `q` capped at 100 characters, and LIKE wildcards in `q` escaped; response bodies contain no upstream text beyond stored, safe fields.
- **Risks.** Contract drift if `API.md` is not updated in this PR (addressed by PR-H, but PR-G should update section 3.1 and 3.4 at least).
- **Rollback.** Remove the route; the analysis view returns `null` again. Additive change, so clients are unaffected.

### PR-H: Documentation finalisation

- **Objective.** Bring every governing document into line with the code, per design section 14.
- **Files.** `docs/MANIFESTS.md` (status, resolved C-2, C-3, budget text, `unavailable`); `docs/ROADMAP.md` (decisions D1, D2, D4, D5, D6, D8, D9; M2a and M2b); `docs/ARCHITECTURE.md` (section 6.1 M2 detail, section 8 confidence); `docs/THREAT_MODEL.md` (T-11 correction, S-M2 threats, T-13 and T-14 links); `docs/DATABASE_SCHEMA.md` (final columns, `lock_path`, `schema_meta`, `pipeline_version`); `docs/API.md` (final); `README.md` (what M2 supports).
- **Dependencies.** PR-G.
- **Acceptance.** A documentation check (a script or a checklist in the PR) confirms that every column in the schema appears in `DATABASE_SCHEMA.md`, every route in the code appears in `API.md`, and every decision in the roadmap has a status.
- **Unit / integration / security tests.** None; the existing suite must pass.
- **Risks.** Documentation drift is the main risk of this PR. A check in CI is recommended (gate G-6 below).
- **Rollback.** Doc-only revert.

### PR-D (optional, M2b): `uv.lock` and `poetry.lock`

- **Objective.** Resolution parsers for the two lockfiles, per design section 5 and decision D5.
- **Files.** `src/depwatch/parsers/uv_lock.py`; `src/depwatch/parsers/poetry_lock.py`; fixtures (`uv.lock` from DepWatch; a Poetry sample is blocked, see B-2); tests.
- **Dependencies.** PR-C (name normalization); PR-F (wiring).
- **Acceptance.** `uv.lock` entries with `editable` or `virtual` sources are `unresolved`; `poetry.lock` entries are used only for names in a supported manifest (D6); the golden test over DepWatch's `uv.lock` (79 KB) matches an expected list generated from the file and reviewed by a human.
- **Unit tests.** Each source type; missing version; duplicate names with different versions.
- **Integration tests.** Golden `uv.lock` through the pipeline.
- **Security tests.** Same as PR-C; TOML nesting; size.
- **Risks.** No real `poetry.lock` sample (B-2). Synthetic only, labelled.
- **Rollback.** Remove the registry entries.

---

## 3. Engineering quality gates

These gates are recommended. Each one has a cost. Gates G-1 to G-4 already exist or are cheap; G-5 to G-9 are new and are justified by a specific M2 risk.

| Gate | What it checks | Status today | Cost | Justification |
|---|---|---|---|---|
| G-1 | pytest on Python 3.11, 3.12, 3.13 | Exists (CI matrix). | Already paid. | Roadmap requirement. |
| G-2 | Ruff lint and format | Exists. | Already paid. | Roadmap requirement. |
| G-3 | CI must pass before merge; branch protection on `main` | **Verified 2026-12-15: not enabled** (404, no rulesets). Owner steps: `docs/reviews/branch-protection-owner-steps.md`. | Free | Roadmap requires CI success. Enable the ruleset, then verify with the command in that document. |
| G-4 | Action pinning to full SHAs | Exists (`pinning` job). | Already paid. | `docs/CI.md`. |
| G-5 | Static safety check for `src/depwatch/parsers`: no `eval(`, `exec(`, `pickle`, `yaml`, `importlib`, `__import__`, and no path to `setup.py` | New | Small (a grep script, about 30 lines, no dependency) | Design S-M2-6. Cheap and effective. |
| G-6 | Documentation consistency check: schema columns in `DATABASE_SCHEMA.md`, routes in `API.md`, and decisions in `ROADMAP.md` | New | Small (a Python script reading the models and routes) | Found drift in M1 (D-1, D-3). Would have caught both. |
| G-7 | Dependency audit (`pip-audit` against the lock file) | New | Small in CI time; no runtime cost. Recommend only when D3 adds `packaging`, or from M9 otherwise. | Justified by adding a dependency. Not justified for two stdlib-only dependencies today. |
| G-8 | Secret detection (for example `gitleaks` or a pattern scan) | New | Small | Fixtures are sanitized by hand; a scanner catches mistakes like the M1 email. Recommend from M2. A pattern scan is enough to start. |
| G-9 | Migration check: start the application against a copy of each supported prior schema version | New | Medium (one fixture per version) | Required by D2. Specific to M2. |
| G-10 | Adversarial corpus run in CI with a time limit per file | New | Small | Design section 12. Catches hangs. |
| G-11 | Fixture provenance check: every synthetic fixture has `_provenance`; every captured fixture has been checked for personal data | New | Small | The M1 email defect was a missed sanitization check. |

**Avoid** (no clear justification now): mutation testing, coverage percentage gates, a full SAST suite, container scanning (no container until M9), and a separate fuzzing service. The adversarial corpus (G-10) covers the parser risk more cheaply. Revisit fuzzing after M2 if parser bugs appear.

---

## 4. Test matrix

| Layer | Files | Runs in |
|---|---|---|
| Parser unit | `tests/parsers/` | G-1 |
| Parser golden (real) | `tests/parsers/test_golden.py`, fixtures in `tests/fixtures/manifests/captured/` | G-1 |
| Adversarial corpus | `tests/security/test_parser_corpus.py` | G-1, G-10 |
| Discovery and blob fetch | `tests/test_discovery.py`, `tests/test_blob_fetch.py` | G-1 |
| Pipeline integration | `tests/test_analysis_m2.py` | G-1 |
| API contract | `tests/test_api_contract.py` | G-1 |
| Static parser safety | `scripts/check_parser_safety.py` | G-5 |
| Doc consistency | `scripts/check_docs.py` | G-6 |
| Migration | `tests/test_schema_version.py` | G-9 |

---

## 5. Rollback summary

| PR | Rollback | Data effect |
|---|---|---|
| PR-0 | Revert doc commit | None |
| PR-A | Revert; restore the pre-migration backup on any upgraded copy | Added columns and tables. Reverse script is part of the PR. |
| PR-B, PR-C | Revert | None (no runtime wiring) |
| PR-E | Revert; budget returns to 10 | None (not wired) |
| PR-F | Revert | M2 rows remain, ignored by M1 code. State this in the PR. |
| PR-G | Remove routes | None (additive) |
| PR-H | Revert | None |
| PR-D | Remove registry entries | None |

---

## 6. Human approval checklist

Answer before PR-A starts. The full decision list with options is in `docs/roadmap/m2-design.md` section 17. The items that gate PR-A are:

- [ ] **PR-0 gate.** D-1 fixed (ARCHITECTURE section 6.1). D-2 either resolved by captures or waived in writing.
- [ ] **D1.** Budget 39 attempts, manifest limit 10 enforced before blob requests.
- [ ] **D2.** Versioned migration runner with pre-migration backup and index drop (no manual script).
- [ ] **D5.** M2a and M2b split.
- [ ] **D12.** Uniqueness fix with `lock_path`.
- [ ] **B-1.** Real npm and requirements fixtures: attach repositories with `add_repo`, provide files, or accept labelled synthetic fixtures for PR-B and PR-C.

Items needed before the PR that uses them:

- [ ] **D3** (before PR-C): `packaging` or own PEP 508 subset.
- [ ] **D4** (before PR-E): wall-clock limit value, or accept none.
- [ ] **D6, D7, D8, D9, D10, D11, D13, D14, D15, D16, D17** (before PR-F and PR-G, as listed in the design).
- [ ] **G-3** (before any PR merges): branch protection requires CI on `main`. **Not enabled as of 2026-12-15** (verified). Owner action required.
- [ ] **G-7, G-8** (before PR-C if `packaging` is approved; otherwise from M2 start): dependency audit and secret detection.

---

## 7. What happens next

Nothing in this plan starts without approval. The next action for the human is to answer the checklist in section 6 (or in the design, section 17), and to resolve PR-0. Once PR-0 and PR-A are approved, M2 implementation can start in the order shown in section 1.
