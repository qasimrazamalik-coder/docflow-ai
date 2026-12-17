# Deployment Guide

The free setup is the API on a **Hugging Face Docker Space** (no card needed) or **Render** (asks for a card to verify), and the frontend on **Vercel**. Any Docker host works for the API.

## 0. API on Hugging Face Spaces (free, no card)

1. Sign in at huggingface.co and create a token with **write** access (Settings > Access Tokens).
2. Log in once on your machine; you paste the token yourself:
   ```bash
   pip install huggingface_hub
   hf auth login
   ```
3. From the repository root: `python scripts/deploy_hf_space.py`. It creates the public Space `<you>/docflow-api`, stores a generated `DOCFLOW_JWT_SECRET` as a Space secret, sets `DOCFLOW_ENVIRONMENT=production` and `DOCFLOW_LLM_PROVIDER=local`, and uploads only `Dockerfile`, `requirements.txt` and `app/` from `backend/` (never `.env`).
4. In the Space **Settings > Variables and secrets**, add the secrets `DOCFLOW_DEMO_USERS` and `DOCFLOW_LLM_SETTINGS_EDITORS` (see below). In production the API refuses to start with the default demo passwords, so the Space shows an error until you set them.
5. After the frontend is deployed: `python scripts/deploy_hf_space.py --cors https://<your-app>.vercel.app`.
6. Check `https://<you>-docflow-api.hf.space/api/health`. Free Spaces sleep when idle and storage resets on restart, which is fine for a demo; set `DOCFLOW_DATABASE_URL` for persistence.

## 1. API on Render (free plan)

1. Push the repository to GitHub.
2. In Render: **New > Blueprint**, pick the repository. Render reads `render.yaml`.
3. Set the secret values when prompted:
   - `DOCFLOW_LLM_API_KEY`: leave it empty and set the provider and key in the app under **AI settings** (editors only). The blueprint starts with `DOCFLOW_LLM_PROVIDER=local` so the API boots without a key; to configure the key here instead, also change the provider to `openai_compatible`. Keys saved there are encrypted with `DOCFLOW_JWT_SECRET`; changing that secret makes saved keys unreadable, so they must be entered again.
   - `DOCFLOW_DEMO_USERS`: for example `reviewer@company.com:<a strong password>:admin`.
   - `DOCFLOW_LLM_SETTINGS_EDITORS`: the email of your own admin account (comma-separated for several). Only these accounts can change the provider or keys in **AI settings**. Do not list an account whose password you share publicly: whoever can edit these settings decides where every user's document text is sent.
   - `DOCFLOW_CORS_ORIGINS`: your Vercel URL, for example `https://docflow-ai.vercel.app`.
   - `DOCFLOW_DATABASE_URL`: optional Supabase Postgres URL. Without it, SQLite is used and **data resets when the free instance restarts**, which is fine for a demo.
4. Check `https://<service>.onrender.com/api/health`.

Free Render instances sleep when idle; the first request can take about 30-60 seconds.

## 2. Frontend on Vercel

1. In Vercel: **Add New > Project**, import the repository, set the **root directory** to `frontend`.
2. Add the environment variable `VITE_API_URL=https://<service>.onrender.com`.
3. Deploy. `frontend/vercel.json` handles the build and SPA routing.
4. Add the Vercel URL to `DOCFLOW_CORS_ORIGINS` on Render if you have not already.

## 3. Docker anywhere

```bash
cp backend/.env.example backend/.env   # edit values
docker compose up --build
```

## Production checklist

- [ ] `DOCFLOW_ENVIRONMENT=production` (the API refuses to start with the default JWT secret or default demo passwords)
- [ ] Strong, unique `DOCFLOW_JWT_SECRET`
- [ ] Demo passwords changed
- [ ] `DOCFLOW_LLM_SETTINGS_EDITORS` lists only private admin accounts (never the public demo login)
- [ ] `DOCFLOW_CORS_ORIGINS` set to the exact frontend URL
- [ ] API key stored only in the host's secret settings, never in Git
- [ ] Health check passing
