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


def test_best_sentence_empty_query_returns_first_sentence():
    assert best_sentence("First one. Second one.", "") == "First one."


def test_best_sentence_caps_length():
    assert len(best_sentence("word " * 400, "word")) <= 300


def test_qa_citations_carry_sentence(client, invoice):  # noqa: F811
    body = ask(client, auth(client), invoice)
    assert any("7,506.00" in c["sentence"] for c in body["citations"]), body["citations"]
