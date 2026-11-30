import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

function App() {
  const [documents, setDocuments] = useState([]);
  const [incidents, setIncidents] = useState([]);
  const [experiments, setExperiments] = useState([]);
  const [health, setHealth] = useState("checking");
  const [busy, setBusy] = useState(false);
  const [question, setQuestion] = useState("What recovery objectives does AgentOps use?");
  const [answer, setAnswer] = useState("");
  const [citations, setCitations] = useState([]);
  const [message, setMessage] = useState("");

  async function refresh() {
    try {
      const [healthResponse, docsResponse, incidentsResponse, chaosResponse] = await Promise.all([
        fetch("/health/ready"), fetch("/api/v1/documents"), fetch("/api/v1/incidents"), fetch("/api/v1/chaos/experiments"),
      ]);
      setHealth(healthResponse.ok ? "ready" : "unavailable");
      if (docsResponse.ok) setDocuments(await docsResponse.json());
      if (incidentsResponse.ok) setIncidents(await incidentsResponse.json());
      if (chaosResponse.ok) setExperiments(await chaosResponse.json());
    } catch { setHealth("unavailable"); }
  }

  useEffect(() => { refresh(); const timer = setInterval(refresh, 5000); return () => clearInterval(timer); }, []);

  async function upload(event) {
    event.preventDefault();
    const file = event.currentTarget.elements.document.files[0];
    if (!file) return;
    setBusy(true); setMessage("Uploading to encrypted S3 storage…");
    const body = new FormData(); body.append("file", file);
    const response = await fetch("/api/v1/documents", { method: "POST", headers: { "Idempotency-Key": `${file.name}-${file.size}-${file.lastModified}` }, body });
    const payload = await response.json();
    setMessage(response.ok ? `Accepted ${payload.filename}` : payload.detail || "Upload failed");
    setBusy(false); refresh();
  }

  async function ask(event) {
    event.preventDefault(); setBusy(true); setAnswer(""); setCitations([]); setMessage("Retrieving grounded evidence…");
    const response = await fetch("/api/v1/query", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }) });
    if (!response.ok || !response.body) { setMessage("Query failed"); setBusy(false); return; }
    const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = "";
    while (true) {
      const { done, value } = await reader.read(); if (done) break;
      buffer += decoder.decode(value, { stream: true }); const frames = buffer.split("\n\n"); buffer = frames.pop();
      for (const frame of frames) {
        const type = frame.match(/^event: (.+)$/m)?.[1]; const data = JSON.parse(frame.match(/^data: (.+)$/m)?.[1] || "null");
        if (type === "token") setAnswer((current) => current + data.text);
        if (type === "citations") setCitations(data);
        if (type === "error") setMessage(data.detail);
        if (type === "done") setMessage(`Grounded response · ${data.provider} · $${data.external_cost_usd}`);
      }
    }
    setBusy(false);
  }

  const openIncidents = incidents.filter((item) => !["RESOLVED", "INCONCLUSIVE"].includes(item.state)).length;
  return <main>
    <header><div><p className="eyebrow">AWS-FIRST · AGENTOPS MVP</p><h1>Evidence in. Safe recovery out.</h1><p className="lede">A controlled two-agent workflow for grounded RAG operations, bounded remediation, and verified incident memory.</p></div><span className={`health ${health}`}>API {health}</span></header>
    <section className="status-strip"><div><span>Open incidents</span><strong>{openIncidents}</strong></div><div><span>Active experiments</span><strong>{experiments.filter((item) => item.state === "ACTIVE").length}</strong></div><div><span>External inference</span><strong>$0.00</strong></div></section>
    <section className="grid">
      <article className="panel"><p className="step">01 · INGEST</p><h2>Knowledge collection</h2><form onSubmit={upload}><input name="document" type="file" accept=".txt,.md,text/plain,text/markdown" /><button disabled={busy}>Upload document</button></form><div className="documents">{documents.length === 0 && <p className="muted">No documents yet.</p>}{documents.map((document) => <div className="document" key={document.id}><span>{document.filename}</span><strong className={document.status}>{document.status}</strong></div>)}</div></article>
      <article className="panel query"><p className="step">02 · ASK</p><h2>Evidence-backed query</h2><form onSubmit={ask}><textarea value={question} onChange={(event) => setQuestion(event.target.value)} /><button disabled={busy || !documents.some((item) => item.status === "ready")}>Ask collection</button></form><div className="answer">{answer || "The streamed answer will appear here."}</div>{citations.length > 0 && <div className="citations">{citations.map((citation) => <span key={citation.chunk_id}>{citation.filename} · chunk {citation.position + 1}</span>)}</div>}</article>
      <article className="panel wide"><p className="step">03 · OPERATE</p><h2>Incident timeline</h2><div className="table">{incidents.length === 0 && <p className="muted">No durable incidents.</p>}{incidents.slice(0, 8).map((incident) => <div className="row" key={incident.id}><span><b>{incident.component}</b><small>{incident.title}</small></span><span className={`pill ${incident.severity}`}>{incident.severity}</span><strong>{incident.state}</strong></div>)}</div></article>
      <article className="panel wide"><p className="step">04 · VALIDATE</p><h2>Bounded chaos leases</h2><div className="table">{experiments.length === 0 && <p className="muted">No experiments. Signed manifests are submitted through the operator API.</p>}{experiments.slice(0, 8).map((experiment) => <div className="row" key={experiment.id}><span><b>{experiment.manifest_hash.slice(0, 12)}</b><small>expires {new Date(experiment.expires_at).toLocaleString()}</small></span><strong>{experiment.state}</strong><span>{experiment.cleanup_verified ? "cleanup verified" : "lease bounded"}</span></div>)}</div></article>
    </section><footer>{message || "R2 actions require an exact, unexpired operator approval. R3 actions are forbidden."}</footer>
  </main>;
}

createRoot(document.getElementById("root")).render(<App />);
