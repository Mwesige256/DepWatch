# M1 Fixture Acceptance Waiver (PROPOSED)

**Status:** APPROVED by the project owner on 2026-12-15, with the conditions in section 3. Recorded in `docs/ROADMAP.md` (2026-12-15 entry).

## 1. The criterion

`docs/ROADMAP.md` (M1 completion rule) requires that the M1 GitHub fixtures be real, sanitized captures from the GitHub REST API. The M1 acceptance review (`docs/reviews/m1-acceptance.md`, defect D-2) found that this criterion is **not met**.

## 2. Actual state (VERIFIED)

Source: `tests/fixtures/github/README.md`, sections 1 and 2, on branch `feature/m1-github-analysis` at `23946a0`.

| Category | Count | Files |
|---|---|---|
| Recorded from api.github.com, sanitized | 3 | `captured/repo_depwatch.json`, `captured/commit_depwatch_head.json`, `captured/tree_depwatch.json` |
| Synthetic, hand-constructed, labelled | 7 | `synthetic/not_found_404.json`, `synthetic/bad_credentials_401.json`, `synthetic/rate_limited_403.json`, `synthetic/access_restricted_403.json`, `synthetic/empty_repository_409.json`, `synthetic/redirect_301.json`, `synthetic/truncated_tree.json` |

No fixture claims to be recorded unless it is in `captured/`. Each synthetic fixture carries a `_provenance` field stating it is hand-constructed and not checked against current GitHub documentation.

## 3. What the waiver would accept

A waiver would accept M1 as complete with **three recorded and seven labelled synthetic fixtures**, on these conditions:

1. Every synthetic fixture stays labelled `SYNTHETIC` in its own `_provenance` field and in the README. Tests and documents must not describe them as recorded.
2. The behaviours listed in README section 4 are recorded as **unverified upstream behaviour**, not as facts:
   - empty repository response (409 versus 404);
   - the exact body and headers of a secondary rate-limit 403;
   - the truncation threshold of the tree endpoint;
   - the shape of a rename 301 response;
   - the blob endpoint, used only for files larger than the tree size limit (M2 scope).
3. Before M2 relies on any of these behaviours, the matching synthetic fixture is replaced by a recorded one, or M2 documents it as still unverified.
4. Sanitization rules stay in force: personal author and committer emails are replaced with `author@example.invalid`; no token-shaped strings are present (scan clean at `23946a0`).

## 4. What the waiver does not accept

- It does **not** accept that all ten fixtures are real.
- It does **not** accept synthetic fixtures as evidence of upstream behaviour. The M1 code paths driven by them (404, 401, 403 variants, 409, 301, truncation) are verified only against the assumed shapes.
- It does **not** change the rule that M2 must not begin until the M1 rule is either satisfied or waived.

## 5. Risk if approved

- The mapping of the 401, 403, 409 and 301 responses to error codes is correct for the assumed shapes. A real response with a different shape would map to `github_service_error` or `github_unsupported_response`. Both are safe failure modes (no fabricated data, no token leak), but the user-facing error may be less precise than documented.
- Rate-limit detection uses a body heuristic for 403 (D-6 in the acceptance review). A real secondary rate limit that lacks the expected signals would be reported as `github_access_restricted`, not `github_rate_limited`.

## 6. Recommended conditions to lift before M2 PR-E

- Record the empty repository, a rate-limited 403, and a 301 rename response, using the owner's own token and a disposable public repository, and replace the matching synthetic fixtures.
- Do not record real credentials. The recording command must read the token from `DEPWATCH_GITHUB_TOKEN` and must not write it to disk.

## 7. Approval

| Item | Decision | Approver | Date |
|---|---|---|---|
| Accept M1 fixture waiver (3 recorded + 7 synthetic) | APPROVED | Project owner (in session) | 2026-12-15 |
| Conditions in section 3 | APPROVED as written; the conditions in section 6 are for M2 | Project owner (in session) | 2026-12-15 |
