# M1 Acceptance Review

**Status:** Review, not approval. Written against the code as it stood on 2026-12-15.
**Reviewed code:** `feature/m1-github-analysis` at `f41a925` (PR #8, not merged).
**Main at review time:** `7fb09ce` (PR #7, the M1 contract).
**Scope:** M1 acceptance per `docs/ROADMAP.md` and the M1 contract in `docs/API.md` section 3.

This review distinguishes four kinds of statement:

- **Verified:** checked by reading the implementation, running tests, or querying live data.
- **Defect:** a problem that is open in the code or docs.
- **Accepted limitation:** a known gap that is documented and that a human has accepted or may accept.
- **Unverified assumption:** a claim the review could not check in this environment.

## 1. What was inspected and how

| Check | Method | Result |
|---|---|---|
| Main and PR state | `git fetch`; `gh api` on PR #8 | Main `7fb09ce`. PR #8 is open, not a draft, `mergeable_state: clean`, head `f41a925`. |
| CI corresponds to the latest commit | `gh run list` | Run `49384256776` ran on head `f41a925` and succeeded (Python 3.11, 3.12, 3.13, Action pinning). |
| Tests | `uv run --locked pytest -q` | 243 passed in this session. The 3.11, 3.12 and 3.13 matrix passed on `f41a925` earlier in the session. It was not rerun during this review. |
| Lint and format | `ruff check .`, `ruff format --check .` | Both pass. |
| Database schema | Created a fresh SQLite database with `create_all` and inspected it with SQLAlchemy | Columns match `docs/DATABASE_SCHEMA.md` for `repositories`, `analyses` and `cache_entries`. `manifests` and `dependencies` are absent, which is correct for M1. |
| Live GitHub shape | `gh api` on public DepWatch (read-only, metadata only) | Blob endpoint returns `content` (base64), `encoding`, `size`, `sha`, `url`, `node_id`. |
| Sample repositories for npm and PyPI | `gh api` on `expressjs/express` and `psf/requests` | Refused: "GitHub access to this repository is not enabled for this session." Not verifiable from here. |
| Secrets in logs | Searched `src/` for logging and token use | The token is used only in app wiring and in the `Authorization` header. No log call receives it. |

## 2. Verified facts

**Identity and persistence**

- Repository identity is keyed by GitHub's numeric ID first. A name held by a different ID raises `409 repository_identity_conflict`, and nothing is overwritten. Tests: `test_name_held_by_another_repository_is_a_conflict_not_an_overwrite`, `test_rename_updates_the_single_repository_row_without_a_duplicate`.
- The partial unique indexes `ux_repositories_github_repo_id` and `ux_analyses_repository_commit_stored` exist in the database.
- A request that fails after the metadata or commit lookup writes no repository row and no analysis row (fixed in `f41a925`). Tests: `test_failure_after_metadata_leaves_no_repository_record`, `test_failure_at_commit_lookup_leaves_no_repository_record`.
- Reuse is idempotent. A repeat request returns the stored analysis with `reused: true` and makes no tree request. Test: `test_repeat_request_is_reused_without_fetching_the_tree`.
- Concurrent first inserts are retried, not surfaced as 500 (fixed in `f41a925`). Test: `test_concurrent_first_insert_of_the_repository_returns_the_stored_analysis`. This is a simulated race. A real multi-process race was not tested.

**Upstream handling**

- Status mapping in `integrations/github.py`: 401 maps to `github_credentials_invalid` (502). 403 with no rate-limit signal maps to `github_access_restricted` (502). 429, and 403 with a rate-limit signal, map to `github_rate_limited` (503) with `Retry-After` where GitHub provides a reset. Timeouts map to `github_timeout` (504). Tests exist for each case.
- Retries apply to timeouts, connection failures and 500, 502, 503 and 504. They do not apply to 429, 403, TLS failures or redirects. Tests: `test_transient_statuses_are_retried`, `test_non_transient_statuses_are_not_retried`, `test_tls_failures_are_not_retried`.
- Redirects are returned, not followed. Test: `test_redirects_are_returned_not_followed`.
- The request budget (10 per analysis, counting retries) is enforced. Test: `test_request_budget_is_enforced_across_retries`.
- The body is read as a stream and stops at the limit. The client does not read the rest. Tests: `test_streaming_stops_at_the_limit_and_does_not_read_the_rest`, `test_declared_length_over_limit_is_rejected_before_reading`.
- Connect and read timeouts are separate (3 s and 10 s). Test: `test_connect_timeout_is_separate_from_read_timeout`.
- The host is fixed to `api.github.com`. Paths that could change the destination are refused. Test: `test_paths_that_could_change_the_destination_are_refused`.

**URL validation**

- Strict `github.com` only, `https` only. Credentials, ports, IP literals, subdomains, `%`, `\`, `?`, `#` and non-ASCII are refused. The 200-character limit is enforced. Error messages never echo the input. Tests in `test_urls.py`.

**Cache**

- TTL expiry marks an entry stale, never fresh. Stale entries with an ETag are revalidated. A `304` refreshes the entry and keeps the payload. Tests: `test_fresh_entry_is_returned_as_fresh`, `test_expired_entry_is_stale_never_fresh`, `test_refresh_extends_expiry_and_keeps_payload`.
- Pruning removes expired rows, then the oldest rows until both the count limit (1,000) and the byte limit (128 MiB) hold. An entry over 8 MiB is not stored. Tests: `test_count_limit_removes_the_oldest_entries`, `test_byte_limit_removes_the_oldest_entries`, `test_entry_over_the_per_entry_limit_is_not_stored`.
- Corrupt or non-object rows are treated as misses and deleted. Tests: `test_corrupt_payload_is_treated_as_a_miss_and_removed`, `test_non_object_payload_is_treated_as_a_miss`.

**Token**

- `DEPWATCH_GITHUB_TOKEN` is read only from the environment. It is sent only as an `Authorization` header. It is hidden from `repr`, and it is never returned to clients. Tests: `test_token_is_sent_only_as_authorization_header`, `test_token_never_appears_in_errors`, `test_config_repr_does_not_reveal_the_token`.

**Truncation**

- A truncated tree is stored as `incomplete` and is never reported as `complete`. Tests: `test_truncated_tree_is_stored_and_reported_as_incomplete`, `test_truncated_tree_is_never_reported_complete`.

**Fixtures**

- Three responses are recorded from DepWatch: repository metadata, head commit and tree. The head commit has been sanitized (the author email is replaced; the SHA is unchanged). Seven cases are synthetic, and each file has a `_provenance` field. The README says so.

## 3. Defects

Open in `f41a925`. None is a code defect that changes behaviour, except where noted.

| ID | Severity | Defect | Evidence | Required action |
|---|---|---|---|---|
| D-1 | High (for doc accuracy) | `docs/ARCHITECTURE.md` section 6.1 says "A single same-host redirect ... is followed explicitly." The code does not follow it, and `docs/API.md` section 3.1.2 says it is not followed in M1. | `grep "followed explicitly" docs/ARCHITECTURE.md` | Correct section 6.1 before merging PR #8. **Status: FIXED (`8ddf3d9`), verified in review on 2026-12-15.** |
| D-2 | Medium (roadmap acceptance) | The M1 acceptance criterion requires "recorded fixtures for the GitHub client, sanitized from public responses." Three of ten cases are recorded. Seven are synthetic. | `tests/fixtures/github/README.md` | Either record the remaining cases (needs attached repositories or user-provided captures) or record an explicit waiver in the roadmap. The roadmap completion rule means M1 is not complete until one of these happens. **Status: waiver APPROVED by the project owner on 2026-12-15 (`docs/reviews/m1-fixture-waiver.md`).** |
| D-3 | Low | `docs/DATABASE_SCHEMA.md` says the `analyses` indexes are for M6. The code creates `ix_analyses_repository_created` and `ix_analyses_status` in M1. | `sqlite_master` dump | Note the change in the schema doc, or defer the indexes. |
| D-4 | Low | The 1 MiB commit response limit and the `invalid_repo_url` code for over-length input are documented in `docs/API.md` but are not in the roadmap decisions table. | `docs/ROADMAP.md` decisions | Add a roadmap decision line when the human approves them. |
| D-5 | Low | The cache byte limit counts `payload_json` only, not keys, ETags or row overhead. | `cache.py` | Document as "payload bytes" (done in `DATABASE_SCHEMA.md`). Consider a row-overhead constant later. |
| D-6 | Low | The 403 rate-limit heuristic checks for the substring "rate limit" in the response body. | `_is_rate_limited` | Keep; verify against a live secondary rate-limit response when one is available. |
| D-7 | Low | A head-commit `404` maps to `github_unsupported_response` ("no commits"). A repository deleted between calls produces the same result. | `_raise_for_status` | Accept for M1. |

## 4. Accepted limitations

These are documented and were accepted for M1 in the approved decisions or in the PR #8 description. They are restated here so the human can accept them explicitly.

| ID | Limitation | Where documented |
|---|---|---|
| L-1 | Rename redirect is not followed. Renamed repositories return `502 github_unsupported_response`. | `docs/API.md` 3.1.2; `docs/THREAT_MODEL.md` R-7 |
| L-2 | Cache limits are provisional: 1,000 entries, 128 MiB total, 8 MiB per entry. | `docs/DATABASE_SCHEMA.md` section 3 |
| L-3 | A normalized tree payload over 8 MiB is never cached, so each request refetches it. | `docs/DATABASE_SCHEMA.md` section 3 |
| L-4 | Metadata is cached by the requested name. After a rename, the old name can return cached metadata for up to 5 minutes. | `docs/DATABASE_SCHEMA.md` section 3 |
| L-5 | `HTTPS_PROXY` is ignored. | `docs/THREAT_MODEL.md` R-8 |
| L-6 | Seven fixture cases are synthetic. | `tests/fixtures/github/README.md` |
| L-7 | Analyses run synchronously. A slow upstream holds a request thread for up to the budget's worst case. | `docs/THREAT_MODEL.md` R-6 |
| L-8 | After a successful reuse, the repository row refresh is best-effort. If it loses a race (`IntegrityError`), the row keeps its previous fields until the next request. The response is unaffected because it comes from the stored snapshot. | Code comment in `services/analysis.py` |

## 5. Unverified assumptions

| ID | Assumption | Why it is unverified |
|---|---|---|
| U-1 | GitHub's empty-repository response is a `409` on the commit lookup. | No empty repository was reachable. The fixture is synthetic. |
| U-2 | Secondary rate limits come back as `403` with `retry-after` or a body containing "rate limit". | Synthetic fixtures only. |
| U-3 | `x-ratelimit-remaining` and `x-ratelimit-reset` have the names and formats used in code. | Not seen in a live response from this environment. |
| U-4 | Concurrent requests across multiple processes are safe under SQLite WAL with `busy_timeout=5000`. | Only single-process simulated races were tested. |
| U-5 | `http.client` behaves the same on Python 3.11, 3.12 and 3.13 for the streaming and timeout paths. | The test matrix passed, which supports this but does not prove it under real network faults. |
| U-6 | A Flask catch-all log line does not leak the token. | No code path logs the token. Exception text was not exercised against every error path. |

## 6. Technical debt register

| ID | Debt | Impact on M2 | Suggested milestone |
|---|---|---|---|
| TD-1 | No schema migration path. `create_all` creates missing tables but never alters existing ones. | Any M2 change to an M1 table is silently not applied to an existing database. | Before M2 PR-A (see design section 8). |
| TD-2 | Reuse keys on repository and commit only. There is no pipeline version. | After M2, a reused M1 analysis has no manifest rows. Reuse would return an analysis with no manifest data. | Before M2 PR-A. |
| TD-3 | Synchronous pipeline with a worst-case duration of several minutes if upstream times out repeatedly. | Adding up to 10 blob fetches makes this worse. | M2 design decision (design section 10). |
| TD-4 | Seven synthetic fixtures. | Error classification is tested against documented shapes, not real ones. | Before M1 is declared complete (D-2). |
| TD-5 | Only single-process concurrency tests. | Multi-worker deployments are untested. | M6, or a smoke test before M2 if a second worker is planned. |
| TD-6 | No dependency audit or secret scanning in CI. | Added dependencies (M2 may add `packaging`) are not audited. | Before M2 PR-C; see the quality gates in the implementation plan. |
| TD-7 | No proxy support. | Operators behind an egress proxy cannot use the GitHub integration. | Post-M2, with a verified test proxy. |

## 7. Acceptance verdict

| Roadmap M1 criterion | Status |
|---|---|
| Strict URL validation and normalization | Met (tests). |
| Outbound guard: fixed host, timeouts, size limits, no cross-host redirects | Met (tests). Redirect handling differs from the design, which is accepted as L-1. |
| GitHub client for metadata and tree, token from environment | Met (tests). |
| Cache with TTLs and ETags | Met (tests). Limits are provisional (L-2). |
| Tables and endpoints | Met. Schema matches the doc. |
| Truncated tree produces `incomplete` | Met (tests). |
| SSRF rejection tests | Met (tests). |
| Recorded, sanitized fixtures | **Met by approved waiver.** Three of ten cases recorded; seven labelled synthetic (D-2). The synthetic cases are not evidence of upstream behaviour. |
| No code from the analyzed repository executed | Met by design. Nothing in `src/` executes repository content. |
| CI passes on 3.11, 3.12, 3.13 | Met on `f41a925` (run `49384256776`). |

**Verdict (2026-12-15):** see section 9. The fixture criterion is met by the approved waiver. D-1 and N-1 are fixed. A new defect found in this review (D-8) is fixed. M1 is ready for human review. It is not merge-ready until the live smoke test in section 9 is run and a human approves the change.



## 9. Status update, 2026-12-15

### 9.1 Changes on `feature/m1-github-analysis` (PR #8)

| Commit | Change |
|---|---|
| `15171dd` | Header fix (D-8); per-attempt cap (N-1); admission control (N-4); tests; docs |

### 9.2 New defect found in this review (D-8, fixed)

| Field | Detail |
|---|---|
| Severity | **High.** Every GitHub request that carried headers failed before it reached GitHub. |
| Cause | `_request` called `connection.request("GET", path, dict(headers))`. The third positional argument of `http.client` is the body, so headers were sent as a body. |
| Why CI passed | The test fake accepted headers in that position, so the defect was hidden. Live use was never exercised. |
| Fix | Headers are passed by keyword. Loopback tests now use a real `http.client` connection and check that each request is well formed. |
| Recommendation | Treat the earlier "CI green" for PR #8 as not evidence of live behaviour. Run the live smoke test in 9.5 before merge. |

### 9.3 N-1: total cap per network attempt (fixed)

- The read timeout applied per socket operation, so a slow drip kept an attempt open for as long as the server kept sending (F-4).
- The fix caps each attempt at 13 s from the start of connecting until the body is read. A monotonic timer aborts the socket when the cap is reached. The timer duplicates each socket descriptor, because `ssl` takes over the original descriptor during the TLS wrap. Without the duplicate, a stalled handshake cannot be interrupted.
- Body reads use `read1`, so a trickling body is checked after every chunk.
- Each attempt closes its connection and cancels its timer, including on failure.
- Tests use real loopback sockets: trickled body, trickled headers, a stall before any response, a stall mid-body, a stalled TLS handshake, cleanup of the connection and the timer, a fast response, and retry bounds. Stability was checked over five runs.
- Limit: the cap is checked by a timer, so a response that finishes at the cap may still be accepted. This is intended.

### 9.4 N-4: admission control (implemented)

| Aspect | Specification |
|---|---|
| Scope | `POST /api/v1/analyses` only. `GET` is not limited. |
| Limit | `DEPWATCH_MAX_CONCURRENT_ANALYSES`, default 4, range 1 to 64, per process. |
| Check | Non-blocking, after body validation, so an invalid request takes no slot. |
| Refusal | `503 analysis_capacity`, `Retry-After: 1`, message does not echo the request. |
| Persistence | None. No database write and no GitHub request for a refused request. |
| Recovery | The slot is released in a `finally` block, including after a failed admitted request. Tests confirm recovery. |
| Retry | The server does not retry. The client may retry after the `Retry-After` interval. |
| Tests | 11 tests: saturation, no side effects, failure release, recovery, concurrent holders, GET not limited, invalid requests take no slot, 30 threads never exceed the limit, range checks. |
| Open point | Four slots can each be held for about 2 minutes in M1, so the limit protects the server but does not provide throughput. The default of 4 needs owner confirmation. |

### 9.5 Verification

| Check | Result |
|---|---|
| `ruff check`, `ruff format --check` | Pass |
| Test suite, Python 3.11, 3.12, 3.13 | 265 passed on each version |
| CI on `15171dd` | Success: Action pinning, Python 3.11, 3.12, 3.13 |
| Live request via the app's default client | **Partly verified.** Metadata request reached GitHub over TLS with headers. Later requests were rate-limited by the sandbox's shared egress IP (`x-ratelimit-remaining: 0`). The classification as `github_rate_limited` is correct. A complete analysis was **not** obtained. |
| Live smoke test still required | Yes. Run `POST /api/v1/analyses` for a public repository from an IP with quota, or with `DEPWATCH_GITHUB_TOKEN`, and confirm `200` with `status: complete` (or `incomplete`) and a non-empty coverage record. Human action. |

### 9.6 Remaining risks in M1

1. The live smoke test in 9.5 has not been completed.
2. The per-process admission limit does not limit multi-process deployments.
3. A full M1 analysis can take up to about 2 minutes and 1 second. Clients must allow for this.
4. No end-to-end deadline exists in M1. The per-attempt cap bounds each request, not the whole analysis.
5. Synthetic fixtures describe upstream behaviour that has not been verified (see the fixture README, section 4).
6. Branch protection is not enabled on `main`, so CI is not enforced before a merge (F-9, N-7).

### 9.7 Merge readiness

**Not merge-ready yet.** The code is ready for human review. Merge should wait for:

1. the live smoke test in 9.5, with the result recorded in this document;
2. a human review of the change, including the new admission control and the timer;
3. branch protection enabled on `main` (owner action, see `docs/reviews/branch-protection-owner-steps.md`).
