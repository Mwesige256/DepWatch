# DepWatch

> Understand your dependencies before they become your problems.

DepWatch is a self-hostable developer tool that analyzes a public GitHub repository and produces an understandable report on dependency health, maintenance signals, known security advisories, licenses, and update recommendations.

DepWatch never executes code from the repositories it analyzes. It reads manifest and lockfile text through the GitHub API and does not clone repositories or run package managers.

## Status

**Milestone M0 (scaffolding) — pre-alpha.** The current release provides only the foundation: the application factory, configuration, SQLite connectivity, a health endpoint, and the test and CI setup. Repository analysis, advisories, licenses, scoring, the dashboard, and exports are not implemented yet. See [docs/ROADMAP.md](docs/ROADMAP.md).

Do not run this build as a public service yet.

## Requirements

- Python 3.11 or newer
- SQLite (bundled with Python)

## Installation

Reproducible install with the locked dependency set (recommended; uses [uv](https://docs.astral.sh/uv/)):

```bash
git clone https://github.com/<your-account>/depwatch.git
cd depwatch
uv sync --locked --extra dev
uv run --locked flask --app "depwatch.app:create_app" run --port 5000
```

Plain pip (resolves current versions, not the locked set):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

## Running the development server

```bash
export DEPWATCH_ENV=development
flask --app "depwatch.app:create_app" run --port 5000
```

Then check the health endpoint:

```bash
curl -i http://127.0.0.1:5000/api/v1/health
```

The database file is created at `instance/depwatch.db` relative to the directory you start from. The `instance/` directory is git-ignored.

## Protecting the database file

The database holds analysis history. Run DepWatch as a dedicated, unprivileged user and restrict the data directory:

```bash
mkdir -p instance && chmod 700 instance
chmod 600 instance/depwatch.db* 2>/dev/null || true   # includes -wal and -shm files
```

SQLite creates the database with the process umask, and WAL mode adds `-wal` and `-shm` files next to it. The application does not change file modes. Keep the umask at `077` (or set the modes above) when running as a service.

## Configuration

All settings come from environment variables. See [`.env.example`](.env.example).

| Variable | Default | Description |
|---|---|---|
| `DEPWATCH_ENV` | `development` | `development`, `testing`, or `production`. Production enables HSTS and requires a file-based database. |
| `DEPWATCH_DATABASE_URL` | `sqlite:///instance/depwatch.db` | SQLite URL. Other database engines are not supported in this release. |
| `DEPWATCH_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, or `ERROR`. |
| `DEPWATCH_MAX_CONTENT_LENGTH` | `1048576` | Maximum request body size in bytes (1 MiB; at most 16 MiB). |
| `DEPWATCH_MAX_CONCURRENT_ANALYSES` | `4` | Analysis requests that may run at once in this process (1 to 64). Further requests get `503 analysis_capacity`. |
| `DEPWATCH_GITHUB_TOKEN` | unset | Optional GitHub token, read only from the environment. Raises GitHub rate limits. Sent only in the `Authorization` header to `api.github.com`. Never logged, never returned by the API. Use a token with read-only public access. |

Invalid values stop the application at startup with a message naming the setting. The message never includes the value itself.

## Tests and linting

```bash
uv run --locked pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
```

With pip-installed dependencies, run the same commands without `uv run --locked`.

Continuous integration runs the same checks on Python 3.11, 3.12, and 3.13, and validates the merge result of each pull request (see `.github/workflows/ci.yml` and [docs/CI.md](docs/CI.md)).

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Database schema](docs/DATABASE_SCHEMA.md)
- [API specification](docs/API.md)
- [Supported manifests and lockfiles](docs/MANIFESTS.md)
- [Threat model](docs/THREAT_MODEL.md)
- [Continuous integration](docs/CI.md)
- [Implementation roadmap](docs/ROADMAP.md)

## License

DepWatch is licensed under the [Apache License, Version 2.0](LICENSE). See [NOTICE](NOTICE). This software is provided without warranty. Its reports are informational and are not legal advice.
