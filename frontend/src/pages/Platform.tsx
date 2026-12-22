import { FormEvent, useCallback, useEffect, useState } from "react";
import { Json, papi, PLATFORM_KEY } from "../api";
import { QrCode } from "../components/QrCode";
import { Alert, Badge, Card, Empty, Field, Loading, Meter, Modal, Stat, Status, Tabs, toast, useAction, useForm } from "../components/ui";
import { date, dateTime, fileSize, kes } from "../format";

/** ElimuBora's partner portal, run by Avinaya: platform admins bill schools and manage agents; agents track leads and
 * commission. Admins must turn on two-step sign-in before anything else opens (unless the server is in debug mode). */
export default function Platform() {
  const [me, setMe] = useState<Json | null>(null);
  const [loading, setLoading] = useState(!!localStorage.getItem(PLATFORM_KEY));
  useEffect(() => {
    if (!localStorage.getItem(PLATFORM_KEY)) return;
    papi("/me").then(setMe).catch(() => undefined).finally(() => setLoading(false));
  }, []);
  if (loading) return <Loading />;
  if (!me) return <PlatformLogin onIn={(r) => { localStorage.setItem(PLATFORM_KEY, r.token); setMe(r.me); }} />;
  const out = () => { localStorage.removeItem(PLATFORM_KEY); setMe(null); };
  return (
    <div style={{ minHeight: "100vh" }}>
      <header className="topbar" style={{ background: "var(--brand-950)", color: "#fff", borderColor: "transparent" }}>
        <div className="row"><img src="/brand/mark-64.png" width={26} alt="" /><strong>ElimuBora partner portal</strong><span className="small" style={{ opacity: .75 }}>Avinaya</span><Badge tone={me.role === "admin" ? "blue" : "green"}>{me.role}</Badge></div>
        <div className="row"><span className="small">{me.full_name}{me.agent_code && <> · code <strong>{me.agent_code}</strong></>}</span>
          <button className="btn sm" onClick={out}>Sign out</button></div>
      </header>
      <main className="content" style={{ margin: "0 auto" }}>
        {me.mfa_required ? <PortalMfa required onDone={setMe} />
          : <>{!me.mfa && <PortalMfa onDone={setMe} />}{me.role === "admin" ? <Admin /> : <Agent me={me} />}</>}
      </main>
    </div>
  );
}

/** Two-step sign-in for a portal account. Required for Avinaya's admins; offered to agents. */
function PortalMfa({ required, onDone }: { required?: boolean; onDone: (me: Json) => void }) {
  const { busy, run } = useAction();
  const [password, setPassword] = useState("");
  const [setup, setSetup] = useState<Json | null>(null);
  const [code, setCode] = useState("");
  const [done, setDone] = useState<Json | null>(null);
  if (done) return (
    <Card title="Two-step sign-in is on">
      <div className="stack">
        <Alert tone="warn">Write these recovery codes down and keep them somewhere safe, away from your phone. Each one signs you in once if you lose the phone. They are shown only now.</Alert>
        <div className="secret" style={{ columns: 2 }}>{done.recovery_codes.map((c: string) => <div key={c}>{c}</div>)}</div>
        <button className="btn primary" onClick={() => onDone(done.me)}>I have written them down</button>
      </div>
    </Card>
  );
  return (
    <Card title={required ? "Turn on two-step sign-in to continue" : <>Two-step sign-in <Badge tone="amber">Off</Badge></>}>
      {required && <p style={{ marginTop: 0 }}>Platform admins control every school's billing, so Avinaya requires a code from an authenticator app on top of the password. Nothing else in the portal opens until this is on.</p>}
      {!setup ? (
        <div className="stack">
          <p className="muted" style={{ margin: 0 }}>After your password, the portal will also ask for a code from an authenticator app on your phone (Google Authenticator, Microsoft Authenticator, Authy and others work).</p>
          <Field label="Confirm your password"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
          <button className="btn primary" disabled={busy || !password} onClick={() => run(async () => setSetup(await papi("/mfa/setup", { body: { password } })))}>Set up</button>
        </div>
      ) : (
        <div className="stack">
          <ol className="steps">
            <li>Open your authenticator app (Google Authenticator, Microsoft Authenticator or similar), add an account and scan this code:<div style={{ margin: "8px 0" }}><QrCode text={setup.otpauth_uri} label="QR code for your authenticator app" /></div>On this phone you can <a href={setup.otpauth_uri}>tap here to add it</a> instead.</li>
            <li>Or choose "enter a setup key" and type this key (time-based):<div className="secret">{setup.secret.match(/.{1,4}/g).join(" ")}</div></li>
            <li>Enter the 6-digit code the app shows.</li>
          </ol>
          <Field label="6-digit code"><input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} style={{ fontSize: 20, letterSpacing: 6 }} /></Field>
          <div className="row">
            <button className="btn primary" disabled={busy || code.length !== 6} onClick={() => run(async () => setDone(await papi("/mfa/enable", { body: { code } })))}>Turn on</button>
            <button className="btn ghost" onClick={() => setSetup(null)}>Cancel</button>
          </div>
        </div>
      )}
    </Card>
  );
}

function PlatformLogin({ onIn }: { onIn: (r: Json) => void }) {
  const [identifier, setId] = useState("");
  const [password, setPw] = useState("");
  const [code, setCode] = useState<string | null>(null); // a string once two-step sign-in asks for it
  const [err, setErr] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      const r = await papi("/login", { body: { identifier, password, code } });
      if (r.mfa_required) setCode("");
      else onIn(r);
    } catch (ex) {
      setErr((ex as Error).message);
    }
  };
  return (
    <div className="auth-form" style={{ minHeight: "100vh" }}>
      <div className="card card-pad stack">
        <div className="brand" style={{ color: "var(--brand-900)", padding: 0 }}><img src="/brand/mark-64.png" alt="" /> Partner portal</div>
        <p className="muted" style={{ margin: 0 }}>For Avinaya staff and ElimuBora sales agents. Schools sign in at <a href="/login">/login</a>.</p>
        {err && <Alert tone="error">{err}</Alert>}
        <form className="form" onSubmit={submit}>
          <Field label="Phone or email"><input autoFocus value={identifier} onChange={(e) => setId(e.target.value)} required /></Field>
          <Field label="Password"><input type="password" value={password} onChange={(e) => setPw(e.target.value)} required /></Field>
          {code !== null && <Field label="Code from your authenticator app"><input autoFocus autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} required /></Field>}
          <button className="btn primary lg">Sign in</button>
        </form>
      </div>
    </div>
  );
}

function usePapi<T = Json>(path: string) {
  const [data, setData] = useState<T | null>(null);
  const reload = useCallback(() => papi<T>(path).then(setData).catch((e) => toast(e.message, true)), [path]);
  useEffect(() => { reload(); }, [reload]);
  return { data, reload };
}

// ------------------------------------------------------------------ admin

type ATab = "overview" | "leads" | "schools" | "invoices" | "payments" | "agents" | "commissions" | "activity" | "team" | "system";

function Admin() {
  const [tab, setTab] = useState<ATab>("overview");
  return (
    <div className="stack">
      <Tabs value={tab} onChange={setTab} tabs={[["overview", "Overview"], ["leads", "Leads"], ["schools", "Schools"], ["invoices", "Invoices"], ["payments", "Payments"], ["agents", "Agents"], ["commissions", "Commissions"], ["activity", "Activity"], ["team", "Team"], ["system", "System"]]} />
      {tab === "overview" && <Overview openLeads={() => setTab("leads")} />}
      {tab === "leads" && <Inbox />}
      {tab === "schools" && <Schools />}
      {tab === "invoices" && <Invoices />}
      {tab === "payments" && <Payments />}
      {tab === "agents" && <Agents />}
      {tab === "commissions" && <Commissions />}
      {tab === "activity" && <Activity />}
      {tab === "team" && <Team />}
      {tab === "system" && <System />}
    </div>
  );
}

function Overview({ openLeads }: { openLeads: () => void }) {
  const { data } = usePapi("/overview");
  if (!data) return <Loading />;
  const g = data.gate;
  return (
    <div className="stack">
      <div className="grid g4">
        <Stat k="Paying schools (12 months)" v={data.paying_schools} s={`phase 4 gate: ${g.paying_target} paying`} tone={data.paying_schools >= g.paying_target ? "good" : undefined} />
        <Stat k="Churn" v={`${data.churn_pct}%`} s={`target under ${g.churn_target_pct}% · ${data.churned} churned`} tone={data.churn_pct < g.churn_target_pct ? "good" : "bad"} />
        <Stat k="Schools on ElimuBora" v={data.schools} s={Object.entries(data.by_plan).map(([p, n]) => `${n} ${p}`).join(" · ")} />
        <Stat k="Learners" v={data.learners.toLocaleString()} />
        <Stat k="Collected, 12 months" v={kes(data.collected_12m_cents)} tone="good" />
        <Stat k="Unpaid invoices" v={kes(data.unpaid_cents)} tone={data.unpaid_cents ? "warn" : undefined} />
        <Stat k="Agent commission due" v={kes(data.commissions_due_cents)} />
        <Stat k="Active agents" v={data.agents} />
      </div>
      {data.new_leads > 0 && <Alert tone="info">{data.new_leads} new {data.new_leads === 1 ? "school is" : "schools are"} waiting for a call. <button className="linkish" onClick={openLeads}>Open Leads</button></Alert>}
      {data.to_call.length > 0 && (
        <Alert tone="error">
          <strong>Call {data.to_call.length === 1 ? "this school" : `these ${data.to_call.length} schools`}:</strong> unpaid and read-only for two months or more. Nothing is suspended by itself: speak to them, then agree a plan or suspend under Schools.
          <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
            {data.to_call.map((c: { id: number; name: string; contacts: string[]; phone: string | null; unpaid_cents: number; locked_days: number }) => (
              <li key={c.id}><strong>{c.name}</strong>: {kes(c.unpaid_cents)} owed, read-only {c.locked_days} days. {(c.contacts.length ? c.contacts : [c.phone]).filter(Boolean).map((ph) => <a key={ph} href={`tel:+${ph}`} style={{ marginRight: 8 }}>{ph}</a>)}</li>))}
          </ul>
        </Alert>
      )}
      {data.unmatched_payments > 0 && <Alert tone="warn">{data.unmatched_payments} payment(s) to ElimuBora's paybill match no school. Open Payments to assign them.</Alert>}
      <Card pad={false} title="Where schools come from">
        {data.sources.length === 0 ? <Empty>Nothing yet. Leads and sign-ups show here by the link that brought them.</Empty> : (
          <table><thead><tr><th>Channel</th><th className="num">Leads</th><th className="num">Schools</th><th className="num">Paying</th></tr></thead>
            <tbody>{data.sources.map((r: Json) => <tr key={r.channel}><td>{CHANNEL[r.channel] || r.channel}</td><td className="num">{r.leads}</td><td className="num">{r.schools}</td><td className="num">{r.paying}</td></tr>)}</tbody></table>)}
      </Card>
    </div>
  );
}

/** How the first part of a source reads to a person. Campaign links (utm) show by their source word. */
const CHANNEL: Record<string, string> = { direct: "Came straight to the site", agent: "An agent's link", school_site: "A school's free website", ref: "A link on another site" };
const SOURCE = (s: string | null) => !s ? "—" : s.startsWith("agent:") ? `Agent ${s.slice(6).toUpperCase()}` : s.startsWith("utm:") ? s.slice(4) : s.startsWith("ref:") ? s.slice(4) : s;

/** Every lead: the website's demo and agent forms first (no one has them yet), then each agent's. */
function Inbox() {
  const { data, reload } = usePapi<Json[]>("/leads");
  const agents = usePapi<Json[]>("/agents");
  const { busy, run } = useAction();
  const [show, setShow] = useState<"new" | "open" | "agents" | "closed">("new");
  const [edit, setEdit] = useState<Json | null>(null);
  const open = (l: Json) => !["signed", "lost"].includes(l.status);
  const groups = {
    new: (data || []).filter((l) => l.kind === "school" && !l.agent_id && l.status === "prospect"),
    open: (data || []).filter((l) => l.kind === "school" && open(l)),
    agents: (data || []).filter((l) => l.kind === "agent" && open(l)),
    closed: (data || []).filter((l) => !open(l)),
  };
  const rows = groups[show];
  const patch = (body: Json) => run(() => papi(`/leads/${edit!.id}`, { method: "PATCH", body }), body.agent_id ? "Handed over: the agent was sent an SMS" : "Saved")
    .then((r) => { if (r) { setEdit(r); reload(); } });
  const active = (agents.data || []).filter((a) => a.is_active);
  return (
    <Card pad={false} title="Leads" actions={<div className="seg">{([["new", "New"], ["open", "All open"], ["agents", "Want to sell"], ["closed", "Closed"]] as const).map(([k, l]) =>
      <button key={k} className={show === k ? "on" : ""} onClick={() => setShow(k)}>{l} {data ? `(${groups[k].length})` : ""}</button>)}</div>}>
      {!data ? <Loading /> : rows.length === 0 ? <Empty>{show === "new" ? "No new schools waiting. Demo requests from the website land here." : "Nothing here."}</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>{show === "agents" ? "Person" : "School"}</th><th>Contact</th><th className="num">Learners</th><th>Came from</th><th>With</th><th>Stage</th><th>Asked</th></tr></thead>
          <tbody>{rows.map((l) => (
            <tr key={l.id} className="click" onClick={() => setEdit(l)}>
              <td><strong>{l.school_name}</strong><div className="muted small">{l.county || "—"}</div></td>
              <td>{l.contact_name}<div className="muted small">{l.phone}</div></td>
              <td className="num">{l.learners_estimate ?? "—"}</td>
              <td className="small">{SOURCE(l.source)}</td>
              <td>{l.agent || <span className="muted">Avinaya</span>}</td>
              <td><Badge tone={LEAD_TONE[l.status]}>{l.status}</Badge></td>
              <td>{date(l.created_at)}</td>
            </tr>))}</tbody></table></div>
      )}
      {edit && <Modal title={edit.school_name} onClose={() => setEdit(null)}>
        <div className="form">
          <p className="small" style={{ margin: 0 }}>{edit.contact_name} · <a href={`tel:+${edit.phone}`}>{edit.phone}</a> · <a href={`https://wa.me/${edit.phone}`} target="_blank" rel="noopener noreferrer">WhatsApp</a>
            {edit.learners_estimate ? ` · about ${edit.learners_estimate} learners, ${kes(edit.term_value_cents)} a term on Core` : ""}</p>
          {edit.message && <Alert tone="info">“{edit.message}”</Alert>}
          <p className="muted small" style={{ margin: 0 }}>Came from: {SOURCE(edit.source)} · asked {dateTime(edit.created_at)}</p>
          <Field label="Stage"><div className="seg">{["prospect", "demo", "pilot", "signed", "lost"].map((st) =>
            <button key={st} disabled={busy} className={edit.status === st ? "on" : ""} onClick={() => patch({ status: st })}>{st}</button>)}</div></Field>
          {edit.kind === "school" && <Field label="Who calls them" hint="The agent gets an SMS with the school's name and number">
            <select value={edit.agent_id ?? ""} disabled={busy} onChange={(e) => patch(e.target.value ? { agent_id: Number(e.target.value) } : { unassign: true })}>
              <option value="">Avinaya</option>
              {active.map((a) => <option key={a.id} value={a.id}>{a.full_name} ({a.agent_code}{a.county ? `, ${a.county}` : ""})</option>)}
            </select></Field>}
          {edit.kind === "agent" && <p className="small" style={{ margin: 0 }}>To take them on, add them under <strong>Agents</strong>; they get their own code and link.</p>}
          <Field label="Notes"><textarea defaultValue={edit.notes || ""} onBlur={(e) => e.target.value !== (edit.notes || "") && patch({ notes: e.target.value })} /></Field>
          {edit.tenant_id && <Alert tone="ok">Signed up: the school is under Schools.</Alert>}
        </div>
      </Modal>}
    </Card>
  );
}

function Schools() {
  const { data, reload } = usePapi<Json[]>("/schools");
  const { run } = useAction();
  const [q, setQ] = useState("");
  const [opening, setOpening] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const shown = (data || []).filter((s) => !q || `${s.name} ${s.county || ""} ${s.slug}`.toLowerCase().includes(q.toLowerCase()));
  const patch = (id: number, body: Json) => run(() => papi(`/schools/${id}`, { method: "PATCH", body }), "Saved").then(reload);
  const trial = (s: Json) => {
    const d = prompt(`${s.name}: last day of the free trial (YYYY-MM-DD). Leave blank to end it now.`, s.trial_ends_on || "");
    if (d === null) return;
    if (d && !/^\d{4}-\d{2}-\d{2}$/.test(d)) return toast("Use the form YYYY-MM-DD", true);
    patch(s.id, { trial_ends_on: d || null });
  };
  const space = (s: Json) => {
    const d = prompt(`${s.name}: file space in MB. Leave blank to use the plan's figure.`, s.storage_limit_mb ?? "");
    if (d === null) return;
    if (d.trim() && !/^\d+$/.test(d.trim())) return toast("Enter a whole number of MB", true);
    patch(s.id, { storage_limit_mb: d.trim() ? Number(d) : null });
  };
  const yearOff = (s: Json) => {
    const d = prompt(`${s.name}: % off when a year (3 terms) is paid at once. Leave blank for the standard ${s.default_discount_pct}%.`, s.annual_discount_pct ?? "");
    if (d === null) return;
    if (d.trim() && !(/^\d+$/.test(d.trim()) && Number(d) <= 50)) return toast("Enter a whole number from 0 to 50", true);
    patch(s.id, { annual_discount_pct: d.trim() ? Number(d) : null });
  };
  return (
    <Card pad={false} title={data ? `${data.length} schools` : "Schools"}
      actions={<div className="row"><input type="search" placeholder="Find a school" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 200 }} />
        <button className="btn primary" onClick={() => setOpening(true)}>Open a school</button></div>}>
      {opening && <OpenSchool onClose={() => setOpening(false)} onDone={(id) => { setOpening(false); reload(); setOpen(id); }} />}
      {open !== null && <SchoolPanel id={open} onClose={() => { setOpen(null); reload(); }} />}
      {!data ? <Loading /> : shown.length === 0 ? <Empty>{q ? "No school matches that search." : "No schools yet. Open the first one with “Open a school”."}</Empty> : <div className="table-wrap"><table>
        <thead><tr><th>School</th><th>Agent</th><th className="num">Learners</th><th className="num">Per term</th><th className="num">Unpaid</th><th>Plan</th><th>Billing</th><th>Account</th></tr></thead>
        <tbody>{shown.map((s) => (
          <tr key={s.id}>
            <td><button className="linkish" onClick={() => setOpen(s.id)}><strong>{s.name}</strong></button><div className="muted small">{s.county || "—"} · since {date(s.signed_on)}</div></td>
            <td>{s.agent || <span className="muted">self-serve</span>}{s.source && !s.source.startsWith("agent:") && <div className="muted small">{SOURCE(s.source)}</div>}</td>
            <td className="num">{s.learners}</td><td className="num">{kes(s.term_value_cents)}</td>
            <td className="num">{s.unpaid_cents ? <span className="owe">{kes(s.unpaid_cents)}</span> : "—"}</td>
            <td><select value={s.plan} onChange={(e) => patch(s.id, { plan: e.target.value })} style={{ minWidth: 118 }}><option value="free">Free</option><option value="core">Core</option><option value="complete">Complete</option></select>{s.pending_plan && <div className="muted small">{s.pending_plan} next term</div>}</td>
            <td><Status s={s.billing_status} />{s.trial_ends_on && <div className="muted small">to {date(s.trial_ends_on)}</div>}
              {s.locked_days > 0 && <div className="muted small">{s.staff_blocked ? "director only, " : ""}{s.locked_days} days read-only</div>}
              <button className="btn sm ghost" onClick={() => trial(s)}>{s.trial_ends_on ? "Change trial" : "Give a trial"}</button></td>
            <td><select value={s.status} onChange={(e) => patch(s.id, { status: e.target.value })} style={{ minWidth: 118 }}><option value="active">Active</option><option value="suspended">Suspended</option><option value="churned">Churned</option></select>
              <button className="btn sm ghost" onClick={() => space(s)}>{s.storage_limit_mb !== null ? `${s.storage_limit_mb.toLocaleString()} MB files` : "File space"}</button>
              <button className="btn sm ghost" onClick={() => yearOff(s)}>{s.annual_discount_pct ?? s.default_discount_pct}% off a year</button>
              {s.paid_ahead > 0 && <div className="muted small">paid ahead: {s.paid_ahead} {s.paid_ahead === 1 ? "term" : "terms"} left</div>}</td>
          </tr>))}</tbody></table></div>}
    </Card>
  );
}

/** A password someone else chose, shown once, to read out by phone. */
function OneTime({ name, phone, password }: { name: string; phone: string; password: string }) {
  return (
    <Alert tone="warn">
      <strong>Give this to {name} by phone ({phone}). It is shown only now.</strong>
      <div className="secret" style={{ margin: "8px 0", fontSize: 20 }}>{password}</div>
      They sign in at the school sign-in page with their phone number and this password, then confirm their phone by SMS and choose their own password.
      <div style={{ marginTop: 8 }}><button className="btn sm" onClick={() => navigator.clipboard?.writeText(password).then(() => toast("Copied"))}>Copy</button></div>
    </Alert>
  );
}

const LEVELS: [string, string][] = [["pre_primary", "Pre-primary"], ["primary", "Primary (Grades 1–6)"], ["junior", "Junior school (Grades 7–9)"], ["senior", "Senior school (Grades 10–12)"]];

function OpenSchool({ onClose, onDone }: { onClose: () => void; onDone: (id: number) => void }) {
  const { busy, run } = useAction();
  const { f, bind, setF } = useForm({ school_name: "", county: "", kind: "private", plan: "core", head_name: "", head_phone: "", head_email: "" });
  const [levels, setLevels] = useState<string[]>(["pre_primary", "primary", "junior"]);
  const [made, setMade] = useState<Json | null>(null);
  if (made) return (
    <Modal title={`${made.name} is open`} onClose={() => onDone(made.id)} footer={<button className="btn primary" onClick={() => onDone(made.id)}>Open the school's page</button>}>
      {made.temp_password ? <OneTime name="the head" phone={made.head_phone} password={made.temp_password} />
        : <Alert tone="ok">{made.head_phone} already had an ElimuBora account: they sign in with their own password and will find the new school there.</Alert>}
      <p className="muted">School code for learner sign-in: <strong>{made.slug}</strong></p>
    </Modal>
  );
  return (
    <Modal title="Open a school" onClose={onClose} wide footer={<>
      <button className="btn ghost" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !f.school_name || !f.head_name || !f.head_phone || !levels.length}
        onClick={() => run(() => papi("/schools", { body: { ...f, head_email: f.head_email || null, county: f.county || null, levels } }), "School opened").then((r) => r && setMade(r))}>Open the school</button></>}>
      <div className="form grid g2">
        <Field label="School name" full><input autoFocus {...bind("school_name")} placeholder="e.g. Baraka Academy, Nakuru" /></Field>
        <Field label="County"><input {...bind("county")} /></Field>
        <Field label="Type"><select {...bind("kind")}><option value="private">Private</option><option value="public">Public</option></select></Field>
        <Field label="Plan"><select {...bind("plan")}><option value="free">Free</option><option value="core">Core</option><option value="complete">Complete</option></select></Field>
        <Field label="Levels the school teaches" full>
          <div className="row" style={{ flexWrap: "wrap", gap: 14 }}>{LEVELS.map(([k, l]) => (
            <label key={k} className="row" style={{ gap: 6, fontWeight: 400 }}><input type="checkbox" checked={levels.includes(k)} onChange={(e) => setLevels(e.target.checked ? [...levels, k] : levels.filter((x) => x !== k))} />{l}</label>))}</div>
        </Field>
        <Field label="Head of the school (director)"><input {...bind("head_name")} placeholder="Full name" /></Field>
        <Field label="Head's phone"><input {...bind("head_phone")} inputMode="tel" placeholder="07…" /></Field>
        <Field label="Head's email (optional)" full><input {...bind("head_email")} type="email" /></Field>
      </div>
      <p className="muted small" style={{ marginBottom: 0 }}>The head gets a one-time password from you. The school starts with the usual free trial and the calendar, grades and fee vote heads set up.{" "}
        <button className="linkish" onClick={() => setF({ ...f, plan: "complete" })}>Use Complete</button> for a pilot school.</p>
    </Modal>
  );
}

const ROLE_NAME: Record<string, string> = { director: "Director", principal: "Principal", deputy: "Deputy", bursar: "Bursar", teacher: "Teacher", staff: "Staff" };

function SchoolPanel({ id, onClose }: { id: number; onClose: () => void }) {
  const { data, reload } = usePapi(`/schools/${id}`);
  const { busy, run } = useAction();
  const [pw, setPw] = useState<Json | null>(null);
  const [adding, setAdding] = useState(false);
  const { f, bind, reset } = useForm({ full_name: "", phone: "", email: "", role: "principal" });
  if (!data) return <Modal title="School" onClose={onClose} wide><Loading /></Modal>;
  const reset_pw = (m: Json) => confirm(`Give ${m.name} a new one-time password? They are signed out everywhere now.`) &&
    run(() => papi(`/schools/${id}/staff/${m.membership_id}/reset-password`, { body: {} })).then((r) => { if (r) { setPw(r); reload(); } });
  const toggle = (m: Json) => (m.active ? confirm(`Switch off ${m.name}'s account at ${data.name}? They are signed out at once.`) : true) &&
    run(() => papi(`/schools/${id}/staff/${m.membership_id}/active`, { body: { active: !m.active } }), m.active ? "Switched off" : "Switched on").then(reload);
  const add = () => run(() => papi(`/schools/${id}/admins`, { body: { ...f, email: f.email || null } }), "Added").then((r) => {
    if (!r) return;
    if (r.temp_password) setPw(r);
    reset(); setAdding(false); reload();
  });
  const b = data.billing || {};
  return (
    <Modal title={data.name} onClose={onClose} wide>
      <div className="stack">
        <div className="grid g4">
          <Stat k="Plan" v={data.plan[0].toUpperCase() + data.plan.slice(1)} s={b.trial_ends_on ? `trial to ${date(b.trial_ends_on)}` : b.status} />
          <Stat k="Account" v={data.status[0].toUpperCase() + data.status.slice(1)} tone={data.status === "active" ? "good" : "warn"} />
          <Stat k="Learners" v={data.learners} />
          <Stat k="Paybill" v={data.paybill || "not set"} s={`code ${data.slug}`} />
        </div>
        <div className="muted small">{[data.county, data.kind, data.phone, data.email].filter(Boolean).join(" · ")} · opened {date(data.created_at)}</div>
        {pw && <OneTime name={pw.name} phone={pw.phone} password={pw.temp_password} />}
        <Card pad={false} title="People who run the school" actions={!adding && <button className="btn sm primary" onClick={() => setAdding(true)}>Add an administrator</button>}>
          {adding && (
            <div className="card-pad stack" style={{ borderBottom: "1px solid var(--line)" }}>
              <div className="form grid g4">
                <Field label="Full name"><input autoFocus {...bind("full_name")} /></Field>
                <Field label="Phone"><input {...bind("phone")} inputMode="tel" placeholder="07…" /></Field>
                <Field label="Email (optional)"><input {...bind("email")} type="email" /></Field>
                <Field label="Role"><select {...bind("role")}><option value="director">Director</option><option value="principal">Principal</option><option value="deputy">Deputy</option><option value="bursar">Bursar</option></select></Field>
              </div>
              <div className="row"><button className="btn primary" disabled={busy || !f.full_name || !f.phone} onClick={add}>Add</button><button className="btn ghost" onClick={() => { reset(); setAdding(false); }}>Cancel</button></div>
            </div>)}
          {!data.staff.length ? <Empty>No staff yet.</Empty> : <div className="table-wrap"><table>
            <thead><tr><th>Name</th><th>Role</th><th>Sign-in</th><th></th></tr></thead>
            <tbody>{data.staff.map((m: Json) => (
              <tr key={m.membership_id} style={m.active ? undefined : { opacity: .55 }}>
                <td><strong>{m.name}</strong>{m.avinaya && <Badge tone="blue">Avinaya</Badge>}<div className="muted small">{m.phone}{m.email && ` · ${m.email}`}</div></td>
                <td>{ROLE_NAME[m.role] || m.role}</td>
                <td>{!m.active ? <Badge tone="red">switched off</Badge> : m.must_choose_password ? <Badge tone="amber">first sign-in pending</Badge> : <Badge tone="green">own password</Badge>}
                  {m.two_step && <Badge tone="blue">two-step</Badge>}</td>
                <td className="num"><div className="row" style={{ justifyContent: "flex-end" }}>
                  {m.active && !m.avinaya && !m.two_step && <button className="btn sm" disabled={busy} onClick={() => reset_pw(m)}>New password</button>}
                  <button className="btn sm ghost" disabled={busy} onClick={() => toggle(m)}>{m.active ? "Switch off" : "Switch on"}</button></div></td>
              </tr>))}</tbody></table></div>}
        </Card>
        <SupportCard id={id} data={data} reload={reload} />
        <RefundCard id={id} credit={data.credit_cents} reload={reload} />
        <Card pad={false} title="Recent activity">
          {!data.activity.length ? <Empty>Nothing yet.</Empty> : <div className="table-wrap"><table><tbody>{data.activity.map((a: Json, i: number) => (
            <tr key={i}><td className="muted small" style={{ whiteSpace: "nowrap" }}>{dateTime(a.at)}</td><td>{say(a.action)}</td><td className="muted">{a.by || "—"}</td></tr>))}</tbody></table></div>}
        </Card>
      </div>
    </Modal>
  );
}

/** Look at the school's screens to help it: read-only, in a new tab, logged for the school to see. */
function SupportCard({ id, data, reload }: { id: number; data: Json; reload: () => void }) {
  const { busy, run } = useAction();
  const { f, bind } = useForm({ reason: "", minutes: "30" });
  const start = () => run(() => papi(`/schools/${id}/support`, { body: { reason: f.reason, minutes: Number(f.minutes) } })).then((r) => {
    if (!r) return;
    window.open(`/support#${r.token}`, "_blank", "noopener");
    reload();
  });
  const end = (sid: number) => run(() => papi(`/support/${sid}/end`, { body: {} }), "Ended").then(reload);
  return (
    <Card title="Support view" actions={<span className="muted small">read-only · the school sees each visit</span>}>
      <div className="stack">
        {!data.support_allowed ? <Alert tone="warn">{data.name} has switched off support access. Its director can switch it on under Settings.</Alert> : (
          <div className="form grid g4" style={{ alignItems: "end" }}>
            <div style={{ gridColumn: "span 2" }}><Field label="Why (the school sees this)"><input {...bind("reason")} placeholder="e.g. Bursar cannot find the term 1 receipts" /></Field></div>
            <Field label="For"><select {...bind("minutes")}><option value="15">15 minutes</option><option value="30">30 minutes</option><option value="60">1 hour</option><option value="120">2 hours</option></select></Field>
            <button className="btn primary" disabled={busy || f.reason.trim().length < 5} onClick={start}>Open support view</button>
          </div>)}
        {data.support.length > 0 && <div className="table-wrap"><table><thead><tr><th>When</th><th>Who</th><th>Why</th><th>Pages</th><th></th></tr></thead>
          <tbody>{data.support.map((s: Json) => (
            <tr key={s.id}><td className="muted small" style={{ whiteSpace: "nowrap" }}>{dateTime(s.started_at)}</td><td>{s.by}</td><td>{s.reason}</td>
              <td>{s.pages.length}</td>
              <td className="num">{s.live ? <button className="btn sm ghost" disabled={busy} onClick={() => end(s.id)}>End now</button>
                : <span className="muted small">{s.ended_by === "school" ? "ended by the school" : "ended"}</span>}</td></tr>))}</tbody></table></div>}
      </div>
    </Card>
  );
}

/** Write down money sent back to a school out of its credit. The money itself goes by M-Pesa or bank first. */
function RefundCard({ id, credit, reload }: { id: number; credit: number; reload: () => void }) {
  const { busy, run } = useAction();
  const [open, setOpen] = useState(false);
  const { f, bind, reset } = useForm({ amount: "", reference: "", note: "" });
  const cents = Math.round(Number(f.amount || 0) * 100);
  const save = () => run(() => papi(`/schools/${id}/refund`, { body: { amount_cents: cents, reference: f.reference, note: f.note || null } }), "Refund recorded")
    .then((r) => { if (r) { reset(); setOpen(false); reload(); } });
  return (
    <Card title="Credit" actions={credit > 0 && !open && <button className="btn sm" onClick={() => setOpen(true)}>Record a refund</button>}>
      <div className="stack">
        <div><strong>{kes(credit)}</strong> <span className="muted">paid ahead, used on the next invoice</span></div>
        {open && <>
          <Alert>Send the money back by M-Pesa or bank first, then write it down here with that transaction's reference.</Alert>
          <div className="form grid g4" style={{ alignItems: "end" }}>
            <Field label="Amount (KES)"><input {...bind("amount")} inputMode="decimal" /></Field>
            <Field label="M-Pesa or bank reference"><input {...bind("reference")} /></Field>
            <Field label="Note (optional)"><input {...bind("note")} /></Field>
            <div className="row"><button className="btn primary" disabled={busy || cents <= 0 || cents > credit || f.reference.trim().length < 3} onClick={save}>Record refund</button>
              <button className="btn ghost" onClick={() => { reset(); setOpen(false); }}>Cancel</button></div>
          </div></>}
      </div>
    </Card>
  );
}

const SAY: Record<string, string> = {
  "platform.support_started": "Avinaya opened a support view", "platform.support_ended": "Avinaya ended a support view",
  "platform.credit_refunded": "Avinaya refunded credit", "platform.payment_recorded": "Avinaya recorded a payment",
  "platform.school_opened": "Avinaya opened the school", "platform.admin_added": "Avinaya added an administrator",
  "platform.password_reset": "Avinaya gave a one-time password", "platform.staff_deactivated": "Avinaya switched an account off",
  "platform.staff_activated": "Avinaya switched an account on", "platform.school_updated": "Avinaya changed the plan or account",
};
const say = (a: string) => SAY[a] || a.replace(/[._]/g, " ");

function Activity() {
  const { data } = usePapi<Json[]>("/activity");
  return (
    <Card pad={false} title="What Avinaya's team did">
      {!data ? <Loading /> : !data.length ? <Empty>Nothing yet. Opening schools, adding administrators and password help show up here.</Empty> : (
        <div className="table-wrap"><table><thead><tr><th>When</th><th>What</th><th>School</th><th>Who</th></tr></thead>
          <tbody>{data.map((a, i) => (
            <tr key={i}><td className="muted small" style={{ whiteSpace: "nowrap" }}>{dateTime(a.at)}</td><td>{say(a.action)}{a.data?.role && <span className="muted"> ({a.data.role})</span>}</td>
              <td>{a.school}</td><td className="muted">{a.by || "—"}</td></tr>))}</tbody></table></div>)}
    </Card>
  );
}

function Team() {
  const { data } = usePapi<Json[]>("/team");
  return (
    <div className="stack">
      <Alert tone="info">Avinaya's platform admins are added and removed on the server only, so nobody can give themselves control through the website:
        <div className="secret" style={{ marginTop: 6 }}>python -m app.manage create-admin --phone 07… --name "…"<br />python -m app.manage remove-admin --phone 07…</div></Alert>
      <Card pad={false} title="Platform admins">
        {!data ? <Loading /> : <div className="table-wrap"><table><thead><tr><th>Name</th><th>Phone</th><th>Two-step sign-in</th><th>Since</th></tr></thead>
          <tbody>{data.map((t) => (
            <tr key={t.phone} style={t.active ? undefined : { opacity: .55 }}><td><strong>{t.name}</strong>{!t.active && <Badge tone="red">removed</Badge>}</td><td>{t.phone}</td>
              <td>{t.two_step ? <Badge tone="green">on</Badge> : <Badge tone="amber">off</Badge>}</td><td className="muted">{date(t.since)}</td></tr>))}</tbody></table></div>}
      </Card>
    </div>
  );
}

function Invoices() {
  const [status, setStatus] = useState("");
  const { data, reload } = usePapi<Json[]>(`/invoices${status ? `?status=${status}` : ""}`);
  const [paying, setPaying] = useState<Json | null>(null);
  const [ref, setRef] = useState("");
  const { busy, run } = useAction();
  const generate = () => run(() => papi("/invoices/generate", { method: "POST" }), (r) => r.issued ? `${r.issued} invoices issued, ${kes(r.amount_cents)}` : "Every school on a paid plan is already billed, or still on trial").then(reload);
  const paid = () => run(() => papi(`/invoices/${paying!.id}/paid`, { body: { reference: ref || null } }), (r) => r.commission_cents ? `Paid; agent earns ${kes(r.commission_cents)}` : "Marked paid").then((r) => { if (r) { setPaying(null); setRef(""); reload(); } });
  const voidIt = (i: Json) => confirm(`Void ${i.number}?`) && run(() => papi(`/invoices/${i.id}/void`, { method: "POST" }), "Voided").then(reload);
  return (
    <Card pad={false} title="Subscription invoices" actions={<>
      <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option><option value="unpaid">Unpaid</option><option value="paid">Paid</option><option value="void">Void</option></select>
      <button className="btn primary sm" disabled={busy} onClick={generate}>Bill this term</button></>}>
      {!data ? <Loading /> : data.length === 0 ? <Empty>No invoices yet. "Bill this term" charges each school its active learners × plan price, once per term. The worker also does this every hour.</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Invoice</th><th>School</th><th>Period</th><th className="num">Learners × rate</th><th className="num">Amount</th><th>Due</th><th>Status</th><th></th></tr></thead>
          <tbody>{data.map((i) => (
            <tr key={i.id}>
              <td>{i.number}</td><td>{i.school}</td><td>{i.period} <span className="muted small">{i.kind === "term" ? i.plan : `upgrade to ${i.plan}`}</span></td>
              <td className="num">{i.learners} × {kes(i.rate_cents)}</td><td className="num"><strong>{kes(i.amount_cents)}</strong>{i.status === "unpaid" && i.paid_cents > 0 && <div className="muted small">{kes(i.left_cents)} left</div>}</td>
              <td>{date(i.due_on)} {i.overdue && <Badge tone="red">overdue</Badge>}</td><td><Status s={i.status} />{i.reference && <div className="muted small">{i.reference}</div>}</td>
              <td className="num">{i.status === "unpaid" && <div className="toolbar" style={{ justifyContent: "flex-end" }}><button className="btn sm primary" onClick={() => setPaying(i)}>Paid</button><button className="btn sm ghost" onClick={() => voidIt(i)}>Void</button></div>}</td>
            </tr>))}</tbody></table></div>
      )}
      {paying && <Modal title={`Record payment: ${paying.number}`} onClose={() => setPaying(null)} footer={<button className="btn primary" disabled={busy} onClick={paid}>Mark paid</button>}>
        <div className="form"><div>{paying.school}: <strong>{kes(paying.left_cents)}</strong></div><Field label="M-Pesa or bank reference"><input autoFocus value={ref} onChange={(e) => setRef(e.target.value)} /></Field></div>
      </Modal>}
    </Card>
  );
}

function Payments() {
  const { data, reload } = usePapi<Json[]>("/payments");
  const { data: schools } = usePapi<Json[]>("/schools");
  const [f, setF] = useState({ tenant_id: "", amount: "", method: "bank", reference: "" });
  const { busy, run } = useAction();
  const assign = (p: Json, tenant: string) => {
    const s = schools!.find((x) => x.id === Number(tenant));
    if (s && confirm(`Give ${kes(p.amount_cents)} (${p.reference}) to ${s.name}?`)) run(() => papi(`/payments/${p.id}/assign`, { body: { tenant_id: s.id } }), "Assigned").then(reload);
  };
  const add = () => run(() => papi("/payments", { body: { tenant_id: Number(f.tenant_id), amount_cents: Math.round(Number(f.amount) * 100), method: f.method, reference: f.reference || null } }), (r) => r.unapplied_cents ? `Recorded; ${kes(r.unapplied_cents)} kept as credit` : "Recorded").then((r) => { if (r) { setF({ tenant_id: "", amount: "", method: "bank", reference: "" }); reload(); } });
  const options = schools?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>);
  return (
    <div className="stack">
      <Card title="Record a payment" actions={<button className="btn sm" disabled={busy} onClick={() => run(() => papi("/register-urls", { method: "POST" }), (r) => r.simulated ? "Demo mode: nothing to register" : r.ResponseDescription || r.errorMessage || "Sent to Safaricom")}>Register paybill callbacks</button>}>
        <div className="form cols">
          <Field label="School"><select value={f.tenant_id} onChange={(e) => setF({ ...f, tenant_id: e.target.value })}><option value="">—</option>{options}</select></Field>
          <Field label="Amount (KES)" hint="Clears the oldest invoices first; the rest is credit"><input inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
          <Field label="Paid by"><select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}><option value="bank">Bank</option><option value="mpesa">M-Pesa</option><option value="manual">Other</option></select></Field>
          <Field label="Reference"><input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
        </div>
        <button className="btn primary" style={{ marginTop: 12 }} disabled={busy || !f.tenant_id || !(Number(f.amount) >= 1)} onClick={add}>Record payment</button>
      </Card>
      <Card pad={false} title="Payments from schools">
        {!data ? <Loading /> : data.length === 0 ? <Empty>No payments yet. M-Pesa payments to ElimuBora's paybill appear here by themselves.</Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Received</th><th>School</th><th>Reference</th><th>Account entered</th><th className="num">Amount</th><th className="num">Credit left</th></tr></thead>
            <tbody>{data.map((p) => (
              <tr key={p.id}><td>{date(p.received_at)}</td>
                <td>{p.school || <select value="" disabled={busy} onChange={(e) => assign(p, e.target.value)}><option value="">Unmatched: choose school…</option>{options}</select>}</td>
                <td>{p.reference || "—"}<div className="muted small">{p.method} {p.payer_name} {p.phone}</div></td><td>{p.bill_ref || "—"}</td>
                <td className="num"><strong>{kes(p.amount_cents)}</strong></td><td className="num">{p.unapplied_cents ? kes(p.unapplied_cents) : "—"}</td></tr>
            ))}</tbody></table></div>
        )}
      </Card>
    </div>
  );
}

function Agents() {
  const { data, reload } = usePapi<Json[]>("/agents");
  const { f, bind, reset } = useForm({ full_name: "", phone: "", password: "", county: "", commission_pct: "12.5" });
  const { busy, run } = useAction();
  const add = () => run(() => papi("/agents", { body: { ...f, county: f.county || null, commission_pct: Number(f.commission_pct) } }), (r) => `Agent added with code ${r.agent_code}`).then((r) => { if (r) { reset(); reload(); } });
  const patch = (id: number, body: Json) => run(() => papi(`/agents/${id}`, { method: "PATCH", body }), "Saved").then(reload);
  return (
    <div className="grid g2">
      <Card pad={false} title="Agents">
        {!data ? <Loading /> : data.length === 0 ? <Empty>No agents yet.</Empty> : (
          <table><thead><tr><th>Agent</th><th className="num">Schools</th><th className="num">Leads</th><th className="num">Due</th><th className="num">Paid</th><th>%</th></tr></thead>
            <tbody>{data.map((a) => (
              <tr key={a.id} style={a.is_active ? undefined : { opacity: 0.5 }}>
                <td><strong>{a.full_name}</strong> <Badge>{a.agent_code}</Badge><div className="muted small">{a.phone} · {a.county || "—"}</div></td>
                <td className="num">{a.schools}</td><td className="num">{a.leads}</td><td className="num">{kes(a.due_cents)}</td><td className="num">{kes(a.paid_cents)}</td>
                <td><select value={a.commission_pct} onChange={(e) => patch(a.id, { commission_pct: Number(e.target.value) })} style={{ minWidth: 0 }}>{[10, 12.5, 15].map((p) => <option key={p} value={p}>{p}%</option>)}</select>
                  <button className="btn sm ghost" onClick={() => patch(a.id, { is_active: !a.is_active })}>{a.is_active ? "Disable" : "Enable"}</button></td>
              </tr>))}</tbody></table>
        )}
      </Card>
      <Card title="Add an agent">
        <div className="form">
          <Field label="Full name"><input {...bind("full_name")} /></Field>
          <div className="form cols"><Field label="Phone"><input inputMode="tel" {...bind("phone")} /></Field><Field label="County"><input {...bind("county")} /></Field></div>
          <div className="form cols"><Field label="Starting password"><input type="password" {...bind("password")} /></Field>
            <Field label="Commission" hint="Of the school's first-year revenue"><select {...bind("commission_pct")}><option value="10">10%</option><option value="12.5">12.5%</option><option value="15">15%</option></select></Field></div>
          <button className="btn primary" disabled={busy || !f.full_name || !f.phone || f.password.length < 8} onClick={add}>Add agent</button>
        </div>
      </Card>
    </div>
  );
}

function Commissions() {
  const { data, reload } = usePapi<Json[]>("/commissions");
  const { run } = useAction();
  const pay = (c: Json) => run(() => papi(`/commissions/${c.id}/paid`, { method: "POST" }), "Commission marked paid").then(reload);
  const send = (c: Json) => {
    if (!window.confirm(`Send ${kes(Math.floor(c.amount_cents / 100) * 100)} to ${c.agent} by M-Pesa from Avinaya's account?`)) return;
    run(() => papi(`/commissions/${c.id}/pay-mpesa`, { method: "POST" }), (r) => r.status === "paid" ? `Paid, M-Pesa receipt ${r.receipt}` : r.status === "sent" ? "Sent. Waiting for Safaricom's answer." : `Not paid: ${r.result}`).then(reload);
  };
  const settle = (p: Json, paid: boolean) => {
    const receipt = paid ? window.prompt("The M-Pesa receipt from Avinaya's statement") : null;
    if (paid && !receipt) return;
    run(() => papi(`/agent-payouts/${p.id}/settle`, { body: { outcome: paid ? "paid" : "failed", receipt } }), paid ? "Recorded as paid" : "Recorded as not paid; it can be sent again").then(reload);
  };
  const said: Record<string, string> = { sending: "Sending", sent: "Waiting for Safaricom", unknown: "Result unknown", failed: "M-Pesa failed" };
  return (
    <Card pad={false} title="Agent commissions" actions={data && <span className="muted small">Due: <strong>{kes(data.filter((c) => c.status === "due").reduce((s, c) => s + c.amount_cents, 0))}</strong></span>}>
      {!data ? <Loading /> : data.length === 0 ? <Empty>No commissions yet. They are earned when a school an agent brought in pays an invoice in its first year.</Empty> : (
        <table><thead><tr><th>Agent</th><th>School</th><th>Invoice</th><th className="num">Amount</th><th>Status</th><th></th></tr></thead>
          <tbody>{data.map((c) => (
            <tr key={c.id}><td>{c.agent}</td><td>{c.school}</td><td>{c.invoice}</td><td className="num">{kes(c.amount_cents)}</td><td><Status s={c.status} /> {c.paid_on && <span className="muted small">{date(c.paid_on)}</span>}
                {c.payout && c.status === "due" && <div className="muted small">{said[c.payout.status] ?? c.payout.status}{c.payout.result && c.payout.status === "failed" ? `: ${c.payout.result}` : ""}</div>}
                {c.payout?.receipt && <div className="muted small">M-Pesa {c.payout.receipt}</div>}</td>
              <td className="num">{c.status === "due" && (c.payout?.status === "unknown" ? <span className="row" style={{ justifyContent: "flex-end" }}>
                <button className="btn sm" onClick={() => settle(c.payout, true)}>It was paid</button><button className="btn sm" onClick={() => settle(c.payout, false)}>It was not</button></span>
                : !c.payout || c.payout.status === "failed" ? <span className="row" style={{ justifyContent: "flex-end" }}>
                <button className="btn primary sm" onClick={() => send(c)}>Pay by M-Pesa</button><button className="btn sm" onClick={() => pay(c)}>Paid another way</button></span> : null)}</td></tr>
          ))}</tbody></table>
      )}
    </Card>
  );
}

/** Is the service itself healthy: what needs fixing, the worker, backups, errors, file space. */
function System() {
  const { data, reload } = usePapi("/system");
  if (!data) return <Loading />;
  const w = data.worker, b = data.backups;
  const said: Record<string, string> = { ok: "Working", late: "Late", never: "Never ran", failed: "Last one failed", off: "Not set up" };
  const tone = (s: string) => (s === "ok" ? "good" : s === "off" ? "warn" : "bad");
  return (
    <div className="stack">
      {data.must_fix.map((m: string) => <Alert key={m} tone="error">{m}</Alert>)}
      {data.debug && <Alert tone="error">Debug mode is on: sign-in codes are shown on screen. Set ELIMU_DEBUG=false before real use.</Alert>}
      {data.warnings.length > 0 && <Alert tone="warn"><strong>Before real use, check:</strong><ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>{data.warnings.map((m: string) => <li key={m}>{m}</li>)}</ul></Alert>}
      <div className="grid g4">
        <Stat k="Backups" v={said[b.state]} s={b.last_ok_at ? `last good one ${dateTime(b.last_ok_at)}` : "no good one yet"} tone={tone(b.state)} />
        <Stat k="Background worker" v={said[w.state]} s={`${w.jobs_waiting} waiting · ${w.jobs_failed_7d} failed this week`} tone={tone(w.state)} />
        <Stat k="Open errors" v={data.errors_open} tone={data.errors_open ? "warn" : "good"} />
        <Stat k="Database" v={fileSize(data.database_bytes)} s={data.release ? `version ${data.release}` : undefined} />
      </div>
      {data.archiving && data.archiving.state !== "off" && (
        <div className={`muted small`}>Restore to any minute: {data.archiving.state === "failing"
          ? <strong style={{ color: "var(--red, #b42318)" }}>changes are not reaching the WAL archive (last failure {dateTime(data.archiving.last_failed_at)}). Check the disk space.</strong>
          : <>working{data.archiving.last_archived_at ? `, last archived ${dateTime(data.archiving.last_archived_at)}` : ""}.</>}</div>)}
      {data.archiving?.state === "off" && <div className="muted small">Restore to any minute is off on this server (it is on with the Docker setup).</div>}
      <Errors onChange={reload} />
      <div className="grid g2" style={{ alignItems: "start" }}>
        <Card pad={false} title="Recent backups">{!b.recent.length ? <Empty>No backups yet. The backup service in docker-compose.yml makes one every night.</Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Started</th><th>Result</th><th className="num">Size</th></tr></thead>
            <tbody>{b.recent.map((r: Json) => (
              <tr key={r.id}><td>{dateTime(r.started_at)}</td>
                <td>{r.status === "ok" ? <Badge tone="green">good</Badge> : r.status === "running" ? <Badge tone="blue">running</Badge> : <Badge tone="red">failed</Badge>}
                  <div className="muted small">{r.error || [r.verified && "test restore passed", r.offsite ? "copied off-site" : "on this server only"].filter(Boolean).join(" · ")}</div></td>
                <td className="num">{r.size_bytes ? fileSize(r.size_bytes) : "—"}</td></tr>))}</tbody></table></div>)}</Card>
        <Card pad={false} title="File space by school">{!data.storage.length ? <Empty>No school has uploaded files yet.</Empty> : (
          <div className="table-wrap"><table><tbody>{data.storage.map((s: Json) => (
            <tr key={s.id}><td><strong>{s.name}</strong>{s.custom && <span className="muted small"> agreed limit</span>}<Meter pct={s.pct} tone={s.pct >= 80 ? "amber" : undefined} /></td>
              <td className="num">{fileSize(s.used_bytes)}<div className="muted small">of {fileSize(s.limit_bytes)}</div></td></tr>))}</tbody></table></div>)}</Card>
      </div>
    </div>
  );
}

function Errors({ onChange }: { onChange: () => void }) {
  const [fixed, setFixed] = useState(false);
  const { data, reload } = usePapi<Json[]>(`/errors?resolved=${fixed}`);
  const [open, setOpen] = useState<Json | null>(null);
  const { busy, run } = useAction();
  return (
    <Card pad={false} title="Errors" actions={<button className="btn sm" onClick={() => setFixed(!fixed)}>{fixed ? "Show open" : "Show dealt with"}</button>}>
      {!data ? <Loading /> : !data.length ? <Empty>{fixed ? "None dealt with yet." : "No open errors."}</Empty> : (
        <div className="table-wrap"><table><thead><tr><th>Code</th><th>What and where</th><th>Last school</th><th className="num">Times</th><th>Last seen</th></tr></thead>
          <tbody>{data.map((e) => (
            <tr key={e.id} className="click" onClick={() => setOpen(e)}>
              <td><code>{e.code}</code><div className="muted small">{e.source}</div></td>
              <td><strong>{e.kind}</strong> {e.message}<div className="muted small">{e.place}</div></td>
              <td>{e.school || "—"}</td><td className="num">{e.count}</td><td>{dateTime(e.last_seen)}</td>
            </tr>))}</tbody></table></div>)}
      {open && (
        <Modal wide title={`${open.kind} · ${open.code}`} onClose={() => setOpen(null)} footer={!open.resolved_at && (
          <button className="btn primary" disabled={busy} onClick={() => run(() => papi(`/errors/${open.id}/resolve`, { method: "POST" }), "Marked as dealt with").then((r) => { if (r) { setOpen(null); reload(); onChange(); } })}>Mark as dealt with</button>)}>
          <div className="stack">
            <div>{open.message}</div>
            <div className="muted small">{open.place} · {open.count} time(s), first {dateTime(open.first_seen)}{open.release && ` · version ${open.release}`}. If it happens again it opens again and sends a new alert.</div>
            {open.trace && <pre className="trace">{open.trace}</pre>}
          </div>
        </Modal>)}
    </Card>
  );
}

// ------------------------------------------------------------------ agent

type GTab = "schools" | "leads" | "commissions" | "signup";
const LEAD_TONE: Record<string, "green" | "amber" | "red" | "blue"> = { prospect: "blue", demo: "amber", pilot: "amber", signed: "green", lost: "red" };

function Agent({ me }: { me: Json }) {
  const [tab, setTab] = useState<GTab>("leads");
  const schools = usePapi<Json[]>("/agent/schools");
  const comm = usePapi("/agent/commissions");
  return (
    <div className="stack">
      <div className="grid g4">
        <Stat k="Schools signed" v={schools.data?.length ?? "—"} />
        <Stat k="Learners in your schools" v={schools.data ? schools.data.reduce((s, x) => s + x.learners, 0) : "—"} />
        <Stat k="Commission due to you" v={comm.data ? kes(comm.data.due_cents) : "—"} tone="good" />
        <Stat k="Paid to you" v={comm.data ? kes(comm.data.paid_cents) : "—"} />
      </div>
      <Alert tone="info">Schools that sign up with your code <strong>{me.agent_code}</strong> are yours. You earn {me.commission_pct}% of what each pays ElimuBora in its first 12 months.</Alert>
      <ShareLink code={me.agent_code} />
      <Tabs value={tab} onChange={setTab} tabs={[["leads", "Leads"], ["schools", "My schools"], ["commissions", "Commission"], ["signup", "Sign up a school"]]} />
      {tab === "leads" && <Leads />}
      {tab === "schools" && (
        <Card pad={false}>{!schools.data ? <Loading /> : schools.data.length === 0 ? <Empty>No schools yet.</Empty> : (
          <table><thead><tr><th>School</th><th>Plan</th><th className="num">Learners</th><th className="num">Billed</th><th className="num">You earned</th><th>Earning until</th></tr></thead>
            <tbody>{schools.data.map((s) => (
              <tr key={s.tenant_id}><td><strong>{s.name}</strong><div className="muted small">{s.county} · signed {date(s.signed_on)}</div></td><td>{s.plan} {s.status !== "active" && <Status s={s.status} />}</td>
                <td className="num">{s.learners}</td><td className="num">{kes(s.billed_cents)}</td><td className="num credit">{kes(s.earned_cents)}</td><td>{date(s.commission_ends)} {!s.earning && <Badge>ended</Badge>}</td></tr>
            ))}</tbody></table>)}</Card>
      )}
      {tab === "commissions" && (
        <Card pad={false}>{!comm.data ? <Loading /> : comm.data.items.length === 0 ? <Empty>Nothing yet: commission is earned when your schools pay.</Empty> : (
          <table><thead><tr><th>School</th><th>Invoice</th><th className="num">Amount</th><th>Status</th></tr></thead>
            <tbody>{comm.data.items.map((c: Json) => <tr key={c.id}><td>{c.school}</td><td>{c.invoice}</td><td className="num">{kes(c.amount_cents)}</td><td><Status s={c.status} /> {c.paid_on && date(c.paid_on)}</td></tr>)}</tbody></table>)}</Card>
      )}
      {tab === "signup" && <AgentSignup onDone={() => { schools.reload(); setTab("schools"); }} />}
    </div>
  );
}

/** The agent's own link: a school that opens it and then asks for a demo or signs up is credited to the agent. */
function ShareLink({ code }: { code: string }) {
  const link = `${location.origin}/?agent=${encodeURIComponent(code)}`;
  const msg = `Hello. I would like to show you ElimuBora: M-Pesa fees matched to each learner, report cards and a parent app, made for Kenyan schools. Try it free for 30 days or ask me for a demo: ${link}`;
  const copy = () => navigator.clipboard.writeText(link).then(() => toast("Link copied"), () => toast("Copy the link by hand", true));
  return (
    <Card title="Your link">
      <div className="row" style={{ alignItems: "flex-start", gap: 20, flexWrap: "wrap" }}>
        <QrCode text={link} label={`QR code for ${link}`} size={132} />
        <div className="stack" style={{ flex: 1, minWidth: 240 }}>
          <p style={{ margin: 0 }}>Send this to school heads and directors, or let them scan the code from your phone. Whoever asks for a demo or signs up through it comes to you.</p>
          <code className="small" style={{ wordBreak: "break-all" }}>{link}</code>
          <div className="row">
            <button className="btn" onClick={copy}>Copy link</button>
            <a className="btn primary" href={`https://wa.me/?text=${encodeURIComponent(msg)}`} target="_blank" rel="noopener noreferrer">Share on WhatsApp</a>
          </div>
        </div>
      </div>
    </Card>
  );
}

function Leads() {
  const { data, reload } = usePapi<Json[]>("/agent/leads");
  const [edit, setEdit] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const save = () => run(() => papi(edit!.id ? `/agent/leads/${edit!.id}` : "/agent/leads", { method: edit!.id ? "PATCH" : "POST", body: { ...edit, learners_estimate: edit!.learners_estimate ? Number(edit!.learners_estimate) : null } }), "Lead saved").then((r) => { if (r) { setEdit(null); reload(); } });
  const pipeline = (data || []).filter((l) => !["signed", "lost"].includes(l.status));
  return (
    <Card pad={false} title={data ? `${pipeline.length} in the pipeline · ${kes(pipeline.reduce((s, l) => s + l.term_value_cents, 0))} a term on Core` : "Leads"}
      actions={<button className="btn primary sm" onClick={() => setEdit({ school_name: "", contact_name: "", phone: "", county: "", learners_estimate: "", status: "prospect", notes: "" })}>Add lead</button>}>
      {!data ? <Loading /> : data.length === 0 ? <Empty>No leads yet.</Empty> : (
        <table><thead><tr><th>School</th><th>Contact</th><th className="num">Learners</th><th>Stage</th><th>Updated</th></tr></thead>
          <tbody>{data.map((l) => (
            <tr key={l.id} className="click" onClick={() => setEdit({ ...l, learners_estimate: l.learners_estimate ?? "", notes: l.notes || "", contact_name: l.contact_name || "", phone: l.phone || "", county: l.county || "" })}>
              <td><strong>{l.school_name}</strong><div className="muted small">{l.county}</div></td><td>{l.contact_name}<div className="muted small">{l.phone}</div></td>
              <td className="num">{l.learners_estimate ?? "—"}</td><td><Badge tone={LEAD_TONE[l.status]}>{l.status}</Badge></td><td>{date(l.updated_at)}</td></tr>
          ))}</tbody></table>
      )}
      {edit && <Modal title={edit.id ? edit.school_name : "New lead"} onClose={() => setEdit(null)} footer={<button className="btn primary" disabled={busy || edit.school_name.length < 3} onClick={save}>Save</button>}>
        <div className="form">
          <Field label="School"><input value={edit.school_name} onChange={(e) => setEdit({ ...edit, school_name: e.target.value })} /></Field>
          <div className="form cols">
            <Field label="Contact person"><input value={edit.contact_name} onChange={(e) => setEdit({ ...edit, contact_name: e.target.value })} /></Field>
            <Field label="Phone"><input value={edit.phone} onChange={(e) => setEdit({ ...edit, phone: e.target.value })} /></Field>
            <Field label="County"><input value={edit.county} onChange={(e) => setEdit({ ...edit, county: e.target.value })} /></Field>
            <Field label="Learners (estimate)"><input inputMode="numeric" value={edit.learners_estimate} onChange={(e) => setEdit({ ...edit, learners_estimate: e.target.value })} /></Field>
          </div>
          <Field label="Stage"><div className="seg">{["prospect", "demo", "pilot", "signed", "lost"].map((s) => <button key={s} className={edit.status === s ? "on" : ""} onClick={() => setEdit({ ...edit, status: s })}>{s}</button>)}</div></Field>
          <Field label="Notes"><textarea value={edit.notes} onChange={(e) => setEdit({ ...edit, notes: e.target.value })} /></Field>
        </div>
      </Modal>}
    </Card>
  );
}

function AgentSignup({ onDone }: { onDone: () => void }) {
  const { f, setF, bind } = useForm({ school_name: "", kind: "private", county: "", full_name: "", phone: "", email: "", password: "", plan: "core" });
  const { busy, run } = useAction();
  const go = () => run(() => papi("/agent/signup", { body: { ...f, email: f.email || null, county: f.county || null } }), (r) => `${r.name} is set up and credited to you`).then((r) => r && onDone());
  return (
    <Card title="Sign up a school on its behalf">
      <div className="form" style={{ maxWidth: 560 }}>
        <Field label="School name"><input {...bind("school_name")} /></Field>
        <div className="form cols">
          <Field label="Type"><select {...bind("kind")}><option value="private">Private</option><option value="public">Public</option></select></Field>
          <Field label="County"><input {...bind("county")} /></Field>
        </div>
        <Field label="Plan"><div className="seg">{[["free", "Free"], ["core", "Core · KES 100"], ["complete", "Complete · KES 180"]].map(([k, l]) => <button key={k} className={f.plan === k ? "on" : ""} onClick={() => setF({ ...f, plan: k })}>{l}</button>)}</div></Field>
        <div className="form cols">
          <Field label="Director / head's name"><input {...bind("full_name")} /></Field>
          <Field label="Their phone"><input inputMode="tel" {...bind("phone")} /></Field>
          <Field label="Email (optional)"><input {...bind("email")} /></Field>
          <Field label="Starting password" hint="They are told to change it"><input {...bind("password")} /></Field>
        </div>
        <button className="btn primary" disabled={busy || !f.school_name || !f.full_name || !f.phone || f.password.length < 8} onClick={go}>Create school</button>
      </div>
    </Card>
  );
}
