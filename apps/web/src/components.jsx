import React from "react";
import { formatNumber } from "./api.js";

const paths = {
  overview: "M3 13h8V3H3v10Zm0 8h8v-6H3v6Zm10 0h8V11h-8v10Zm0-18v6h8V3h-8Z",
  rag: "M4 4h16v13H6l-2 2V4Zm4 4h8M8 12h5", monitoring: "M3 12h4l2-6 4 12 2-6h6",
  incidents: "M12 3 2 20h20L12 3Zm0 6v4m0 3h.01", agents: "M9 3h6v3H9V3ZM5 9h14v10H5V9Zm4 4h.01M15 13h.01M9 17h6",
  chaos: "M12 2v4m0 12v4M4.93 4.93l2.83 2.83m8.48 8.48 2.83 2.83M2 12h4m12 0h4M4.93 19.07l2.83-2.83m8.48-8.48 2.83-2.83M9 12a3 3 0 1 0 6 0 3 3 0 0 0-6 0Z",
  memory: "M5 4h14v16H5zM8 8h8M8 12h8M8 16h5", benchmarks: "M4 20V10m5 10V4m6 16v-7m5 7V7",
  infrastructure: "M4 5h16v5H4V5Zm0 9h16v5H4v-5ZM8 7.5h.01M8 16.5h.01", refresh: "M20 11a8 8 0 1 0-2.34 5.66M20 4v7h-7",
  check: "m5 12 4 4L19 6", close: "m6 6 12 12M18 6 6 18", upload: "M12 16V4m0 0L7 9m5-5 5 5M4 20h16",
  search: "m21 21-4.35-4.35M19 11a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z", arrow: "m9 18 6-6-6-6", menu: "M4 7h16M4 12h16M4 17h16",
};

export function Icon({ name, size = 20 }) {
  return <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name] || paths.overview} /></svg>;
}
export function Badge({ children, tone = "neutral" }) { return <span className={`badge badge-${tone}`}>{children}</span>; }
export function Status({ value, label }) {
  const normalized = String(value || "unknown").toLowerCase();
  const tone = ["ready", "available", "active", "resolved", "completed", "healthy", "ok"].includes(normalized) ? "success" : ["failed", "critical", "unavailable", "error", "rolled_back"].includes(normalized) ? "danger" : ["pending", "processing", "awaiting_approval", "warning", "degraded"].includes(normalized) ? "warning" : "neutral";
  return <span className={`status status-${tone}`}><i />{label || String(value || "unknown").replaceAll("_", " ")}</span>;
}
export function PageHeader({ eyebrow, title, description, actions }) { return <div className="page-header"><div><p className="eyebrow">{eyebrow}</p><h1>{title}</h1>{description && <p className="page-description">{description}</p>}</div>{actions && <div className="page-actions">{actions}</div>}</div>; }
export function Panel({ title, subtitle, children, className = "", action }) { return <section className={`panel ${className}`}>{(title || action) && <div className="panel-heading"><div>{title && <h2>{title}</h2>}{subtitle && <p>{subtitle}</p>}</div>{action}</div>}{children}</section>; }
export function Metric({ label, value, unit, change, tone = "default", icon }) { return <div className={`metric metric-${tone}`}><div className="metric-label">{icon && <Icon name={icon} size={17} />}<span>{label}</span></div><div className="metric-value">{value ?? "—"}{unit && <small>{unit}</small>}</div>{change && <div className="metric-change">{change}</div>}</div>; }
export function Skeleton({ rows = 4 }) { return <div className="skeleton" aria-label="Loading">{Array.from({ length: rows }, (_, index) => <i key={index} />)}</div>; }
export function Empty({ title = "No recorded data", detail = "Data will appear when the backend records it." }) { return <div className="empty"><div className="empty-mark">∅</div><strong>{title}</strong><p>{detail}</p></div>; }
export function ErrorState({ message, onRetry }) { return <div className="error-state"><strong>Data source unavailable</strong><p>{message}</p>{onRetry && <button className="button secondary small" onClick={onRetry}>Retry</button>}</div>; }
export function Sparkline({ values = [], color = "#35d6cf", height = 64 }) {
  if (!values.length) return <div className="chart-empty">No samples in this range</div>;
  const numbers = values.map(Number); const min = Math.min(...numbers); const max = Math.max(...numbers); const range = max - min || 1;
  const points = numbers.map((value, index) => `${(index / Math.max(numbers.length - 1, 1)) * 100},${height - 6 - ((value - min) / range) * (height - 12)}`).join(" ");
  return <svg className="sparkline" viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" aria-hidden="true"><polygon points={`0,${height} ${points} 100,${height}`} fill={color} opacity=".09" /><polyline points={points} fill="none" stroke={color} strokeWidth="1.8" vectorEffect="non-scaling-stroke" /></svg>;
}
export function Progress({ value, label }) { const bounded = Math.min(Math.max(Number(value || 0), 0), 100); return <div className="progress-wrap"><div className="progress-meta"><span>{label}</span><strong>{formatNumber(bounded)}%</strong></div><div className="progress"><i style={{ width: `${bounded}%` }} /></div></div>; }
export function RefreshButton({ onClick }) { return <button className="icon-button" onClick={onClick} aria-label="Refresh" title="Refresh"><Icon name="refresh" size={17} /></button>; }
export function Tabs({ items, value, onChange }) { return <div className="tabs">{items.map((item) => <button key={item.value} className={value === item.value ? "active" : ""} onClick={() => onChange(item.value)}>{item.label}</button>)}</div>; }
export function Donut({ value = 0, label, tone = "cyan" }) { const bounded = Math.min(Math.max(Number(value || 0), 0), 100); return <div className={`donut donut-${tone}`} style={{ "--value": `${bounded * 3.6}deg` }}><div><strong>{formatNumber(bounded)}%</strong><span>{label}</span></div></div>; }
