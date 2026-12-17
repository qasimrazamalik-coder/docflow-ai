"""Deploy the API to a Hugging Face Docker Space (free CPU, no card needed).

Only an allow-list of files from backend/ is uploaded (Dockerfile, requirements.txt, app/), plus the Space README in
deploy/hf-space/. Nothing else, so backend/.env, data and tests never leave the machine.

One-time setup (you type the token yourself; this script never asks for it):
    pip install huggingface_hub
    hf auth login            # paste a token with write access from https://huggingface.co/settings/tokens

Usage (from the repository root):
    python scripts/deploy_hf_space.py                     # creates or updates <you>/docflow-api
    python scripts/deploy_hf_space.py --cors https://docflow-ai.vercel.app

Secrets you set yourself in the Space settings (Settings > Variables and secrets):
    DOCFLOW_DEMO_USERS            e.g. reviewer@docflow.ai:<public demo password>:user,<you>@<domain>:<private>:admin
    DOCFLOW_LLM_SETTINGS_EDITORS  your private admin email
"""

import argparse
import secrets
import shutil
import tempfile
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
ALLOWED = ["Dockerfile", "requirements.txt", "app"]


def stage(target: Path) -> None:
    for name in ALLOWED:
        source = BACKEND / name
        if source.is_dir():
            shutil.copytree(source, target / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy2(source, target / name)
    shutil.copy2(ROOT / "deploy" / "hf-space" / "README.md", target / "README.md")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", default="docflow-api", help="Space name under your account")
    parser.add_argument("--cors", help="Frontend origin(s), comma-separated, e.g. https://docflow-ai.vercel.app")
    args = parser.parse_args()

    api = HfApi()
    user = api.whoami()["name"]
    repo_id = f"{user}/{args.name}"
    exists = api.repo_exists(repo_id, repo_type="space")
    if not exists:
        # Public so the browser frontend can call it; a private Space would need a token on every request.
        api.create_repo(repo_id, repo_type="space", space_sdk="docker", private=False)
        # Generated here, stored only as a Space secret, never printed.
        api.add_space_secret(repo_id, "DOCFLOW_JWT_SECRET", secrets.token_urlsafe(48))
    for key, value in {"DOCFLOW_ENVIRONMENT": "production", "DOCFLOW_LLM_PROVIDER": "local"}.items():
        api.add_space_variable(repo_id, key, value)
    if args.cors:
        api.add_space_variable(repo_id, "DOCFLOW_CORS_ORIGINS", args.cors)

    with tempfile.TemporaryDirectory() as tmp:
        stage(Path(tmp))
        api.upload_folder(
            folder_path=tmp,
            repo_id=repo_id,
            repo_type="space",
            commit_message="Deploy from GitHub main",
            delete_patterns=["app/**"],  # drop files removed from backend/app
        )

    host = f"https://{user.lower()}-{args.name.lower()}.hf.space"
    print(f"Space: https://huggingface.co/spaces/{repo_id}")
    print(f"API:   {host}/api/health")
    if not exists:
        print("Now set DOCFLOW_DEMO_USERS and DOCFLOW_LLM_SETTINGS_EDITORS as secrets in the Space settings.")


if __name__ == "__main__":
    main()
