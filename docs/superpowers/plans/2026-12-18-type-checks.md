# Type-specific Fields and Checks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After field extraction, pull type-specific fields for invoices, contracts and meeting notes, run deterministic pass/warn/fail checks, and show them live, in the report, the PDF and the UI.

**Architecture:** Pydantic schemas for typed fields in `schemas.py`; offline regex extractors in `local_ai.py`; pure check functions plus the step entry point in a new `checks.py`; a new `run_checks` pipeline step stores results in `reports.structured` (no migration); `report.py` and the React report view render them.

**Tech Stack:** Python 3.11, FastAPI, Pydantic v2, reportlab, pytest; React 18 + TypeScript.

**Spec:** `docs/superpowers/specs/2026-12-18-type-checks-design.md`

## Global Constraints

- Every AI call goes through `AIRouter.run(...)` with a `local_fn` fallback and `schema=`.
- Every query on user data filters by `owner`.
- Tests run offline (local provider). `cd backend && pytest -q` and `cd frontend && npm run build` pass after every task.
- The LLM only extracts values; Python decides check status.
- Missing values give `warn`, never `fail`. Numeric tolerance 0.01.
- Work on branch `feat/type-checks` (create it from `main` before Task 1). One commit per task.

## Review Focus

1. Tax rate given as `8` instead of `0.08`: treat a rate > 1 as a percent (Task 1 test `test_tax_rate_as_percent`).
2. Report stored before this feature (no `checks` key): API, PDF and UI still render (Task 5 test `test_pdf_without_checks`, Task 6 optional field).
3. Invoice with no line items or no total: warns, never crashes (Task 1 test `test_invoice_missing_values_warn`).
4. Due date relative to "today": checks take `today: date` so tests do not rot (Task 1 `test_due_date_past_warns`).
5. Unparseable date strings ("end of Q1"): `parse_date` returns `None`, check warns (Task 1 `test_parse_date`).

---

### Task 1: Typed schemas, date helper and invoice checks

**Files:**
- Modify: `backend/app/schemas.py`
- Create: `backend/app/checks.py`
- Test: `backend/tests/test_checks.py`

**Interfaces:**
- Produces in `schemas.py`:
  - `LineItem(description: str = "", quantity: float | None = None, unit_price: float | None = None, line_total: float | None = None)`
  - `InvoiceFields(invoice_number: str = "", currency: str = "", line_items: list[LineItem] = [], subtotal: float | None, tax_rate: float | None, tax_amount: float | None, total: float | None, issue_date: str = "", due_date: str = "")`
  - `ContractFields(start_date: str = "", end_date: str = "", term_months: int | None, auto_renews: bool | None, notice_period_days: int | None, termination_fee: str = "", governing_law: str = "", signatories: list[str] = [])`
  - `MeetingAction(task: str, owner: str = "", due_date: str = "")`, `MeetingFields(action_items: list[MeetingAction] = [])`
  - `Check(id: str, label: str, status: Literal["pass", "warn", "fail"], detail: str)`
- Produces in `checks.py`:
  - `parse_date(text: str) -> date | None` — accepts ISO `2026-12-31`, `31 December 2026`, `01 Dec 2026`, `December 31, 2026`; anything else `None`.
  - `money(value: float, currency: str) -> str` — `USD`/`$`→`$`, `EUR`→`€`, `GBP`→`£`, empty→`$`, other codes→`"PKR "`; format `f"{sym}{value:,.2f}"`.
  - `check_invoice(f: InvoiceFields, today: date) -> list[Check]` — ids in order: `line_math`, `lines_sum`, `tax_math`, `total_math`, `due_date`.

- [ ] **Step 1: Write failing tests** in `test_checks.py`:
  - `test_parse_date`: `parse_date("31 December 2026") == date(2026,12,31)`; same for `"2026-12-31"`, `"December 31, 2026"`; `parse_date("end of Q1") is None`.
  - `test_northwind_invoice_passes`: lines 4800/1200/950 (quantity None), subtotal 6950, tax_rate 0.08, tax_amount 556, total 7506, due `"31 December 2026"`, today `date(2026,12,18)` → all five statuses `pass`.
  - `test_lines_sum_mismatch_fails`: lines 6000/4200/2200, subtotal 12500 → `lines_sum` is `fail` and its detail == `"Line items sum to $12,400.00, but the subtotal says $12,500.00."`
  - `test_line_math_fails`: one line qty 2, unit 100, line_total 250 → `line_math` `fail`.
  - `test_tax_rate_as_percent`: tax_rate 8 with subtotal 6950, tax 556 → `tax_math` `pass`.
  - `test_invoice_missing_values_warn`: `InvoiceFields()` → every status is `warn`.
  - `test_due_date_past_warns`: due `"31 December 2026"`, today `date(2027,1,5)` → `due_date` `warn`, detail contains `"has passed"`.
- [ ] **Step 2: Run** `cd backend && pytest tests/test_checks.py -q` → FAIL (import error).
- [ ] **Step 3: Implement** the schemas and the three functions. Rules: `line_math` checks only lines with all three numbers (none such → `pass` "No quantities to check" if lines exist, else warn); `lines_sum` compares sum of `line_total` to `subtotal` (fallback `total` when subtotal missing and no tax); `tax_math` needs subtotal + rate + amount; `total_math` is subtotal + tax_amount (tax 0 if None) vs total; `due_date` missing/unparseable → warn, past → warn `"Due date 31 Dec 2026 has passed."`, else pass.
- [ ] **Step 4: Run** `pytest tests/test_checks.py -q` → PASS; `pytest -q` → all pass.
- [ ] **Step 5: Commit** `git add backend/app/schemas.py backend/app/checks.py backend/tests/test_checks.py && git commit -m "feat(checks): typed invoice fields and invoice checks"`

### Task 2: Contract and meeting checks

**Files:**
- Modify: `backend/app/checks.py`
- Test: `backend/tests/test_checks.py`

**Interfaces:**
- Consumes: `ContractFields`, `MeetingFields`, `Check`, `parse_date` (Task 1).
- Produces: `check_contract(f: ContractFields, today: date) -> list[Check]` with ids `term`, `renewal`, `termination_fee`, `governing_law`, `signatories`; `check_meeting(f: MeetingFields) -> list[Check]` with ids `owners`, `due_dates`.

- [ ] **Step 1: Write failing tests:**
  - `test_contract_renewal_deadline`: start `"5 November 2026"`, term_months 12, auto_renews True, notice 60 → `renewal` is `warn`, detail == `"Auto-renews on 5 Nov 2027; give notice by 6 Sep 2027."` (end date = start + term when end_date empty; notice deadline = end − notice days).
  - `test_contract_no_law_warns`: `ContractFields()` → `governing_law` and `signatories` are `warn`, `term` is `warn`.
  - `test_contract_termination_fee_warns`: termination_fee `"$5,000"` → `termination_fee` `warn`; empty → `pass`.
  - `test_meeting_missing_owners`: 5 actions, 3 without owner → `owners` `warn`, detail == `"3 of 5 action items have no owner."`
  - `test_meeting_all_complete_passes`: 2 actions with owner and due date → both `pass`.
  - `test_meeting_no_actions_warns`: empty → both `warn`.
- [ ] **Step 2: Run** `pytest tests/test_checks.py -q` → FAIL.
- [ ] **Step 3: Implement** both functions. Month arithmetic for start + term: add months with day clamped to month length (no new dependency).
- [ ] **Step 4: Run** `pytest -q` → PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(checks): contract and meeting-notes checks" -- backend/app/checks.py backend/tests/test_checks.py`

### Task 3: Offline extractors for typed fields

**Files:**
- Modify: `backend/app/local_ai.py`
- Test: `backend/tests/test_checks.py`

**Interfaces:**
- Consumes: `InvoiceFields`, `ContractFields`, `MeetingFields` (Task 1).
- Produces: `local_ai.invoice_fields(text: str) -> InvoiceFields`, `local_ai.contract_fields(text: str) -> ContractFields`, `local_ai.meeting_fields(text: str) -> MeetingFields`.

- [ ] **Step 1: Write failing tests** that load sample text with `app.ingestion.extract_text` from `samples/`:
  - `test_local_invoice_fields_northwind`: 3 line items with totals 4800, 1200, 950; subtotal 6950; tax_rate 0.08; tax_amount 556; total 7506; due_date `"31 December 2026"`.
  - `test_local_contract_fields_msa`: start_date contains `"5 November 2026"`, term_months 12, auto_renews True, notice_period_days 60, governing_law contains `"England and Wales"`.
  - `test_local_meeting_fields_notes`: `len(action_items) >= 1`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** with regexes over lines. Invoice line item = a line ending `- <money>` that is not a subtotal/tax/total line; tax rate from `Tax (8%)`; parse money with the existing `MONEY_RE` and strip symbols/commas. Contract: number words `twelve`→12 for terms (map one–twenty-four), `renews automatically` → True, `(\d+) days written notice`. Meeting: lines under an "Action items" heading or matching `ACTION_HINTS`; owner = leading `Name:` or `(Name)` or `Name will`; due = `DATE_RE` match.
- [ ] **Step 4: Run** `pytest -q` → PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(local-ai): offline typed-field extractors" -- backend/app/local_ai.py backend/tests/test_checks.py`

### Task 4: `run_checks` pipeline step and error sample

**Files:**
- Modify: `backend/app/checks.py`, `backend/app/pipeline.py`, `scripts/make_samples.py`, `backend/tests/test_api.py`
- Create: `samples/acme-invoice-error.pdf` (generated)

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces: `checks.run_type_checks(document_type: str, text: str, router: AIRouter, owner: str, job_id: str, today: date) -> tuple[dict, list[Check]]` (type_fields dump, checks); `checks.summarize_checks(document_type: str, checks: list[Check]) -> str`. `STEPS` gains `"run_checks"` after `"extract_fields"`. `reports.structured` gains keys `"type_fields"` and `"checks"` (list of `Check.model_dump()`).

- [ ] **Step 1: Add** `invoice_error_pdf(path)` to `make_samples.py` (same layout as `invoice_pdf`; issuer "Acme Print Supplies Ltd", invoice `INV-2026-0977`, lines `$6,000.00`, `$4,200.00`, `$2,200.00`, `Subtotal: $12,500.00`, `Tax (8%): $1,000.00`, `Total amount due: $13,500.00`, due `15 January 2027`) and call it from `main`. Run `python scripts/make_samples.py`.
- [ ] **Step 2: Write failing tests** in `test_api.py`:
  - extend `test_pipeline_produces_report`: `"run_checks"` is in step names; for invoice, every check status is `"pass"` except `due_date` may be `pass` or `warn`.
  - `test_error_invoice_flags_mismatch`: upload `acme-invoice-error.pdf`; the `lines_sum` check is `fail`; the `run_checks` step detail contains `"1 failed"`.
  - `test_summarize_checks` (in `test_checks.py`): pass/pass/fail for `invoice` → `"invoice: 2 passed, 1 failed"`; empty list for `"report"` → `"no checks for this document type"`.
- [ ] **Step 3: Run** `pytest -q` → new tests FAIL.
- [ ] **Step 4: Implement.** `run_type_checks` maps type → (schema, local extractor, check fn); unknown type → `({}, [])` with no AI call. One `router.run(task="extract", schema=..., local_fn=lambda: extractor(text), prompt=...)`; prompt asks for the schema fields from the `<document>` with numbers as plain numbers (no symbols) and dates as written. In `pipeline.py` add `do_checks` between fields and summary storing `state["type_fields"]`, `state["checks"]`; `do_report` writes both into `structured` (Task 5 passes them to `render_markdown`). Dates in check details use `f"{d.day} {d:%b %Y}"` (e.g. `5 Nov 2027`). `summarize_checks` omits zero counts and uses "warning(s)".
- [ ] **Step 5: Run** `pytest -q` → PASS.
- [ ] **Step 6: Commit** `git commit -m "feat(pipeline): run_checks step and error-invoice sample" -- backend/app scripts/make_samples.py samples/acme-invoice-error.pdf backend/tests`

### Task 5: Checks in Markdown and PDF reports

**Files:**
- Modify: `backend/app/report.py`, `backend/app/main.py`, `backend/app/pipeline.py`
- Test: `backend/tests/test_checks.py`

**Interfaces:**
- Consumes: `Check`.
- Produces: `render_markdown(..., checks: Sequence[Check] = ())` and `render_pdf(..., checks: Sequence[Check] = ())`. Markdown section `## Checks` right after the header table, a table `| Result | Check | Detail |` with result `✅ Pass` / `⚠️ Warning` / `❌ Fail`; omitted entirely when `checks` is empty.

- [ ] **Step 1: Write failing tests:** `test_markdown_has_checks` (a `fail` check renders `"❌ Fail"` and its detail under `"## Checks"`); `test_markdown_no_checks_section` (empty → no `"## Checks"`); `test_pdf_without_checks` (call `render_pdf` with no `checks` → bytes start with `b"%PDF"`); `test_pdf_with_checks` (renders, starts `b"%PDF"`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** PDF: same table after the header table, words "Pass/Warning/Fail" (reportlab base fonts lack emoji), `Fail` cell text red `#b42318`, `Warning` `#b54708`. `pipeline.do_report` passes `state["checks"]` to `render_markdown`; `main.download_report` passes `[Check.model_validate(c) for c in structured.get("checks") or []]`.
- [ ] **Step 4: Run** `pytest -q` → PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(report): checks section in markdown and PDF" -- backend/app backend/tests`

### Task 6: UI badges, step label and docs

**Files:**
- Modify: `frontend/src/api.ts`, `frontend/src/App.tsx`, `frontend/src/styles.css`, `README.md`, `CLAUDE.md`, `docs/ARCHITECTURE.md` (step list only)

**Interfaces:**
- Consumes: `structured.checks` from the report API.
- Produces: TS `type Check = { id: string; label: string; status: "pass" | "warn" | "fail"; detail: string }`; `Report.structured` gains `checks?: Check[]`.

- [ ] **Step 1: Implement.** `STEP_LABELS.run_checks = "Run checks"`. New `ChecksPanel` component at the top of the report view: hidden when `checks` is missing or empty; header shows counts ("4 passed · 1 failed"); each row = badge (Pass/Warning/Fail, colour plus text, not colour alone) + label + detail. Fail rows first. Styles use existing tokens in `styles.css`.
- [ ] **Step 2: Docs.** README: "six-step" → "seven-step", add a Features row "Automatic checks", list `acme-invoice-error.pdf` in samples. CLAUDE.md: update the test count to the new `pytest -q` total. Architecture step list adds `run_checks`.
- [ ] **Step 3: Verify.** `cd frontend && npm run build` → success. `cd backend && pytest -q` → all pass. Start backend + frontend, upload `acme-invoice-error.pdf`, see the live "Run checks" step and a red Fail badge; check 375px and 1440px widths, zero console errors.
- [ ] **Step 4: Commit** `git commit -m "feat(web): checks panel and run_checks step label" -- frontend/src README.md CLAUDE.md docs/ARCHITECTURE.md`
