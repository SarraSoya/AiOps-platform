import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

function App() {
  const [documents, setDocuments] = useState([]);
  const [health, setHealth] = useState("checking");
  const [busy, setBusy] = useState(false);
  const [question, setQuestion] = useState("What recovery objectives does AgentOps use?");
  const [answer, setAnswer] = useState("");
  const [citations, setCitations] = useState([]);
  const [message, setMessage] = useState("");

  async function refresh() {
    try {
      const [healthResponse, docsResponse] = await Promise.all([fetch("/health/ready"), fetch("/api/v1/documents")]);
      setHealth(healthResponse.ok ? "ready" : "unavailable");
      if (docsResponse.ok) setDocuments(await docsResponse.json());
    } catch { setHealth("unavailable"); }
  }

  useEffect(() => { refresh(); const timer = setInterval(refresh, 3000); return () => clearInterval(timer); }, []);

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

  return <main>
    <header><div><p className="eyebrow">AWS-FIRST · PHASE 1</p><h1>Grounded answers, observable evidence.</h1><p className="lede">A compact RAG slice running on k3s, PostgreSQL/pgvector, and private S3.</p></div><span className={`health ${health}`}>API {health}</span></header>
    <section className="grid">
      <article className="panel"><p className="step">01 · INGEST</p><h2>Knowledge collection</h2><form onSubmit={upload}><input name="document" type="file" accept=".txt,.md,text/plain,text/markdown" /><button disabled={busy}>Upload document</button></form><div className="documents">{documents.length === 0 && <p className="muted">No documents yet.</p>}{documents.map((document) => <div className="document" key={document.id}><span>{document.filename}</span><strong className={document.status}>{document.status}</strong></div>)}</div></article>
      <article className="panel query"><p className="step">02 · ASK</p><h2>Evidence-backed query</h2><form onSubmit={ask}><textarea value={question} onChange={(event) => setQuestion(event.target.value)} /><button disabled={busy || !documents.some((item) => item.status === "ready")}>Ask collection</button></form><div className="answer">{answer || "The streamed answer will appear here."}</div>{citations.length > 0 && <div className="citations">{citations.map((citation) => <span key={citation.chunk_id}>{citation.filename} · chunk {citation.position + 1}</span>)}</div>}</article>
    </section><footer>{message || "External inference spend: $0.00"}</footer>
  </main>;
}

createRoot(document.getElementById("root")).render(<App />);
