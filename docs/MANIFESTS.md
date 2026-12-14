# Supported Manifests and Lockfiles

This document is the authoritative support matrix. If DepWatch encounters a file not listed as supported, it records the file in the report with `parse_status: unsupported` and states that its dependencies were not analyzed. Unsupported files are never silently ignored.

Status: planned for M2 (parsers) unless noted. No parser is implemented in M0.

## 1. Principles

1. **Lockfiles take priority for resolved versions.** A lockfile records what a project actually resolved; a manifest records what it asked for.
2. **Declared specs are always reported.** Even when a lockfile resolves a version, the manifest's declared range remains visible.
3. **Nothing is installed or executed.** Parsers read text only.
4. **Root-level files only in v1.** Files in subdirectories are listed as unsupported with the reason "nested manifests not analyzed in this release." Monorepo support is a later milestone.
5. **Unknown is better than wrong.** When a version or license cannot be determined, the field is `null` and the report says why.

## 2. Supported in v1

### 2.1 npm

| File | Kind | What is read | Status |
|---|---|---|---|
| `package.json` | manifest | `dependencies`, `devDependencies`, `optionalDependencies`, `peerDependencies` (reported as scope `peer`, not counted as installed) | M2 |
| `package-lock.json` (lockfileVersion 2 and 3) | lockfile | Resolved `version` for each entry under `packages`, keyed by install path | M2 |

Notes:

- `package-lock.json` version 1 is unsupported. Projects using it are told to regenerate with npm 7 or later.
- `workspaces` in the root `package.json` are reported as unsupported; only the root package is analyzed.
- Git, file, and tarball URL dependencies are reported with `resolution_source: unresolved` and are not sent to the registry.

### 2.2 Python

| File | Kind | What is read | Status |
|---|---|---|---|
| `requirements.txt` | manifest | One requirement per line in PEP 508 form; environment markers are recorded; comments and blank lines are skipped | M2 |
| `pyproject.toml` (PEP 621) | manifest | `[project].dependencies` and `[project].optional-dependencies` | M2 |
| `uv.lock` | lockfile | Resolved `version` for each `[[package]]` | M2 (second wave) |
| `poetry.lock` | lockfile | Resolved `version` for each `[[package]]` | M2 (second wave) |

Notes:

- `requirements.txt` lines with `==` are `resolution_source: exact_pin`; other operators leave `resolved_version` `null` unless a lockfile is present.
- Option lines (`-r`, `-c`, `--index-url`, `-e`) are reported as unsupported lines. Included files are not followed in v1.
- Direct URL and VCS requirements (`name @ https://...`, `git+https://...`) are reported as unresolved and are not sent to the registry.
- Names are normalized according to PEP 503 for registry lookups and matching.
- `pyproject.toml` files without a PEP 621 `[project]` table (for example, Poetry-only files) are reported as unsupported; if `poetry.lock` is present, its entries are still reported as lockfile resolutions for matching declared names where possible. This is a second-wave behaviour and is flagged in the report.

## 3. Unsupported in v1

These files are detected and reported with `parse_status: unsupported`. The report names the file and states that its dependencies were not analyzed.

| File | Ecosystem | Reason |
|---|---|---|
| `yarn.lock` | npm | Non-JSON format; planned after v1 |
| `pnpm-lock.yaml` | npm | YAML; requires a safe parser and format-version handling; planned after v1 |
| `bun.lock`, `bun.lockb` | npm | Newer or binary formats; not planned until stable parsers exist |
| `npm-shrinkwrap.json` | npm | Same format as `package-lock.json`; planned with it |
| `package-lock.json` lockfileVersion 1 | npm | Legacy format; users should regenerate |
| `Pipfile`, `Pipfile.lock` | PyPI | Pipenv format; planned after v1 |
| `pdm.lock` | PyPI | PDM format; planned after v1 |
| `setup.py`, `setup.cfg` | PyPI | Executable (`setup.py`) or legacy (`setup.cfg`); DepWatch never executes `setup.py` |
| `requirements/*.txt`, `requirements-dev.txt`, and other non-root requirement files | PyPI | Only root-level `requirements.txt` in v1 |
| `Cargo.toml`, `go.mod`, `Gemfile`, `composer.json`, `pom.xml`, `build.gradle` | Other | Ecosystems not yet supported |

## 4. Size and content limits

- Manifest and lockfile content is limited to 1 MiB. Larger files are reported as `too_large` and not parsed.
- Each analysis processes at most 10 manifests and 20,000 dependency entries across all files. When a limit is reached, the report says so and lists what was skipped.
- Parsers reject NUL bytes and invalid UTF-8 with `parse_status: malformed`.
- `yaml.load` and `eval` are not used anywhere in the parsers.

## 5. Ecosystem metadata sources

| Ecosystem | Latest version and release date | License metadata | Repository link |
|---|---|---|---|
| npm | `https://registry.npmjs.org/{name}` (fixed host) | `license` field of the latest version | `repository` field |
| PyPI | `https://pypi.org/pypi/{name}/json` (fixed host) | `info.license` and classifiers, reported as provided | `info.project_urls` |

License values are reported as the registry provides them. DepWatch does not normalize them into legal conclusions.

## 6. Vulnerability data

Advisories are queried from OSV (`https://api.osv.dev`, fixed host) using the ecosystem and the resolved version. Dependencies without a resolved version are not queried; the report says so for each one.
