import { defineConfig } from "@playwright/test";

// End-to-end tests against a real API (offline engine, throwaway database) and the Vite dev server, on ports that do
// not clash with a normal dev setup. Locally set E2E_PYTHON to the backend virtualenv's python.
const python = process.env.E2E_PYTHON ?? "python";
const dataDir = process.env.E2E_DATA_DIR ?? `../.e2e-data/${Date.now()}`; // fresh database per run

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: { baseURL: "http://localhost:5183", trace: "retain-on-failure" },
  projects: [
    { name: "mobile-375", use: { viewport: { width: 375, height: 812 } } },
    { name: "desktop-1440", use: { viewport: { width: 1440, height: 900 } } },
  ],
  webServer: [
    {
      name: "API",
      command: `"${python}" -m uvicorn app.main:app --port 8010`,
      cwd: "../backend",
      url: "http://localhost:8010/api/health",
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        DOCFLOW_DATA_DIR: dataDir,
        DOCFLOW_LLM_PROVIDER: "local",
        DOCFLOW_JWT_SECRET: "e2e-only",
        DOCFLOW_CORS_ORIGINS: "http://localhost:5183",
        DOCFLOW_RATE_LIMIT_PER_MINUTE: "1000",
        DOCFLOW_LOGIN_ATTEMPTS_PER_MINUTE: "1000",
        DOCFLOW_QUESTIONS_PER_MINUTE: "1000",
        DOCFLOW_UPLOADS_PER_HOUR: "1000",
      },
    },
    {
      name: "Web",
      command: "npx vite --port 5183 --strictPort",
      url: "http://localhost:5183",
      reuseExistingServer: false,
      timeout: 60_000,
      env: { VITE_API_URL: "http://localhost:8010" },
    },
  ],
});
