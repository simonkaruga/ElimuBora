import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { api, Json, pageGet } from "../api";
import { kes } from "../format";

export function Page({ title, sub, actions, children }: { title: string; sub?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <div>
      <div className="page-head">
        <div>
          <h1>{title}</h1>
          {sub && <p>{sub}</p>}
        </div>
        {actions && <div className="toolbar no-print">{actions}</div>}
      </div>
      <div className="stack">{children}</div>
    </div>
  );
}

export function Card({ title, actions, children, pad = true }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; pad?: boolean }) {
  return (
    <div className="card">
      {(title || actions) && (
        <div className="card-head">
          <h2>{title}</h2>
          {actions && <div className="toolbar">{actions}</div>}
        </div>
      )}
      <div className={pad ? "card-pad" : ""}>{children}</div>
    </div>
  );
}

export function Stat({ k, v, s, tone }: { k: string; v: ReactNode; s?: ReactNode; tone?: "good" | "warn" | "bad" }) {
  return (
    <div className={`card stat ${tone || ""}`}>
      <div className="k">{k}</div>
      <div className="v">{v}</div>
      {s && <div className="s">{s}</div>}
    </div>
  );
}

export function Money({ cents, owe }: { cents: number | null | undefined; owe?: boolean }) {
  const cls = owe && cents ? (cents > 0 ? "owe" : "credit") : "";
  return <span className={`num ${cls}`}>{owe && cents !== null && cents !== undefined && cents < 0 ? `${kes(-cents)} CR` : kes(cents)}</span>;
}

export function Badge({ tone, children }: { tone?: "green" | "amber" | "red" | "blue"; children: ReactNode }) {
  return <span className={`badge ${tone || ""}`}>{children}</span>;
}

const STATUS_TONE: Record<string, "green" | "amber" | "red" | "blue"> = {
  matched: "green", unmatched: "amber", voided: "red", open: "blue", void: "red", sent: "green", delivered: "green",
  failed: "red", queued: "amber", active: "green", fulfilled: "green", overdue: "red", cancelled: "red", pending: "amber",
  success: "green", approved: "green", draft: "amber", present: "green", absent: "red", late: "amber", excused: "blue",
  completed: "green", unpaid: "amber", paid: "green", transferred: "amber", left: "red", alumni: "blue",
  prepared: "amber", billed: "blue", part_paid: "amber", ignored: "blue", rejected: "red", receive: "green", issue: "blue",
  trial: "blue", past_due: "amber", locked: "red", suspended: "red", churned: "red",
  adjust: "amber", deposit: "green", spend: "blue", withdraw: "amber", tsc: "blue", bom: "green", private: "green",
};

export function Status({ s }: { s: string }) {
  return <Badge tone={STATUS_TONE[s]}>{s.replace(/_/g, " ")}</Badge>;
}

export function Modal({ title, onClose, children, footer, wide }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // with one dialog over another (a photo over the marking sheet), Escape closes only the top one
    const h = (e: KeyboardEvent) => e.key === "Escape" && [...document.querySelectorAll(".overlay")].pop() === ref.current && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div ref={ref} className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? "wide" : ""}`} role="dialog" aria-label={title}>
        <div className="modal-head">
          <h2>{title}</h2>
          <button className="btn ghost sm" onClick={onClose} aria-label="Close">✕</button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function Field({ label, children, full, hint }: { label: string; children: ReactNode; full?: boolean; hint?: ReactNode }) {
  return (
    <label className={`field ${full ? "full" : ""}`}>
      {label}
      {children}
      {hint && <span className="muted small" style={{ fontWeight: 400 }}>{hint}</span>}
    </label>
  );
}

export function Alert({ tone = "info", children }: { tone?: "error" | "ok" | "info" | "warn"; children: ReactNode }) {
  return <div className={`alert ${tone}`}>{children}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function Tabs<T extends string>({ value, onChange, tabs }: { value: T; onChange: (v: T) => void; tabs: [T, ReactNode][] }) {
  return (
    <div className="tabs no-print">
      {tabs.map(([k, l]) => (
        <button key={k} className={value === k ? "on" : ""} onClick={() => onChange(k)}>{l}</button>
      ))}
    </div>
  );
}

/** Load data from the API; reload() refetches. */
export function useApi<T = Json>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [savedAt, setSavedAt] = useState<number | null>(null); // showing the copy kept on this device
  const seq = useRef(0);
  const load = useCallback(async () => {
    if (!path) return;
    const n = ++seq.current;
    setLoading(true);
    try {
      const r = await pageGet<T>(path);
      if (n === seq.current) {
        setData(r.data);
        setSavedAt(r.savedAt);
        setError(null);
      }
    } catch (e) {
      if (n === seq.current) setError((e as Error).message);
    } finally {
      if (n === seq.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(() => {
    load();
  }, [load]);
  return { data, error, loading, reload: load, setData, savedAt };
}

let toastTimer: number | undefined;
export function toast(message: string, error = false) {
  document.querySelectorAll(".toast").forEach((t) => t.remove());
  const el = document.createElement("div");
  el.className = `toast ${error ? "error" : ""}`;
  el.textContent = message;
  document.body.appendChild(el);
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => el.remove(), error ? 6000 : 3500);
}

/** POST work that the server may move to the background (big schools). When it is queued, say so, wait for
 * the job and return its result, so callers handle both cases the same way. */
export async function bulk<T = Json>(path: string, body: Json): Promise<T> {
  const r = await api(path, { body });
  if (!r?.queued) return r as T;
  let job = r.job;
  toast(`${job.label} is running in the background${job.kind.startsWith("timetable") ? "" : ` (${job.size} learners)`}. You can keep working.`);
  for (let wait = 1500; job.status === "queued" || job.status === "running"; wait = Math.min(wait * 1.5, 10000)) {
    await new Promise((ok) => setTimeout(ok, wait));
    job = await api(`/jobs/${job.id}`);
  }
  if (job.status === "failed") throw new Error(`${job.label} failed: ${job.error || "unknown error"}`);
  return job.result as T;
}

/** Wrap an async action: shows errors as a toast, success message optional, and tracks busy state. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const run = useCallback(async <T,>(fn: () => Promise<T>, ok?: string | ((r: T) => string)): Promise<T | undefined> => {
    setBusy(true);
    try {
      const r = await fn();
      if (ok) toast(typeof ok === "function" ? ok(r) : ok);
      return r;
    } catch (e) {
      toast((e as Error).message, true);
      return undefined;
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, run };
}

export function Loading({ error }: { error?: string | null }) {
  return error ? <Alert tone="error">{error}</Alert> : <div className="muted" style={{ padding: 24 }}>Loading…</div>;
}

export function Meter({ pct, tone }: { pct: number | null | undefined; tone?: "amber" }) {
  return (
    <div className={`meter ${tone || ""}`}>
      <i style={{ width: `${Math.max(0, Math.min(100, pct || 0))}%` }} />
    </div>
  );
}

/** Form state for simple flat forms: [values, bind(name) for inputs, set(values), reset]. */
export function useForm<T extends Record<string, Json>>(initial: T) {
  const [f, setF] = useState<T>(initial);
  const bind = (k: keyof T) => ({
    value: String(f[k] ?? ""),
    onChange: (e: { target: { value: string; type?: string; checked?: boolean } }) =>
      setF((prev) => ({ ...prev, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value })),
  });
  return { f, setF, bind, reset: () => setF(initial) };
}

export const total = (rows: Json[] | null | undefined, key: string) => (rows || []).reduce((s, r) => s + (r[key] || 0), 0);

/** Account picker for expense accounts (5xxx). */
export function useExpenseAccounts() {
  const { data } = useApi<Json[]>("/accounting/accounts");
  return (data || []).filter((a) => a.type === "expense");
}
