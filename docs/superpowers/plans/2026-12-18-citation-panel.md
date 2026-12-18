# Clickable Citations with a Passage Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn every `[n]` in a finished answer, and every Sources item, into a button that opens the full cited passage with the cited sentence highlighted.

**Architecture:** The backend adds a `sentence` to each citation and one owner-filtered endpoint that returns a chunk with its neighbours. The frontend post-processes the sanitised answer HTML to turn known `[n]` markers into buttons, and shows a `PassagePanel` dialog that fetches the chunk and marks the sentence.

**Tech Stack:** FastAPI, Pydantic v2, SQLAlchemy Core, pytest (offline); React 18 + TypeScript + Vite, marked + DOMPurify, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-18-citation-panel-design.md`

## Global Constraints
- Every query on user data filters by `owner` (CLAUDE.md). A foreign chunk and a missing chunk return the same 404 detail: `"Passage not found"`.
- Answer HTML stays behind `DOMPurify.sanitize`; buttons are added to the sanitised DOM, never by string concatenation of model text.
- Offline mode must keep working; tests must not call real providers.
- `Citation.sentence` defaults to `""` so answers saved before this change still validate.
- Markers become buttons only for refs present in that answer's `citations`; others stay text.
- Before done: `cd backend && pytest -q`, `cd frontend && npm run build`, and a look at 375px and 1440px with zero console errors.

## Review Focus
1. Grouped and range markers such as `[1, 3]` and `[1–2]` (the backend's `cited_only` accepts both): each listed number that is a known ref becomes its own button; brackets and separators stay text.
2. `[n]` inside inline code or a code block stays text.
3. A sentence that spans a line break in the chunk, or differs only in whitespace, still gets marked (whitespace-normalised search).
4. Previous / Next at the first and last chunk: the button is disabled, not hidden, and no request is sent.
5. A citation whose document was deleted: the panel shows "This passage is no longer available." and focus still returns on close.

---

### Task 1: `best_sentence` and `Citation.sentence`

**Files:**
- Modify: `backend/app/retrieval.py`, `backend/app/schemas.py`, `backend/app/main.py` (`_retrieve`), `frontend/src/api.ts` (`Citation` type)
- Create: `backend/tests/test_citations.py`

**Interfaces:**
- Produces: `best_sentence(text: str, query: str) -> str` in `retrieval.py`; `Citation.sentence: str = ""`; TS `Citation.sentence?: string`.

- [ ] **Step 1: Write the failing tests** in `backend/tests/test_citations.py`. Reuse the helpers and fixtures from `test_api.py` (`from tests.test_api import auth, client, samples, upload  # noqa: F401`). The file must pass when run alone, and must not leave an extra invoice behind (a second invoice in the corpus broke `test_api`'s Q&A test before), so add a module fixture that uploads the invoice, waits for its job to complete the way `test_pipeline_produces_report` does, yields, and deletes it with `DELETE /api/documents/{id}`. Every test that calls `/api/qa` takes this fixture and scopes the question with `"document_ids": [doc["id"]]`.

```python
from app.retrieval import best_sentence

def test_best_sentence_picks_most_overlapping_sentence():
    text = "Shipping is free. The total amount due is 7,506.00 USD. Pay by wire."
    assert best_sentence(text, "What is the total amount due?") == "The total amount due is 7,506.00 USD."

def test_best_sentence_empty_query_returns_first_sentence():
    assert best_sentence("First one. Second one.", "") == "First one."

def test_best_sentence_caps_length():
    assert len(best_sentence("word " * 400, "word")) <= 300

def test_qa_citations_carry_sentence(client):
    headers = auth(client)
    body = client.post("/api/qa", headers=headers,
                       json={"question": "What is the total amount due on the invoice?"}).json()
    assert any("7,506.00" in c["sentence"] for c in body["citations"])
```

- [ ] **Step 2: Run to see them fail.** `cd backend && pytest tests/test_citations.py -q` → FAIL with `ImportError: cannot import name 'best_sentence'`.

- [ ] **Step 3: Implement.** `best_sentence` splits with the same `[^.!?\n]+[.!?]?` regex as `best_snippet`, scores by `len(set(tokenize(query)) & set(tokenize(sentence)))`, keeps the first best, returns it stripped and cut to 300 characters. Add `sentence: str = ""` to `Citation`. In `_retrieve`, set `sentence=best_sentence(h.chunk.text, body.question)`. Add `sentence?: string` to the TS type.

- [ ] **Step 4: Run.** `pytest tests/test_citations.py -q` → 4 passed; `pytest -q` → all pass.

- [ ] **Step 5: Commit.** `git commit -m "feat(qa): cite the best-matching sentence"` (with the files above).

### Task 2: Passage endpoint

**Files:**
- Modify: `backend/app/schemas.py`, `backend/app/main.py`, `frontend/src/api.ts`
- Test: `backend/tests/test_citations.py`

**Interfaces:**
- Consumes: `_owned_document(conn, document_id, owner)` is NOT used here (it says "Document not found"); write the chunk query directly.
- Produces: `Passage(document_id: str, filename: str, page: int | None, idx: int, text: str, prev_idx: int | None, next_idx: int | None, total: int)`; `GET /api/documents/{document_id}/chunks/{idx}` → `Passage`; TS `api.passage(documentId: string, idx: number): Promise<Passage>`.

- [ ] **Step 1: Write the failing tests.**

```python
def _first_citation(client, headers):
    body = client.post("/api/qa", headers=headers,
                       json={"question": "What is the total amount due on the invoice?"}).json()
    return body["citations"][0]

def test_passage_returns_full_chunk(client):
    headers = auth(client)
    c = _first_citation(client, headers)
    r = client.get(f"/api/documents/{c['document_id']}/chunks/{c['chunk']}", headers=headers)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["filename"] == c["filename"] and p["idx"] == c["chunk"]
    assert c["snippet"].strip(". ").split(" ... ")[0][:40] in p["text"]
    assert p["total"] >= 1
    assert p["prev_idx"] == (p["idx"] - 1 if p["idx"] > 0 else None)
    assert p["next_idx"] == (p["idx"] + 1 if p["idx"] < p["total"] - 1 else None)

def test_passage_is_owner_only(client):
    c = _first_citation(client, auth(client))
    other = auth(client, "viewer@docflow.ai", "viewer12345")  # second demo user in config.DEFAULT_DEMO_USERS
    r = client.get(f"/api/documents/{c['document_id']}/chunks/{c['chunk']}", headers=other)
    assert r.status_code == 404 and r.json()["detail"] == "Passage not found"

def test_passage_unknown_idx_404(client):
    headers = auth(client)
    c = _first_citation(client, headers)
    r = client.get(f"/api/documents/{c['document_id']}/chunks/99999", headers=headers)
    assert r.status_code == 404 and r.json()["detail"] == "Passage not found"

def test_passage_requires_auth(client):
    assert client.get("/api/documents/x/chunks/0").status_code == 401
```

- [ ] **Step 2: Run** `pytest tests/test_citations.py -q` → the 4 new tests FAIL (404 Not Found route / 405).

- [ ] **Step 3: Implement** the route next to `get_document`, with `CurrentUser`. One query joins `chunks` to `documents` for `filename`, filtered by `chunks.c.document_id == document_id`, `chunks.c.idx == idx`, `chunks.c.owner == user["email"]`; `total` is a `count()` of the owner's chunks for that document. `prev_idx`/`next_idx` derive from `idx` and `total` (chunk idx is contiguous from 0, as `pipeline.py` writes it). 404 `"Passage not found"` when no row. Add `api.passage` and the `Passage` TS type.

- [ ] **Step 4: Run** `pytest -q` → all pass.

- [ ] **Step 5: Commit** `feat(api): passage endpoint for cited chunks`.

### Task 3: Clickable markers and the passage panel

**Files:**
- Create: `frontend/src/citations.ts`
- Modify: `frontend/src/App.tsx` (`AskView`, new `PassagePanel`), `frontend/src/styles.css`, `frontend/e2e/app.spec.ts`

**Interfaces:**
- Consumes: `api.passage`, `Citation.sentence`.
- Produces: `linkCitations(html: string, refs: Set<number>): string` (input already sanitised; uses `DOMParser`, walks text nodes not inside `code`/`pre`, replaces each known number inside a `[...]` group with `<button type="button" class="cite-ref" data-ref="n" aria-label="Source n">n</button>`, returns `body.innerHTML`); `markSentence(text: string, sentence: string, snippet: string): { before: string; mark: string; after: string } | null` (whitespace-normalised search for `sentence`, then for `snippet` with leading/trailing `... ` removed).

- [ ] **Step 1: Write the failing e2e test** in `frontend/e2e/app.spec.ts`:

```ts
test("a citation opens its source passage", async ({ page }) => {
  await signIn(page);
  await uploadSample(page, "q4-marketing-review-notes.txt");
  await page.getByRole("button", { name: "Ask documents" }).click();
  await page.getByLabel("Question").fill("What paid media budget was proposed for Q1 2027?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const answer = page.locator(".answer").first();
  await expect(answer).toContainText("45,000");
  const ref = answer.getByRole("button", { name: "Source 1" }).first();
  await ref.click();
  const panel = page.getByRole("dialog", { name: /q4-marketing-review-notes\.txt/ });
  await expect(panel).toBeVisible();
  await expect(panel.locator("mark")).toContainText("45,000");
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(ref).toBeFocused();
});
```

- [ ] **Step 2: Run** `cd frontend && npm run e2e -- -g "source passage"` → FAIL (no "Source 1" button). If Chromium cannot install locally, record that and rely on CI's Playwright job for this step and Step 5.

- [ ] **Step 3: Implement.**
  - In `AskView`, render each finished answer as `linkCitations(renderMarkdown(a.answer), new Set(a.citations.map(c => c.ref)))`; the live streaming answer stays `renderMarkdown` only.
  - One `onClick` on the `.markdown` container: if `e.target.closest(".cite-ref")`, open the panel for that ref's citation, remembering the button as the return-focus element. Sources items become `<button className="cite-source">` wrapping the existing head and blockquote, opening the same panel.
  - `PassagePanel({ citation, onClose, returnFocus })`: `role="dialog"`, `aria-modal="true"`, `aria-labelledby` on a heading "Source passage — {filename}{, page n}". Fetches `api.passage(document_id, idx)` for the current idx (starts at `citation.chunk`); shows loading, the 404 text "This passage is no longer available.", or another error with a Retry button. Body renders `markSentence(...)` as text plus `<mark>` (React text nodes, no innerHTML), scrolled into view on load. Previous / Next disabled when `prev_idx`/`next_idx` is null; the mark only applies on the cited chunk. Esc and Close call `onClose`; focus moves to the Close button on open and to `returnFocus` on close.
  - Styles: `.cite-ref` as a small inline pill button; `.passage-panel` fixed right drawer `width: min(440px, 100%)` at ≥1024px, full-screen sheet below; `mark` uses the existing accent token.

- [ ] **Step 4: Build.** `npm run build` → success, no type errors.

- [ ] **Step 5: Run** `npm run e2e` → all pass, including the overflow test at 375px and 1440px.

- [ ] **Step 6: Look at it.** Start backend offline and frontend dev server, ask a question, click `[1]` at 1440px and at 375px; check the mark, Previous/Next, Esc, and zero console errors.

- [ ] **Step 7: Commit** `feat(web): clickable citations open the source passage`.

### Task 4: Docs

**Files:** `README.md` (Features row for Q&A, Tests paragraph, e2e list), `CLAUDE.md` (test count line), `docs/ARCHITECTURE.md` (Q&A flow, if it lists endpoints).

- [ ] **Step 1:** Mention clickable citations with the passage panel and `GET /api/documents/{id}/chunks/{idx}`; update the backend test count to the number `pytest -q` prints.
- [ ] **Step 2:** `pytest -q` and `npm run build` pass.
- [ ] **Step 3: Commit** `docs: clickable citations and passage endpoint`.
