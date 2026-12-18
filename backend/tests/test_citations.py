"""Clickable citations: the cited sentence on each citation, and the passage endpoint behind the panel."""

import pytest

# test_api sets the offline DOCFLOW_* environment, so it is imported before any app module.
from tests.test_api import auth, client, samples, upload  # noqa: F401, I001
from app.retrieval import best_sentence  # noqa: E402

QUESTION = "What is the total amount due on the invoice?"


@pytest.fixture(scope="module")
def invoice(client):  # noqa: F811
    """An invoice of this module's own, deleted afterwards so other tests see an unchanged corpus."""
    headers = auth(client)
    doc = upload(client, headers, "northwind-invoice.pdf")
    # TestClient runs background tasks before returning, so the job is finished here.
    assert client.get(f"/api/documents/{doc['id']}", headers=headers).json()["latest_job"]["status"] == "completed"
    yield doc
    client.delete(f"/api/documents/{doc['id']}", headers=headers)


def ask(client, headers, doc) -> dict:  # noqa: F811
    response = client.post("/api/qa", headers=headers, json={"question": QUESTION, "document_ids": [doc["id"]]})
    assert response.status_code == 200, response.text
    return response.json()


def test_best_sentence_picks_most_overlapping_sentence():
    text = "Shipping is free. The total amount due is 7,506.00 USD. Pay by wire."
    assert best_sentence(text, "What is the total amount due?") == "The total amount due is 7,506.00 USD."


def test_best_sentence_empty_query_highlights_nothing():
    assert best_sentence("First one. Second one.", "") == ""


def test_best_sentence_caps_length():
    assert len(best_sentence("word " * 400, "word")) <= 300


def test_qa_citations_carry_sentence(client, invoice):  # noqa: F811
    body = ask(client, auth(client), invoice)
    assert any("7,506.00" in c["sentence"] for c in body["citations"]), body["citations"]


def passage(client, headers, document_id, idx):  # noqa: F811
    return client.get(f"/api/documents/{document_id}/chunks/{idx}", headers=headers)


def test_passage_returns_full_chunk(client, invoice):  # noqa: F811
    headers = auth(client)
    c = ask(client, headers, invoice)["citations"][0]
    r = passage(client, headers, c["document_id"], c["chunk"])
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["filename"] == c["filename"] and p["idx"] == c["chunk"] and p["page"] == c["page"]
    assert c["sentence"] in p["text"]
    assert p["total"] >= 1
    assert p["prev_idx"] == (p["idx"] - 1 if p["idx"] > 0 else None)
    assert p["next_idx"] == (p["idx"] + 1 if p["idx"] < p["total"] - 1 else None)


def test_passage_is_owner_only(client, invoice):  # noqa: F811
    c = ask(client, auth(client), invoice)["citations"][0]
    other = auth(client, "viewer@docflow.ai", "viewer12345")  # second demo user in config.DEFAULT_DEMO_USERS
    r = passage(client, other, c["document_id"], c["chunk"])
    assert r.status_code == 404 and r.json()["detail"] == "Passage not found"


def test_passage_unknown_idx_404(client, invoice):  # noqa: F811
    r = passage(client, auth(client), invoice["id"], 99999)
    assert r.status_code == 404 and r.json()["detail"] == "Passage not found"


def test_passage_requires_auth(client):  # noqa: F811
    assert client.get("/api/documents/x/chunks/0").status_code == 401


def test_best_sentence_prefers_the_clause_over_a_heading_that_ties():
    text = "Fees and payment\nLate payments incur a penalty of 1.5% per month on the unpaid fees."
    assert best_sentence(text, "What are the payment terms and late fee?").startswith("Late payments incur")


def test_best_sentence_rejoins_a_hard_wrapped_sentence():
    text = "INVOICE\nPayment terms: Net 30. A late fee of 1.5% per month\napplies to overdue balances."
    assert best_sentence(text, "late fee overdue balances") == "A late fee of 1.5% per month applies to overdue balances."


def test_best_sentence_is_empty_when_nothing_overlaps():
    assert best_sentence("INVOICE\nThe total is 7,506.00 USD.", "governing law jurisdiction") == ""
