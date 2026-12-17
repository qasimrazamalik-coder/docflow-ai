"""Deterministic, offline implementations of every AI task.

Used when no API key is configured, when a user's token budget is spent, and as the fallback when a hosted model
fails or returns invalid output. Quality is lower than an LLM, but the app always works and costs nothing.
"""

import re
from collections import Counter

from .retrieval import tokenize
from .schemas import Amount, ExtractedInfo, Insights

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


def answer(question: str, contexts: list[str]) -> str:
    if not contexts:
        return "I could not find this in the selected documents."
    q_terms = set(tokenize(question))
    picked: list[tuple[float, int, str]] = []
    for ref, context in enumerate(contexts, start=1):
        for sentence in split_sentences(context):
            overlap = len(q_terms & set(tokenize(sentence)))
            if overlap:
                picked.append((overlap / (len(q_terms) or 1), ref, sentence))
    if not picked:
        return "The selected documents do not appear to answer this directly. The closest passages are cited below."
    top = max(p[0] for p in picked)
    best = [p for p in sorted(picked, key=lambda p: -p[0]) if p[0] >= top * 0.6][:3]
    lines = [f"{sentence} [{ref}]" for _, ref, sentence in best]
    return "Based on the documents:\n\n" + "\n".join(f"- {line}" for line in lines)
