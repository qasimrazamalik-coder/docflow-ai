"""The golden-fact eval set (evals/golden.json) must keep passing with the offline engine."""

import sys

from tests.test_api import ROOT, SAMPLES, auth, client  # noqa: F401  (sets the test environment; fixture)

sys.path.insert(0, str(ROOT / "scripts"))
import run_evals  # noqa: E402


def test_golden_eval_score(client):
    failures: list[str] = []
    passed, total = run_evals.run(
        client, auth(client, "viewer@docflow.ai", "viewer12345"), SAMPLES, log=lambda line: failures.append(line)
    )
    failed = [line for line in failures if line.startswith("FAIL")]
    assert total >= 20 and passed / total >= 0.9, "\n".join(failed)
