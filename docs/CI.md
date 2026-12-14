# Continuous Integration

This document describes how DepWatch's GitHub Actions workflow checks code, why it is built that way, and what it does not yet verify.

## 1. What runs

`.github/workflows/ci.yml` runs on pushes to `main` and on every pull-request event.

| Job | Purpose |
|---|---|
| `pinning` | Fails if any `uses:` reference is not pinned to a full 40-character commit SHA. |
| `test` (matrix: Python 3.11, 3.12, 3.13) | Merges the base branch into the PR head (pull requests only), installs from `uv.lock`, runs Ruff lint and format checks, and runs pytest. |

Permissions are `contents: read` at the workflow level. Checkout runs with `persist-credentials: false`, so the job token is not left in the git configuration. No secrets are used.

## 2. Checkout strategy and the failure it avoids

### 2.1 The original failure

The first workflow used the default `actions/checkout` behaviour for pull requests. That behaviour fetches the synthetic merge commit (`refs/pull/<n>/merge`) by its object ID. On this repository the job failed at that step on every Python version, on two attempts:

```
fetch --no-tags --prune --no-recurse-submodules --depth=1 origin \
  +4de7d253…068da3:refs/remotes/pull/1/merge
fatal: couldn't find remote ref 4de7d253…068da3
```

The merge ref was advertised by the remote (`git ls-remote` showed it), so the object existed.

### 2.2 What was tested

| Test | Client | Result |
|---|---|---|
| Fetch by ref name `refs/pull/1/head` | git 2.43 (local) | Succeeds |
| Fetch raw head commit ID | git 2.43 (local) | Succeeds |
| Fetch raw merge commit ID | git 2.43 (local) | Succeeds |
| Runner's exact refspec, old merge ID | git 2.43 (local) | Succeeds |
| Same refspec on the runner | git 2.56.1 (GitHub runner) | Fails |

The repository uses SHA-256 object IDs. Fetching by object ID works from a SHA-256 client, so the object format alone does not explain the failure. The working explanation is that the runner's git (2.56.1) cannot resolve a raw object ID used as a refspec source in this situation. This is **not confirmed**. It is the leading explanation given the evidence, and it should be re-tested if the runner's git changes.

The repository must keep SHA-256 object IDs. Changing the hash algorithm would require recreating the repository, which is out of scope.

### 2.3 What the workflow does now

- **Pull requests** check out `refs/pull/<n>/head` by name. This is the exact PR head commit, and no commit is fetched by SHA.
- **Pushes** check out `github.ref`, a branch name.

## 3. Merge-result validation

### 3.1 Limitation of head-only checkout

Testing the PR head alone does not test what would land on `main`. A change can pass alone and fail after merging with newer commits on `main`.

### 3.2 Current strategy: merge locally, by name

For pull requests the `test` job:

1. Fetches the base branch by name (`refs/heads/<base>`), with full history from the head checkout.
2. Merges it into the checked-out head with `git merge --no-edit`. This is a local commit that is never pushed.
3. Runs lint and tests on the merged tree.

A conflict fails the merge step, so a conflicting PR is reported as failing. If the base branch is already contained in the head, the merge is a no-op and the head itself is tested.

No commit is fetched by SHA, so this path does not depend on the runner's raw-SHA fetch behaviour. It uses only ref-name fetches, which work.

### 3.3 Differences from GitHub's own merge commit

GitHub's `refs/pull/<n>/merge` is created by GitHub, and its tree is the same as this local merge when there are no conflicts. The local merge is a separate commit with a different parent order and a different commit ID. The tested tree is what matters for validation.

### 3.4 Limitations that remain

- The base branch is read when the job runs. A new commit pushed to `main` during the run is not tested.
- The validation covers merges at the moment the PR event fires. Base-branch changes do not re-trigger PR runs unless the PR is updated. This is a standard property of `pull_request` workflows.
- The `push` path (to `main`) tests the pushed commit only. That is the correct scope for a push.

## 4. Action pinning

Every `uses:` line references a full commit SHA with a version comment:

| Action | Version | Commit SHA |
|---|---|---|
| `actions/checkout` | v7.0.1 | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| `actions/setup-python` | v7.1.0 | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` |
| `astral-sh/setup-uv` | v10.4.2 | `36300bab3f61b84e19f32b6bd26b7897f3c7e951` |

Each SHA was resolved from the upstream tag and confirmed to be a commit object by fetching it.

Tags are mutable, so a `@v7` reference can change under you. A full SHA cannot. The `pinning` job prevents accidental regressions.

To upgrade an action: resolve the new tag to its commit SHA (`git ls-remote https://github.com/<owner>/<action> refs/tags/<tag>^{}`, or the tag itself for lightweight tags), confirm the commit exists, update the `uses:` line and its comment in the same change, and let CI run.

Dependabot for GitHub Actions is planned for M9 and will keep these pins current.

## 5. Dependency locking

- `uv.lock` is the source of truth for runtime and development dependencies. It is generated by uv 0.13.15 and resolves for all Python versions allowed by `requires-python = ">=3.11"`.
- Every package entry records its source index and file hashes. A reinstall gets the same files.
- CI installs with `uv sync --locked`, which fails if `uv.lock` does not match `pyproject.toml`. Nothing is re-resolved in CI.
- uv itself is pinned in the workflow (`UV_VERSION`), and `astral-sh/setup-uv` is pinned by SHA.

To change a dependency:

```bash
uv lock --upgrade-package <name>   # or: uv add <name> / uv remove <name>
uv lock --check                    # confirms the lock matches pyproject.toml
```

Commit `uv.lock` with the `pyproject.toml` change. Runtime bounds stay in `pyproject.toml` (`Flask>=3.0,<4`, `SQLAlchemy>=2.0,<3`); the lock records the exact resolved versions.

pip users can still run `pip install -e ".[dev]"`, which resolves unpinned versions. Use uv for reproducible installs.

## 6. Verification status

Verified by running the workflow on GitHub:

- Pull-request runs check out the PR head by name and pass on Python 3.11, 3.12, and 3.13 (PR #1).
- A pull request whose base has diverged from the head produced a real merge commit (`Merge made by the 'ort' strategy`), and lint, format, and all 34 tests passed on the merged tree.
- Push-triggered runs pass on a passing commit and fail on a commit with a lint violation (throwaway branch, the same job definitions as `main`, with only the trigger branch name changed).
- The `Action pinning` job passes, and it fails when given an unpinned reference (tested locally).
- The locked install (`uv sync --locked`) matched `uv.lock` on every run.

Verified locally only:

- The merge step's failure on a conflict: run under `bash -e` against a conflicting history, it exits with status 1.

Not verified:

- **Conflicting pull requests get no CI run.** GitHub does not start `pull_request` workflows for PRs with conflicts (the test PR was reported `dirty` with no run). Conflicts are visible in the PR, and the merge step would fail if a run started, but CI does not gate them. Branch protection that requires the CI checks will block such PRs.
- **The `push` trigger on `main`** has not run: `main` is unchanged, and it will first run after merge.
- **Lock with pip:** `pip install -e ".[dev]"` is not tested against the lock; it resolves current versions.
- **Dependency upgrades:** the lock-update procedure is documented but was not exercised.
