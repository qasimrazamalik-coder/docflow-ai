# Clickable citations with a passage panel: design

Status: approved 2026-12-18.

## Intent
Feature 2 of 4 for the reviewer demo (type checks, streaming chat, deadlines board, field review). Streaming chat already ships (`/api/qa/stream`, follow-ups, cited sources). The gap: `[2]` in an answer is plain text, and the Sources list shows only a 420-character snippet. This feature makes every citation open the exact passage it came from, so a reviewer can check in one click that the answer is not made up.

## Goals
- `[n]` markers in a finished answer, and each item in its Sources list, are buttons.
- Clicking one opens a passage panel: file name, page, the full chunk text, the cited sentence highlighted, and Previous / Next passage links within the same document.
- Works the same for PDF, DOCX and TXT, and in offline mode.

## Non-goals
- Rendering the original PDF page (approach B, possible later on top of this panel).
- Clickable markers while an answer is still streaming: they turn into buttons when the `done` event brings the citations.
- Citations in the Compare view or in reports.

## Anti-goals
- Any way to read another user's passages.
- Injecting unsanitised HTML: answer text is model output and stays behind DOMPurify.

## Approaches
- **A. Passage panel (picked).** One owner-filtered endpoint returns the chunk; the frontend shows it in a side panel with the sentence highlighted. Same for every file type, no new dependency.
- B. Real PDF page with pdf.js: biggest wow, but PDF only, about 1 MB more, fragile highlighting, 2-3x the work.
- C. Scroll to the Sources item and flash it: frontend only, but still only the short snippet.

## Design
**Backend**
- `Citation` gets `sentence: str = ""`: the chunk sentence that best matches the question, picked by the same term overlap `best_snippet` already uses (new `best_sentence(text, query)` in `retrieval.py`). Older saved answers have no `sentence` and fall back to the snippet.
- New `GET /api/documents/{document_id}/chunks/{idx}` (`CurrentUser`), response model `Passage`: `document_id, filename, page, idx, text, prev_idx: int | None, next_idx: int | None, total: int`. The query filters `chunks.owner == user email`; a missing or foreign chunk returns 404 with the same message, so it reveals nothing.

**Frontend**
- After `renderMarkdown` (marked + DOMPurify), a post-pass walks text nodes outside `code`/`pre` and replaces `[n]` with `<button type="button" class="cite-ref" data-ref="n">` only when `n` is one of that answer's citation refs. Other `[n]` stay text. One click handler on the answer container (event delegation).
- Sources list items become buttons that open the same panel.
- `PassagePanel`: `role="dialog"`, labelled by the file name. At ≥1024px a right-side drawer next to the answers; below that a full-screen sheet. Esc and a Close button close it; focus moves into the panel on open and back to the clicked marker on close. Previous / Next fetch the neighbouring chunk.
- Highlight: find `sentence` in the chunk text (whitespace-normalised) and wrap it in `<mark>`, scrolled into view; if not found, try the snippet without its `... ` ends; if neither is found, show the text without a mark.
- States: loading, "This passage is no longer available." on 404 (document deleted or reprocessed), and a retry on other errors.

## Testing
- pytest: `best_sentence`; the endpoint returns the chunk with correct prev/next and total; another user's chunk and an unknown idx both 404; the Q&A response carries `sentence`.
- Playwright e2e: ask a question, click `[1]`, the "Source passage" dialog shows the cited file and a highlighted mark; Esc closes it.
- `pytest -q`, `npm run build`, and a look at 375px and 1440px with zero console errors.

## Left to the builder
Panel styling within the existing `styles.css` tokens; exact copy of loading and error text.
