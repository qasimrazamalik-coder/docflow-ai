"""Score DocFlow AI against the golden facts in evals/golden.json.

Offline (default): runs the API in-process with the local engine, as CI does.
    python scripts/run_evals.py
Against a running server, with whatever AI provider it uses (for example Groq), to check a prompt change:
    python scripts/run_evals.py --url http://localhost:8000 --email demo@docflow.ai --password ...

Prints one line per check and the overall score; exits non-zero when the score is below --min-score.
"""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = json.loads((ROOT / "evals" / "golden.json").read_text(encoding="utf-8"))
DECLINES = ("the selected documents do not answer", "i could not find")


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=False).lower() if not isinstance(value, str) else value.lower()


def run(client, headers: dict, samples: Path, log=print) -> tuple[int, int]:
    passed = total = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal passed, total
        total += 1
        passed += ok
        log(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))

    doc_ids: dict[str, str] = {}
    for case in GOLDEN["documents"]:
        name = case["file"]
        response = client.post("/api/documents", headers=headers, files={"file": (name, (samples / name).read_bytes())})
        doc = response.json()
        for _ in range(240):  # background processing on a real server
            doc = client.get(f"/api/documents/{doc['id']}", headers=headers).json()
            if doc["status"] in ("ready", "failed"):
                break
            if doc.get("latest_job") and doc["latest_job"]["status"] in ("queued", "waiting"):
                client.post(f"/api/jobs/{doc['latest_job']['id']}/advance", headers=headers)
            time.sleep(0.5)
        doc_ids[name] = doc["id"]
        if doc["status"] != "ready":
            check(f"{name}: processed", False, doc.get("latest_job", {}).get("error") or doc["status"])
            continue
        report = client.get(f"/api/reports/{doc['report_id']}", headers=headers).json()
        fields = report["structured"]["fields"]
        check(f"{name}: type is {case['document_type']}", fields["document_type"] == case["document_type"], fields["document_type"])
        for field, expected in case["fields"].items():
            for value in expected:
                check(f"{name}: {field} has '{value}'", value.lower() in _text(fields.get(field)), _text(fields.get(field))[:120])

    for case in GOLDEN["documents"]:
        for item in case["questions"]:
            answer = client.post("/api/qa", headers=headers, json={"question": item["q"]}).json()
            text = answer.get("answer", "")
            for value in item["expect"]:
                check(f"Q '{item['q']}' mentions '{value}'", value.lower() in text.lower(), text[:120])
            cited = {c["filename"] for c in answer.get("citations", [])}
            check(f"Q '{item['q']}' cites {item['cites']}", item["cites"] in cited, ", ".join(sorted(cited)))

    for item in GOLDEN["unanswerable"]:
        answer = client.post("/api/qa", headers=headers, json={"question": item["q"]}).json()
        text = answer.get("answer", "").strip().lower()
        check(f"Q '{item['q']}' is declined", text.startswith(DECLINES) or "not" in text[:80], text[:120])

    for doc_id in doc_ids.values():
        client.delete(f"/api/documents/{doc_id}", headers=headers)
    return passed, total


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", help="base URL of a running API; omit to run in-process with the offline engine")
    parser.add_argument("--email", default="demo@docflow.ai")
    parser.add_argument("--password", default="demo12345")
    parser.add_argument("--min-score", type=float, default=0.8)
    args = parser.parse_args()

    if args.url:
        import httpx

        client = httpx.Client(base_url=args.url.rstrip("/"), timeout=180)
    else:
        import os
        import tempfile

        os.environ.update(DOCFLOW_DATA_DIR=tempfile.mkdtemp(prefix="docflow-eval-"), DOCFLOW_LLM_PROVIDER="local")
        os.environ.setdefault("DOCFLOW_JWT_SECRET", "eval-only")
        sys.path.insert(0, str(ROOT / "backend"))
        from fastapi.testclient import TestClient

        from app.main import app

        client = TestClient(app)
    login = client.post("/api/auth/login", json={"email": args.email, "password": args.password})
    login.raise_for_status()
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    passed, total = run(client, headers, ROOT / "samples")
    score = passed / total if total else 0.0
    print(f"\nScore: {passed}/{total} = {score:.0%} (minimum {args.min_score:.0%})")
    return 0 if score >= args.min_score else 1


if __name__ == "__main__":
    sys.exit(main())
