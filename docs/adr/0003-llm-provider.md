# ADR 0003: LLM provider and model

**Status:** Accepted 2026-12-09 (Aditya). **Phase:** 1.6. **Rules:** BR-SEC-01, BR-SEC-03, BR-OR-04, BR-CC-01.

## Decision

- Chat model: `gemini-3.5-flash`. Embeddings: `gemini-embedding-001` (see ADR 0004, not yet written).
- Provider: the Gemini API, reached through the official `google-genai` SDK, imported only in `services/api/llm/gemini.py`. Application code sees the `LLMClient` interface (`chat`, `embed`) and nothing else.
- Function calling is driven by our own agent loop. The SDK's automatic function calling is disabled.

## Facts checked on 2026-12-10 (Google's documentation)

- Model ids `gemini-3.5-flash` and `gemini-embedding-001` are the strings on the pricing page.
- Paid-tier standard prices in **USD**: `gemini-3.5-flash` $1.50 per 1M input tokens and $9.00 per 1M output tokens, "including thinking tokens"; `gemini-embedding-001` $0.15 per 1M input tokens. The cost code therefore counts thinking tokens as output.
- Free-tier content is used to improve Google's products; paid-tier content is not. **Use a paid-tier key only.** This matters for BR-SEC-03: hosted environments analyse open-source reference systems only, and proprietary code needs the provider's terms checked first.
- Structured output (`response_json_schema`) combined with tools is documented for Gemini 3 only, and labelled **Preview**, for `gemini-3.1-pro-preview` and `gemini-3.5-flash`. A provider swap to an older model loses that combination.
- Gemini 3 function calling uses thought signatures. The documentation says the SDKs handle them. The adapter keeps the model's `Content` object in `ModelMessage.raw` and replays it unchanged.

## Verified in code, not against the live service

The adapter was written against the field names of `google-genai` 3.9.0, read from the installed package (config, usage metadata, function-call and embedding types). No live call has been made: CI has no key, and there was none in the build environment. These are **unverified until a first live smoke test**:

- That `gemini-3.5-flash` accepts `response_json_schema` together with function declarations in one request.
- The role (`user`) used for function-result turns, and replay of `raw` content across turns.
- Embedding batch limits (the adapter batches 100 texts, an unverified guess) and whether `usage_metadata` is returned for embeddings (otherwise tokens are estimated at one per four characters).
- Whether a low temperature is advisable for Gemini 3. The default is 0.2 (`LLM_TEMPERATURE`) because AGENTS.md asks for a low value; check Google's guidance before the first live eval.

## Consequences

- Prices are configured in **INR** (`LLM_INPUT_PRICE_INR_PER_1M`, `LLM_OUTPUT_PRICE_INR_PER_1M`, `EMBED_PRICE_INR_PER_1M`). Converting the USD prices needs an exchange rate that the owner supplies; the repository holds none. Zero prices are allowed in code, and live evals must refuse to start with them (AGENTS.md section 10).
- Embeddings are requested at `EMBED_DIMENSIONS` (768, OQ-4) and L2-normalised by the adapter. Whether truncated vectors need that is not confirmed by the pages read; normalising is harmless for cosine search.
- `EGRESS_MODE=none` refuses hosted providers at startup. `openai_compat` counts as hosted unless its base URL is loopback, a private address or `host.docker.internal` (OQ-9).
- Call stack, outermost first: masking, recording, resilience, provider. Secrets are masked at the model boundary even though tools mask too (BR-SEC-01). Every call, including failures, is recorded with model, prompt version and hash, temperature, tokens, latency and INR cost (BR-OR-04).
- Provider errors never produce findings. Transient errors (429, 5xx, timeouts, transport) retry with jittered backoff and open a circuit breaker; everything else fails at once.

## Local provider: `openai_compat` (added 2026-12-11)

- `services/api/llm/openai_compat.py` speaks the OpenAI chat-completions and embeddings shapes over httpx, so Ollama, vLLM, llama.cpp server and LM Studio all work. Chat and embeddings are chosen separately (`LLM_PROVIDER`, `EMBED_PROVIDER`, `LLM_BASE_URL`, `EMBED_BASE_URL`), so Gemini chat with local embeddings is possible.
- Ollama's documentation lists tools, `response_format` and `/v1/embeddings` (with `dimensions`) as supported, and lists `tool_choice` as unsupported; the adapter never sends it. It does **not** confirm `json_schema` response format, or schema plus tools in one request.
- Unverified until `scripts/local_llm_smoke.py` is run on the target machine: structured output with a schema, a tool call from the chosen model, schema plus tools together, embedding dimensions honoured, and speed. A small model that emits broken tool arguments makes the run fail (never a guessed call).
- **Smoke result, 2026-12-11** (owner's laptop, Ollama, CPU only: Core Ultra 9 285H, 32 GB; chat `ornith:9b`, embeddings `embeddinggemma` at 768 dims). Chat 33.5 s (includes model load; 184 output tokens for a one-word reply, so the model probably emits reasoning tokens), structured output 7.1 s and valid, tool call 16.1 s and correct, embeddings 3.8 s and 768 dims. **Schema plus tools in one request failed**: the model did not return a tool call when a response schema was also set. Consequence: against this provider an agent must call tools first and request the final structured result in a separate call without tools. Gemini 3.5 Flash documents the combination as supported (Preview), so the agent loop must not depend on it for either provider. The smoke run proves shapes work, not that the model's analysis is any good; that is measured by evals.
- Embeddings from a different model live in a different vector space: changing `EMBED_MODEL` needs a re-index (per-snapshot indexes, so a new snapshot).

## Alternatives considered

- **Raw REST over httpx:** no new SDK, but the Gemini 3 function-calling request and response shapes were not confirmed in the pages read (the documentation now leads with a newer "Interactions" API). Guessing them is worse than using the SDK.
- **A different hosted provider:** not evaluated; the owner chose Gemini on 2026-12-09.
