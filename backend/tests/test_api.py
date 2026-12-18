"""End-to-end API tests. They run fully offline using the local AI engine."""

import io
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_tmp = tempfile.mkdtemp(prefix="docflow-test-")
os.environ.update(
    DOCFLOW_DATA_DIR=_tmp,
    DOCFLOW_LLM_PROVIDER="local",
    DOCFLOW_JWT_SECRET="test-secret",
    DOCFLOW_RATE_LIMIT_PER_MINUTE="1000",
    DOCFLOW_LOGIN_ATTEMPTS_PER_MINUTE="1000",
    DOCFLOW_QUESTIONS_PER_MINUTE="1000",
    DOCFLOW_UPLOADS_PER_HOUR="1000",
)
sys.path.insert(0, str(ROOT / "scripts"))

import pytest  # noqa: E402
from app.main import app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

SAMPLES = ROOT / "samples"


@pytest.fixture(scope="session", autouse=True)
def samples() -> None:
    if not (SAMPLES / "northwind-invoice.pdf").exists():
        import make_samples

        SAMPLES.mkdir(exist_ok=True)
        make_samples.invoice_pdf(SAMPLES / "northwind-invoice.pdf")
        make_samples.contract_docx(SAMPLES / "master-services-agreement.docx")
        make_samples.meeting_txt(SAMPLES / "q4-marketing-review-notes.txt")


@pytest.fixture(scope="session")
def client() -> TestClient:
    return TestClient(app)


def auth(client: TestClient, email: str = "demo@docflow.ai", password: str = "demo12345") -> dict[str, str]:
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def upload(client: TestClient, headers: dict, name: str) -> dict:
    data = (SAMPLES / name).read_bytes()
    response = client.post("/api/documents", headers=headers, files={"file": (name, data)})
    assert response.status_code == 201, response.text
    return response.json()


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["llm_provider"] == "local"


def test_login_rejects_bad_password(client):
    assert client.post("/api/auth/login", json={"email": "demo@docflow.ai", "password": "wrong"}).status_code == 401


def test_endpoints_require_auth(client):
    assert client.get("/api/documents").status_code == 401


@pytest.mark.parametrize(
    "name,expected_type",
    [
        ("northwind-invoice.pdf", "invoice"),
        ("master-services-agreement.docx", "contract"),
        ("q4-marketing-review-notes.txt", "meeting_notes"),
    ],
)
def test_pipeline_produces_report(client, name, expected_type):
    headers = auth(client)
    doc = upload(client, headers, name)
    # TestClient runs background tasks before returning, so the job is finished here.
    detail = client.get(f"/api/documents/{doc['id']}", headers=headers).json()
    job = detail["latest_job"]
    assert job["status"] == "completed", job
    assert all(step["status"] == "completed" for step in job["steps"])
    report = client.get(f"/api/reports/{detail['report_id']}", headers=headers).json()
    assert report["document_type"] == expected_type
    assert report["summary"]
    assert "## Executive summary" in report["markdown"]
    fields = report["structured"]["fields"]
    if expected_type == "invoice":
        assert any("7,506.00" in a["value"] for a in fields["amounts"])
        assert "31 December 2026" in fields["dates"]
        assert detail["page_count"] == 2
    assert "run_checks" in [step["name"] for step in job["steps"]]
    checks = report["structured"]["checks"]
    if expected_type == "invoice":
        assert {c["id"]: c["status"] for c in checks if c["id"] != "due_date"} == {
            "line_math": "pass", "lines_sum": "pass", "tax_math": "pass", "total_math": "pass"
        }
        assert next(c for c in checks if c["id"] == "due_date")["status"] in ("pass", "warn")


def test_error_invoice_flags_mismatch(client):
    headers = auth(client)
    doc = upload(client, headers, "acme-invoice-error.pdf")
    detail = client.get(f"/api/documents/{doc['id']}", headers=headers).json()
    step = next(s for s in detail["latest_job"]["steps"] if s["name"] == "run_checks")
    assert "1 failed" in step["detail"], step
    report = client.get(f"/api/reports/{detail['report_id']}", headers=headers).json()
    lines_sum = next(c for c in report["structured"]["checks"] if c["id"] == "lines_sum")
    assert lines_sum["status"] == "fail"
    assert "$12,400.00" in lines_sum["detail"]
    # Remove it again so later tests that ask about "the invoice" still see only the Northwind one.
    assert client.delete(f"/api/documents/{doc['id']}", headers=headers).status_code in (200, 204)


def test_qa_returns_cited_answer(client):
    headers = auth(client)
    response = client.post(
        "/api/qa", headers=headers, json={"question": "What is the total amount due on the invoice?"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["citations"], body
    assert any("7,506.00" in c["snippet"] for c in body["citations"])
    assert "[1]" in body["answer"] or "[" in body["answer"]
    assert body["citations"][0]["filename"] == "northwind-invoice.pdf"


def test_qa_can_be_scoped_to_one_document(client):
    headers = auth(client)
    docs = client.get("/api/documents", headers=headers).json()
    contract = next(d for d in docs if d["filename"] == "master-services-agreement.docx")
    body = client.post(
        "/api/qa",
        headers=headers,
        json={"question": "How much notice is needed to stop renewal?", "document_ids": [contract["id"]]},
    ).json()
    assert {c["filename"] for c in body["citations"]} == {"master-services-agreement.docx"}
    assert any("60 days" in c["snippet"] for c in body["citations"])


def test_repeated_question_is_cached(client):
    headers = auth(client)
    question = {"question": "When is the next meeting?"}
    client.post("/api/qa", headers=headers, json=question)
    second = client.post("/api/qa", headers=headers, json=question).json()
    assert second["cached"] is True


def test_users_cannot_see_each_others_documents(client):
    admin_docs = client.get("/api/documents", headers=auth(client)).json()
    viewer = auth(client, "viewer@docflow.ai", "viewer12345")
    assert client.get("/api/documents", headers=viewer).json() == []
    assert client.get(f"/api/documents/{admin_docs[0]['id']}", headers=viewer).status_code == 404
    assert client.get(f"/api/reports/{admin_docs[0]['report_id']}", headers=viewer).status_code == 404


def test_rejects_disguised_and_unsupported_files(client):
    headers = auth(client)
    fake_pdf = client.post("/api/documents", headers=headers, files={"file": ("x.pdf", b"not a pdf at all")})
    assert fake_pdf.status_code == 415
    exe = client.post("/api/documents", headers=headers, files={"file": ("run.exe", b"MZ....")})
    assert exe.status_code == 415


def test_unreadable_pdf_fails_gracefully(client):
    headers = auth(client)
    broken = b"%PDF-1.4\n%garbage that is not a real pdf body"
    doc = client.post("/api/documents", headers=headers, files={"file": ("broken.pdf", broken)}).json()
    detail = client.get(f"/api/documents/{doc['id']}", headers=headers).json()
    assert detail["status"] == "failed"
    assert detail["latest_job"]["error"]


def test_report_downloads(client):
    headers = auth(client)
    docs = client.get("/api/documents", headers=headers).json()
    report_id = next(d["report_id"] for d in docs if d["report_id"])
    md = client.get(f"/api/reports/{report_id}/download?format=md", headers=headers)
    assert md.status_code == 200 and md.text.startswith("# Document Report")
    js = client.get(f"/api/reports/{report_id}/download?format=json", headers=headers)
    assert js.status_code == 200 and "fields" in js.json()
    pdf = client.get(f"/api/reports/{report_id}/download?format=pdf", headers=headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["content-type"] == "application/pdf"
    assert "-report.pdf" in pdf.headers["content-disposition"]


def test_pdf_escapes_markup_from_documents():
    from datetime import datetime, timezone

    from app.report import render_pdf
    from app.schemas import ExtractedInfo, Insights

    info = ExtractedInfo(document_type="other", title="<b>Bold & <font size=90>huge</font>", key_points=["a < b"])
    pdf = render_pdf("x.txt", info, "Summary with <para> tag & ampersand.", Insights(), datetime.now(timezone.utc))
    assert pdf.startswith(b"%PDF")


def test_pdf_survives_huge_amount_cells_from_model_output():
    from datetime import datetime

    from app.report import render_pdf
    from app.schemas import Amount, ExtractedInfo, Insights

    info = ExtractedInfo(amounts=[Amount(value="$1" * 5000, context="word " * 8000)])
    assert len(info.amounts[0].context) <= 400
    assert render_pdf("x.txt", info, "s", Insights(), datetime(2026, 1, 1)).startswith(b"%PDF")


def test_usage_dashboard(client):
    body = client.get("/api/usage", headers=auth(client)).json()
    assert body["totals"]["calls"] > 0
    assert body["totals"]["cache_hits"] >= 1
    assert body["budget"]["daily_token_budget"] > 0


def test_delete_document(client):
    headers = auth(client)
    doc = upload(client, headers, "q4-marketing-review-notes.txt")
    assert client.delete(f"/api/documents/{doc['id']}", headers=headers).status_code == 204
    assert client.get(f"/api/documents/{doc['id']}", headers=headers).status_code == 404


def test_upload_size_limit(client):
    headers = auth(client)
    big = io.BytesIO(b"a" * (16 * 1024 * 1024))
    assert client.post("/api/documents", headers=headers, files={"file": ("big.txt", big)}).status_code == 413


def test_offline_answer_says_when_documents_do_not_answer():
    from app import local_ai

    notes = (SAMPLES / "q4-marketing-review-notes.txt").read_text()
    reply = local_ai.answer("What is the CEO's favourite football team?", [notes])
    assert "not" in reply.lower() and "[1]" not in reply


def test_offline_answer_uses_section_headings_and_word_stems():
    from app import local_ai

    notes = (SAMPLES / "q4-marketing-review-notes.txt").read_text()
    reply = local_ai.answer("What action items came out of the Q4 marketing review?", [notes])
    assert "automate the weekly performance report" in reply and "Priya" in reply

    contract = (
        "Master Services Agreement\n2. Fees and payment\nInvoices are payable within 30 days.\n"
        "3. Term and termination\nThe agreement runs for twelve months from 5 November 2026.\n"
        "Either party may terminate for material breach that is not cured within 15 days of notice.\n"
        "4. Liability\nThe Provider's total liability is limited to the fees paid in the previous three months."
    )
    reply = local_ai.answer("What are the termination terms in the services agreement?", [contract])
    assert "terminate for material breach" in reply and "liability" not in reply.lower()

    invoice = (
        "INVOICE\nPayment due: 31 December 2026\nDescription of services:\nDashboard setup - $4,800.00\n"
        "Subtotal: $6,950.00\nTotal amount due: $7,506.00\n"
        "Questions about this invoice should be sent to billing@northwind-analytics.example."
    )
    first = local_ai.answer("What is the total amount due on the Northwind invoice?", [invoice]).split("\n")[2]
    assert "Total amount due: $7,506.00" in first and "Description of services" not in first


def test_uploads_are_kept_in_the_database_not_on_disk(client):
    from app.config import get_settings
    from app.db import document_files, get_engine
    from sqlalchemy import select

    headers = auth(client)
    data = (SAMPLES / "q4-marketing-review-notes.txt").read_bytes()
    doc = client.post("/api/documents", headers=headers, files={"file": ("disk-check.txt", data)}).json()
    with get_engine().connect() as conn:
        stored = conn.execute(select(document_files.c.content).where(document_files.c.document_id == doc["id"]))
        assert stored.scalar_one() == data
    assert not list(get_settings().upload_dir.glob(f"{doc['id']}*"))  # serverless hosts have no shared disk
    assert client.post(f"/api/documents/{doc['id']}/reprocess", headers=headers).status_code == 200
    assert client.delete(f"/api/documents/{doc['id']}", headers=headers).status_code == 204
    with get_engine().connect() as conn:
        assert conn.execute(select(document_files).where(document_files.c.document_id == doc["id"])).first() is None


def test_client_driven_workflow_runs_step_by_step(client):
    """Serverless mode: the upload only stores the file; each /advance call runs steps until its time budget."""
    from app.config import get_settings

    cfg = get_settings()
    cfg.inline_pipeline, cfg.step_budget_seconds = True, 0.0  # a zero budget runs exactly one step per call
    try:
        headers = auth(client)
        data = (SAMPLES / "q4-marketing-review-notes.txt").read_bytes()
        doc = client.post("/api/documents", headers=headers, files={"file": ("inline.txt", data)}).json()
        assert doc["status"] == "queued" and doc["latest_job"]["status"] == "queued"
        job_id = doc["latest_job"]["id"]
        statuses = []
        for _ in range(10):
            job = client.post(f"/api/jobs/{job_id}/advance", headers=headers).json()
            statuses.append(job["status"])
            if job["status"] == "completed":
                break
        assert statuses[:6] == ["waiting"] * 6 and statuses[6] == "completed", statuses
        assert all(s["status"] == "completed" for s in job["steps"]) and job["report_id"]
        again = client.post(f"/api/jobs/{job_id}/advance", headers=headers).json()
        assert again["status"] == "completed"  # finished jobs are not run twice
    finally:
        cfg.inline_pipeline, cfg.step_budget_seconds = False, 20.0


def test_only_cited_passages_are_returned_as_sources():
    from app.main import cited_only
    from app.schemas import Citation

    cites = [Citation(ref=i, document_id="d", filename="f", page=None, chunk=i, score=1.0, snippet="s") for i in (1, 2, 3)]
    assert [c.ref for c in cited_only(cites, "Total is $7,506.00 [1]. Due 31 December [3].")] == [1, 3]
    assert cited_only(cites, "The selected documents do not answer this question.") == []
    assert cited_only(cites, "I could not find this in the selected documents.") == []
    assert len(cited_only(cites, "An answer the model forgot to cite.")) == 3
    assert [c.ref for c in cited_only(cites, "A [1, 3]. B [2].")] == [1, 2, 3]
    assert [c.ref for c in cited_only(cites, "Spans [1-2].")] == [1, 2]
    assert len(cited_only(cites, "Paid in [2023] only.")) == 3
