# GitHub response fixtures

Two kinds of fixture live here. Their status is stated per file, and tests must not treat synthetic data as evidence of GitHub's behaviour.

## `captured/` (recorded)

Real responses from `api.github.com`, recorded with `gh api` for the public repository `Mwesige256/DepWatch`. Sanitized: the commit author and committer email addresses were replaced with `author@example.invalid`. Nothing else was changed, and the commit SHA is untouched:

- `repo_depwatch.json`: `GET /repos/Mwesige256/DepWatch`.
- `commit_depwatch_head.json`: `GET /repos/Mwesige256/DepWatch/commits/main`.
- `tree_depwatch.json`: `GET /repos/Mwesige256/DepWatch/git/trees/{tree}?recursive=1`, not truncated, 41 entries.

Note: the commit SHA of this repository is 64 hexadecimal characters, so the repository uses SHA-256 object identifiers. The parser accepts both 40- and 64-character identifiers.

## `synthetic/` (NOT recorded)

Constructed from GitHub's documented error-message conventions. Each file contains a `_provenance` field that says so. They cover cases this environment could not reach:

| File | Case | Why it could not be recorded |
|---|---|---|
| `not_found_404.json` | Missing or private repository | Only attached repositories are reachable. |
| `bad_credentials_401.json` | Invalid credentials | Cannot send a real invalid token through the sandbox proxy. |
| `rate_limited_403.json` | Rate limit | Requires exhausting a real rate limit. |
| `access_restricted_403.json` | Permission restriction | Requires a repository that refuses access to the token. |
| `empty_repository_409.json` | Empty repository | Requires a public empty repository. |
| `redirect_301.json` | Repository rename | Requires a renamed public repository; `joyent/node` is only available as git, not via the API. |
| `truncated_tree.json` | Truncated tree | Requires a repository with more than 100,000 entries. The file is trimmed. |

Replace each synthetic file with a recorded response when one is available, then remove its `_provenance` field.

The sandbox proxy returns its own 403 messages for `api.github.com` requests to unattached repositories. Those responses are not GitHub responses and must never be recorded as fixtures.
