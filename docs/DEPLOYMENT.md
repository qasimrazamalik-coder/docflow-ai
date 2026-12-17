# Deployment Guide

The live demo runs fully on free tiers: the API and the frontend on **Vercel**, the database on **Supabase** (section A). Alternatives for the API: a **Hugging Face Docker Space** (needs a PRO account) or **Render** (asks for a card to verify). Any Docker host works.

## A. Vercel + Supabase (used for the live demo)

1. **Database.** Create a Supabase project and run `deploy/supabase/schema.sql` in its SQL editor. It creates the tables, enables row-level security and revokes the `anon` and `authenticated` roles, so the tables are not reachable through Supabase's public REST API; only the backend's own connection can use them.
2. **Connection string.** In Supabase, click **Connect** and copy the **Transaction pooler** URI (port 6543). Change `postgresql://` to `postgresql+psycopg://` and put in the database password (URL-encoded). `db.py` disables psycopg prepared statements for this pooler.
3. **API project.** In Vercel, import the repository with root directory `backend`. Vercel detects FastAPI from `app/main.py`. `backend/vercel.json` pins the region; pick the one closest to your database.
4. **API environment variables** (Production and Preview):
   - plain: `DOCFLOW_ENVIRONMENT=production`, `DOCFLOW_DATA_DIR=/tmp/docflow`, `DOCFLOW_INLINE_PIPELINE=true`, `DOCFLOW_LLM_PROVIDER=local`
   - sensitive: `DOCFLOW_DATABASE_URL`, `DOCFLOW_JWT_SECRET`, `DOCFLOW_DEMO_USERS`, `DOCFLOW_LLM_SETTINGS_EDITORS`

   `DOCFLOW_INLINE_PIPELINE=true` runs the workflow inside the upload request, because a serverless function may stop once its response is sent. Uploaded files are stored in the database, not on disk.

   Enter secret values in each variable's **Value** box. Pasting a whole `.env` block into the Key box parses it like a `.env` file, so an unquoted `#` in a password starts a comment and cuts the value.
5. **Frontend project.** Import the same repository again with root directory `frontend`. `frontend/vercel.json` proxies `/api/*` to the API project's URL (edit it for your deployment), so the browser stays on one origin and no CORS or `VITE_API_URL` is needed.
6. Check `https://<api>.vercel.app/api/health`. It reads saved settings from the database, so a 200 also confirms the database connection.

To use a real model later, sign in with an address listed in `DOCFLOW_LLM_SETTINGS_EDITORS` and paste the key in **AI settings**. It is stored encrypted in the database.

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
