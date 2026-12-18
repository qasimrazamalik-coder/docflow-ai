// Typed client for the DocFlow AI API.

const BASE = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");
const TOKEN_KEY = "docflow.token";

export type Step = { name: string; status: string; started_at: string | null; finished_at: string | null; detail: string };
export type Job = { id: string; document_id: string; status: string; steps: Step[]; error: string | null; created_at: string; finished_at: string | null; report_id: string | null };
export type Doc = { id: string; filename: string; file_type: string; size_bytes: number; char_count: number; page_count: number; status: string; created_at: string; latest_job: Job | null; report_id: string | null };
export type Amount = { value: string; context: string };
export type Fields = { document_type: string; title: string; parties: string[]; dates: string[]; amounts: Amount[]; key_points: string[]; action_items: string[]; risks: string[] };
export type Insights = { executive_summary: string; recommendations: string[]; open_questions: string[] };
export type Check = { id: string; label: string; status: "pass" | "warn" | "fail"; detail: string };
export type Report = { id: string; document_id: string; job_id: string; filename: string; document_type: string; summary: string; structured: { fields: Fields; insights: Insights; checks?: Check[] }; markdown: string; created_at: string };
export type Citation = { ref: number; document_id: string; filename: string; page: number | null; chunk: number; score: number; snippet: string; sentence?: string };
export type Answer = { id: string; thread_id: string | null; question: string; answer: string; citations: Citation[]; model: string; tier: string; cached: boolean; tokens: number; cost_usd: number };
export type Passage = { document_id: string; filename: string; page: number | null; idx: number; text: string; prev_idx: number | null; next_idx: number | null; total: number };
export type Turn = { question: string; answer: string };
export type Health = { status: string; llm_provider: string; fast_model: string; smart_model: string; worker: "server" | "client"; ocr: boolean; redact_pii: boolean };
export type Difference = { topic: string; document_a: string; document_b: string; significance: "high" | "medium" | "low" };
export type Comparison = { summary: string; differences: Difference[]; recommendations: string[] };
export type UsageRow = { operation: string; tier: string; model: string; calls: number; prompt_tokens: number; completion_tokens: number; cost_usd: number; cache_hits: number };
export type Usage = {
  by_operation: UsageRow[];
  totals: { calls: number; tokens: number; cost_usd: number; cache_hits: number };
  budget: { daily_token_budget: number; used_last_24h: number; remaining: number };
  policy: { provider: string; fast_model: string; smart_model: string; routing: Record<string, string>; redact_pii: boolean };
};

export type LLMProvider = {
  id: string;
  label: string;
  base_url: string;
  default_fast_model: string;
  default_smart_model: string;
  needs_key: boolean;
  key_url: string;
  editable_url: boolean;
  has_key: boolean;
  key_hint: string | null;
  key_source: "saved" | "environment" | null;
};
export type LLMSettings = {
  active: { provider: string; base_url: string; fast_model: string; smart_model: string; source: "saved" | "environment" };
  providers: LLMProvider[];
  editable: boolean;
};
export type LLMSettingsInput = { provider: string; base_url?: string; fast_model?: string; smart_model?: string; api_key?: string; clear_key?: boolean };

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export const session = {
  get: () => {
    try {
      return localStorage.getItem(TOKEN_KEY);
    } catch {
      return null;
    }
  },
  set: (token: string | null) => {
    try {
      if (token) localStorage.setItem(TOKEN_KEY, token);
      else localStorage.removeItem(TOKEN_KEY);
    } catch {
      /* storage unavailable: session lasts for this tab only */
    }
  },
};

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = session.get();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetch(`${BASE}${path}`, { ...init, headers });
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      /* non-JSON error */
    }
    if (response.status === 401) session.set(null);
    throw new ApiError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  login: (email: string, password: string) =>
    request<{ access_token: string; email: string; role: string }>("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  me: () => request<{ email: string; role: string }>("/api/auth/me"),
  health: () => request<Health>("/api/health"),
  documents: () => request<Doc[]>("/api/documents"),
  document: (id: string) => request<Doc>(`/api/documents/${id}`),
  upload: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<Doc>("/api/documents", { method: "POST", body: form });
  },
  reprocess: (id: string) => request<Job>(`/api/documents/${id}/reprocess`, { method: "POST" }),
  advance: (jobId: string) => request<Job>(`/api/jobs/${jobId}/advance`, { method: "POST" }),
  remove: (id: string) => request<void>(`/api/documents/${id}`, { method: "DELETE" }),
  report: (id: string) => request<Report>(`/api/reports/${id}`),
  downloadReport: async (id: string, format: "md" | "json" | "pdf" | "docx", filename: string) => {
    const token = session.get();
    const response = await fetch(`${BASE}/api/reports/${id}/download?format=${format}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
    if (!response.ok) throw new ApiError(response.status, "Download failed");
    const url = URL.createObjectURL(await response.blob());
    const link = Object.assign(document.createElement("a"), { href: url, download: `${filename.replace(/\.[^.]+$/, "")}-report.${format}` });
    link.click();
    URL.revokeObjectURL(url);
  },
  passage: (documentId: string, idx: number) =>
    request<Passage>(`/api/documents/${encodeURIComponent(documentId)}/chunks/${idx}`),
  ask: (question: string, document_ids: string[], thread_id: string | null = null, history: Turn[] = []) =>
    request<Answer>("/api/qa", { method: "POST", body: JSON.stringify({ question, document_ids, thread_id, history }) }),
  /** Streams the answer: onDelta receives text as the model writes it; resolves with the saved answer. */
  askStream: async (question: string, document_ids: string[], thread_id: string | null, history: Turn[], onDelta: (text: string) => void): Promise<Answer> => {
    const token = session.get();
    const response = await fetch(`${BASE}/api/qa/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify({ question, document_ids, thread_id, history }),
    });
    if (!response.ok || !response.body) {
      let message = `Request failed (${response.status})`;
      try {
        const body = await response.json();
        if (typeof body.detail === "string") message = body.detail;
      } catch {
        /* non-JSON error */
      }
      if (response.status === 401) session.set(null);
      throw new ApiError(response.status, message);
    }
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (value) buffer += value;
      let end: number;
      while ((end = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        const event = /^event: (.*)$/m.exec(block)?.[1];
        const data = /^data: (.*)$/m.exec(block)?.[1];
        if (!event || data === undefined) continue;
        const payload = JSON.parse(data);
        if (event === "delta") onDelta(payload.text);
        else if (event === "done") return payload as Answer;
        else if (event === "error") throw new ApiError(500, payload.detail);
      }
      if (done) throw new ApiError(0, "The answer stream ended early.");
    }
  },
  compare: (document_a: string, document_b: string) =>
    request<Comparison>("/api/compare", { method: "POST", body: JSON.stringify({ document_a, document_b }) }),
  usage: () => request<Usage>("/api/usage"),
  llmSettings: () => request<LLMSettings>("/api/admin/llm"),
  saveLlmSettings: (body: LLMSettingsInput) => request<LLMSettings>("/api/admin/llm", { method: "PUT", body: JSON.stringify(body) }),
  testLlmSettings: (body: LLMSettingsInput) =>
    request<{ ok: boolean; message: string; models: string[] }>("/api/admin/llm/test", { method: "POST", body: JSON.stringify(body) }),
};
