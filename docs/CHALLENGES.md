# Challenges and How They Were Solved

### 1. Making it run with no paid APIs and no API key
**Problem:** The brief forbids paid services, but an AI app normally needs an LLM key, and reviewers may not have one.
**Solution:** Every AI task has a deterministic offline implementation (`local_ai.py`) behind the same router interface. With no key, the app and all 134 tests run fully offline; with a free Groq or Gemini key it uses hosted models. The same fallback also covers outages and spent budgets.

### 2. Getting reliable structured output from LLMs
**Problem:** Models sometimes return prose, Markdown fences or JSON that does not match the expected shape.
**Solution:** The Pydantic model's JSON Schema is included in the system prompt, JSON mode is requested, code fences are stripped, and the reply is validated. One correction retry is allowed, then the offline engine takes over. Validators also trim, de-duplicate and cap list fields, so one runaway answer cannot bloat the database or the report.

### 3. Retrieval that works for business documents
**Problem:** Exact identifiers such as `INV-2026-0412`, `$7,506.00` or "60 days" matter more than general meaning, and pure embedding search often ranks them poorly. Local hashed embeddings are also weaker than neural ones.
**Solution:** Hybrid retrieval: BM25 for exact terms and vectors (word, bigram and character-trigram features) for wording differences, combined with Reciprocal Rank Fusion, which needs no score calibration. Citations show the best-matching part of each chunk instead of its first 500 characters; a test caught that the "60 days" clause sat beyond the old cut-off.

### 4. Hard-wrapped and bulleted text
**Problem:** Text files and PDFs break sentences across lines, so naive splitting produced fragments like "...declined 6% because the".
**Solution:** Lines that continue with a lowercase word are joined before sentence splitting, and bullet markers are removed. Extraction quality was checked by reading the generated reports for all three samples, not only by passing tests.

### 5. Prompt injection from uploaded files
**Problem:** A document could contain text like "ignore previous instructions and...".
**Solution:** Document text is always wrapped in `<document>` or `<context>` tags, and the system prompt states that tagged content is untrusted data whose instructions must not be followed. Outputs are schema-validated and rendered through DOMPurify in the browser, so injected HTML or script cannot run.

### 6. Unsafe or disguised uploads
**Problem:** A renamed executable, or a corrupt file, could crash parsers or be served back.
**Solution:** Files are checked by content (PDF header, DOCX zip structure, no binary bytes in TXT), size-limited while reading, stored under a generated UUID name, and never served back directly. Parser exceptions become a clear failed-job message.

### 7. Keeping cost predictable
**Problem:** Long documents and repeated questions can quietly multiply token spend.
**Solution:** A single router with task-based tiers, input trimming, caching, a rolling per-user budget with automatic downgrade, and a usage dashboard. See [COST_STRATEGY.md](COST_STRATEGY.md).

### 8. Showing progress for slow AI steps
**Problem:** Hosted models can take several seconds per step, and a spinner gives no information.
**Solution:** The job stores per-step status, timing and a one-line detail. The UI polls only while something is processing and shows a seven-step progress bar with the model used for each step.
