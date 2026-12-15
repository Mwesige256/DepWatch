# Branch protection for `main`: owner steps

**Status on 2026-12-15 (verified):** `main` is **not** protected. `gh api repos/Mwesige256/DepWatch/branches/main/protection` returns 404 "Branch not protected". No rulesets exist. Until the steps below are done, CI success is not required before a merge.

This session cannot change repository settings. Only a repository owner or admin can do this.

## Required checks: exact names

The CI workflow reports four jobs. Required status checks match these names exactly (verified from the workflow run on `15171dd`):

- `Action pinning`
- `Python 3.11`
- `Python 3.12`
- `Python 3.13`

## Steps (GitHub web interface)

1. Open the repository on GitHub, then **Settings** > **Rules** > **Rulesets** > **New branch ruleset**. (Classic branch protection under **Settings** > **Branches** is equivalent for this purpose.)
2. Name: `protect-main`. Enforcement: **Active**. Target: the default branch (`main`).
3. Enable **Restrict deletions** and **Block force pushes**.
4. Enable **Require a pull request before merging**:
   - Required approving reviews: **1** (at least one approval from someone other than the author).
   - Dismiss stale approvals when new commits are pushed: **on**.
   - Require conversation resolution before merging: **on**.
5. Enable **Require status checks to pass**:
   - Add the four checks listed above.
   - Enable **Require branches to be up to date before merging**.
6. Enable **Restrict who can push to matching branches** and leave the list empty, so that only pull requests can change `main`. Repository admins may still be able to bypass; to remove the bypass, enable **Do not allow bypassing the above settings**.
7. Save the ruleset.

## Verify

Run this from a machine with `gh` access. It must return JSON with `required_status_checks`, `required_pull_request_reviews` and `allow_force_pushes.enabled: false`:

```
gh api repos/Mwesige256/DepWatch/branches/main/protection
```

If the ruleset was used instead of classic protection, verify it with:

```
gh api repos/Mwesige256/DepWatch/rulesets
```

Until the command returns that JSON, do not describe `main` as protected in any document.

## Notes

- The checks must have run at least once on the branch before they can be selected as required. They have run on PRs for this repository, so they should appear in the list.
- Once protection is on, this session's agents cannot merge to `main` either. That is the intended result.
