# GitHub response fixtures

Fixtures in this directory fall into three categories. Each file says which category it belongs to. Tests must not treat synthetic data as evidence of GitHub's behaviour.

| Category | Location | Meaning |
|---|---|---|
| **Recorded** | `captured/` | Bytes received from `api.github.com`, sanitized as described below. |
| **Synthetic** | `synthetic/` | Hand-written files in the shape the client expects. Not recorded. Each has a `_provenance` field. |
| **Unverified upstream behaviour** | Section 4 below | Behaviour the client relies on that no recorded fixture confirms. |

## 1. Recorded (3 files)

Recorded with `gh api` for the public repository `Mwesige256/DepWatch` (SHA-256 object format).

| File | Request | Notes |
|---|---|---|
| `captured/repo_depwatch.json` | `GET /repos/Mwesige256/DepWatch` | Metadata. |
| `captured/commit_depwatch_head.json` | `GET /repos/Mwesige256/DepWatch/commits/main` | Head commit. |
| `captured/tree_depwatch.json` | `GET /repos/Mwesige256/DepWatch/git/trees/{sha}?recursive=1` | Not truncated; 41 entries. |

The commit SHA of this repository is 64 hexadecimal characters. The parser accepts 40- and 64-character identifiers.

### Sanitization applied

1. Author and committer email addresses in `commit_depwatch_head.json` were replaced with `author@example.invalid`. The check was a text search for the personal address, which now returns no matches.
2. The three files were re-serialized as compact JSON. Field values and order are otherwise unchanged. The commit SHA is unchanged.
3. Searched all three files for token patterns (`ghp_`, `github_pat_`, `gho_`, `Bearer`) and found none.

Public account metadata (login, avatar URL, repository description) was kept. It is already public and the tests depend on the repository's identifiers.

## 2. Synthetic (7 files, NOT recorded)

Each file says it is synthetic in its `_provenance` field. The shapes were written by hand from memory of GitHub's REST response conventions. They were not checked against live responses or against current GitHub documentation in this repository, so the tests prove only that the client handles these shapes.

| File | Case the test exercises | Why it could not be recorded here |
|---|---|---|
| `not_found_404.json` | Missing or private repository | Only attached repositories are reachable from this environment. |
| `bad_credentials_401.json` | Invalid credentials | A probe with a placeholder token was made. The request succeeded and returned the repository name, so the sandbox did not send the placeholder as the credential. The mechanism is not verified. |
| `rate_limited_403.json` | Rate limiting | Requires exhausting a real rate limit. |
| `access_restricted_403.json` | Permission restriction | Requires a repository that refuses access to the token. |
| `empty_repository_409.json` | Empty repository | Requires an empty public repository. Creating one would be a write to GitHub, which is out of scope. |
| `redirect_301.json` | Renamed repository | Requires a renamed public repository reachable through the API. `joyent/node` is reachable only as git. |
| `truncated_tree.json` | Truncated tree | Requires a repository large enough for GitHub to truncate. Trimmed to two entries. |

The sandbox proxy returns its own 403 messages for `api.github.com` requests to unattached repositories. Those are not GitHub responses and must never be recorded.

To replace a synthetic file: record the real response, sanitize it under section 1, then delete its `_provenance` field and update this table.

## 3. Acceptance status

The roadmap's M1 acceptance criterion asks for recorded fixtures for the GitHub client. This directory has **3 recorded and 7 synthetic** fixtures. The gap is covered by a written waiver, **approved by the project owner on 2026-12-15** (`docs/reviews/m1-fixture-waiver.md`). The waiver accepts 3 recorded and 7 labelled synthetic fixtures. It does not make the synthetic fixtures evidence of upstream behaviour, and the unverified behaviour in section 4 stays unverified.

## 4. Unverified upstream behaviour

The client relies on the following, and no recorded fixture confirms them:

- The response for an empty repository (client assumes `409` or `404` on the commit lookup; both map to `github_unsupported_response`).
- The body and headers of a secondary rate-limit `403`. The client looks for `x-ratelimit-remaining: 0`, a `retry-after` header, or the text "rate limit" in the body.
- The exact truncation threshold for recursive trees.
- The shape of a rename redirect (`301` with a `Location` header). Redirects are not followed in M1, so this shape is not used.
- The blob endpoint's response for files larger than the tree-listed size. Only a small file has been recorded (see the M2 design).
