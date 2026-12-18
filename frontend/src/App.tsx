import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { api, ApiError, session, type Answer, type Check, type Citation, type Comparison, type Doc, type Health, type LLMSettings, type Passage, type Report, type Usage } from "./api";
import { linkCitations, markSentence } from "./citations";

type View = "documents" | "ask" | "compare" | "usage" | "settings";

const VIEW_LABELS: Record<View, string> = { documents: "Documents", ask: "Ask documents", compare: "Compare", usage: "Usage & cost", settings: "AI settings" };

const STEP_LABELS: Record<string, string> = {
  extract_text: "Extract text",
  chunk_and_index: "Chunk & index",
  extract_fields: "Extract fields",
  run_checks: "Run checks",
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
  const [email, setEmail] = useState(import.meta.env.DEV ? "demo@docflow.ai" : "");
  const [password, setPassword] = useState(import.meta.env.DEV ? "demo12345" : "");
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
        <p className="hint">{import.meta.env.DEV ? "Demo account is pre-filled." : "Demo login is in the README."}</p>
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
  const [health, setHealth] = useState<Health | null>(null);

  const refresh = useCallback(async () => {
    try {
      setDocs(await api.documents());
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onLogout();
    }
  }, [onLogout]);

  const loadHealth = useCallback(() => {
    api.health().then(setHealth).catch(() => undefined);
  }, []);

  useEffect(() => {
    refresh();
    loadHealth();
  }, [refresh, loadHealth]);

  const views: View[] = user.role === "admin" ? ["documents", "ask", "compare", "usage", "settings"] : ["documents", "ask", "compare", "usage"];

  // Poll while any document is still being processed.
  const busy = docs.some((d) => d.status === "queued" || d.status === "processing");
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(refresh, 1200);
    return () => clearInterval(timer);
  }, [busy, refresh]);

  // Serverless hosting: the server cannot work after it answers, so the browser asks it to run the next steps.
  const driving = useRef(false);
  const pendingJob = docs.find((d) => d.latest_job && ["queued", "waiting", "running"].includes(d.latest_job.status))?.latest_job;
  const pending = pendingJob?.id;
  const doneSteps = (job?: { steps: { status: string }[] } | null) => job?.steps.filter((s) => s.status === "completed").length ?? 0;
  useEffect(() => {
    if (health?.worker !== "client" || !pending || driving.current) return;
    driving.current = true;
    const before = doneSteps(pendingJob);
    api
      .advance(pending)
      // No progress (another tab or a stalled call holds the job, or an error): wait before asking again.
      .then((job) => (job.status === "running" || doneSteps(job) === before ? wait(3000) : undefined))
      .catch(() => wait(3000))
      .then(refresh)
      .finally(() => {
        driving.current = false;
      });
  }, [health?.worker, pending, docs, refresh]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="app">
      <header className="topbar">
        <Logo />
        <nav>
          {views.map((v) => (
            <button key={v} className={view === v ? "tab active" : "tab"} aria-current={view === v ? "page" : undefined} onClick={() => setView(v)}>
              {VIEW_LABELS[v]}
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
        {view === "compare" && <CompareView docs={docs.filter((d) => d.status === "ready")} />}
        {view === "usage" && <UsageView />}
        {view === "settings" && user.role === "admin" && <SettingsView onSaved={loadHealth} />}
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
            <p className="muted empty">No documents yet. Upload a PDF, DOCX, TXT or image file to start.</p>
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
        <li><strong>Upload</strong> a PDF, DOCX or TXT business document, or a scan (PNG/JPG or scanned PDF).</li>
        <li>The workflow <strong>extracts text</strong>, <strong>indexes</strong> it for search, pulls out <strong>structured fields</strong> and writes a <strong>summary</strong>.</li>
        <li>You get a <strong>business report</strong> with action items, risks and recommendations, downloadable as PDF, Word, Markdown or JSON.</li>
        <li>Use <strong>Ask documents</strong> for answers with source references you can check, and <strong>Compare</strong> to see what changed between two documents.</li>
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
      <input ref={input} type="file" accept=".pdf,.docx,.txt,.png,.jpg,.jpeg" multiple hidden onChange={(e) => send(e.target.files)} />
      <div className="drop-icon" aria-hidden>⇪</div>
      <strong>{busy ? "Uploading..." : "Drop files or click to upload"}</strong>
      <span className="muted small">PDF, DOCX, TXT, PNG or JPG · up to 15 MB each</span>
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

  // The checks panel shows the checks, so the in-app report drops its copy of the table (downloads keep it).
  const html = useMemo(
    () => (report ? DOMPurify.sanitize(marked.parse(report.markdown.replace(/^## Checks\n[\s\S]*?(?=^## )/m, ""), { async: false }) as string) : ""),
    [report],
  );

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
              <button className="ghost" onClick={() => api.downloadReport(report.id, "pdf", doc.filename)}>Download PDF</button>
              <button className="ghost" onClick={() => api.downloadReport(report.id, "docx", doc.filename)}>Word</button>
              <button className="ghost" onClick={() => api.downloadReport(report.id, "md", doc.filename)}>.md</button>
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
          <ChecksPanel checks={report.structured.checks} />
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

const CHECK_ORDER = { fail: 0, warn: 1, pass: 2 } as const;
const CHECK_WORDS = { pass: "Pass", warn: "Warning", fail: "Fail" } as const;

function ChecksPanel({ checks }: { checks?: Check[] }) {
  if (!checks?.length) return null;
  const count = (status: Check["status"]) => checks.filter((c) => c.status === status).length;
  const summary = [
    count("pass") && `${count("pass")} passed`,
    count("warn") && `${count("warn")} ${count("warn") === 1 ? "warning" : "warnings"}`,
    count("fail") && `${count("fail")} failed`,
  ].filter(Boolean).join(" · ");
  const rows = [...checks].sort((a, b) => CHECK_ORDER[a.status] - CHECK_ORDER[b.status]);
  return (
    <section className="checks" aria-label="Automatic checks">
      <div className="checks-head">
        <h3>Automatic checks</h3>
        <span className="muted small">{summary}</span>
      </div>
      <ul>
        {rows.map((c) => (
          <li key={c.id} className={`check ${c.status}`}>
            <span className={`check-badge ${c.status}`}>{CHECK_WORDS[c.status]}</span>
            <span className="check-label">{c.label}</span>
            <span className="check-detail">{c.detail}</span>
          </li>
        ))}
      </ul>
    </section>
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

const renderMarkdown = (text: string) => DOMPurify.sanitize(marked.parse(text, { async: false }) as string);

function AskView({ docs }: { docs: Doc[] }) {
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [thread, setThread] = useState<Answer[]>([]); // the current conversation, oldest first
  const [live, setLive] = useState<{ question: string; text: string } | null>(null);
  const [source, setSource] = useState<{ citation: Citation; from: HTMLElement; answerId: string } | null>(null);

  const openRef = (a: Answer) => (e: React.MouseEvent<HTMLDivElement>) => {
    const button = (e.target as HTMLElement).closest<HTMLButtonElement>(".cite-ref");
    const citation = button && a.citations.find((c) => String(c.ref) === button.dataset.ref);
    if (button && citation) setSource({ citation, from: button, answerId: a.id });
  };

  const ask = async (e: React.FormEvent) => {
    e.preventDefault();
    const q = question.trim();
    if (q.length < 3) return;
    setBusy(true);
    setError("");
    setLive({ question: q, text: "" });
    const threadId = thread.at(-1)?.thread_id ?? null;
    const history = thread.slice(-4).map((a) => ({ question: a.question, answer: a.answer.slice(0, 3000) }));
    try {
      let res: Answer;
      let received = false;
      try {
        res = await api.askStream(q, scope, threadId, history, (t) => {
          received = true;
          setLive((l) => (l ? { ...l, text: l.text + t } : l));
        });
      } catch (err) {
        // A proxy that cannot stream: ask again without streaming. Once text has arrived the server is answering
        // (and may already have saved the answer), so a retry would only duplicate it.
        if (received || (err instanceof ApiError && err.status >= 400 && err.status < 500)) throw err;
        res = await api.ask(q, scope, threadId, history);
      }
      setThread((prev) => [...prev, res]);
      setQuestion("");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLive(null);
      setBusy(false);
    }
  };

  return (
    <div className="ask">
      <form className="card" onSubmit={ask}>
        <div className="card-head">
          <h2>Ask your documents</h2>
          {thread.length > 0 && (
            <button type="button" className="ghost" onClick={() => setThread([])} disabled={busy}>
              New conversation
            </button>
          )}
        </div>
        <p className="muted small">
          Answers use only your uploaded documents and cite the passages they come from.{" "}
          {thread.length > 0 && "Follow-up questions keep the context of this conversation."}
        </p>
        <div className="ask-row">
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={thread.length ? "Ask a follow-up, e.g. And when is it due?" : "e.g. What is the total amount due and when?"}
            maxLength={1000}
            aria-label="Question"
          />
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

      {live && (
        <div className="card answer" aria-live="polite">
          <h3>{live.question}</h3>
          {live.text ? <div className="markdown" dangerouslySetInnerHTML={{ __html: renderMarkdown(live.text) }} /> : <p className="muted">Searching your documents...</p>}
        </div>
      )}
      {[...thread].reverse().map((a) => (
        <div className="card answer" key={a.id} data-answer-id={a.id}>
          <h3>{a.question}</h3>
          <div
            className="markdown"
            onClick={openRef(a)}
            dangerouslySetInnerHTML={{ __html: linkCitations(renderMarkdown(a.answer), new Set(a.citations.map((c) => c.ref))) }}
          />
          <div className="meta">
            <span className="pill">{a.model}</span>
            <span className="muted small">{a.cached ? "served from cache · 0 tokens" : `${a.tokens.toLocaleString()} tokens · $${a.cost_usd.toFixed(5)}`}</span>
          </div>
          {a.citations.length > 0 && <h4>Sources</h4>}
          <ol className="citations">
            {a.citations.map((c) => (
              <li key={c.ref}>
                <div className="cite-head">
                  <button
                    type="button"
                    className="cite-source"
                    aria-label={`Source ${c.ref}: open the passage in ${c.filename}`}
                    data-ref={c.ref}
                    onClick={(e) => setSource({ citation: c, from: e.currentTarget, answerId: a.id })}
                  >
                    [{c.ref}] {c.filename}
                    {c.page ? `, page ${c.page}` : ""}
                  </button>{" "}
                  <span className="muted small">· chunk {c.chunk} · relevance {Math.round(c.score * 100)}%</span>
                </div>
                <blockquote>{c.snippet}</blockquote>
              </li>
            ))}
          </ol>
        </div>
      ))}
      {source && (
        <PassagePanel
          citation={source.citation}
          onClose={() => {
            const { from, citation, answerId } = source;
            setSource(null);
            // The answer may have re-rendered while the panel was open: focus the same button by its place if needed.
            requestAnimationFrame(() => {
              const card = from.isConnected ? null : document.querySelector(`[data-answer-id="${CSS.escape(answerId)}"]`);
              const target = from.isConnected ? from : card?.querySelector<HTMLElement>(`.${from.classList[0]}[data-ref="${citation.ref}"]`);
              target?.focus();
            });
          }}
        />
      )}
    </div>
  );
}

function PassagePanel({ citation, onClose }: { citation: Citation; onClose: () => void }) {
  const [idx, setIdx] = useState(citation.chunk);
  // The last loaded passage stays on screen while the next one loads, so the nav buttons keep focus.
  const [passage, setPassage] = useState<Passage | null>(null);
  const [status, setStatus] = useState<{ kind: "loading" | "ok" | "gone" } | { kind: "error"; text: string }>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const prevRef = useRef<HTMLButtonElement>(null);
  const nextRef = useRef<HTMLButtonElement>(null);
  const markRef = useRef<HTMLElement>(null);
  const lastNav = useRef<"prev" | "next" | null>(null);
  const downOnBackdrop = useRef(false);

  // showModal() traps focus, makes the page behind inert and puts the panel in the top layer.
  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) dialog.showModal();
    closeRef.current?.focus();
    return () => dialog?.close();
  }, []);
  useEffect(() => {
    let alive = true;
    setStatus({ kind: "loading" });
    api.passage(citation.document_id, idx).then(
      (p) => {
        if (!alive) return;
        setPassage(p);
        setStatus({ kind: "ok" });
      },
      (err) => {
        if (!alive) return;
        setPassage(null);
        setStatus(err instanceof ApiError && err.status === 404 ? { kind: "gone" } : { kind: "error", text: errorText(err) });
      },
    );
    return () => {
      alive = false;
    };
  }, [citation.document_id, idx, attempt]);
  useEffect(() => {
    if (status.kind !== "ok" || !passage) return;
    markRef.current?.scrollIntoView({ block: "center" });
    // Reaching the first or last passage disables the button that has focus: move focus to the other one.
    if (lastNav.current === "next" && passage.next_idx == null) (passage.prev_idx != null ? prevRef : closeRef).current?.focus();
    if (lastNav.current === "prev" && passage.prev_idx == null) (passage.next_idx != null ? nextRef : closeRef).current?.focus();
    lastNav.current = null;
  }, [status, passage]);

  const loading = status.kind === "loading";
  const go = (dir: "prev" | "next") => {
    const target = dir === "prev" ? passage?.prev_idx : passage?.next_idx;
    if (loading || target == null) return;
    lastNav.current = dir;
    setIdx(target);
  };
  const shown = status.kind === "ok" || loading ? passage : null;
  const marked = shown && shown.idx === citation.chunk ? markSentence(shown.text, citation.sentence ?? "", citation.snippet) : null;
  const page = shown?.page ?? citation.page;
  const where = `${citation.filename}${page ? `, page ${page}` : ""}`;

  return (
    <dialog
      ref={dialogRef}
      className="passage-panel"
      aria-labelledby="passage-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      // Close on a click on the backdrop only when the press also started there, so a text selection dragged out of
      // the panel does not close it.
      onMouseDown={(e) => (downOnBackdrop.current = e.target === e.currentTarget)}
      onClick={(e) => e.target === e.currentTarget && downOnBackdrop.current && onClose()}
    >
      <div className="passage-inner">
        <div className="passage-head">
          <h3 id="passage-title">Source passage — {where}</h3>
          <button ref={closeRef} type="button" className="ghost" onClick={onClose}>
            Close
          </button>
        </div>
        {shown && (
          <p className="muted small" aria-live="polite">
            Passage {shown.idx + 1} of {shown.total}
            {shown.idx !== citation.chunk ? " · not the cited passage" : ""}
            {loading ? " · loading..." : ""}
          </p>
        )}
        <div className="passage-body">
          {loading && !shown && <p className="muted">Loading the passage...</p>}
          {status.kind === "gone" && <p className="muted">This passage is no longer available.</p>}
          {status.kind === "error" && (
            <p className="error">
              {status.text}{" "}
              <button type="button" className="ghost" onClick={() => setAttempt((n) => n + 1)}>
                Retry
              </button>
            </p>
          )}
          {shown &&
            (marked ? (
              <p className="passage-text">
                {marked.before}
                <mark ref={markRef}>{marked.mark}</mark>
                {marked.after}
              </p>
            ) : (
              <p className="passage-text">{shown.text}</p>
            ))}
        </div>
        <div className="passage-nav">
          <button ref={prevRef} type="button" className="ghost" disabled={shown?.prev_idx == null} onClick={() => go("prev")}>
            Previous passage
          </button>
          <button ref={nextRef} type="button" className="ghost" disabled={shown?.next_idx == null} onClick={() => go("next")}>
            Next passage
          </button>
        </div>
      </div>
    </dialog>
  );
}

function CompareView({ docs }: { docs: Doc[] }) {
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Comparison | null>(null);
  const name = (id: string) => docs.find((d) => d.id === id)?.filename ?? "";

  const run = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    setResult(null);
    try {
      setResult(await api.compare(a, b));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ask">
      <form className="card" onSubmit={run}>
        <h2>Compare two documents</h2>
        <p className="muted small">For example two versions of a contract, or a quote and its invoice. Uses the extracted data of both reports.</p>
        {docs.length < 2 ? (
          <p className="muted small">Process at least two documents first.</p>
        ) : (
          <div className="compare-row">
            <label>
              Document A
              <select value={a} onChange={(e) => setA(e.target.value)} required>
                <option value="">Choose...</option>
                {docs.map((d) => <option key={d.id} value={d.id} disabled={d.id === b}>{d.filename}</option>)}
              </select>
            </label>
            <label>
              Document B
              <select value={b} onChange={(e) => setB(e.target.value)} required>
                <option value="">Choose...</option>
                {docs.map((d) => <option key={d.id} value={d.id} disabled={d.id === a}>{d.filename}</option>)}
              </select>
            </label>
            <button className="primary" disabled={busy || !a || !b}>{busy ? "Comparing..." : "Compare"}</button>
          </div>
        )}
        {error && <p className="error">{error}</p>}
      </form>
      {result && (
        <div className="card">
          <h3>Summary</h3>
          <p>{result.summary}</p>
          {result.differences.length > 0 && (
            <div className="table-scroll">
              <table className="compare-table">
                <thead>
                  <tr>
                    <th>Topic</th>
                    <th className="ellipsis">{name(a)}</th>
                    <th className="ellipsis">{name(b)}</th>
                    <th>Impact</th>
                  </tr>
                </thead>
                <tbody>
                  {result.differences.map((d, i) => (
                    <tr key={i}>
                      <td><strong>{d.topic}</strong></td>
                      <td>{d.document_a}</td>
                      <td>{d.document_b}</td>
                      <td><span className={`impact ${d.significance}`}>{d.significance}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {result.recommendations.length > 0 && (
            <>
              <h3>Recommendations</h3>
              <ul>{result.recommendations.map((r, i) => <li key={i}>{r}</li>)}</ul>
            </>
          )}
        </div>
      )}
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

function SettingsView({ onSaved }: { onSaved: () => void }) {
  const [data, setData] = useState<LLMSettings | null>(null);
  const [providerId, setProviderId] = useState("local");
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [fastModel, setFastModel] = useState("");
  const [smartModel, setSmartModel] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const [busy, setBusy] = useState<"" | "test" | "save" | "clear">("");
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const pick = useCallback((settings: LLMSettings, id: string) => {
    const p = settings.providers.find((x) => x.id === id);
    const isActive = settings.active.provider === id;
    setProviderId(id);
    setApiKey("");
    setModels([]);
    setBaseUrl(isActive && p?.editable_url ? settings.active.base_url : p?.base_url ?? "");
    setFastModel(isActive && id !== "local" ? settings.active.fast_model : p?.default_fast_model ?? "");
    setSmartModel(isActive && id !== "local" ? settings.active.smart_model : p?.default_smart_model ?? "");
  }, []);

  useEffect(() => {
    api
      .llmSettings()
      .then((s) => {
        setData(s);
        pick(s, s.active.provider);
      })
      .catch((e) => setNotice({ ok: false, text: errorText(e) }));
  }, [pick]);

  if (!data) return notice ? <p className="error">{notice.text}</p> : <p className="muted">Loading...</p>;
  const provider = data.providers.find((p) => p.id === providerId) ?? data.providers[0];
  const isLocal = provider.id === "local";
  const payload = (extra: { clear_key?: boolean } = {}) => ({
    provider: provider.id,
    base_url: provider.editable_url ? baseUrl : undefined,
    fast_model: isLocal ? undefined : fastModel,
    smart_model: isLocal ? undefined : smartModel,
    api_key: apiKey || undefined,
    ...extra,
  });
  const missingKey = provider.needs_key && !provider.has_key && !apiKey.trim();
  const locked = !data.editable;
  const modelOptions = Array.from(new Set([provider.default_fast_model, provider.default_smart_model, ...models].filter(Boolean)));

  const run = async (kind: "test" | "save" | "clear") => {
    setBusy(kind);
    setNotice(null);
    try {
      if (kind === "test") {
        const res = await api.testLlmSettings(payload());
        setModels(res.models);
        setNotice({ ok: res.ok, text: res.message + (res.models.length ? ` ${res.models.length} models loaded into the model menus.` : "") });
      } else {
        const res = await api.saveLlmSettings(payload(kind === "clear" ? { clear_key: true } : {}));
        setData(res);
        setApiKey("");
        onSaved();
        setNotice({ ok: true, text: kind === "clear" ? "Saved key removed." : `Saved. ${provider.label} is now used for all AI tasks.` });
      }
    } catch (e) {
      setNotice({ ok: false, text: errorText(e) });
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="stack settings">
      <div className="card">
        <div className="card-head">
          <div>
            <h2>AI provider</h2>
            <p className="muted small">Pick which API runs extraction, summaries, insights and answers. Changes apply right away for every user.</p>
          </div>
          <span className="pill">Active: {data.providers.find((p) => p.id === data.active.provider)?.label ?? data.active.provider}</span>
        </div>
        {locked && (
          <p className="notice warn" role="note">
            View only. On this server, only accounts listed in <code>DOCFLOW_LLM_SETTINGS_EDITORS</code> can change the provider or keys.
          </p>
        )}
        <div className="provider-menu" role="radiogroup" aria-label="AI provider">
          {data.providers.map((p) => (
            <button
              key={p.id}
              type="button"
              role="radio"
              aria-checked={p.id === providerId}
              className={p.id === providerId ? "provider active" : "provider"}
              onClick={() => {
                setNotice(null);
                pick(data, p.id);
              }}
            >
              <span className="provider-name">{p.label}</span>
              <span className="muted small">
                {p.id === data.active.provider ? "In use" : !p.needs_key ? "No key needed" : p.has_key ? `Key ${p.key_hint}` : "Needs a key"}
              </span>
            </button>
          ))}
        </div>
      </div>

      <form
        className="card form"
        onSubmit={(e) => {
          e.preventDefault();
          if (!locked) run("save");
        }}
      >
        <fieldset disabled={locked} className="plain">
        <h2>{provider.label}</h2>
        {isLocal ? (
          <p className="muted small">The offline engine runs on the server with no API calls and no cost. Answers are extractive and simpler than a hosted model.</p>
        ) : (
          <>
            {(provider.needs_key || provider.has_key || provider.editable_url) && (
              <label>
                API key
                <input
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={provider.has_key ? `Saved key ${provider.key_hint} (from ${provider.key_source}). Paste to replace.` : provider.needs_key ? "Paste your API key" : "Optional"}
                />
                <span className="muted small">
                  Stored encrypted on the server and never shown again.
                  {provider.key_url && (
                    <>
                      {" "}
                      <a href={provider.key_url} target="_blank" rel="noreferrer noopener">
                        Get a {provider.label} key
                      </a>
                    </>
                  )}
                </span>
              </label>
            )}
            {provider.editable_url && (
              <label>
                Base URL
                <input type="url" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://host/v1" spellCheck={false} />
              </label>
            )}
            <div className="form-row">
              <label>
                Fast model <span className="muted small">extraction, summaries, short answers</span>
                <input list="model-options" value={fastModel} onChange={(e) => setFastModel(e.target.value)} spellCheck={false} />
              </label>
              <label>
                Smart model <span className="muted small">insights, analytical answers</span>
                <input list="model-options" value={smartModel} onChange={(e) => setSmartModel(e.target.value)} spellCheck={false} />
              </label>
              <datalist id="model-options">
                {modelOptions.map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
            </div>
          </>
        )}
        {notice && (
          <p className={notice.ok ? "notice ok" : "error"} role="status" aria-live="polite">
            {notice.text}
          </p>
        )}
        <div className="actions start">
          <button type="submit" className="primary" disabled={!!busy || missingKey}>
            {busy === "save" ? "Saving..." : isLocal ? "Use offline engine" : `Save and use ${provider.label}`}
          </button>
          {!isLocal && (
            <button type="button" onClick={() => run("test")} disabled={!!busy || missingKey}>
              {busy === "test" ? "Testing..." : "Test connection & load models"}
            </button>
          )}
          {provider.key_source === "saved" && (
            <button type="button" className="ghost danger" onClick={() => run("clear")} disabled={!!busy || provider.id === data.active.provider}>
              {busy === "clear" ? "Removing..." : "Remove saved key"}
            </button>
          )}
        </div>
        </fieldset>
      </form>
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

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
