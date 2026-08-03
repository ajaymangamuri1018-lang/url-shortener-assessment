# Limitations and tradeoffs

- SQLite is reliable for this local single-node prototype but is not the target for high write volume or many replicas.
- Rate limits are in memory and reset on restart.
- Runtime agents are deterministic. This makes the assessment reproducible offline, but open-ended code generation needs a separately governed model provider.
- The repository explorer uses bounded text matching; production should add AST/symbol/index analysis.
- URL validation does not resolve DNS, so DNS rebinding must be handled by production egress controls.
- API-key authentication is a prototype boundary, not full user/tenant authorization.
- Analytics stores only total/recent click timestamps; there is no geographic or unique-visitor analysis.
- No real deployment, schema migration execution, PR merge, or production rollback occurs. These remain human-controlled.
- The demo's “human” actor is clearly synthetic. The normal CLI requires explicit approval commands.



