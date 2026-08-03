# Security and responsibility boundaries

## Implemented controls

- Only HTTP/HTTPS destinations are accepted.
- Credentials, control characters, localhost, `.local`, single-label hosts, and private/non-routable IPs are rejected.
- Management APIs support constant-time API-key comparison; production requires a strong key.
- Fixed-window per-client rate limiting returns `429` and `Retry-After`.
- Request bodies and aliases have strict size/character limits.
- Deletion is a reversible soft disable.
- SQLite updates click count and click event in one transaction.
- The workflow allowlists deterministic tools, uses `shell=False`, bounds time/retries/output, redacts secrets, and blocks destructive/external commands.
- Architecture, clarification, and release decisions carry actor, reason, time, and evidence artifact ID.

## Threats and decisions

| Threat | Current control | Production addition |
| --- | --- | --- |
| Malicious/open redirects | Scheme/host validation | Reputation service and abuse review |
| SSRF/DNS rebinding | Reject literal private/local targets | DNS resolution plus controlled egress at use time |
| Alias enumeration | Random 8-character codes | Longer codes, abuse detection, optional signed links |
| Management abuse | Optional local API key | SSO/RBAC, tenant ownership, audit SIEM |
| Rate-limit bypass | Per-process limiter | Shared Redis/gateway limiter |
| Secret leakage | Environment configuration and trace redaction | Secret manager and automated scanning |
| Data/privacy retention | Only click timestamps stored | Retention policy, aggregation, deletion workflow |

No deployment, migration, merge, external network request, or production deletion is performed by the agentic workflow.

