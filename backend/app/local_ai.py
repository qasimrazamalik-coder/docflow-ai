"""Deterministic, offline implementations of every AI task.

Used when no API key is configured, when a user's token budget is spent, and as the fallback when a hosted model
fails or returns invalid output. Quality is lower than an LLM, but the app always works and costs nothing.
"""

import re
from collections import Counter

from .retrieval import tokenize
from .schemas import (
    Amount,
    ContractFields,
    ExtractedInfo,
    Insights,
    InvoiceFields,
    LineItem,
    MeetingAction,
    MeetingFields,
)

SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])|\n+")
DATE_RE = re.compile(
    r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|"
    r"(?:\d{1,2}\s+)?(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|"
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s+\d{4})\b",
    re.IGNORECASE,
)
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
MONEY_RE = re.compile(
    rf"(?:(?:USD|EUR|GBP|PKR|AED|SAR|Rs\.?)[ ]?|[$€£])[ ]?(?:{_NUM})(?:[ ]?(?:k|m|million|billion)\b)?"
    rf"|\b(?:{_NUM})[ ]?(?:USD|EUR|GBP|PKR|AED|SAR|dollars)\b",
    re.IGNORECASE,
)
ATTENDEES_RE = re.compile(r"^(?:attendees|participants|present)\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
ORG_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&.'-]+(?:\s+[A-Z][A-Za-z0-9&.'-]+){0,4}\s+"
    r"(?:Inc\.?|LLC|Ltd\.?|Limited|Corp\.?|Corporation|GmbH|PLC|LLP|Co\.|Company|Group|Pvt\.?\s?Ltd\.?|FZ-?LLC|FZE))"
)
BETWEEN_RE = re.compile(r"\bbetween\s+(.{3,80}?)\s+(?:\(|and)\s+(.{3,80}?)(?:\(|,|\.|\n)", re.IGNORECASE)

TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "invoice": ("invoice", "bill to", "amount due", "subtotal", "tax", "payment terms", "invoice number"),
    "contract": ("agreement", "party", "parties", "hereby", "term", "termination", "governing law", "shall"),
    "report": ("report", "quarter", "findings", "analysis", "results", "revenue", "kpi", "performance"),
    "proposal": ("proposal", "scope", "deliverables", "timeline", "pricing", "we propose", "objectives"),
    "resume": ("experience", "education", "skills", "curriculum vitae", "resume", "employment"),
    "policy": ("policy", "employees must", "compliance", "procedure", "applies to", "violation"),
    "meeting_notes": ("meeting", "attendees", "agenda", "minutes", "action items", "next steps"),
    "letter": ("dear", "sincerely", "regards", "yours faithfully"),
}
ACTION_HINTS = re.compile(
    r"\b(must|shall|should|required|deadline|action|follow up|follow-up|next step|please|to do|assign)\b"
    r"|\bwill\b.+\bby\b|\bdue (?:on|by)\b",
    re.IGNORECASE,
)
RISK_HINTS = re.compile(
    r"\b(risk|penalt|late fee|terminat|liabilit|breach|delay|overdue|fail|decline|dropped|churn|dispute|indemn|"
    r"non-compliance|shortfall|deficit|exceed)\w*",
    re.IGNORECASE,
)


BULLET_RE = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+")


def unwrap(text: str) -> str:
    """Join hard-wrapped lines (a line break followed by a lowercase word) back into one sentence."""
    return re.sub(r"(?<=[A-Za-z0-9,;])\n(?=[a-z(])", " ", text)


def split_sentences(text: str) -> list[str]:
    parts = [" ".join(BULLET_RE.sub("", s).split()) for s in SENTENCE_RE.split(unwrap(text))]
    return [p for p in parts if 25 <= len(p) <= 600]


def rank_sentences(text: str, limit: int) -> list[str]:
    sentences = split_sentences(text)
    if not sentences:
        return []
    freq = Counter(tokenize(text))
    top = max(freq.values()) if freq else 1
    scored = []
    for pos, sentence in enumerate(sentences):
        terms = tokenize(sentence)
        if not terms:
            continue
        score = sum(freq[t] / top for t in terms) / (len(terms) ** 0.6)
        score *= 1.25 if pos < 3 else 1.0
        score *= 1.3 if MONEY_RE.search(sentence) else 1.0  # figures matter in business summaries
        scored.append((score, pos, sentence))
    best = sorted(scored, key=lambda s: -s[0])[:limit]
    return [s for _, _, s in sorted(best, key=lambda s: s[1])]


# Phrases that almost only appear in one document type count three times as much.
STRONG_KEYWORDS: dict[str, tuple[str, ...]] = {
    "invoice": ("invoice number", "amount due", "bill to", "invoice date"),
    "contract": ("this agreement", "governing law", "made on", "between", "terminate"),
    "meeting_notes": ("attendees", "agenda", "meeting notes", "minutes", "action items"),
    "resume": ("curriculum vitae", "work experience", "education"),
    "proposal": ("we propose", "scope of work", "deliverables"),
}


def classify(text: str) -> str:
    lowered = text[:20000].lower()
    scores = {kind: sum(lowered.count(k) for k in keys) for kind, keys in TYPE_KEYWORDS.items()}
    for kind, keys in STRONG_KEYWORDS.items():
        scores[kind] += 3 * sum(lowered.count(k) for k in keys)
    kind, score = max(scores.items(), key=lambda kv: kv[1])
    return kind if score >= 2 else "other"


def _title(text: str) -> str:
    for line in text.splitlines():
        line = line.strip(" #*-\t")
        if 3 <= len(line) <= 120 and any(ch.isalpha() for ch in line):
            return line
    return ""


def extract(text: str) -> ExtractedInfo:
    sample = text[:60000]
    parties: list[str] = []
    for a, b in BETWEEN_RE.findall(sample[:5000]):
        parties += [re.sub(r"\s*\(.*$", "", x).strip(" ,\"'") for x in (a, b)]
    parties += [m.strip() for m in ORG_RE.findall(sample)]
    for line in ATTENDEES_RE.findall(sample[:5000]):
        parties += [p.strip(" .") for p in line.split(",") if p.strip()]

    amounts = []
    for match in MONEY_RE.finditer(sample):
        start = max(0, match.start() - 60)
        context = " ".join(sample[start : match.start()].split()[-6:])
        amounts.append(Amount(value=match.group(0).strip(), context=context))
    unique_amounts: dict[str, Amount] = {}
    for amount in amounts:
        unique_amounts.setdefault(amount.value, amount)

    sentences = split_sentences(sample)
    return ExtractedInfo(
        document_type=classify(sample),  # type: ignore[arg-type]
        title=_title(sample),
        parties=parties,
        dates=list(dict.fromkeys(m.group(0) for m in DATE_RE.finditer(sample))),
        amounts=list(unique_amounts.values())[:12],
        key_points=rank_sentences(sample, 5),
        action_items=[s for s in sentences if ACTION_HINTS.search(s)][:6],
        risks=[s for s in sentences if RISK_HINTS.search(s)][:6],
    )


def summarize(text: str) -> str:
    return " ".join(rank_sentences(text, 4)) or text[:500]


def insights(summary: str, info: ExtractedInfo) -> Insights:
    recs: list[str] = []
    if info.action_items:
        recs.append(f"Assign owners and dates for the {len(info.action_items)} action item(s) identified.")
    if info.risks:
        recs.append(f"Review the {len(info.risks)} risk statement(s) flagged before approving or signing.")
    if info.amounts:
        recs.append("Reconcile the monetary amounts against your finance records.")
    if info.dates:
        recs.append("Add the key dates to the team calendar and set reminders.")
    if not recs:
        recs.append("No obvious follow-ups detected; file the document and its summary for reference.")
    questions = []
    if not info.parties:
        questions.append("Who are the responsible parties? None were identified automatically.")
    if not info.dates:
        questions.append("Are there deadlines that the document leaves implicit?")
    return Insights(executive_summary=summary, recommendations=recs, open_questions=questions)


NOT_FOUND = "The selected documents do not appear to answer this. The closest passages are cited below."
TERMINAL_RE = re.compile(r"[.!?]$")
INLINE_LABEL_RE = re.compile(r"^[^:]{1,40}:\s+\S")  # "Subtotal: $6,950.00" carries its own label


def stem(term: str) -> str:
    """Very light stemmer so 'terminate', 'termination' and 'terms'/'term' match each other."""
    term = term.removesuffix("'s")
    if len(term) > 3 and term.endswith("s") and not term.endswith("ss"):
        term = term[:-1]
    return term[:5] if len(term) > 5 else term


def _heading(line: str) -> str | None:
    """A section label such as 'Action items:' or '3. Term and termination', or None."""
    label = BULLET_RE.sub("", line).strip()
    if label.endswith(":") and len(label) <= 60:
        return label[:-1].strip()
    if BULLET_RE.match(line) and len(label.split()) <= 6 and not TERMINAL_RE.search(label) and ":" not in label:
        return label
    return None


def _passages(context: str) -> list[tuple[str, str]]:
    """(section heading, sentence) pairs; a heading applies to the lines below it until a blank line or the next one."""
    out: list[tuple[str, str]] = []
    heading = ""
    for index, line in enumerate(unwrap(context).split("\n")):
        if not line.strip():
            heading = ""
            continue
        label = _heading(line) if index else None  # the first line is usually the document title
        if label:
            heading = label
            continue
        if INLINE_LABEL_RE.match(BULLET_RE.sub("", line)):
            heading = ""  # a "Key: value" line ends a "Label:" list such as invoice line items
        out.extend((heading, sentence) for sentence in split_sentences(line))
    return out


def answer(question: str, contexts: list[str]) -> str:
    if not contexts:
        return "I could not find this in the selected documents."
    q_stems = {stem(t) for t in tokenize(question)}
    if not q_stems:
        return NOT_FOUND
    picked: list[tuple[float, int, str]] = []
    for ref, context in enumerate(contexts, start=1):
        for heading, sentence in _passages(context):
            heading_stems = {stem(t) for t in tokenize(heading)}
            matched = q_stems & ({stem(t) for t in tokenize(sentence)} | heading_stems)
            # Require two matching terms for longer questions, so one shared word is not passed off as an answer.
            if not matched or (len(q_stems) >= 3 and len(matched) < 2):
                continue
            score = len(matched) / len(q_stems)
            if q_stems & heading_stems:
                score += 0.1  # the passage sits in a section the question is about
            if len(sentence) < 50 and not TERMINAL_RE.search(sentence) and ":" not in sentence:
                score *= 0.5  # bare titles are weak evidence; "Key: value" facts are not
            shown = f"{heading}: {sentence}" if heading else sentence
            picked.append((score, ref, shown))
    if not picked:
        return NOT_FOUND
    top = max(p[0] for p in picked)
    best = [p for p in sorted(picked, key=lambda p: -p[0]) if p[0] >= top * 0.6][:3]
    lines = [f"{sentence} [{ref}]" for _, ref, sentence in best]
    return "Based on the documents:\n\n" + "\n".join(f"- {line}" for line in lines)


# --- Type-specific fields (offline). Values only; checks.py decides pass/warn/fail. ---

_SUBTOTAL_RE = re.compile(r"^\s*sub-?\s?total\b", re.IGNORECASE)
_TAX_RE = re.compile(r"^\s*(?:sales\s+)?(?:tax|vat|gst)\b", re.IGNORECASE)
_TOTAL_RE = re.compile(r"^\s*(?:grand\s+)?total\b|^\s*(?:amount|balance)\s+due\b", re.IGNORECASE)
_PRE_TAX_TOTAL_RE = re.compile(r"\b(?:excl\w*|before\s+tax|net|ex\.?\s*(?:vat|tax))\b", re.IGNORECASE)
_CHARGE_RE = re.compile(r"^\s*(?:shipping|delivery|postage|handling|freight|surcharge|service\s+fee|fees?)\b",
                        re.IGNORECASE)
_DISCOUNT_RE = re.compile(r"^\s*(?:discount|credit|rebate|less)\b", re.IGNORECASE)
_LINE_ITEM_RE = re.compile(rf"^(?P<desc>[^\n]+?)\s+[-\u2013:]\s+(?P<amount>{MONEY_RE.pattern})\s*$", re.IGNORECASE)
_RATE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_MAX_ITEM_LINE = 300  # real line items are short; skipping long lines keeps the scan linear on hostile input
_NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty twenty-one twenty-two twenty-three twenty-four".split())}


def parse_money(text: str) -> float | None:
    match = re.search(_NUM, text or "")
    return float(match.group(0).replace(",", "")) if match else None


def _last_money(line: str) -> float | None:
    """The line's last currency amount, so a rate such as '20%' is never read as the amount."""
    hits = MONEY_RE.findall(line)
    return parse_money(hits[-1]) if hits else None


def invoice_fields(text: str) -> InvoiceFields:
    lines = [line.strip() for line in text.splitlines()]
    subtotal_at = next((i for i, line in enumerate(lines) if _SUBTOTAL_RE.match(line)), None)
    items: list[LineItem] = []
    subtotal = tax_rate = tax_amount = other = None
    totals: list[tuple[str, float]] = []
    for i, line in enumerate(lines):
        after_subtotal = subtotal_at is not None and i > subtotal_at
        amount = _last_money(line) if len(line) <= _MAX_ITEM_LINE else None
        if i == subtotal_at:
            subtotal = amount
        elif _TAX_RE.match(line):
            if amount is not None:
                tax_amount = amount
            rate = _RATE_RE.search(line)
            if rate:
                tax_rate = float(rate.group(1)) / 100
        elif _TOTAL_RE.match(line):
            if amount is not None:
                totals.append((line, amount))
        elif after_subtotal and (_CHARGE_RE.match(line) or _DISCOUNT_RE.match(line)):
            if amount is not None:
                other = (other or 0) + (-amount if _DISCOUNT_RE.match(line) else amount)
        elif len(line) <= _MAX_ITEM_LINE:
            match = _LINE_ITEM_RE.match(line)
            if match:
                value = parse_money(match.group("amount"))
                if value is not None and _DISCOUNT_RE.match(line):
                    value = -value
                items.append(LineItem(description=match.group("desc").strip(), line_total=value))
    # The total the customer pays: 'grand' or 'incl.' first, else the last total line that is not a pre-tax total.
    total = next((v for line, v in totals if re.search(r"\bgrand\b|\bincl", line, re.IGNORECASE)), None)
    if total is None:
        payable = [v for line, v in totals if not _PRE_TAX_TOTAL_RE.search(line)]
        total = payable[-1] if payable else None
    number = re.search(r"invoice\s*(?:number|no\.?|#)\s*:?\s*([A-Z0-9][\w-]*)", text, re.IGNORECASE)
    due = None
    for hit in re.finditer(r"\b(?:payment\s+due|due\s+date|due\s+by|due)\b\s*:?\s*(.+)$", text,
                           re.IGNORECASE | re.MULTILINE):
        due = DATE_RE.search(hit.group(1))
        if due:
            break
    issued = re.search(r"invoice\s+date\s*:?\s*(.+)$", text, re.IGNORECASE | re.MULTILINE)
    issue_match = DATE_RE.search(issued.group(1)) if issued else None
    currency_hit = MONEY_RE.search(text)
    currency = ""
    if currency_hit:
        token = currency_hit.group(0).strip()
        currency = {"$": "USD", "€": "EUR", "£": "GBP"}.get(token[0], re.sub(r"[^A-Za-z]", "", token)[:3].upper())
    return InvoiceFields(
        invoice_number=number.group(1) if number else "",
        currency=currency,
        line_items=items,
        subtotal=subtotal,
        other_charges=other,
        tax_rate=tax_rate,
        tax_amount=tax_amount,
        total=total,
        issue_date=issue_match.group(0) if issue_match else "",
        due_date=due.group(0) if due else "",
    )


def contract_fields(text: str) -> ContractFields:
    flat = " ".join(text.split())
    term_months = None  # first "<n> months" that is a number, so "1.5% per month" is skipped
    for word in re.findall(r"\b(\d{1,2}|[a-z]+(?:-[a-z]+)?)\s*(?:\(\d+\)\s*)?months?\b", flat, re.IGNORECASE):
        word = word.lower()
        term_months = int(word) if word.isdigit() else _NUMBER_WORDS.get(word)
        if term_months:
            break
    start = re.search(rf"(?:from|commenc\w*\s+on|effective\s+(?:from|on)?|made on)\s+({DATE_RE.pattern})",
                      flat, re.IGNORECASE)
    end = re.search(rf"(?:until|ends? on|expires? on|terminates? on)\s+({DATE_RE.pattern})", flat, re.IGNORECASE)
    notice = re.search(r"(\d+)\s*(?:calendar\s+)?days'?\s*(?:prior\s+)?(?:written\s+)?notice", flat, re.IGNORECASE)
    if re.search(r"(?:renews?|renewed)\s+automatically|auto(?:matic(?:ally)?)?[- ]renew", flat, re.IGNORECASE):
        auto_renews: bool | None = True
    elif re.search(r"(?:will|shall)\s+not\s+renew|no\s+automatic\s+renewal", flat, re.IGNORECASE):
        auto_renews = False
    else:
        auto_renews = None
    fee = re.search(rf"(?:termination|cancellation|early\s+exit)\s+fee\s+(?:of\s+)?({MONEY_RE.pattern})", flat,
                    re.IGNORECASE)
    law = re.search(r"governing\s+law\s*[|:]\s*([^\n|]+)", text, re.IGNORECASE) or re.search(
        r"governed\s+by\s+the\s+laws?\s+of\s+([A-Z][\w ,&]+?)(?:\.|;|$)", flat)
    signed = re.findall(r"^\s*(?:signed(?:\s+by)?|signature)\s*[|:]\s*(.+)$", text, re.IGNORECASE | re.MULTILINE)
    return ContractFields(
        start_date=start.group(1) if start else "",
        end_date=end.group(1) if end else "",
        term_months=term_months,
        auto_renews=auto_renews,
        notice_period_days=int(notice.group(1)) if notice and int(notice.group(1)) <= 3650 else None,
        termination_fee=fee.group(1) if fee else "",
        governing_law=law.group(1).strip() if law else "",
        signatories=[s.strip() for s in signed if s.strip()],
    )


_OWNER_RE = re.compile(r"^(?:(?P<colon>[A-Z][a-z]+(?: [A-Z][a-z]+)?)\s*:\s+|(?P<verb>[A-Z][a-z]+)\s+"
                       r"(?:will|must|should|to|is to|needs to)\b)")


def meeting_fields(text: str) -> MeetingFields:
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines)
                  if re.match(r"^\s*(?:action items|actions|next steps|to-?dos?)\s*:?\s*$", line, re.IGNORECASE)), None)
    candidates: list[str] = []
    if start is not None:
        for line in lines[start + 1:]:
            if not line.strip():
                if candidates:
                    break
                continue
            if not BULLET_RE.match(line) and candidates:
                break
            candidates.append(BULLET_RE.sub("", line).strip())
    else:
        candidates = [BULLET_RE.sub("", line).strip() for line in lines
                      if BULLET_RE.match(line) and ACTION_HINTS.search(line)]
    actions = []
    for task in candidates[:20]:
        owner = _OWNER_RE.match(task)
        paren = re.search(r"\(([A-Z][a-z]+(?: [A-Z][a-z]+)?)\)", task)
        due = DATE_RE.search(task)
        actions.append(MeetingAction(
            task=task[:300],
            owner=(owner.group("colon") or owner.group("verb")) if owner else (paren.group(1) if paren else ""),
            due_date=due.group(0) if due else "",
        ))
    return MeetingFields(action_items=actions)
