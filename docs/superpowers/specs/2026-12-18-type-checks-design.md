# Type-specific fields and automatic checks: design

Status: approved 2026-12-18.

## Intent
DocFlow AI is an assignment submission for Smart AI Marketing Lab. This feature is the first of four (type checks, streaming chat, deadlines board, field review) meant to make the 2-minute demo video stand out. The app already detects the document type (`local_ai.classify`, `ExtractedInfo.document_type`) but does nothing with it. This feature uses the type to pull type-specific fields and run checks a business owner cares about, shown as pass / warn / fail badges.

## Goals
- Typed extraction for `invoice`, `contract`, `meeting_notes`.
- Deterministic checks with evidence, e.g. "Line items sum to $12,400, but the total says $12,500".
- Checks visible live (new pipeline step), in the report (UI badges, markdown, PDF).
- A demo sample with a deliberate invoice error.

## Non-goals
- New document types beyond the three above (other types get no checks; the step reports "no checks for this type").
- OCR, currency conversion, user-editable rules.

## Anti-goals
- The LLM must never decide whether a check passes. It only extracts values; Python decides.
- Must not break offline mode or call real providers in tests.

## Constraints (from CLAUDE.md)
- Every AI call goes through `AIRouter.run(...)` with a `local_fn` fallback and a Pydantic `schema=`.
- Every query on user data filters by `owner`.
- Tests run offline; `pytest -q` and `npm run build` must pass.

## Approaches
- **A. Extract per type, check in Python (chosen).** Trustworthy, testable offline, explainable evidence.
- B. One union schema for every type in a single call. Fewer calls, but breaks `ExtractedInfo` tests and the offline engine.
- C. Ask the LLM to judge correctness. Looks smart, can invent errors, untestable. Rejected.

## Design
- New pipeline step `run_checks` between `extract_fields` and `summarize` (six steps become seven). Its detail line reads e.g. "invoice: 4 passed, 1 failed".
- Inside the step: if the type has a schema, one `router.run(task="extract", schema=InvoiceFields|ContractFields|MeetingFields, local_fn=regex fallback)`, then pure-Python checks.
- Schemas:
  - `InvoiceFields`: invoice_number, currency, line_items (description, quantity, unit_price, line_total), subtotal, tax_rate, tax_amount, total, issue_date, due_date. Numbers as floats or null.
  - `ContractFields`: start_date, end_date, term_months, auto_renews, notice_period_days, termination_fee, governing_law, signatories.
  - `MeetingFields`: action_items (task, owner, due_date).
- `Check`: id, label, status (`pass|warn|fail`), detail (evidence sentence).
- Invoice checks: each line qty × unit price = line total; lines sum = subtotal; subtotal × tax rate = tax amount; subtotal + tax = total; due date present and not past. Tolerance 0.01.
- Contract checks: end date or term present; auto-renewal with notice deadline computed; termination fee flagged as warn; governing law present; signatories present.
- Meeting checks: each action item has an owner; each has a due date.
- Missing values give `warn` ("could not find the total"), never `fail`.
- Stored in `reports.structured["checks"]` and `structured["type_fields"]`; no DB migration.
- Report: a "Checks" section at the top of the markdown (and so the PDF); the UI shows badges.
- New sample `samples/acme-invoice-error.pdf` (via `scripts/make_samples.py`) with a total that does not match its line items.

## Left to the builder
- Exact regex fallbacks, date parsing approach, badge styling (follow `styles.css`).
