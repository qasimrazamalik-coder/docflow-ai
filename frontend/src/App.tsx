import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { api, ApiError, session, type Answer, type Doc, type Report, type Usage } from "./api";

type View = "documents" | "ask" | "usage";

const STEP_LABELS: Record<string, string> = {
  extract_text: "Extract text",
  chunk_and_index: "Chunk & index",
  extract_fields: "Extract fields",
  summarize: "Summarize",
  generate_insights: "Insights",
  build_report: "Build report",
};

const TYPE_LABELS: Record<string, string> = {
  invoice: "Invoice",
  contract: "Contract",
  report: "Report",
  proposal: "Proposal",
  resume: "Resume",
  policy: "Policy",
  meeting_notes: "Meeting notes",
  letter: "Letter",
  other: "Document",
};

const formatBytes = (n: number) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);
const formatDate = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const errorText = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong");

export default function App() {
  const [user, setUser] = useState<{ email: string; role: string } | null>(null);
  const [checking, setChecking] = useState(Boolean(session.get()));

  useEffect(() => {
    if (!session.get()) return;
    api
      .me()
      .then(setUser)
      .catch(() => session.set(null))
      .finally(() => setChecking(false));
  }, []);

  if (checking) return <div className="center muted">Loading...</div>;
  if (!user) return <Login onLogin={setUser} />;
  return (
    <Shell
      user={user}
      onLogout={() => {
        session.set(null);
        setUser(null);
      }}
    />
  );
}

function Login({ onLogin }: { onLogin: (u: { email: string; role: string }) => void }) {
  const [email, setEmail] = useState("demo@docflow.ai");
  const [password, setPassword] = useState("demo12345");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const res = await api.login(email, password);
      session.set(res.access_token);
      onLogin({ email: res.email, role: res.role });
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="login">
      <form className="card login-card" onSubmit={submit}>
        <Logo />
        <h1>Sign in</h1>
        <p className="muted">Upload business documents and get summaries, structured data, cited answers and reports.</p>
        <label>
          Email
          <input value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" required />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
        </label>
        {error && <p className="error">{error}</p>}
        <button className="primary" disabled={busy}>
          {busy ? "Signing in..." : "Sign in"}
        </button>
        <p className="hint">Demo account is pre-filled.</p>
      </form>
    </main>
  );
}

function Logo() {
  return (
    <div className="logo">
      <span className="logo-mark" aria-hidden>
        ◆
      </span>
      DocFlow <strong>AI</strong>
    </div>
  );
}

function Shell({ user, onLogout }: { user: { email: string; role: string }; onLogout: () => void }) {
  const [view, setView] = useState<View>("documents");
  const [docs, setDocs] = useState<Doc[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [health, setHealth] = useState<{ llm_provider: string; fast_model: string; smart_model: string } | null>(null);

  const refresh = useCallback(async () => {
    try {
      setDocs(await api.documents());
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onLogout();
    }
  }, [onLogout]);

  useEffect(() => {
    refresh();
    api.health().then(setHealth).catch(() => undefined);
  }, [refresh]);

  // Poll while any document is still being processed.
  const busy = docs.some((d) => d.status === "queued" || d.status === "processing");
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(refresh, 1200);
    return () => clearInterval(timer);
  }, [busy, refresh]);

  return (
    <div className="app">
      <header className="topbar">
        <Logo />
        <nav>
          {(["documents", "ask", "usage"] as View[]).map((v) => (
            <button key={v} className={view === v ? "tab active" : "tab"} onClick={() => setView(v)}>
              {v === "documents" ? "Documents" : v === "ask" ? "Ask documents" : "Usage & cost"}
            </button>
          ))}
        </nav>
        <div className="who">
          {health && (
            <span className="pill" title={`Fast: ${health.fast_model} · Smart: ${health.smart_model}`}>
              {health.llm_provider === "local" ? "Offline engine" : "LLM connected"}
            </span>
          )}
          <span className="muted small">{user.email}</span>
          <button className="ghost" onClick={onLogout}>
            Sign out
          </button>
        </div>
      </header>
      <main className="content">
        {view === "documents" && <DocumentsView docs={docs} refresh={refresh} selected={selected} setSelected={setSelected} />}
        {view === "ask" && <AskView docs={docs.filter((d) => d.status === "ready")} />}
        {view === "usage" && <UsageView />}
      </main>
    </div>
  );
}

function DocumentsView({ docs, refresh, selected, setSelected }: { docs: Doc[]; refresh: () => Promise<void>; selected: string | null; setSelected: (id: string | null) => void }) {
  const current = docs.find((d) => d.id === selected) ?? null;
  return (
    <div className="grid">
      <section className="stack">
        <Uploader onUploaded={async (doc) => { await refresh(); setSelected(doc.id); }} />
        <div className="card">
          <div className="card-head">
            <h2>Processing history</h2>
            <span className="muted small">{docs.length} document{docs.length === 1 ? "" : "s"}</span>
          </div>
          {docs.length === 0 ? (
            <p className="muted empty">No documents yet. Upload a PDF, DOCX or TXT file to start.</p>
          ) : (
            <ul className="doc-list">
              {docs.map((d) => (
                <li key={d.id}>
                  <button className={d.id === selected ? "doc-row active" : "doc-row"} onClick={() => setSelected(d.id)}>
                    <span className={`badge ${d.file_type}`}>{d.file_type.toUpperCase()}</span>
                    <span className="doc-name">
                      {d.filename}
                      <span className="muted small">
                        {formatDate(d.created_at)} · {formatBytes(d.size_bytes)}
                      </span>
                    </span>
                    <StatusDot status={d.status} />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
      <section>
        {current ? <DocumentDetail doc={current} refresh={refresh} onDeleted={() => setSelected(null)} /> : <Placeholder />}
      </section>
    </div>
  );
}

function Placeholder() {
  return (
    <div className="card placeholder">
      <h2>How it works</h2>
      <ol className="how">
        <li><strong>Upload</strong> a PDF, DOCX or TXT business document.</li>
        <li>The workflow <strong>extracts text</strong>, <strong>indexes</strong> it for search, pulls out <strong>structured fields</strong> and writes a <strong>summary</strong>.</li>
        <li>You get a <strong>business report</strong> with action items, risks and recommendations, downloadable as Markdown or JSON.</li>
        <li>Use <strong>Ask documents</strong> for answers with source references you can check.</li>
      </ol>
      <p className="muted small">Try the sample files in the repository's <code>samples/</code> folder.</p>
    </div>
  );
}

function Uploader({ onUploaded }: { onUploaded: (doc: Doc) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const send = async (files: FileList | null) => {
    if (!files?.length) return;
    setBusy(true);
    setError("");
    try {
      let last: Doc | null = null;
      for (const file of Array.from(files)) last = await api.upload(file);
      if (last) onUploaded(last);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  };

  return (
    <div
      className={drag ? "card dropzone drag" : "card dropzone"}
      onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); send(e.dataTransfer.files); }}
      onClick={() => input.current?.click()}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
    >
      <input ref={input} type="file" accept=".pdf,.docx,.txt" multiple hidden onChange={(e) => send(e.target.files)} />
      <div className="drop-icon" aria-hidden>⇪</div>
      <strong>{busy ? "Uploading..." : "Drop files or click to upload"}</strong>
      <span className="muted small">PDF, DOCX or TXT · up to 15 MB each</span>
      {error && <p className="error" onClick={(e) => e.stopPropagation()}>{error}</p>}
    </div>
  );
}

function StatusDot({ status }: { status: string }) {
  const label = status === "ready" ? "Ready" : status === "failed" ? "Failed" : "Processing";
  return <span className={`status ${status}`}>{label}</span>;
}

function DocumentDetail({ doc, refresh, onDeleted }: { doc: Doc; refresh: () => Promise<void>; onDeleted: () => void }) {
  const [report, setReport] = useState<Report | null>(null);
  const [tab, setTab] = useState<"report" | "fields">("report");
  const [error, setError] = useState("");

  useEffect(() => {
    setReport(null);
    if (doc.report_id) api.report(doc.report_id).then(setReport).catch((e) => setError(errorText(e)));
  }, [doc.report_id]);

  const html = useMemo(() => (report ? DOMPurify.sanitize(marked.parse(report.markdown, { async: false }) as string) : ""), [report]);

  const remove = async () => {
    if (!confirm(`Delete ${doc.filename} and its report? This cannot be undone.`)) return;
    await api.remove(doc.id);
    onDeleted();
    await refresh();
  };

  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2 className="ellipsis">{doc.filename}</h2>
          <span className="muted small">
            {doc.page_count ? `${doc.page_count} page(s) · ` : ""}
            {doc.char_count ? `${doc.char_count.toLocaleString()} characters · ` : ""}
            {formatDate(doc.created_at)}
          </span>
        </div>
        <div className="actions">
          {report && (
            <>
              <button className="ghost" onClick={() => api.downloadReport(report.id, "md", doc.filename)}>Download .md</button>
              <button className="ghost" onClick={() => api.downloadReport(report.id, "json", doc.filename)}>.json</button>
            </>
          )}
          <button className="ghost" onClick={async () => { await api.reprocess(doc.id); await refresh(); }}>Reprocess</button>
          <button className="ghost danger" onClick={remove}>Delete</button>
        </div>
      </div>

      {doc.latest_job && <Pipeline job={doc.latest_job} />}
      {doc.latest_job?.error && <p className="error">{doc.latest_job.error}</p>}
      {error && <p className="error">{error}</p>}

      {report && (
        <>
          <div className="subtabs">
            <button className={tab === "report" ? "tab active" : "tab"} onClick={() => setTab("report")}>Report</button>
            <button className={tab === "fields" ? "tab active" : "tab"} onClick={() => setTab("fields")}>Structured data</button>
            <span className="pill">{TYPE_LABELS[report.document_type] ?? report.document_type}</span>
          </div>
          {tab === "report" ? <article className="markdown" dangerouslySetInnerHTML={{ __html: html }} /> : <FieldsView report={report} />}
        </>
      )}
    </div>
  );
}

function Pipeline({ job }: { job: NonNullable<Doc["latest_job"]> }) {
  return (
    <ol className="pipeline">
      {job.steps.map((s) => (
        <li key={s.name} className={`step ${s.status}`} title={s.detail || s.status}>
          <span className="step-dot" />
          <span className="step-name">{STEP_LABELS[s.name] ?? s.name}</span>
          {s.detail && <span className="step-detail">{s.detail}</span>}
        </li>
      ))}
    </ol>
  );
}

function FieldsView({ report }: { report: Report }) {
  const f = report.structured.fields;
  const groups: [string, string[]][] = [
    ["Parties", f.parties],
    ["Dates", f.dates],
    ["Key points", f.key_points],
    ["Action items", f.action_items],
    ["Risks", f.risks],
    ["Recommendations", report.structured.insights.recommendations],
  ];
  return (
    <div className="fields">
      <div className="field-grid">
        {groups.map(([title, items]) => (
          <div key={title} className="field">
            <h3>{title}</h3>
            {items.length ? <ul>{items.map((i) => <li key={i}>{i}</li>)}</ul> : <p className="muted small">None found</p>}
          </div>
        ))}
        <div className="field">
          <h3>Amounts</h3>
          {f.amounts.length ? (
            <table>
              <tbody>
                {f.amounts.map((a) => (
                  <tr key={a.value}>
                    <td className="mono">{a.value}</td>
                    <td className="muted small">{a.context}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="muted small">None found</p>
          )}
        </div>
      </div>
      <details>
        <summary>Raw JSON</summary>
        <pre>{JSON.stringify(report.structured, null, 2)}</pre>
      </details>
    </div>
  );
}

function AskView({ docs }: { docs: Doc[] }) {
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [answers, setAnswers] = useState<Answer[]>([]);

  const ask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (question.trim().length < 3) return;
    setBusy(true);
    setError("");
    try {
      const res = await api.ask(question.trim(), scope);
      setAnswers((prev) => [res, ...prev]);
      setQuestion("");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ask">
      <form className="card" onSubmit={ask}>
        <h2>Ask your documents</h2>
        <p className="muted small">Answers use only your uploaded documents and cite the passages they come from.</p>
        <div className="ask-row">
          <input value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. What is the total amount due and when?" maxLength={1000} />
          <button className="primary" disabled={busy || !docs.length}>{busy ? "Thinking..." : "Ask"}</button>
        </div>
        {docs.length > 0 ? (
          <div className="scope">
            <span className="muted small">Search in:</span>
            <button type="button" className={scope.length === 0 ? "chip active" : "chip"} onClick={() => setScope([])}>All documents</button>
            {docs.map((d) => (
              <button
                type="button"
                key={d.id}
                className={scope.includes(d.id) ? "chip active" : "chip"}
                onClick={() => setScope((s) => (s.includes(d.id) ? s.filter((x) => x !== d.id) : [...s, d.id]))}
              >
                {d.filename}
              </button>
            ))}
          </div>
        ) : (
          <p className="muted small">Upload and process a document first.</p>
        )}
        {error && <p className="error">{error}</p>}
      </form>

      {answers.map((a) => (
        <div className="card answer" key={a.id}>
          <h3>{a.question}</h3>
          <div className="markdown" dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(marked.parse(a.answer, { async: false }) as string) }} />
          <div className="meta">
            <span className="pill">{a.model}</span>
            <span className="muted small">{a.cached ? "served from cache · 0 tokens" : `${a.tokens.toLocaleString()} tokens · $${a.cost_usd.toFixed(5)}`}</span>
          </div>
          <h4>Sources</h4>
          <ol className="citations">
            {a.citations.map((c) => (
              <li key={c.ref}>
                <div className="cite-head">
                  <strong>[{c.ref}]</strong> {c.filename}
                  {c.page ? `, page ${c.page}` : ""} <span className="muted small">· chunk {c.chunk} · relevance {Math.round(c.score * 100)}%</span>
                </div>
                <blockquote>{c.snippet}</blockquote>
              </li>
            ))}
          </ol>
        </div>
      ))}
    </div>
  );
}

function UsageView() {
  const [usage, setUsage] = useState<Usage | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api.usage().then(setUsage).catch((e) => setError(errorText(e)));
  }, []);
  if (error) return <p className="error">{error}</p>;
  if (!usage) return <p className="muted">Loading...</p>;
  const pct = Math.min(100, Math.round((usage.budget.used_last_24h / usage.budget.daily_token_budget) * 100));
  return (
    <div className="stack">
      <div className="stats">
        <Stat label="AI calls" value={usage.totals.calls.toLocaleString()} />
        <Stat label="Tokens used" value={usage.totals.tokens.toLocaleString()} />
        <Stat label="Estimated cost" value={`$${usage.totals.cost_usd.toFixed(4)}`} />
        <Stat label="Cache hits" value={usage.totals.cache_hits.toLocaleString()} />
      </div>
      <div className="card">
        <div className="card-head">
          <h2>Daily token budget</h2>
          <span className="muted small">
            {usage.budget.used_last_24h.toLocaleString()} / {usage.budget.daily_token_budget.toLocaleString()} tokens (last 24h)
          </span>
        </div>
        <div className="meter" role="meter" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
          <span style={{ width: `${pct}%` }} />
        </div>
        <p className="muted small">When the budget runs low, analytical tasks drop to the fast model; when it runs out, the offline engine takes over so the app keeps working at zero cost.</p>
      </div>
      <div className="card">
        <h2>Routing policy</h2>
        <p className="muted small">
          Provider: <strong>{usage.policy.provider}</strong> · fast model <code>{usage.policy.fast_model}</code> · smart model <code>{usage.policy.smart_model}</code>
        </p>
        <table className="table">
          <thead><tr><th>Task</th><th>Model tier</th></tr></thead>
          <tbody>
            {Object.entries(usage.policy.routing).map(([task, rule]) => (
              <tr key={task}><td>{task}</td><td>{rule}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="card">
        <h2>Usage by operation</h2>
        {usage.by_operation.length === 0 ? (
          <p className="muted">No AI calls yet.</p>
        ) : (
          <table className="table">
            <thead>
              <tr><th>Operation</th><th>Tier</th><th>Model</th><th className="num">Calls</th><th className="num">Tokens in</th><th className="num">Tokens out</th><th className="num">Cache hits</th><th className="num">Cost</th></tr>
            </thead>
            <tbody>
              {usage.by_operation.map((r) => (
                <tr key={`${r.operation}-${r.model}`}>
                  <td>{r.operation}</td><td>{r.tier}</td><td className="mono small">{r.model}</td>
                  <td className="num">{r.calls}</td><td className="num">{(r.prompt_tokens ?? 0).toLocaleString()}</td><td className="num">{(r.completion_tokens ?? 0).toLocaleString()}</td>
                  <td className="num">{r.cache_hits}</td><td className="num">${r.cost_usd.toFixed(5)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="card stat">
      <span className="muted small">{label}</span>
      <strong>{value}</strong>
    </div>
  );
}
