import { FormEvent, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, Json } from "../api";
import { Alert, Field } from "../components/ui";
import { ApplicationFields, cleanApplication } from "./Admissions";

/** The school's public admissions page: apply for a place, or check an application. No sign-in. */
export default function Apply() {
  const { slug = "" } = useParams();
  const [school, setSchool] = useState<Json | null>(null);
  const [missing, setMissing] = useState(false);
  const [mode, setMode] = useState<"apply" | "check">("apply");
  const [f, setF] = useState<Json>({});
  const [done, setDone] = useState<Json | null>(null);
  const [check, setCheck] = useState({ ref: "", phone: "" });
  const [status, setStatus] = useState<Json | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api(`/admissions/public/${encodeURIComponent(slug)}`).then(setSchool).catch(() => setMissing(true)); }, [slug]);
  const go = (fn: () => Promise<void>) => async (e: FormEvent) => {
    e.preventDefault(); setErr(null); setBusy(true);
    try { await fn(); } catch (ex) { setErr((ex as Error).message); } finally { setBusy(false); }
  };
  const submit = go(async () => setDone(await api(`/admissions/public/${encodeURIComponent(slug)}`, { body: cleanApplication(f) })));
  const lookup = go(async () => setStatus(await api(`/admissions/public/${encodeURIComponent(slug)}/status?${new URLSearchParams(check)}`)));
  if (missing) return <Shell><Alert tone="info">This school is not taking applications online at the moment. Please contact the school directly.</Alert></Shell>;
  if (!school) return <Shell><div className="muted">Loading…</div></Shell>;
  return (
    <Shell title={school.school} sub={`Admissions ${school.intake_year}${school.county ? ` · ${school.county}` : ""}`}>
      <div className="toolbar" style={{ marginBottom: 16 }}>
        <button className={`btn ${mode === "apply" ? "primary" : ""}`} onClick={() => setMode("apply")}>Apply for a place</button>
        <button className={`btn ${mode === "check" ? "primary" : ""}`} onClick={() => setMode("check")}>Check an application</button>
      </div>
      {err && <Alert tone="error">{err}</Alert>}
      {mode === "check" ? (
        <form className="stack" onSubmit={lookup}>
          <div className="form cols">
            <Field label="Reference (from the SMS)"><input required placeholder="APP-2027-0001" value={check.ref} onChange={(e) => setCheck({ ...check, ref: e.target.value })} /></Field>
            <Field label="Parent's phone"><input required inputMode="tel" placeholder="07…" value={check.phone} onChange={(e) => setCheck({ ...check, phone: e.target.value })} /></Field>
          </div>
          <button className="btn primary" disabled={busy}>Check</button>
          {status && <Alert tone="ok">{status.name}'s application for {status.grade} ({status.ref}) is <strong>{status.status}</strong>.{status.interview_on && ` Interview: ${new Date(status.interview_on).toLocaleString()}.`}</Alert>}
        </form>
      ) : done ? (
        <Alert tone="ok">{done.already ? "We already have this application." : "Thank you, your application has been received."} Your reference is <strong>{done.ref}</strong>. We have sent it to you by SMS. The school will contact you on the phone number you gave.</Alert>
      ) : (
        <form className="stack" onSubmit={submit}>
          {school.message && <Alert tone="info"><span style={{ whiteSpace: "pre-wrap" }}>{school.message}</span></Alert>}
          <ApplicationFields f={f} set={(k, v) => setF({ ...f, [k]: v })} grades={school.grades} pathways={school.pathways} />
          <p className="muted small" style={{ margin: 0 }}>The school uses these details to consider the application and to contact you. {school.phone && `Questions: ${school.phone}.`}</p>
          <button className="btn primary lg" disabled={busy}>{busy ? "Sending…" : "Send application"}</button>
        </form>
      )}
    </Shell>
  );
}

function Shell({ title, sub, children }: { title?: string; sub?: string; children: React.ReactNode }) {
  return (
    <div style={{ maxWidth: 820, margin: "0 auto", padding: "32px 16px" }}>
      <div className="row" style={{ marginBottom: 20 }}><img src="/brand/mark-64.png" width={32} alt="" /><div><h1 style={{ margin: 0, fontSize: 22 }}>{title || "Admissions"}</h1>{sub && <div className="muted">{sub}</div>}</div></div>
      <div className="card card-pad">{children}</div>
      <div className="muted small" style={{ textAlign: "center", marginTop: 16 }}>Powered by ElimuBora</div>
    </div>
  );
}
