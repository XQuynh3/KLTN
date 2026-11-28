# Provider B: Groq

Implemented in `app/providers/provider_b.py` against the existing
`GenerationProvider` / `ProviderResult` contract. The existing registry selects
this adapter; no changes to generation methods, prompts, analytics, or evaluation.

Create `backend/.env` (ignored by Git), and set:

```text
GENERATION_PROVIDER=provider_b
GROQ_API_KEY=<your Groq API key>
PROVIDER_B_MODEL=openai/gpt-oss-20b
GENERATION_TEMPERATURE=0
GENERATION_MAX_OUTPUT_TOKENS=700
```

When starting `uvicorn app.main:app` from `backend`, the app loads `backend/.env`.
Existing process environment variables take precedence. The local file is ignored
by Git. Only `.env.example` with an empty key may be committed. Never commit the API key.

The adapter sends the supplied prompt unchanged using Groq's OpenAI-compatible
Chat Completions API in JSON Object Mode. It parses `summary` and `claims`,
validates claim structure using the existing `GenerationClaim`, and returns
`ProviderResult` with the raw output, reported model, and common generation
configuration. Visible reference checking stays in the existing generation layer.

No automatic retries, fallback model, or mock fallback. Auth/access, rate/quota,
timeout, connection, refusal, incomplete and malformed-response errors return
sanitized provider errors. Upstream error bodies are not exposed.

Integration tests exercise `/api/summaries/generate` for B1/B2/B3/M1 in both
summary scopes, and `/api/benchmarks/run` on one frozen snapshot. Only upstream
HTTP is mocked; the real SDK, registry, routes, projection, prompt construction,
reference validation and persistence execute normally. Mocked responses are
test fixtures, not research results. Live testing requires a configured API key.

References:
- https://console.groq.com/docs/openai
- https://console.groq.com/docs/api-reference
- https://console.groq.com/docs/structured-outputs
- https://console.groq.com/docs/models
