# Brownfield scenario

Input: “Add optional expiration support to existing short links.”

Reasoning: bounded repository search selects domain, schema, service, HTTP, tests, and OpenAPI evidence. Existing links remain non-expiring; expired links retain analytics and return 410.

Non-linear proof: repository exploration has one simulated transient failure and succeeds within its retry bound. Code review then requests an explicit expired-link regression check, marks downstream implementation evidence stale, and re-enters the graph before final validation.

Expected result: `SUCCEEDED`, `retry_count >= 1`, `replanning_count = 1`, all tests pass.

