# Cost-Aware AI Strategy

All AI calls go through one place, `AIRouter.run` in `backend/app/llm.py`. That makes cost a property of the system rather than of individual features.

## 1. Model selection by task

| Task | Default tier | Reason |
|---|---|---|
| Field extraction | fast | Pattern-finding against a strict schema; small models do this well. |
| Summary | fast | Short output; quality difference is small for most business documents. |
| Insights and recommendations | smart | Reasoning task where a larger model is clearly better. It receives only the summary and the extracted fields, about 10x fewer tokens than the full document. |
| Q&A, factual | fast | "What is the total?" needs retrieval, not reasoning. |
| Q&A, analytical | smart | Questions with compare, why, risk, recommend, explain, evaluate, or long questions. |

Default models on Groq's free tier: `openai/gpt-oss-20b` (fast) and `openai/gpt-oss-120b` (smart). Prices in settings are used for estimates and can be changed per provider.

## 2. Token consumption controls

- **Input trimming.** Prompts are capped at `DOCFLOW_LLM_MAX_INPUT_TOKENS` (6,000 by default). Long documents keep the first 75% and last 25% of the allowed length, because titles, parties and totals usually sit at the start and end.
- **Output cap.** `max_tokens` is fixed (2048 by default; gpt-oss models spend part of it on hidden reasoning, and 900 cut JSON replies short).
- **Retrieval, not stuffing.** Q&A sends only the top passages (6 by default), never whole documents.
- **Compact second pass.** The expensive insights step never sees the raw document.
- **Low temperature (0.1)** keeps outputs short and consistent, which also makes caching more effective.

## 3. Caching

Each call is keyed by `sha256(task + model + prompt)`. A repeated question, or reprocessing an unchanged document, is served from cache at zero tokens. Cache hits are logged and shown on the usage page. The cache is a database table with a TTL (`llm_cache`), so every server instance shares it and it survives restarts and serverless cold starts. Only successful provider replies are cached; a fallback result is not, so a short outage is not remembered for an hour. Saving new AI settings clears it.

Tokens a provider used on an attempt that then failed (for example invalid JSON twice) are still recorded, as `<model> (failed) + local`, so the usage page shows the real bill.

## 4. Budgets and graceful degradation

Each user has a rolling 24-hour token budget (`DOCFLOW_USER_DAILY_TOKEN_BUDGET`, 200,000 by default). Before each call the router estimates the call's size:

1. If the user has enough budget, the task's default tier is used.
2. If a smart-tier call would use more than half of the remaining budget, it is downgraded to the fast tier.
3. If the budget cannot cover the call, the offline engine handles it at zero cost.

The app keeps working in every case; only output quality changes.

## 5. Reliability features that also save money

- Retries with backoff only on 429 and 5xx, at most two retries.
- One correction retry for invalid JSON, then fallback. This prevents loops that burn tokens.
- Output validated against Pydantic schemas, so a bad response is never stored and then regenerated later.

## 6. Visibility

`GET /api/usage` and the **Usage & cost** page show calls, input and output tokens, cache hits and estimated cost per operation and model, the 24-hour budget meter, and the active routing policy.

## 7. Rough unit economics

These are estimates, not measured figures. They assume a typical 3-page business document (about 2,500 tokens) and Groq list prices for the two default models.

| Step | Tier | Tokens in / out | Estimated cost |
|---|---|---|---|
| Extract fields | fast | ~3,300 / 400 | ~$0.0002 |
| Summarize | fast | ~2,700 / 150 | ~$0.00015 |
| Insights | smart | ~900 / 350 | ~$0.0008 |
| **Per document** | | ~7,800 tokens | **about $0.001** |

On free tiers the billed cost is $0, subject to the provider's rate limits. At these estimates, 10,000 documents a month would cost about $10 on paid tiers.

## 8. Further savings in production

- Provider-side prompt caching for the fixed system prompt.
- Batch APIs for overnight bulk processing, which are typically about half price.
- A small fine-tuned or distilled extractor for the most common document types.
- Skip the LLM entirely for high-confidence documents where the offline extractor fills every required field.
