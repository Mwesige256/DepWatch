# DepWatch Threat Model

Status: living document. Each threat lists its mitigation and whether it is implemented in M0, scheduled for a later milestone, or accepted as a residual risk. Update this document whenever a trust boundary, data flow, or dependency changes.

## 1. Scope and assets

**In scope:** the DepWatch web application and API, its SQLite database, its outbound HTTP client, the GitHub Actions CI, and the released container image (M9).

**Out of scope:** the security of GitHub, OSV, npm, and PyPI themselves; the security of the operator's reverse proxy and host operating system; the content and safety of analyzed repositories beyond what DepWatch parses.

| Asset | Why it matters |
|---|---|
| Availability of the service | Self-hosted instances must stay up for their owners. |
| Integrity of reports | A report that states something false (for example, "no advisories") can mislead a team into shipping a vulnerable release. |
| The host running DepWatch | Compromise of the process must not grant access to other services on the network. |
| Operator credentials (`DEPWATCH_GITHUB_TOKEN`, optional from M1) | A leaked token allows API abuse under the operator's account. |
| The SQLite database | Contains analysis history, which reveals which repositories an operator is interested in. |

## 2. Trust boundaries

```
 Browser / API client  --(1)-->  Reverse proxy (operator)  --(2)-->  DepWatch (Flask)
                                                                        |     |
                                                              (3) SQLite file  (4) Outbound HTTPS
                                                                                      |
                                              api.github.com, api.osv.dev, registry.npmjs.org, pypi.org
```

1. **Client to service.** Untrusted input: URLs, JSON bodies, query parameters.
2. **Proxy to application.** The application trusts only the connection it receives. Forwarded headers are ignored unless the operator configures a trusted proxy (planned, M6).
3. **Application to database.** Local file; access controlled by filesystem permissions.
4. **Application to upstream services.** The application initiates these requests. Responses are untrusted input and are size-capped, time-limited, and validated before use.

The analyzed repository is untrusted data. Its files are read as text and parsed by pure functions. No part of it is ever executed, imported, or passed to a shell.

## 3. Threats and mitigations

Status key: **M0** implemented now; **Mx** planned for milestone x; **Accepted** residual risk, documented.

### 3.1 Input and request handling

| ID | Threat | Mitigation | Status |
|---|---|---|---|
| T-01 | SSRF: user supplies a URL that makes the server fetch internal or metadata endpoints | Only `https://github.com/{owner}/{repo}` is accepted (API section 3.1.1 lists the rules, including no user information, port, query, fragment, IP literal, or percent-encoding). The host is never taken from user input. Outbound requests go only to `api.github.com`, which is set in code. | M1 |
| T-02 | Oversized request bodies exhaust memory | `MAX_CONTENT_LENGTH` (1 MiB default) enforced by Flask before handlers run. | M0 |
| T-03 | Malformed JSON or unexpected types cause crashes or leak internals | Strict validation at the route boundary; errors returned as generic JSON; 500 responses never include exception text. | M0 (framework); M1 (per-route validation) |
| T-04 | Error messages reveal stack traces, paths, or configuration | Catch-all handler logs server-side and returns a fixed message; configuration errors name the setting but not its value. | M0 |
| T-05 | Request flooding | Per-IP rate limiting. | M6 |
| T-06 | Path traversal through repository paths or export filenames | Owner and repository names are validated against GitHub's documented rules, and `.` and `..` are rejected; percent-encoded path components are rejected; export filenames are generated from validated fields only. | M1, M8 |
| T-07 | Spreadsheet formula injection through CSV exports | Cells starting with `=`, `+`, `-`, or `@` are prefixed with `'`. | M8 |

### 3.2 Analysis of untrusted repository content

| ID | Threat | Mitigation | Status |
|---|---|---|---|
| T-10 | Arbitrary code execution from the analyzed repository | Repositories are never cloned. No package manager, build tool, or script from the repository runs. Parsers are pure functions over text. | M1 (design); enforced by tests in M2 |
| T-11 | Decompression or parsing bombs: huge manifests, deeply nested structures | Files over 1 MiB are rejected before parsing (`too_large`); parsing is bounded by size, nesting and count limits (no runtime timer); `yaml.load` and `eval` are forbidden; `json` and `tomllib` are used with default limits. | M2 |
| T-12 | Malicious or misleading package metadata (names that look like popular packages, prompt-like text in descriptions) | Names are displayed as text, never interpreted; metadata is not used to alter scores beyond documented rules. | M3 |
| T-13 | Lockfile and manifest contents that claim false versions to hide vulnerabilities | Resolved versions come from the lockfile as written; the report states the source of each version; the report never claims a version is current or safe without evidence. | M2, M4 |
| T-14 | Repository contents designed to produce misleading "clean" results | "No advisories found" is reported with coverage details and never as "secure"; unsupported or unparsed files are listed in the report. | M4 |
| T-15 | Truncated or partial upstream data presented as a complete analysis | A GitHub tree reported as truncated produces an analysis with status `incomplete` and a coverage note listing what is missing. Partial data is never reported as `complete`, clean, or current. | M1 |

### 3.3 Outbound requests

| ID | Threat | Mitigation | Status |
|---|---|---|---|
| T-20 | Server hangs on slow upstreams and exhausts workers | Connect timeout 3 s and read timeout 10 s on every outbound request, plus a total cap of 13 s per network attempt enforced by a monotonic timer that aborts the socket (covers trickled headers, bodies and TLS handshakes). At most 2 retries for transient failures, with exponential backoff and full jitter (0.5 s base, 4 s cap). At most 4 analyses run at once per process; further requests get `503 analysis_capacity` with nothing stored (N-4). | M1 |
| T-21 | Upstream responses are unbounded in size | Response bodies are read as a stream with a limit: 1 MiB for metadata and 10 MiB for trees. A response over its limit is abandoned, and the analysis fails with `github_response_too_large`. | M1 |
| T-22 | Upstream TLS downgraded or redirected to a malicious host | HTTPS only; certificate verification enabled (never disabled). Automatic redirects are disabled, and M1 does not follow any redirect: a `3xx` becomes `502 github_unsupported_response` and is never retried. The approved rename-redirect support is deferred until a real response is recorded (see `docs/ARCHITECTURE.md` section 6.1). Credentials are sent only to `api.github.com`. | M1 |
| T-23 | Exhausting the GitHub rate limit from one analysis | At most 10 GitHub network attempts per analysis, counting retries. Redirects are never followed. Cache with TTLs (metadata 5 min, tree 10 min) and ETag revalidation. Error responses are never cached. Rate-limit responses are not retried. | M1 |
| T-24 | Upstream data injected into HTML | The frontend inserts all server data with `textContent`; the API returns data, not markup. | M7 |

### 3.4 Secrets and credentials

| ID | Threat | Mitigation | Status |
|---|---|---|---|
| T-30 | GitHub token leaked through logs, responses, or exports | `DEPWATCH_GITHUB_TOKEN` (optional) is read only from the environment; it is sent only to `api.github.com`; never logged; never included in responses, cache entries, exports, or error messages. Configuration errors name the setting but never its value (T-32). | M1 |
| T-31 | Secrets committed to the repository | `.gitignore` excludes `.env`; `.env.example` contains placeholders only; CI runs a secret scan (M9). | M0 (`.gitignore`); M9 (secret scan) |
| T-32 | Configuration values echoed in error messages | `ConfigError` names settings but never values; database URL errors suppress the chained exception. | M0 |
| T-33 | Dependency supply chain: compromised packages in DepWatch's own dependencies | Minimal dependency set (Flask, SQLAlchemy); version ranges with upper bounds; `uv.lock` pins every resolved version with file hashes and CI installs with `--locked`; actions pinned to commit SHAs (docs/CI.md). Dependabot and a dependency audit job are planned for M9. | M0 (lock, pins); M9 (automation) |

### 3.5 Web application hardening

| ID | Threat | Mitigation | Status |
|---|---|---|---|
| T-40 | Clickjacking | `X-Frame-Options: DENY` and `frame-ancestors 'none'` on all responses. | M0 |
| T-41 | MIME sniffing causes content to execute as a different type | `X-Content-Type-Options: nosniff`. | M0 |
| T-42 | Downgrade and cookie attacks against self-hosted instances | `Strict-Transport-Security` in production; no cookies or sessions are used by the API in M0. | M0 |
| T-43 | Cross-site scripting in the dashboard | Strict CSP for HTML responses (no inline scripts, same-origin only); `textContent` for all data. | M7 |
| T-44 | Cross-origin reads of API responses | No CORS headers are sent by default; a cross-origin policy is configured explicitly by operators if needed. | M0 (default); documented |
| T-45 | Responses cached by shared caches or browsers | `Cache-Control: no-store` on all responses. | M0 |
| T-46 | Information leakage via server version headers | Werkzeug and Python versions appear in the `Server` header. Accepted in M0; can be hidden at the proxy. | Accepted |

### 3.6 Data and privacy

| ID | Threat | Mitigation | Status |
|---|---|---|---|
| T-50 | Analysis history reveals an operator's interests | The database is stored on a local file with restricted permissions; there is no multi-tenant data sharing; retention controls planned. | M9 (retention) |
| T-51 | Client IP addresses retained | IPs are used only in memory for rate limiting and are not persisted. | M6 |
| T-52 | Denial of service through very large analyses | Maximum manifests per analysis, maximum dependencies per manifest, and a concurrency cap on workers. | M6 |

### 3.7 Persistence

| ID | Threat | Mitigation | Status |
|---|---|---|---|
| T-60 | Inconsistent state after crash mid-analysis | Status transitions in the database; interrupted analyses marked `failed` at startup; writes in transactions. | M6 |
| T-61 | SQL injection | SQLAlchemy parameterized queries only; no string-built SQL. | M0 (policy); enforced by review |
| T-62 | Database file readable by other local users | Operator guidance in README ("Protecting the database file"): run as a dedicated user, use a `0700` data directory, and keep the database and its `-wal`/`-shm` files `0600`. The application does not change file modes. | M0 (documentation); M9 (container runs as non-root) |

### 3.8 Operational

| ID | Threat | Mitigation | Status |
|---|---|---|---|
| T-70 | Debug mode in production exposes the interactive debugger | The application never enables Flask debug mode; `flask run` is documented for development only. | M0 |
| T-71 | Unreviewed changes reach the default branch | CI must pass before merge; branch protection recommended in CONTRIBUTING (M9). | M0 (CI); M9 (docs) |
| T-72 | Insecure defaults deployed unchanged | Production mode refuses in-memory databases; HSTS enabled in production; the default bind address is `127.0.0.1` for development. | M0 |

## 4. Residual risks

- **R-1: GitHub and registry data can be wrong or malicious.** DepWatch reports what those services return and shows sources. It cannot independently verify package contents.
- **R-2: OSV coverage is incomplete.** A clean advisory result means only that OSV had no matching record. The report says so.
- **R-3: Single-process deployment.** A large analysis can slow other requests. Concurrency limits mitigate this; horizontal scaling is out of scope.
- **R-4: Development server.** The Werkzeug development server is not hardened for internet exposure. Production deployment must use a WSGI server (planned in the Docker image, M9).
- **R-5: Cache byte limits are provisional (M1).** The cache holds at most 1,000 entries and 128 MiB in total. A single entry over 8 MiB is not stored. These values are provisional and need review against real tree sizes.
- **R-6: Synchronous analysis (M1).** Each analysis holds a request thread while it makes up to 10 upstream requests. Each attempt is capped at 13 seconds in total, so a single request with its retries takes at most 40.5 seconds (three attempts plus at most 1.5 seconds of backoff). M1 makes three such requests in sequence, so one analysis takes at most about 2 minutes and 1 second. Admission control limits concurrent analyses per process. This is acceptable for a single-process deployment and is removed by the M6 worker.
- **R-7: Redirects not followed (M1).** A renamed repository returns `502 github_unsupported_response` until a real rename response is recorded and reviewed (API section 3.1.2). This is a documented deviation from the approved design, pending human acceptance.
- **R-8: Operator proxies are ignored (M1).** The outbound client uses `http.client` directly and does not read `HTTPS_PROXY`. Operators behind an egress proxy cannot use DepWatch's GitHub integration until proxy support is added. Not verified against a real proxy.

## 5. Review schedule

Review this model at the end of each milestone, and whenever a new upstream service, a new manifest format, or a new network-facing endpoint is added.
