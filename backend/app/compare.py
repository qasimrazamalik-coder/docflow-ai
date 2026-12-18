"""Side-by-side comparison of two processed documents (for example two versions of a contract).

The model receives the two reports' extracted fields and summaries, not the full documents, which keeps the call
small. The local engine compares the extracted fields directly.
"""

from .llm import fence
from .schemas import Comparison, Difference, ExtractedInfo

_FIELDS = (
    ("title", "Title"),
    ("document_type", "Document type"),
    ("parties", "Parties"),
    ("dates", "Key dates"),
    ("amounts", "Amounts"),
    ("key_points", "Key points"),
    ("action_items", "Action items"),
    ("risks", "Risks"),
)


def _values(info: ExtractedInfo, field: str) -> list[str]:
    value = getattr(info, field)
    if field == "amounts":
        return [f"{a.value} ({a.context})" if a.context else a.value for a in value]
    return value if isinstance(value, list) else ([str(value)] if value else [])


def local_compare(name_a: str, info_a: ExtractedInfo, name_b: str, info_b: ExtractedInfo) -> Comparison:
    differences: list[Difference] = []
    same = 0
    for field, label in _FIELDS:
        a, b = _values(info_a, field), _values(info_b, field)
        only_a = [v for v in a if v not in b]
        only_b = [v for v in b if v not in a]
        if not only_a and not only_b:
            same += 1
            continue
        differences.append(
            Difference(
                topic=label,
                document_a="; ".join(only_a) or "(not present)",
                document_b="; ".join(only_b) or "(not present)",
                significance="high" if field in ("amounts", "dates", "parties", "risks") else "medium",
            )
        )
    summary = (
        f"{name_a} and {name_b} differ in {len(differences)} of {len(_FIELDS)} compared fields"
        + (f" and match in {same}." if same else ".")
        if differences
        else f"No differences were found between the extracted fields of {name_a} and {name_b}."
    )
    return Comparison(summary=summary, differences=differences, recommendations=[])


def compare_prompt(name_a: str, summary_a: str, info_a: ExtractedInfo, name_b: str, summary_b: str, info_b: ExtractedInfo) -> str:
    def block(name: str, summary: str, info: ExtractedInfo) -> str:
        # Summaries and fields are model output over an untrusted file: fence them like every other prompt.
        return fence(f"File: {name}\nSummary:\n{summary}\n\nExtracted fields:\n{info.model_dump_json(indent=1)}")

    return (
        "Compare document A and document B. List every material difference (amounts, dates, parties, obligations, "
        "terms, risks), quoting each side exactly as written, and rate each difference's significance as high, "
        "medium or low. Then write a 2-3 sentence summary and recommendations for the reader. Use document_a and "
        "document_b for what each document says; write '(not present)' when a side does not mention it.\n\n"
        f"<context>\nDocument A\n{block(name_a, summary_a, info_a)}\n\nDocument B\n{block(name_b, summary_b, info_b)}\n"
        "</context>"
    )
