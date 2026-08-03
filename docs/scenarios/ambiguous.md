# Ambiguous scenario

Input: “Make short links more secure.”

The analyst identifies authentication, malicious destinations, signed links, tenant access, rate limits, and expiration as different meanings. The workflow enters `NEEDS_CLARIFICATION`; implementation remains `PENDING`.

The demonstration reviewer explicitly accepts three assumptions: public redirects remain anonymous, production management APIs need a key, and URL/rate-limit controls are required. Only then does planning continue.

Expected result: clarification stop first; after clarification, architecture, and release approvals, `SUCCEEDED`.

