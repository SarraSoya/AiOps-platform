import { useCallback, useEffect, useRef, useState } from "react";

export async function request(path, options = {}) {
  const response = await fetch(path, options);
  const type = response.headers.get("content-type") || "";
  const payload = type.includes("json") ? await response.json() : await response.text();
  if (!response.ok) {
    const message = typeof payload === "object" ? payload.detail : payload;
    throw new Error(message || `Request failed (${response.status})`);
  }
  return payload;
}

export function useResource(path, { interval = 0, enabled = true } = {}) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const mounted = useRef(true);
  const refresh = useCallback(async () => {
    if (!enabled) return;
    try {
      const value = await request(path);
      if (mounted.current) { setData(value); setError(""); }
    } catch (reason) {
      if (mounted.current) setError(reason.message || "Service unavailable");
    } finally {
      if (mounted.current) setLoading(false);
    }
  }, [path, enabled]);
  useEffect(() => {
    mounted.current = true; setLoading(true); refresh();
    const timer = interval ? window.setInterval(refresh, interval) : null;
    return () => { mounted.current = false; if (timer) window.clearInterval(timer); };
  }, [refresh, interval]);
  return { data, error, loading, refresh, setData };
}

export async function streamQuery(question, handlers) {
  const response = await fetch("/api/v1/query", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }) });
  if (!response.ok || !response.body) {
    let detail = "Query failed";
    try { detail = (await response.json()).detail || detail; } catch { /* empty */ }
    throw new Error(detail);
  }
  const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = "";
  while (true) {
    const { done, value } = await reader.read(); if (done) break;
    buffer += decoder.decode(value, { stream: true }); const frames = buffer.split("\n\n"); buffer = frames.pop() || "";
    for (const frame of frames) {
      const event = frame.match(/^event: (.+)$/m)?.[1]; const raw = frame.match(/^data: (.+)$/m)?.[1];
      if (event && raw) handlers[event]?.(JSON.parse(raw));
    }
  }
}

export const formatNumber = (value, digits = 0) => value == null
  ? "—"
  : new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(Number(value));
export const formatTime = (value) => value ? new Intl.DateTimeFormat(undefined, { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" }).format(new Date(value)) : "—";
export function relativeTime(value) {
  if (!value) return "—"; const seconds = Math.round((new Date(value).getTime() - Date.now()) / 1000); const formatter = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  if (Math.abs(seconds) < 60) return formatter.format(seconds, "second"); const minutes = Math.round(seconds / 60);
  if (Math.abs(minutes) < 60) return formatter.format(minutes, "minute"); return formatter.format(Math.round(minutes / 60), "hour");
}
