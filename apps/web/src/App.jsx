import React, { useEffect, useState } from "react";
import { useResource } from "./api.js";
import { Badge, Icon, Status } from "./components.jsx";
import { BenchmarksPage, ChaosPage, IncidentsPage, InfrastructurePage, MemoryPage, MonitoringPage, ObservatoryPage, OverviewPage, RagPage } from "./pages.jsx";

const navigation = [
  { id: "overview", label: "Overview", icon: "overview" },
  { id: "rag", label: "RAG Playground", icon: "rag" },
  { group: "OPERATIONS" },
  { id: "monitoring", label: "Live Monitoring", icon: "monitoring" },
  { id: "incidents", label: "Incidents", icon: "incidents" },
  { id: "observatory", label: "Agent Observatory", icon: "agents" },
  { id: "chaos", label: "Chaos Laboratory", icon: "chaos", priority: true },
  { group: "KNOWLEDGE & SYSTEM" },
  { id: "memory", label: "Verified Memory", icon: "memory" },
  { id: "benchmarks", label: "Evaluation", icon: "benchmarks" },
  { id: "infrastructure", label: "Infrastructure", icon: "infrastructure" },
];

function currentRoute() {
  const value = window.location.hash.replace(/^#\/?/, "");
  return navigation.some((item) => item.id === value) ? value : "overview";
}

export default function App() {
  const [route, setRoute] = useState(currentRoute); const [sidebar, setSidebar] = useState(false);
  const health = useResource("/health/ready", { interval: 10000 });
  const overview = useResource("/api/v1/dashboard/overview", { interval: 10000 });
  useEffect(() => { const onHash = () => { setRoute(currentRoute()); setSidebar(false); }; window.addEventListener("hashchange", onHash); return () => window.removeEventListener("hashchange", onHash); }, []);
  function navigate(value) { window.location.hash = `/${value}`; setRoute(value); setSidebar(false); }
  const page = {
    overview: <OverviewPage navigate={navigate} />, rag: <RagPage />, monitoring: <MonitoringPage />,
    incidents: <IncidentsPage />, observatory: <ObservatoryPage />, chaos: <ChaosPage />,
    memory: <MemoryPage />, benchmarks: <BenchmarksPage />, infrastructure: <InfrastructurePage />,
  }[route];
  const routeLabel = navigation.find((item) => item.id === route)?.label;
  return <div className="app-shell">
    <aside className={`sidebar ${sidebar ? "open" : ""}`}>
      <div className="brand"><div className="brand-mark"><span /><span /><span /></div><div><strong>AgentOps</strong><small>CONTROL PLANE</small></div></div>
      <nav>{navigation.map((item, index) => item.group ? <p className="nav-group" key={`${item.group}-${index}`}>{item.group}</p> : <button key={item.id} className={`${route === item.id ? "active" : ""} ${item.priority ? "priority" : ""}`} onClick={() => navigate(item.id)}><Icon name={item.icon} size={18} /><span>{item.label}</span>{item.priority && <i />}</button>)}</nav>
      <div className="sidebar-status"><div><Status value={health.error ? "unavailable" : health.data?.status || "pending"} label="API connection" /><small>{health.error ? "Backend unavailable" : "AWS learner-lab"}</small></div><Badge tone={overview.data?.external_cost_usd != null ? "success" : "neutral"}>{overview.data?.external_cost_usd != null ? `$${Number(overview.data.external_cost_usd).toFixed(2)} inference` : "cost unavailable"}</Badge></div>
      <div className="operator"><div>OP</div><span><strong>Operator</strong><small>Bounded access</small></span></div>
    </aside>
    {sidebar && <button className="sidebar-backdrop" onClick={() => setSidebar(false)} aria-label="Close navigation" />}
    <div className="workspace">
      <header className="topbar"><button className="mobile-menu" onClick={() => setSidebar(true)}><Icon name="menu" /></button><div><span>AgentOps</span><b>/</b><strong>{routeLabel}</strong></div><div className="topbar-right"><Badge tone="info">AWS · us-east-1</Badge><span className="utc-clock">{new Intl.DateTimeFormat(undefined, { timeZoneName: "short", hour: "2-digit", minute: "2-digit" }).format(new Date())}</span></div></header>
      <main className="content">{page}</main>
      <footer className="app-footer"><span>Controlled multi-agent AIOps · learner-lab</span><span>Prohibited actions blocked · integrity-bound approvals · durable audit</span></footer>
    </div>
  </div>;
}
