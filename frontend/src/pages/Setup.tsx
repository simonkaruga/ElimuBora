import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, download, Json } from "../api";
import { can, useAuth } from "../auth";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Page, Tabs, useAction, useApi } from "../components/ui";
import { date } from "../format";
import { invalidateLookups, useLookups } from "../lookups";

type Tab = "school" | "site" | "calendar" | "grades" | "voteheads" | "staff" | "curriculum" | "rubrics" | "subscription" | "access";

export default function Setup() {
  const { me } = useAuth();
  const sub = can(me, "director", "principal", "bursar");
  const admin = can(me, "director", "principal") && !me?.support;
  const [params, setParams] = useSearchParams(); // links can open a tab: /setup?tab=subscription
  const tab = (params.get("tab") as Tab) || "school";
  const setTab = (t: Tab) => setParams({ tab: t }, { replace: true });
  return (
    <Page title="School setup" sub="Everything here is yours to change. Nothing is locked behind a support call.">
      <Tabs value={tab} onChange={setTab} tabs={([["school", "School profile"]] as [Tab, string][]).concat(admin ? [["site", "Brand & website"]] : []).concat([["calendar", "Terms"], ["grades", "Grades & streams"], ["voteheads", "Vote heads"], ["staff", "Staff"], ["curriculum", "Curriculum"], ["rubrics", "Rubrics"]] as [Tab, string][]).concat(sub ? [["subscription", "Plan & billing"]] : []).concat(admin ? [["access", "Support & payments"]] : [])} />
      {tab === "school" && <School />}
      {tab === "site" && admin && <Site />}
      {tab === "calendar" && <Calendar />}
      {tab === "grades" && <Grades />}
      {tab === "voteheads" && <VoteHeads />}
      {tab === "staff" && <Staff />}
      {tab === "curriculum" && <Curriculum />}
      {tab === "rubrics" && <Rubrics />}
      {tab === "subscription" && sub && <Subscription />}
      {tab === "access" && admin && <><SupportAccess /><PayoutKeys /><PaystackKeys /></>}
    </Page>
  );
}

function School() {
  const { me, refresh } = useAuth();
  const { data } = useApi("/setup/school");
  const [f, setF] = useState<Json | null>(null);
  const { busy, run } = useAction();
  useEffect(() => { if (data) setF({ ...data, reminder_template: data.settings.reminder_template || "", absence_template: data.settings.absence_template || "", kra_pin: data.settings.kra_pin || "" }); }, [data]);
  if (!f) return <Loading />;
  const admin = can(me, "director", "principal");
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <div className="grid g2">
      <Card title="Profile" actions={admin && <button className="btn sm primary" disabled={busy} onClick={() => run(() => api("/setup/school", { method: "PATCH", body: {
        name: f.name, county: f.county, uic: f.uic, mpesa_shortcode: f.mpesa_shortcode, sms_sender_id: f.sms_sender_id, phone: f.phone, email: f.email, address: f.address,
        settings: { reminder_template: f.reminder_template, absence_template: f.absence_template, kra_pin: f.kra_pin.trim().toUpperCase() } } }), "Saved").then(refresh)}>Save</button>}>
        <div className="form">
          <Field label="School name"><input value={f.name || ""} onChange={set("name")} disabled={!admin} /></Field>
          <div className="form cols">
            <Field label="M-Pesa paybill" hint="Parents use the admission number as the account"><input value={f.mpesa_shortcode || ""} onChange={set("mpesa_shortcode")} disabled={!admin} /></Field>
            <Field label="KEMIS institution code (UIC)"><input value={f.uic || ""} onChange={set("uic")} disabled={!admin} /></Field>
            <Field label="SMS sender ID"><input value={f.sms_sender_id || ""} onChange={set("sms_sender_id")} disabled={!admin} /></Field>
            <Field label="County"><input value={f.county || ""} onChange={set("county")} disabled={!admin} /></Field>
            <Field label="KRA PIN" hint="Suppliers quote it on eTIMS invoices"><input value={f.kra_pin || ""} onChange={set("kra_pin")} disabled={!admin} maxLength={11} /></Field>
            <Field label="Phone"><input value={f.phone || ""} onChange={set("phone")} disabled={!admin} /></Field>
            <Field label="Email"><input value={f.email || ""} onChange={set("email")} disabled={!admin} /></Field>
          </div>
          <Field label="Postal address (printed on receipts)"><input value={f.address || ""} onChange={set("address")} disabled={!admin} /></Field>
          <Field label="Fee reminder SMS" hint="{learner} {adm} {balance} {school} {paybill}"><textarea value={f.reminder_template} onChange={set("reminder_template")} disabled={!admin} /></Field>
          <Field label="Absence SMS" hint="{learner} {date} {school}"><textarea value={f.absence_template} onChange={set("absence_template")} disabled={!admin} /></Field>
        </div>
      </Card>
      <ClaudeCard admin={admin} settings={data.settings} onSaved={refresh} />
      <EtimsCard admin={admin} />
      <div className="stack">
        <Card title="M-Pesa go-live">
          <ol className="small" style={{ paddingLeft: 18, margin: 0, lineHeight: 1.8 }}>
            <li>Enter the school's paybill number here and save.</li>
            <li>Create a Daraja app on the Safaricom developer portal for that paybill and request go-live.</li>
            <li>Give the consumer key, secret and passkey to whoever runs your ElimuBora server (environment settings).</li>
            <li>Press “Register callback URLs” below. Payments then land on learners automatically.</li>
          </ol>
          {admin && <button className="btn sm" style={{ marginTop: 12 }} onClick={() => run(() => api("/mpesa/register-urls", { method: "POST" }), (r: Json) => r.simulated ? "Test mode: no registration needed" : "Callback URLs registered")}>Register callback URLs</button>}
        </Card>
        <Card title="Your data">
          <p className="muted" style={{ marginTop: 0 }}>Download everything — learners, guardians, invoices, payments, attendance and marks — as CSV files. No lock-in.</p>
          {admin && <button className="btn" onClick={() => run(() => download("/export/all.zip", "elimubora-export.zip"))}>Download full export</button>}
        </Card>
        <Card title="Plan"><Badge tone="green">{f.plan}</Badge> <span className="muted small">No setup fee. Priced per learner per term.</span></Card>
      </div>
    </div>
  );
}

function Calendar() {
  const { data, reload } = useApi("/setup/terms");
  const [f, setF] = useState({ year: new Date().getFullYear() + 1, number: 1, start_date: "", end_date: "" });
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="grid g2">
      <Card title="Terms" pad={false}>
        <table><tbody>{data.map((t: Json) => (
          <tr key={t.id}><td><strong>{t.label}</strong></td><td>{date(t.start_date)} – {date(t.end_date)}</td>
            <td className="num">{t.is_current ? <Badge tone="green">current</Badge> : <button className="btn sm" onClick={() => run(() => api(`/setup/terms/${t.id}/current`, { method: "POST" }), "Current term changed").then(() => { reload(); invalidateLookups(); })}>Make current</button>}</td></tr>
        ))}</tbody></table>
      </Card>
      <Card title="Add a term">
        <div className="form cols">
          <Field label="Year"><input type="number" value={f.year} onChange={(e) => setF({ ...f, year: Number(e.target.value) })} /></Field>
          <Field label="Term"><select value={f.number} onChange={(e) => setF({ ...f, number: Number(e.target.value) })}>{[1, 2, 3].map((n) => <option key={n}>{n}</option>)}</select></Field>
          <Field label="Opens"><input type="date" value={f.start_date} onChange={(e) => setF({ ...f, start_date: e.target.value })} /></Field>
          <Field label="Closes"><input type="date" value={f.end_date} onChange={(e) => setF({ ...f, end_date: e.target.value })} /></Field>
          <button className="btn primary" disabled={busy || !f.start_date || !f.end_date} onClick={() => run(() => api("/setup/terms", { body: f }), "Term added").then(() => { reload(); invalidateLookups(); })}>Add term</button>
        </div>
      </Card>
    </div>
  );
}

function Grades() {
  const lk = useLookups();
  const [newStream, setNewStream] = useState<Record<number, string>>({});
  const [g, setG] = useState({ name: "", level: "primary" });
  const [promote, setPromote] = useState({ from: "", to: "" });
  const { busy, run } = useAction();
  if (!lk) return <Loading />;
  const refresh = () => invalidateLookups();
  return (
    <div className="stack">
      <Card pad={false} title="Grades and streams">
        <table><thead><tr><th>Grade</th><th>Level</th><th>Streams</th><th className="num">Learners</th></tr></thead>
          <tbody>{lk.grades.map((gr) => (
            <tr key={gr.id}><td><strong>{gr.name}</strong></td><td className="muted">{gr.level.replace("_", "-")}</td>
              <td><div className="row wrap">
                {gr.streams.map((s) => <Badge key={s.id}>{s.name} · {s.learners}</Badge>)}
                <input style={{ width: 110, padding: "3px 8px" }} placeholder="+ stream" value={newStream[gr.id] || ""} onChange={(e) => setNewStream({ ...newStream, [gr.id]: e.target.value })}
                  onKeyDown={(e) => e.key === "Enter" && newStream[gr.id] && run(() => api("/setup/streams", { body: { grade_id: gr.id, name: newStream[gr.id] } }), "Stream added").then(() => { setNewStream({ ...newStream, [gr.id]: "" }); refresh(); })} />
              </div></td>
              <td className="num">{gr.learners}</td></tr>
          ))}</tbody></table>
      </Card>
      <div className="grid g2">
        <Card title="Add a grade">
          <div className="form cols">
            <Field label="Name"><input value={g.name} onChange={(e) => setG({ ...g, name: e.target.value })} placeholder="e.g. Grade 10" /></Field>
            <Field label="Level"><select value={g.level} onChange={(e) => setG({ ...g, level: e.target.value })}>{["pre_primary", "primary", "junior", "senior", "legacy"].map((l) => <option key={l} value={l}>{l.replace("_", "-")}</option>)}</select></Field>
            <button className="btn primary" disabled={busy || !g.name} onClick={() => run(() => api("/setup/grades", { body: { ...g, order: lk.grades.length + 1 } }), "Grade added").then(refresh)}>Add</button>
          </div>
        </Card>
        <Card title="End-of-year promotion">
          <div className="form cols">
            <Field label="Move everyone in"><select value={promote.from} onChange={(e) => setPromote({ ...promote, from: e.target.value })}><option value="">—</option>{lk.grades.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
            <Field label="To"><select value={promote.to} onChange={(e) => setPromote({ ...promote, to: e.target.value })}><option value="">Graduate (alumni)</option>{lk.grades.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
            <button className="btn" disabled={busy || !promote.from} onClick={() => confirm("Move every active learner in this grade? Do the highest grade first.") && run(() => api("/learners/promote", { body: { from_grade_id: Number(promote.from), to_grade_id: promote.to ? Number(promote.to) : null } }), (r: Json) => `${r.moved} learners moved`).then(refresh)}>Promote</button>
          </div>
          <p className="muted small">Start with the top grade so classes don't merge. Stream names carry over where the next grade has them.</p>
        </Card>
      </div>
    </div>
  );
}

function VoteHeads() {
  const lk = useLookups();
  const [f, setF] = useState({ code: "", name: "", priority: 100, is_optional: false });
  const { busy, run } = useAction();
  if (!lk) return <Loading />;
  return (
    <div className="grid g2">
      <Card pad={false} title="Vote heads (payment priority order)">
        <table><thead><tr><th>Code</th><th>Name</th><th className="num">Priority</th><th></th></tr></thead>
          <tbody>{lk.voteHeads.map((v) => <tr key={v.id}><td>{v.code}</td><td>{v.name}</td><td className="num">{v.priority}</td><td>{v.is_optional && <Badge>optional</Badge>}</td></tr>)}</tbody></table>
      </Card>
      <Card title="Add a vote head">
        <div className="form">
          <Alert tone="info">Payments clear the oldest invoice first, then vote heads in priority order (lowest number first).</Alert>
          <div className="form cols">
            <Field label="Code"><input value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} /></Field>
            <Field label="Priority"><input type="number" value={f.priority} onChange={(e) => setF({ ...f, priority: Number(e.target.value) })} /></Field>
          </div>
          <Field label="Name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <label className="check"><input type="checkbox" checked={f.is_optional} onChange={(e) => setF({ ...f, is_optional: e.target.checked })} /> Optional service (only billed to learners who take it)</label>
          <button className="btn primary" disabled={busy || !f.code || !f.name} onClick={() => run(() => api("/setup/vote-heads", { body: f }), "Vote head added").then(() => invalidateLookups())}>Add</button>
        </div>
      </Card>
    </div>
  );
}

/** Extra trust a general "staff" login can be given. Without a duty a guard, cook or driver sees neither. */
const DUTIES: [string, string, string][] = [
  ["nurse", "School nurse", "Opens the sick bay and learners' health notes"],
  ["office", "School office", "Opens the learner register and the KEMIS export"],
];

function DutyPicker({ value, onChange, disabled }: { value: string[]; onChange: (v: string[]) => void; disabled?: boolean }) {
  return (
    <div className="duty-picker">
      {DUTIES.map(([k, label, what]) => (
        <label key={k} className="check" title={what}>
          <input type="checkbox" checked={value.includes(k)} disabled={disabled}
            onChange={(e) => onChange(e.target.checked ? [...value, k] : value.filter((x) => x !== k))} /> {label}
        </label>
      ))}
    </div>
  );
}

function Staff() {
  const { me } = useAuth();
  const { data, reload } = useApi("/setup/staff");
  const blank = { full_name: "", phone: "", email: "", role: "teacher", password: "", duties: [] as string[] };
  const [f, setF] = useState(blank);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const admin = can(me, "director", "principal");
  return (
    <div className="grid g2">
      <Card pad={false} title="Staff accounts">
        <table><tbody>{data.map((s: Json) => (
          <tr key={s.membership_id} style={!s.is_active ? { opacity: 0.5 } : undefined}><td><strong>{s.full_name}</strong><div className="muted small">{s.phone} {s.email}</div></td><td><Badge>{s.role}</Badge>
              {s.role === "staff" && (admin && s.is_active
                ? <DutyPicker value={s.duties || []} disabled={busy} onChange={(d) => run(() => api(`/setup/staff/${s.membership_id}/duties`, { method: "PUT", body: { duties: d } }), "Duties saved").then(reload)} />
                : (s.duties || []).map((d: string) => <div key={d} className="muted small">{DUTIES.find(([k]) => k === d)?.[1] || d}</div>))}</td>
            <td className="num">{admin && s.is_active && s.user_id !== me!.user.id && <button className="btn sm ghost" title="End their session on every device, e.g. when a phone is lost" onClick={() => confirm(`Sign ${s.full_name} out on every device? They can sign in again.`) && run(() => api(`/setup/staff/${s.membership_id}/sign-out`, { method: "POST" }), "Signed out everywhere")}>Sign out</button>}
              {admin && s.is_active && s.user_id !== me!.user.id && <button className="btn sm ghost danger" onClick={() => confirm(`Remove ${s.full_name}'s access?`) && run(() => api(`/setup/staff/${s.membership_id}/deactivate`, { method: "POST" }), "Access removed").then(reload)}>Remove</button>}</td></tr>
        ))}</tbody></table>
      </Card>
      {admin && (
        <Card title="Add staff">
          <div className="form">
            <Field label="Full name"><input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
            <div className="form cols">
              <Field label="Phone"><input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
              <Field label="Role"><select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value, duties: [] })}>{["principal", "deputy", "bursar", "teacher", "staff", "director"].map((r) => <option key={r}>{r}</option>)}</select></Field>
            </div>
            {f.role === "staff" && <Field label="Duties" hint="Staff logins are for the office, the nurse, the gate, drivers and stores. Tick only what this person's job needs: without a duty they cannot open health records or the learner register."><DutyPicker value={f.duties} onChange={(d) => setF({ ...f, duties: d })} /></Field>}
            <Field label="Email (optional)"><input value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
            <Field label="Temporary password" hint="At least 8 characters"><input value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></Field>
            <button className="btn primary" disabled={busy || !f.full_name || !f.phone || f.password.length < 8} onClick={() => run(() => api("/setup/staff", { body: { ...f, email: f.email || null } }), (r: Json) => r.own_password ? "Added. They already have an ElimuBora account, so they sign in with their own password (or “Forgot password”), not this one." : "Staff added").then(() => { setF(blank); reload(); })}>Add</button>
          </div>
        </Card>
      )}
    </div>
  );
}

function Curriculum() {
  const lk = useLookups();
  const [subjectId, setSubjectId] = useState<number | null>(null);
  const [gradeId, setGradeId] = useState<string>("");
  const sid = subjectId || lk?.subjects[0]?.id;
  const { data, reload } = useApi(sid ? `/setup/curriculum/${sid}${gradeId ? `?grade_id=${gradeId}` : ""}` : null);
  const [f, setF] = useState({ name: "", subs: "" });
  const { data: comps } = useApi("/setup/competencies");
  const { busy, run } = useAction();
  if (!lk) return <Loading />;
  return (
    <div className="stack">
      <div className="toolbar">
        <select value={sid} onChange={(e) => setSubjectId(Number(e.target.value))}>{lk.subjects.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
        <select value={gradeId} onChange={(e) => setGradeId(e.target.value)}><option value="">All grades</option>{lk.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>
      </div>
      <div className="grid g2">
        <Card title="Strands and sub-strands">
          {!data ? <Loading /> : data.length === 0 ? <Empty>No strands yet for this learning area.</Empty> : data.map((st: Json) => (
            <div key={st.id} style={{ marginBottom: 10 }}><strong>{st.name}</strong><ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{st.sub_strands.map((ss: Json) => <li key={ss.id}>{ss.name}</li>)}</ul></div>
          ))}
        </Card>
        <div className="stack">
          <Card title="Add a strand">
            <div className="form">
              <Field label="Strand"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="e.g. Mixtures, Elements and Compounds" /></Field>
              <Field label="Sub-strands (one per line)"><textarea value={f.subs} onChange={(e) => setF({ ...f, subs: e.target.value })} /></Field>
              <button className="btn primary" disabled={busy || !f.name} onClick={() => run(() => api("/setup/strands", { body: { subject_id: sid, grade_id: gradeId ? Number(gradeId) : null, name: f.name, sub_strands: f.subs.split("\n") } }), "Strand added").then(() => { setF({ name: "", subs: "" }); reload(); })}>Add</button>
            </div>
          </Card>
          <Card title="Core competencies">{comps?.map((c: Json) => <Badge key={c.id}>{c.name}</Badge>)}</Card>
        </div>
      </div>
    </div>
  );
}

function Rubrics() {
  const { data } = useApi("/setup/rubrics");
  const { data: schemes } = useApi("/setup/grading-schemes");
  if (!data || !schemes) return <Loading />;
  return (
    <div className="stack">
      <Alert tone="info">Rubrics are versioned. When KICD or KNEC changes the levels, a new version is created; results already entered keep pointing at the version they were rated on.</Alert>
      <div className="grid g2">
        {data.map((r: Json) => (
          <Card key={r.id} title={<>{r.name} <span className="muted">v{r.version}</span> {!r.is_active && <Badge tone="red">retired</Badge>}</>} pad={false}>
            <table><tbody>{r.levels.map((lv: Json) => <tr key={lv.id}><td><strong>{lv.code}</strong></td><td>{lv.label}</td><td className="num">{lv.points} pts</td><td className="num muted">≥ {lv.min_percent}%</td></tr>)}</tbody></table>
          </Card>
        ))}
        {schemes.map((s: Json) => (
          <Card key={s.id} title={s.name} pad={false}>
            <table><tbody>{s.bands.map((b: Json) => <tr key={b.label}><td><strong>{b.label}</strong></td><td className="num">≥ {b.min_score}%</td><td className="num">{b.points} pts</td></tr>)}</tbody></table>
          </Card>
        ))}
      </div>
    </div>
  );
}

const money = (c: number) => `KES ${(c / 100).toLocaleString()}`;

function Subscription() {
  const { me, refresh } = useAuth();
  const { data, reload } = useApi("/subscription");
  const { busy, run } = useAction();
  const [paying, setPaying] = useState<false | { owed: number; invoice?: number }>(false);
  if (!data) return <Loading />;
  const b = data.billing;
  const rank = (code: string) => data.plans.findIndex((p: Json) => p.code === code);
  const done = () => { reload(); refresh(); };
  const change = (p: Json) => {
    const up = rank(p.code) > rank(data.plan.code);
    const text = b.status === "trial" ? `Choose ${p.name} for when your free trial ends? You keep every feature until then.`
      : up ? `Upgrade to ${p.name}? It starts now, and this term's price (or the difference, if this term is already billed) is invoiced now.`
      : `Move to ${p.name}? If this term is already billed, you keep ${data.plan.name} until next term. Nothing you entered is deleted.`;
    if (!confirm(text)) return;
    run(() => api("/subscription/plan", { body: { plan: p.code } }), (r: Json) => r.takes_effect === "next_term" ? `${p.name} starts next term` : r.invoice ? `You are on ${p.name}. Invoice ${r.invoice.number}: ${money(r.invoice.amount_cents)}` : `You are on ${p.name}`).then((r) => r && done());
  };
  const keep = () => run(() => api("/subscription/plan", { body: { plan: data.plan.code } }), `You are staying on ${data.plan.name}`).then((r) => r && done());
  return (
    <div className="stack">
      {b.message && <Alert tone={b.read_only ? "error" : b.status === "past_due" ? "warn" : "info"}>{b.message}</Alert>}
      {b.pending_plan && <Alert tone="info">You move to the {data.plans[rank(b.pending_plan)].name} plan next term. {me?.active.role === "director" && <button className="btn sm" disabled={busy} onClick={keep}>Stay on {data.plan.name}</button>}</Alert>}
      {data.unpaid_cents > 0 && (
        <Card>
          <div className="spread" style={{ flexWrap: "wrap", gap: 12 }}>
            <div><div className="muted small">You owe ElimuBora</div><div style={{ fontSize: 24, fontWeight: 650 }}>{money(data.unpaid_cents)}</div>
              <div className="muted small">Or pay to M-Pesa paybill <strong>{data.paybill}</strong>, account <strong>{data.account}</strong></div></div>
            <button className="btn primary" onClick={() => setPaying({ owed: data.unpaid_cents })}>Pay with M-Pesa</button>
          </div>
        </Card>
      )}
      <div className="grid g3">
        {data.plans.map((p: Json) => (
          <Card key={p.code} title={<>{p.name} {p.code === data.plan.code && <Badge tone="green">{b.status === "trial" ? "after the trial" : "current"}</Badge>}</>}>
            <div className="stack tight">
              <div style={{ fontSize: 22, fontWeight: 650 }}>{p.rate_cents ? `${p.rate}` : "KES 0"}<span className="muted small"> per learner per term</span></div>
              <div className="muted small">{p.summary}</div>
              <div className="small">For your {data.learners} learners: <strong>{p.rate_cents ? money(p.rate_cents * data.learners) : "free"}</strong> a term</div>
              {p.code !== data.plan.code && p.code !== b.pending_plan && me?.active.role === "director" && <button className="btn sm" disabled={busy} onClick={() => change(p)}>{b.status === "trial" ? "Choose" : rank(p.code) > rank(data.plan.code) ? "Upgrade to" : "Move to"} {p.name}</button>}
            </div>
          </Card>
        ))}
      </div>
      <YearAhead y={data.year} director={me?.active.role === "director"} paybill={data.paybill}
        onPay={(inv) => setPaying({ owed: inv.left_cents, invoice: inv.id })} onChanged={done} />
      <Card pad={false} title="ElimuBora invoices" actions={data.credit_cents > 0 && <span className="small">Credit: <strong>{money(data.credit_cents)}</strong>, used on your next invoice</span>}>
        {data.invoices.length === 0 ? <Empty>No invoices yet. You are billed once a term for active learners.</Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Invoice</th><th>Term</th><th className="num">Learners</th><th className="num">Amount</th><th className="num">Left to pay</th><th>Due</th><th>Status</th></tr></thead>
            <tbody>{data.invoices.map((i: Json) => (
              <tr key={i.id}><td>{i.number}</td><td>{i.kind === "year" ? "A year ahead (3 terms)" : i.period} {i.kind.startsWith("upgrade") && <span className="muted small">upgrade to {i.plan}</span>}
                {i.kind === "term" && i.reference?.startsWith("EB-") && <span className="muted small">paid ahead</span>}</td><td className="num">{i.learners}</td><td className="num">{money(i.amount_cents)}</td><td className="num">{i.left_cents ? money(i.left_cents) : "—"}</td><td>{date(i.due_on)}</td>
                <td><Badge tone={i.status === "paid" ? "green" : i.status === "void" ? undefined : i.overdue ? "red" : "amber"}>{i.overdue ? "overdue" : i.status}</Badge></td></tr>
            ))}</tbody></table></div>
        )}
      </Card>
      {data.payments.length > 0 && (
        <Card pad={false} title="Payments to ElimuBora">
          <table><thead><tr><th>Date</th><th>Reference</th><th className="num">Amount</th></tr></thead>
            <tbody>{data.payments.map((p: Json) => <tr key={p.id}><td>{date(p.received_at)}</td><td>{p.reference || p.method}</td><td className="num">{money(p.amount_cents)}</td></tr>)}</tbody></table>
        </Card>
      )}
      {paying && <PayElimuBora owed={paying.owed} invoice={paying.invoice} phone={me?.user.phone || ""} onClose={() => setPaying(false)} onDone={done} />}
    </div>
  );
}

/** Pay three terms at once for a discount. Until it is paid it is only an offer: it never makes the school overdue. */
function YearAhead({ y, director, paybill, onPay, onChanged }: { y: Json; director: boolean; paybill: string; onPay: (inv: Json) => void; onChanged: () => void }) {
  const { busy, run } = useAction();
  if (y.paid_ahead) {
    const left = y.paid_ahead.terms_left;
    return <Alert tone="ok">Paid a year ahead (invoice {y.paid_ahead.invoice}) for {y.paid_ahead.learners} learners: {left} {left === 1 ? "term" : "terms"} still covered. New learners beyond those are billed at the same {y.paid_ahead.pct}% off.</Alert>;
  }
  if (!y.quote || !y.pct) return null;
  const q = y.quote;
  const start = () => run(() => api("/subscription/year", { method: "POST" })).then((inv) => { if (inv) { onChanged(); onPay(inv); } });
  return (
    <Card title={`Pay a year ahead and save ${q.pct}%`}>
      <div className="spread" style={{ flexWrap: "wrap", gap: 12 }}>
        <div className="stack tight">
          <div><span style={{ fontSize: 22, fontWeight: 650 }}>{money(q.amount_cents)}</span> <span className="muted small">for {q.terms} terms, {q.learners} learners</span></div>
          <div className="small">Instead of {money(q.full_cents)} term by term: you save <strong>{money(q.saving_cents)}</strong>. Your next {q.terms} term invoices are then already paid.</div>
          {y.offer && <div className="muted small">Offer {y.offer.number} is open until {date(y.offer.due_on)}{y.offer.paid_cents > 0 ? `, ${money(y.offer.paid_cents)} paid so far` : ""}. Or pay to paybill <strong>{paybill}</strong>, account <strong>{y.offer.number}</strong>.</div>}
        </div>
        {director ? (y.offer
          ? <button className="btn primary" disabled={busy} onClick={() => onPay(y.offer)}>Pay {money(y.offer.left_cents)} with M-Pesa</button>
          : <button className="btn primary" disabled={busy} onClick={start}>Pay a year ahead</button>)
          : <span className="muted small">The director can choose this.</span>}
      </div>
    </Card>
  );
}

function PayElimuBora({ owed, invoice, phone: mine, onClose, onDone }: { owed: number; invoice?: number; phone: string; onClose: () => void; onDone: () => void }) {
  const [amount] = useState(owed); // the balance behind the dialog drops to 0 once paid
  const [phone, setPhone] = useState(mine);
  const [req, setReq] = useState<Json | null>(null);
  const [status, setStatus] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const waiting = !!req && (!status || status.status === "pending");
  useEffect(() => {
    if (!waiting) return;
    const t = setInterval(async () => {
      const s = await api(`/subscription/pay/${req!.checkout_request_id}`).catch(() => null);
      if (!s || s.status === "pending") return;
      setStatus(s);
      if (s.status === "success") onDone();
    }, 3000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [waiting, req]);
  const send = () => run(async () => { setStatus(null); setReq(await api("/subscription/pay", { body: invoice ? { phone, invoice_id: invoice } : { phone } })); });
  const simulate = (ok: boolean) => run(async () => {
    const s = await api(`/subscription/pay/${req!.checkout_request_id}/simulate?success=${ok}`, { method: "POST" });
    setStatus(s);
    if (s.status === "success") onDone();
  });
  return (
    <Modal title="Pay ElimuBora with M-Pesa" onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Close</button>
      {!waiting && status?.status !== "success" && <button className="btn primary" disabled={busy || !phone} onClick={send}>Send {money(amount)} prompt</button>}
    </>}>
      <div className="form">
        {!waiting && status?.status !== "success" && <Field label="Safaricom number" hint="A prompt appears on this phone; enter your M-Pesa PIN there"><input inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} /></Field>}
        {waiting && <Alert tone="info">Waiting for the PIN on {phone}. This updates by itself.</Alert>}
        {status?.status === "success" && <Alert tone="ok">Paid. Thank you.</Alert>}
        {status?.status === "failed" && <Alert tone="error">Not paid: {status.result_desc}</Alert>}
        {waiting && req!.simulated && <div className="row"><span className="muted small">Demo mode (no real M-Pesa):</span>
          <button className="btn sm primary" disabled={busy} onClick={() => simulate(true)}>Simulate PIN entered</button>
          <button className="btn sm" disabled={busy} onClick={() => simulate(false)}>Simulate cancel</button></div>}
      </div>
    </Modal>
  );
}

/** Whether Claude helps this school, what it is used for, and what is sent. */
function ClaudeCard({ admin, settings, onSaved }: { admin: boolean; settings: Json; onSaved: () => void }) {
  const { data, reload } = useApi("/setup/ai");
  const { busy, run } = useAction();
  if (!data) return null;
  const on = !settings.ai_off;
  const toggle = () => run(() => api("/setup/school", { method: "PATCH", body: { settings: { ai_off: on } } }), on ? "Claude turned off" : "Claude turned on").then(() => { reload(); onSaved(); });
  return (
    <Card title={<>Claude <span className="muted small" style={{ fontWeight: 400 }}>· AI help</span></>}
      actions={data.configured && admin && <button className="btn sm" disabled={busy} onClick={toggle}>{on ? "Turn off" : "Turn on"}</button>}>
      <div className="stack tight small">
        {!data.configured ? <Alert tone="info">Not set up on this server, so ElimuBora uses its built-in rules. Whoever runs your server can add a Claude API key (ELIMU_AI_API_KEY).</Alert>
          : <div>{on ? <Badge tone="green">on</Badge> : <Badge>off</Badge>} <span className="muted">{data.calls_today} of {data.daily_limit} requests used today</span></div>}
        <div>When on, Claude helps with:</div>
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          <li>Ask the data: understanding questions in English, Kiswahili or Sheng</li>
          <li>Report-card comments: a draft the class teacher edits and approves</li>
          <li>Quiz questions: drafts a teacher checks before saving</li>
          <li>The parent assistant: understanding messages its keywords miss</li>
        </ul>
        <div className="muted">Claude is sent class, subject and score figures, never a learner's name, admission number or phone number. The assistant sends the parent's message text only. If Claude is off or unavailable, each of these falls back to the built-in rules.</div>
      </div>
    </Card>
  );
}

const TAX: [string, string][] = [["A", "A · Exempt (school fees)"], ["B", "B · VAT 16%"], ["C", "C · Zero-rated"], ["D", "D · Not VAT"], ["E", "E · VAT 8%"]];

/** KRA eTIMS: each fee invoice signed by KRA, and a credit note for each one voided. */
function EtimsCard({ admin }: { admin: boolean }) {
  const { data, reload, setData } = useApi("/etims/settings");
  const [f, setF] = useState<Json | null>(null);
  const { busy, run } = useAction();
  if (!data) return null;
  const form = f || { on: data.on, tin: data.tin || "", bhf_id: data.bhf_id, device_serial: data.device_serial || "", tax_code: data.tax_code, item_class_code: data.item_class_code || "" };
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...form, [k]: e.target.value });
  const save = (on: boolean) => run(() => api("/etims/settings", { method: "PUT", body: { ...form, on, tin: form.tin.trim().toUpperCase(), device_serial: form.device_serial || null, item_class_code: form.item_class_code || null } }),
    on ? "eTIMS on: new invoices go to KRA" : "Saved").then((x) => { if (x) { setData(x); setF(null); } });
  return (
    <Card title={<>KRA eTIMS <span className="muted small" style={{ fontWeight: 400 }}>· signed fee invoices</span></>}
      actions={data.queued > 0 && <button className="btn sm" disabled={busy} onClick={() => run(() => api("/etims/send", { method: "POST" }), (x: Json) => `${x.signed} signed`).then(reload)}>Send waiting now</button>}>
      <div className="stack tight small">
        {data.env === "simulate" && <Alert tone="info">eTIMS is simulated on this server: invoices are numbered and signed here, not by KRA. Whoever runs the server sets ELIMU_ETIMS_ENV.</Alert>}
        <div>{data.on ? <Badge tone="green">on</Badge> : <Badge>off</Badge>} <span className="muted">{data.signed} signed{data.queued ? `, ${data.queued} waiting` : ""}{data.cu_id ? ` · device ${data.cu_id}` : ""}</span></div>
        {data.error && <Alert tone="warn">Waiting since {date(data.oldest_waiting)}: {data.error}. It is tried again on its own; invoices stay in order.</Alert>}
        <div className="grid g2">
          <Field label="School KRA PIN"><input value={form.tin} onChange={set("tin")} disabled={!admin} maxLength={11} placeholder="P051234567X" /></Field>
          <Field label="Branch" hint="00 unless KRA gave the school branches"><input value={form.bhf_id} onChange={set("bhf_id")} disabled={!admin} maxLength={2} /></Field>
          <Field label="Device serial" hint="From KRA when the school applied for eTIMS (OSCU)"><input value={form.device_serial} onChange={set("device_serial")} disabled={!admin} /></Field>
          <Field label="Tax on fees"><select value={form.tax_code} onChange={set("tax_code")} disabled={!admin}>{TAX.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
          <Field label="Item classification code" hint="The code KRA lists for education services"><input value={form.item_class_code} onChange={set("item_class_code")} disabled={!admin} /></Field>
        </div>
        <div className="muted">Each new fee invoice (not opening balances) gets the next eTIMS number and is sent to KRA in order. A voided invoice is cancelled with a credit note. If KRA is down, invoices wait and are sent when it is back.</div>
        {admin && <div className="row wrap" style={{ gap: 8 }}>
          {!data.on ? <button className="btn primary" disabled={busy || !form.tin} onClick={() => save(true)}>Turn on</button>
            : <><button className="btn primary" disabled={busy || !f} onClick={() => save(true)}>Save</button><button className="btn" disabled={busy} onClick={() => confirm("Stop sending new invoices to KRA? Invoices already waiting are still sent.") && save(false)}>Turn off</button></>}
        </div>}
      </div>
    </Card>
  );
}

/** When Avinaya's team looked at the school's screens, and whether it may. */
function SupportAccess() {
  const { me } = useAuth();
  const { data, reload } = useApi("/setup/support");
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const director = can(me, "director");
  const toggle = () => run(() => api("/setup/support-access", { method: "PUT", body: { allowed: !data.allowed } }),
    data.allowed ? "Support access switched off" : "Support access switched on").then(reload);
  const end = (id: number) => run(() => api(`/setup/support/${id}/end`, { body: {} }), "Support view ended").then(reload);
  return (
    <Card title="Avinaya support access" actions={director && <button className="btn sm" disabled={busy} onClick={toggle}>{data.allowed ? "Switch off" : "Switch on"}</button>}>
      <div className="stack">
        <p className="muted" style={{ margin: 0 }}>
          {data.allowed ? "When you call for help, Avinaya's team can look at your screens for up to two hours, read-only: they cannot change anything or download your data. Every visit is listed here with the reason and the pages opened."
            : "Support access is off: Avinaya's team cannot look at your screens. Switch it on when you want help with something on screen."}
          {!director && " Only the director can switch this."}
        </p>
        {!data.sessions.length ? <Empty>Avinaya has not looked at your screens.</Empty> : <div className="table-wrap"><table>
          <thead><tr><th>When</th><th>Who</th><th>Why</th><th>Pages opened</th><th></th></tr></thead>
          <tbody>{data.sessions.map((s: Json) => (
            <tr key={s.id}><td className="muted small" style={{ whiteSpace: "nowrap" }}>{new Date(s.started_at).toLocaleString("en-KE")}</td>
              <td>{s.by}</td><td>{s.reason}</td>
              <td className="small">{s.pages.length ? <details><summary>{s.pages.length} page{s.pages.length === 1 ? "" : "s"}</summary>{s.pages.map((p: string, i: number) => <div key={i} className="muted">{p.replace("/api/", "")}</div>)}</details> : "none yet"}</td>
              <td className="num">{s.live ? <button className="btn sm" disabled={busy} onClick={() => end(s.id)}>End now</button> : <span className="muted small">{s.ended_by === "school" ? "ended by you" : "ended"}</span>}</td></tr>))}</tbody></table></div>}
      </div>
    </Card>
  );
}

/** The school's own M-Pesa B2C keys, so salaries leave from its own shortcode. The secrets never come back. */
function PayoutKeys() {
  const { me } = useAuth();
  const { data, reload } = useApi("/setup/payout-keys");
  const { busy, run } = useAction();
  const [edit, setEdit] = useState(false);
  const [f, setF] = useState({ consumer_key: "", consumer_secret: "", shortcode: "", initiator: "", security_credential: "" });
  if (!data) return <Loading />;
  const director = can(me, "director");
  const bind = (k: keyof typeof f) => ({ value: f[k], onChange: (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value }) });
  const save = () => run(() => api("/setup/payout-keys", { method: "PUT", body: f }), "Payout keys saved").then((r) => { if (r) { setEdit(false); setF({ consumer_key: "", consumer_secret: "", shortcode: "", initiator: "", security_credential: "" }); reload(); } });
  const remove = () => confirm("Remove the school's payout keys? Salaries can then only be paid by bank file or the server's keys.") &&
    run(() => api("/setup/payout-keys", { method: "DELETE" }), "Payout keys removed").then(reload);
  return (
    <Card title="M-Pesa salary payouts" actions={director && !edit && <div className="row">
      <button className="btn sm" onClick={() => setEdit(true)}>{data.set ? "Replace keys" : "Add keys"}</button>
      {data.set && <button className="btn sm ghost" disabled={busy} onClick={remove}>Remove</button>}</div>}>
      <div className="stack">
        {data.set ? <div>Salaries are paid from <strong>shortcode {data.shortcode}</strong> (initiator {data.initiator}), saved {date(data.updated_at)}.</div>
          : <p className="muted" style={{ margin: 0 }}>Pay salaries to staff phones from the school's own B2C shortcode. Get the keys from your Daraja app on developer.safaricom.co.ke (Go Live gives the production ones).</p>}
        {!director && <div className="muted small">Only the director can change these.</div>}
        {edit && <>
          <Alert>The keys are sealed on the server and never shown again. You need two-step sign-in on to save them.</Alert>
          <div className="form grid g2">
            <Field label="Consumer key"><input {...bind("consumer_key")} autoComplete="off" /></Field>
            <Field label="Consumer secret"><input {...bind("consumer_secret")} type="password" autoComplete="off" /></Field>
            <Field label="B2C shortcode"><input {...bind("shortcode")} inputMode="numeric" /></Field>
            <Field label="Initiator name"><input {...bind("initiator")} autoComplete="off" /></Field>
          </div>
          <Field label="Security credential (the initiator password encrypted with Safaricom's certificate, from the Daraja portal)"><textarea rows={3} {...bind("security_credential")} /></Field>
          <div className="row"><button className="btn primary" disabled={busy || Object.values(f).some((v) => !v.trim())} onClick={save}>Save keys</button>
            <button className="btn ghost" onClick={() => setEdit(false)}>Cancel</button></div></>}
      </div>
    </Card>
  );
}

/** The school's own Paystack account, so parents can pay fees by Visa/Mastercard or Airtel Money. */
function PaystackKeys() {
  const { me } = useAuth();
  const { data, reload } = useApi("/setup/paystack-keys");
  const { busy, run } = useAction();
  const [edit, setEdit] = useState(false);
  const [f, setF] = useState({ public_key: "", secret_key: "" });
  if (!data) return <Loading />;
  const director = can(me, "director");
  const save = () => run(() => api("/setup/paystack-keys", { method: "PUT", body: { public_key: f.public_key.trim(), secret_key: f.secret_key.trim() } }), "Card and Airtel Money payments turned on").then((r) => { if (r) { setEdit(false); setF({ public_key: "", secret_key: "" }); reload(); } });
  const remove = () => confirm("Turn off card and Airtel Money payments? Parents can still pay by M-Pesa.") &&
    run(() => api("/setup/paystack-keys", { method: "DELETE" }), "Card and Airtel Money payments turned off").then(reload);
  return (
    <Card title="Card and Airtel Money payments" actions={director && !edit && <div className="row">
      <button className="btn sm" onClick={() => setEdit(true)}>{data.set ? "Replace keys" : "Turn on"}</button>
      {data.set && <button className="btn sm ghost" disabled={busy} onClick={remove}>Turn off</button>}</div>}>
      <div className="stack">
        {data.set ? <>
          <div>Parents can pay by Visa, Mastercard or Airtel Money. The money goes to the school's Paystack account and on to its bank{data.live ? "" : <> <strong>(test keys: no real money moves)</strong></>}.</div>
          <Field label="Webhook URL: paste it in Paystack under Settings, API Keys & Webhooks" hint="So payments show up even when a parent closes the page early">
            <input value={data.webhook_url} readOnly onFocus={(e) => e.target.select()} /></Field>
        </> : <p className="muted" style={{ margin: 0 }}>Let parents pay fees by Visa or Mastercard, or Airtel Money, as well as M-Pesa. Open a free Paystack account for the school at paystack.com, then paste its API keys here. Paystack takes a small fee on each payment and pays the rest into the school's bank.</p>}
        {!director && <div className="muted small">Only the director can change these.</div>}
        {edit && <>
          <Alert>The secret key is sealed on the server and never shown again. You need two-step sign-in on to save it.</Alert>
          <div className="form grid g2">
            <Field label="Public key (pk_live_…)"><input value={f.public_key} onChange={(e) => setF({ ...f, public_key: e.target.value })} autoComplete="off" /></Field>
            <Field label="Secret key (sk_live_…)"><input value={f.secret_key} onChange={(e) => setF({ ...f, secret_key: e.target.value })} type="password" autoComplete="off" /></Field>
          </div>
          <div className="row"><button className="btn primary" disabled={busy || !f.public_key.trim() || !f.secret_key.trim()} onClick={save}>Save keys</button>
            <button className="btn ghost" onClick={() => setEdit(false)}>Cancel</button></div></>}
      </div>
    </Card>
  );
}

/** Shrink a logo to at most 512 px, keeping a transparent background, so it stays well under 300 KB. */
async function logoFile(file: File): Promise<Blob> {
  const img = await createImageBitmap(file);
  const scale = Math.min(1, 512 / Math.max(img.width, img.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(img.width * scale);
  canvas.height = Math.round(img.height * scale);
  canvas.getContext("2d")!.drawImage(img, 0, 0, canvas.width, canvas.height);
  const as = (type: string, q?: number) => new Promise<Blob>((ok, fail) => canvas.toBlob((b) => (b ? ok(b) : fail(new Error("Could not read that image"))), type, q));
  const png = await as("image/png");
  return png.size <= 280 * 1024 ? png : as("image/webp", 0.9);
}

/** Shrink a cover photo to 1600 px wide as a JPEG: sharp on a big screen, well under the 900 KB limit. */
async function coverFile(file: File): Promise<Blob> {
  const img = await createImageBitmap(file);
  const scale = Math.min(1, 1600 / img.width);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(img.width * scale);
  canvas.height = Math.round(img.height * scale);
  canvas.getContext("2d")!.drawImage(img, 0, 0, canvas.width, canvas.height);
  for (const q of [0.82, 0.7, 0.55]) {
    const b = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, "image/jpeg", q));
    if (!b) throw new Error("Could not read that photo");
    if (b.size <= 850 * 1024) return b;
  }
  throw new Error("That photo is too detailed to shrink. Try another one.");
}

const RED = "#a3172c";

function Site() {
  const { refresh } = useAuth();
  const { data, reload } = useApi("/site");
  const { busy, run } = useAction();
  const [colour, setColour] = useState<string | null>(null);
  const [w, setW] = useState<Json | null>(null);
  const [post, setPost] = useState<Json | null>(null);
  useEffect(() => {
    if (!data) return;
    setColour(data.brand_colour || RED);
    setW({ ...data.website, highlights: data.website.highlights.join("\n") });
  }, [data]);
  if (!data || !w || colour === null) return <Loading />;
  const link = `${location.origin}/s/${data.slug}`;
  const pick = (file?: File) => file && run(async () => {
    const form = new FormData();
    const blob = await logoFile(file);
    form.append("file", blob, blob.type === "image/png" ? "logo.png" : "logo.webp");
    await api("/site/logo", { method: "PUT", form });
    reload(); refresh();
  }, "Logo saved");
  const pickCover = (file?: File) => file && run(async () => {
    const form = new FormData();
    form.append("file", await coverFile(file), "cover.jpg");
    await api("/site/cover", { method: "PUT", form });
    reload(); refresh();
  }, "Cover photo saved");
  const saveColour = (c: string | null) => run(async () => { await api("/site/brand", { method: "PUT", body: { brand_colour: c } }); reload(); refresh(); }, "Colour saved");
  const saveSite = (published: boolean) => run(async () => {
    await api("/site/website", { method: "PUT", body: { published, motto: w.motto, about: w.about, highlights: String(w.highlights).split("\n").map((h) => h.trim()).filter(Boolean) } });
    reload();
  }, published ? "Website published" : "Website saved");
  const savePost = () => run(async () => {
    const body = { title: post.title, body: post.body, published: post.published };
    await api(post.id ? `/site/posts/${post.id}` : "/site/posts", { method: post.id ? "PUT" : "POST", body });
    setPost(null); reload();
  }, post?.id ? "News updated" : "News added");
  return (
    <div className="grid g2">
      <Card title="Logo and colour">
        <div className="form">
          <div className="brand-preview">
            {data.logo ? <img src={data.logo} alt="School logo" /> : <span className="muted small">No logo yet</span>}
            <div className="toolbar">
              <label className="btn sm">{data.logo ? "Change logo" : "Add logo"}<input type="file" accept="image/png,image/jpeg,image/webp" hidden disabled={busy} onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ""; }} /></label>
              {data.logo && <button className="btn sm ghost" disabled={busy} onClick={() => run(async () => { await api("/site/logo", { method: "DELETE" }); reload(); refresh(); }, "Logo removed")}>Remove</button>}
            </div>
          </div>
          <p className="muted small" style={{ margin: 0 }}>A PNG with a clear background looks best. It shows at the top of the portal, on report cards, receipts and the school website.</p>
          <Field label="School colour" hint="Buttons, links and the menu take this colour. A light colour is darkened so text on it stays readable.">
            <div className="row" style={{ gap: 8 }}>
              <input type="color" value={colour} onChange={(e) => setColour(e.target.value)} style={{ width: 52, padding: 2, height: 40 }} aria-label="Pick a colour" />
              <input value={colour} onChange={(e) => setColour(e.target.value)} maxLength={7} style={{ width: 110 }} aria-label="Colour code" />
              <button className="btn sm primary" disabled={busy || !/^#[0-9a-f]{6}$/i.test(colour)} onClick={() => saveColour(colour.toLowerCase() === RED ? null : colour)}>Save colour</button>
              {data.brand_colour && <button className="btn sm ghost" disabled={busy} onClick={() => saveColour(null)}>Use ElimuBora red</button>}
            </div>
          </Field>
        </div>
      </Card>
      <Card title="Cover photo">
        <div className="form">
          <div className={`cover-preview ${data.cover ? "" : "empty"}`}>
            {data.cover ? <img src={data.cover} alt="The school's cover photo" /> : <span className="muted small">No cover photo yet. The dashboard shows a classroom photo until you add one.</span>}
          </div>
          <div className="toolbar">
            <label className="btn sm">{data.cover ? "Change photo" : "Add photo"}<input type="file" accept="image/png,image/jpeg,image/webp" hidden disabled={busy} onChange={(e) => { pickCover(e.target.files?.[0]); e.target.value = ""; }} /></label>
            {data.cover && <button className="btn sm ghost" disabled={busy} onClick={() => run(async () => { await api("/site/cover", { method: "DELETE" }); reload(); refresh(); }, "Cover photo removed")}>Remove</button>}
          </div>
          <p className="muted small" style={{ margin: 0 }}>A wide photo of your school: the gate, the buildings, an assembly or learners in class. It goes across the top of the dashboard and of your school website, so anyone can see it. Use a photo the school has permission to share.</p>
        </div>
      </Card>
      <Card title="School website" actions={w.published ? <Badge tone="green">Published</Badge> : <Badge>Not published</Badge>}>
        <div className="form">
          <p className="muted small" style={{ margin: 0 }}>A free page for your school at <a href={link} target="_blank" rel="noreferrer">{link}</a>, with your logo, contacts, news{data.admissions_open ? " and the online application form" : ". Open online admissions to add an Apply button"}.</p>
          <Field label="Motto"><input value={w.motto} maxLength={160} onChange={(e) => setW({ ...w, motto: e.target.value })} /></Field>
          <Field label="About the school" hint="Who you are, the levels you teach, what makes the school special"><textarea rows={6} value={w.about} maxLength={4000} onChange={(e) => setW({ ...w, about: e.target.value })} /></Field>
          <Field label="Highlights" hint="One per line, up to 8. For example: CBE from PP1 to Grade 9"><textarea rows={4} value={w.highlights} onChange={(e) => setW({ ...w, highlights: e.target.value })} /></Field>
          <div className="toolbar">
            {w.published
              ? <><button className="btn primary" disabled={busy} onClick={() => saveSite(true)}>Save changes</button><button className="btn" disabled={busy} onClick={() => saveSite(false)}>Take website down</button></>
              : <><button className="btn primary" disabled={busy || !w.about.trim()} onClick={() => saveSite(true)}>Publish website</button><button className="btn" disabled={busy} onClick={() => saveSite(false)}>Save without publishing</button></>}
          </div>
        </div>
      </Card>
      <Card title="News on the website" actions={<button className="btn sm primary" onClick={() => setPost({ title: "", body: "", published: true })}>Add news</button>}>
        {data.posts.length === 0 ? <Empty>No news yet. Add sports days, open days, results and term dates.</Empty> : (
          <table><tbody>{data.posts.map((p: Json) => (
            <tr key={p.id}>
              <td><strong>{p.title}</strong><div className="muted small">{date(p.created_at)}{!p.published && " · hidden"}</div></td>
              <td className="num" style={{ whiteSpace: "nowrap" }}>
                <button className="btn sm" onClick={() => setPost(p)}>Edit</button>{" "}
                <button className="btn sm ghost" disabled={busy} onClick={() => confirm(`Delete “${p.title}”?`) && run(async () => { await api(`/site/posts/${p.id}`, { method: "DELETE" }); reload(); }, "News deleted")}>Delete</button>
              </td>
            </tr>))}</tbody></table>
        )}
      </Card>
      {post && (
        <Modal title={post.id ? "Edit news" : "Add news"} onClose={() => setPost(null)}
          footer={<><button className="btn" onClick={() => setPost(null)}>Cancel</button><button className="btn primary" disabled={busy || post.title.trim().length < 2 || post.body.trim().length < 2} onClick={savePost}>{post.id ? "Save news" : "Add news"}</button></>}>
          <div className="form">
            <Field label="Title"><input value={post.title} maxLength={200} onChange={(e) => setPost({ ...post, title: e.target.value })} /></Field>
            <Field label="Story"><textarea rows={8} value={post.body} maxLength={8000} onChange={(e) => setPost({ ...post, body: e.target.value })} /></Field>
            <label className="row" style={{ gap: 8 }}><input type="checkbox" checked={post.published} onChange={(e) => setPost({ ...post, published: e.target.checked })} /> Show on the website</label>
          </div>
        </Modal>
      )}
    </div>
  );
}
