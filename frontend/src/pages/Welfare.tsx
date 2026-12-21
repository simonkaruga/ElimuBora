import { useState } from "react";
import { Link } from "react-router-dom";
import { api, Json } from "../api";
import { can, duty, useAuth } from "../auth";
import { LearnerPicker } from "../components/PaymentForms";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Page, Tabs, useAction, useApi } from "../components/ui";
import { date } from "../format";

type Tab = "conduct" | "clinic" | "exeat" | "visitors";
const when = (s: string | null) => (s ? new Date(s).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");
const CATEGORIES = ["Lateness", "Uniform", "Noise making", "Fighting", "Bullying", "Absconding", "Exam irregularity", "Drugs or alcohol", "Damage to property", "Disrespect", "Other"];
const MERITS = ["Leadership", "Academic improvement", "Helping others", "Sports", "Clubs & societies", "Cleanliness", "Honesty", "Other"];
const ACTIONS = ["warning", "counselling", "manual_work", "detention", "parent_meeting", "suspension"];
const OUTCOMES: Record<string, string> = { back_to_class: "Back to class", rest: "Resting in sick bay", sent_home: "Sent home", referred: "Referred to hospital" };

export default function Welfare() {
  const { me } = useAuth();
  // privacy: discipline is for leaders and teachers, the sick bay for leaders and the nurse
  const discipline = can(me, "director", "principal", "deputy", "teacher");
  const health = can(me, "director", "principal", "deputy") || duty(me, "nurse");
  const [tab, setTab] = useState<Tab>(discipline ? "conduct" : health ? "clinic" : "exeat");
  const tabs: [Tab, string][] = [...(discipline ? [["conduct", "Discipline & merits"]] as [Tab, string][] : []), ...(health ? [["clinic", "Sick bay"]] as [Tab, string][] : []), ["exeat", "Exeat & gate"], ["visitors", "Visitors"]];
  return (
    <Page title="Welfare" sub="Discipline and merits, the sick bay, leave-out passes checked at the gate, and the visitors' book">
      <Tabs value={tab} onChange={setTab} tabs={tabs} />
      {tab === "conduct" && <Conduct />}
      {tab === "clinic" && <Clinic />}
      {tab === "exeat" && <Exeats />}
      {tab === "visitors" && <Visitors />}
    </Page>
  );
}

function Conduct() {
  const { me } = useAuth();
  const [kind, setKind] = useState("");
  const { data, error, reload } = useApi(`/welfare/conduct?days=120${kind ? `&kind=${kind}` : ""}`);
  const { data: sum, reload: reloadSum } = useApi("/welfare/conduct/summary?days=120");
  const [adding, setAdding] = useState<string | null>(null);
  const { run } = useAction();
  const writer = can(me, "director", "principal", "deputy", "teacher");
  const done = () => { setAdding(null); reload(); reloadSum(); };
  return (
    <div className="stack">
      {sum && (
        <div className="grid g4">
          <Card><div className="muted small">Incidents (120 days)</div><div style={{ fontSize: 24, fontWeight: 700 }}>{sum.incidents}</div></Card>
          <Card><div className="muted small">Still open</div><div style={{ fontSize: 24, fontWeight: 700 }}>{sum.open}</div></Card>
          <Card><div className="muted small">Merits</div><div style={{ fontSize: 24, fontWeight: 700 }}>{sum.merits}</div></Card>
          <Card><div className="muted small">Most common</div><div style={{ fontWeight: 600 }}>{sum.categories[0]?.category || "—"}</div></Card>
        </div>
      )}
      {sum?.repeat.length > 0 && <Alert tone="warn">Three or more incidents: {sum.repeat.map((r: Json) => <Link key={r.learner_id} to={`/learners/${r.learner_id}`} style={{ marginRight: 8 }}>{r.name} ({r.incidents})</Link>)} Consider guidance and counselling or a parent meeting.</Alert>}
      <Card pad={false} title="Records" actions={<>
        <select value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All</option><option value="incident">Incidents</option><option value="merit">Merits</option></select>
        {writer && <><button className="btn sm" onClick={() => setAdding("merit")}>Add merit</button><button className="btn primary sm" onClick={() => setAdding("incident")}>Record incident</button></>}
      </>}>
        {!data ? <Loading error={error} /> : data.length === 0 ? <Empty>Nothing recorded in the last 120 days.</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Date</th><th>Learner</th><th>What</th><th>Action</th><th className="num">Points</th><th></th></tr></thead>
            <tbody>{data.map((r: Json) => (
              <tr key={r.id}>
                <td>{date(r.happened_on)}</td>
                <td><Link to={`/learners/${r.learner_id}`}>{r.name}</Link><div className="muted small">{r.class}</div></td>
                <td>{r.kind === "merit" ? <Badge tone="green">merit</Badge> : <Badge tone={r.severity === "serious" ? "red" : r.severity === "major" ? "amber" : undefined}>{r.severity}</Badge>} {r.category}<div className="muted small">{r.description}</div></td>
                <td>{r.action ? r.action.replace("_", " ") : "—"}{r.action_until && <div className="muted small">until {date(r.action_until)}</div>}{r.parent_notified && <div className="muted small">parent told</div>}</td>
                <td className="num">{r.points > 0 ? `+${r.points}` : r.points}</td>
                <td className="num">{r.status === "open" && writer && <button className="btn sm" onClick={() => run(() => api(`/welfare/conduct/${r.id}/close`, { method: "POST" }), "Closed").then(done)}>Close</button>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      {adding && <ConductForm kind={adding} principal={can(me, "director", "principal")} onClose={() => setAdding(null)} onDone={done} />}
    </div>
  );
}

function ConductForm({ kind, principal, onClose, onDone }: { kind: string; principal: boolean; onClose: () => void; onDone: () => void }) {
  const [l, setL] = useState<Json | null>(null);
  const merit = kind === "merit";
  const [f, setF] = useState<Json>({ category: merit ? MERITS[0] : CATEGORIES[0], severity: "minor", points: merit ? 2 : 1, description: "", action: "", action_until: "", notify: merit });
  const { busy, run } = useAction();
  const save = () => run(() => api("/welfare/conduct", { body: { ...f, kind, learner_id: l!.id, points: Number(f.points), action: f.action || null, action_until: f.action_until || null } }), "Saved").then((r) => r && onDone());
  return (
    <Modal title={merit ? "Add a merit" : "Record an incident"} onClose={onClose} footer={<button className="btn primary" disabled={busy || !l || f.description.trim().length < 3} onClick={save}>Save</button>}>
      <div className="form">
        <Field label="Learner"><LearnerPicker value={l} onChange={setL} autoFocus /></Field>
        <div className="form cols">
          <Field label="Category"><select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>{(merit ? MERITS : CATEGORIES).map((c) => <option key={c}>{c}</option>)}</select></Field>
          {!merit && <Field label="How serious"><select value={f.severity} onChange={(e) => setF({ ...f, severity: e.target.value })}><option value="minor">Minor</option><option value="major">Major</option><option value="serious">Serious</option></select></Field>}
          <Field label={merit ? "Points earned" : "Points lost"}><input type="number" min={0} max={100} value={f.points} onChange={(e) => setF({ ...f, points: e.target.value })} /></Field>
        </div>
        <Field label="What happened"><textarea value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
        {!merit && (
          <div className="form cols">
            <Field label="Action taken"><select value={f.action} onChange={(e) => setF({ ...f, action: e.target.value })}><option value="">None yet</option>{ACTIONS.filter((a) => a !== "suspension" || principal).map((a) => <option key={a} value={a}>{a.replace("_", " ")}</option>)}</select></Field>
            {f.action && <Field label="Until (optional)"><input type="date" value={f.action_until} onChange={(e) => setF({ ...f, action_until: e.target.value })} /></Field>}
          </div>
        )}
        <label className="row"><input type="checkbox" checked={f.notify} onChange={(e) => setF({ ...f, notify: e.target.checked })} /> Send the parent an SMS</label>
        {!principal && !merit && <p className="muted small" style={{ margin: 0 }}>Only the principal or director can suspend. A suspension must follow the Basic Education Act and the school's rules, with the parent informed.</p>}
      </div>
    </Modal>
  );
}

function Clinic() {
  const { data, error, reload } = useApi("/welfare/clinic?days=30");
  const [adding, setAdding] = useState(false);
  return (
    <div className="stack">
      {data?.clusters.length > 0 && <Alert tone="error">Possible outbreak: {data.clusters.map((c: Json) => `${c.learners} learners with ${c.complaint}`).join("; ")} in two days. Inform the principal and the county public health office.</Alert>}
      <Card pad={false} title="Sick bay visits · last 30 days" actions={<button className="btn primary sm" onClick={() => setAdding(true)}>Record a visit</button>}>
        {!data ? <Loading error={error} /> : data.visits.length === 0 ? <Empty>No visits recorded.</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Seen</th><th>Learner</th><th>Complaint</th><th>Treatment</th><th>Outcome</th></tr></thead>
            <tbody>{data.visits.map((v: Json) => (
              <tr key={v.id}>
                <td>{when(v.seen_at)}</td>
                <td>{v.name} <span className="muted small">{v.admission_no}</span>{v.medical_notes && <div className="small owe">{v.medical_notes}</div>}</td>
                <td>{v.complaint}{v.temperature && <div className="muted small">{v.temperature}°C</div>}</td>
                <td>{v.treatment || "—"}{v.medication && <div className="muted small">{v.medication}</div>}</td>
                <td><Badge tone={v.outcome === "referred" ? "red" : v.outcome === "sent_home" ? "amber" : undefined}>{OUTCOMES[v.outcome]}</Badge>{v.parent_notified && <div className="muted small">parent told</div>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      <p className="muted small">Health records are sensitive personal data: only the nurse and the school's leaders can see this page. Parents' SMS say the child was seen and what happens next, not the complaint.</p>
      {adding && <VisitForm onClose={() => setAdding(false)} onDone={() => { setAdding(false); reload(); }} />}
    </div>
  );
}

function VisitForm({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [l, setL] = useState<Json | null>(null);
  const [f, setF] = useState<Json>({ complaint: "", temperature: "", treatment: "", medication: "", outcome: "back_to_class", notify: true });
  const { busy, run } = useAction();
  const must = ["sent_home", "referred"].includes(f.outcome);
  const save = () => run(() => api("/welfare/clinic", { body: { ...f, learner_id: l!.id, temperature: f.temperature ? Number(f.temperature) : null, treatment: f.treatment || null, medication: f.medication || null } }), "Saved").then((r) => r && onDone());
  return (
    <Modal title="Sick bay visit" onClose={onClose} footer={<button className="btn primary" disabled={busy || !l || f.complaint.trim().length < 2} onClick={save}>Save</button>}>
      <div className="form">
        <Field label="Learner"><LearnerPicker value={l} onChange={setL} autoFocus /></Field>
        {l?.medical_notes && <Alert tone="warn">Health notes: {l.medical_notes}</Alert>}
        <div className="form cols">
          <Field label="Complaint"><input value={f.complaint} maxLength={300} onChange={(e) => setF({ ...f, complaint: e.target.value })} /></Field>
          <Field label="Temperature °C"><input type="number" step="0.1" min={30} max={45} value={f.temperature} onChange={(e) => setF({ ...f, temperature: e.target.value })} /></Field>
        </div>
        <Field label="Treatment given"><textarea value={f.treatment} onChange={(e) => setF({ ...f, treatment: e.target.value })} /></Field>
        <div className="form cols">
          <Field label="Medication"><input value={f.medication} maxLength={300} onChange={(e) => setF({ ...f, medication: e.target.value })} /></Field>
          <Field label="Outcome"><select value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value })}>{Object.entries(OUTCOMES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
        </div>
        <label className="row"><input type="checkbox" checked={must || f.notify} disabled={must} onChange={(e) => setF({ ...f, notify: e.target.checked })} /> Send the parent an SMS{must && " (always, when the child leaves or goes to hospital)"}</label>
      </div>
    </Modal>
  );
}

function Exeats() {
  const { me } = useAuth();
  const [code, setCode] = useState("");
  const [found, setFound] = useState<Json | null>(null);
  const [adding, setAdding] = useState(false);
  const { data, error, reload } = useApi("/welfare/exeats?status=active");
  const { busy, run } = useAction();
  const approver = can(me, "director", "principal", "deputy", "teacher");
  const mark = (e: Json, action: string) => run(() => api(`/welfare/exeats/${e.id}/gate`, { body: { action } }), action === "out" ? "Signed out; the parent was told" : action === "returned" ? "Signed back in; the parent was told" : "Cancelled").then((r) => { if (r) { setFound(found ? r : null); reload(); } });
  const look = () => run(() => api(`/welfare/gate/${encodeURIComponent(code.trim())}`)).then((r) => setFound(r || null));
  return (
    <div className="stack">
      <Card title="At the gate">
        <form className="row" onSubmit={(e) => { e.preventDefault(); look(); }}>
          <input placeholder="Gate pass code, e.g. K7M2QX" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} style={{ fontSize: 18, letterSpacing: 2, maxWidth: 260 }} />
          <button className="btn primary" disabled={busy || code.trim().length < 4}>Check</button>
        </form>
        {found && (
          <div className="stack tight" style={{ marginTop: 12 }}>
            <Alert tone={found.status === "approved" ? "ok" : found.status === "out" ? "info" : "warn"}><strong>{found.name}</strong> ({found.admission_no}, {found.class}) · {found.reason} · leaves {when(found.leaves_at)}, back by {when(found.due_back_at)}{found.collected_by && ` · collected by ${found.collected_by}${found.collector_id_no ? `, ID ${found.collector_id_no}` : ""}`} · <strong>{found.status}</strong></Alert>
            <div className="row">{found.status === "approved" && <button className="btn primary" disabled={busy} onClick={() => mark(found, "out")}>Let out</button>}{found.status === "out" && <button className="btn primary" disabled={busy} onClick={() => mark(found, "returned")}>Back in school</button>}</div>
          </div>
        )}
      </Card>
      <Card pad={false} title="Open passes" actions={approver && <button className="btn primary sm" onClick={() => setAdding(true)}>New exeat</button>}>
        {!data ? <Loading error={error} /> : data.length === 0 ? <Empty>No learner is out or due out.</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Code</th><th>Learner</th><th>Reason</th><th>Leaves</th><th>Back by</th><th>Status</th><th></th></tr></thead>
            <tbody>{data.map((e: Json) => (
              <tr key={e.id}>
                <td><code>{e.code}</code></td><td>{e.name}<div className="muted small">{e.class}</div></td><td>{e.reason}</td><td>{when(e.leaves_at)}</td><td>{when(e.due_back_at)}</td>
                <td>{e.late ? <Badge tone="red">overdue</Badge> : <Badge tone={e.status === "out" ? "blue" : undefined}>{e.status}</Badge>}</td>
                <td className="num">{e.status === "approved" && <><button className="btn sm" disabled={busy} onClick={() => mark(e, "out")}>Out</button> <button className="btn sm ghost" disabled={busy} onClick={() => mark(e, "cancelled")}>Cancel</button></>}{e.status === "out" && <button className="btn sm" disabled={busy} onClick={() => mark(e, "returned")}>Back</button>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      {adding && <ExeatForm onClose={() => setAdding(false)} onDone={() => { setAdding(false); reload(); }} />}
    </div>
  );
}

function ExeatForm({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [l, setL] = useState<Json | null>(null);
  const local = (d: Date) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const [f, setF] = useState<Json>({ reason: "", leaves_at: local(new Date()), due_back_at: local(new Date(Date.now() + 8 * 3600e3)), collected_by: "", collector_phone: "", collector_id_no: "" });
  const { busy, run } = useAction();
  const save = () => run(() => api("/welfare/exeats", { body: { ...f, learner_id: l!.id, leaves_at: new Date(f.leaves_at).toISOString(), due_back_at: new Date(f.due_back_at).toISOString(), collected_by: f.collected_by || null, collector_phone: f.collector_phone || null, collector_id_no: f.collector_id_no || null } }), (r) => `Gate pass ${r.code} sent to the parent`).then((r) => r && onDone());
  return (
    <Modal title="New exeat (leave-out pass)" onClose={onClose} footer={<button className="btn primary" disabled={busy || !l || f.reason.trim().length < 3} onClick={save}>Approve and send pass</button>}>
      <div className="form">
        <Field label="Learner"><LearnerPicker value={l} onChange={setL} autoFocus /></Field>
        <Field label="Reason"><input value={f.reason} maxLength={300} placeholder="Medical appointment, family function…" onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
        <div className="form cols">
          <Field label="Leaves"><input type="datetime-local" value={f.leaves_at} onChange={(e) => setF({ ...f, leaves_at: e.target.value })} /></Field>
          <Field label="Back by"><input type="datetime-local" value={f.due_back_at} onChange={(e) => setF({ ...f, due_back_at: e.target.value })} /></Field>
          <Field label="Collected by (optional)"><input value={f.collected_by} onChange={(e) => setF({ ...f, collected_by: e.target.value })} /></Field>
          <Field label="Their ID number"><input value={f.collector_id_no} onChange={(e) => setF({ ...f, collector_id_no: e.target.value })} /></Field>
        </div>
        <p className="muted small" style={{ margin: 0 }}>The parent gets the gate pass code by SMS, and another SMS when the child goes out and comes back.</p>
      </div>
    </Modal>
  );
}

function Visitors() {
  const [inside, setInside] = useState(true);
  const { data, error, reload } = useApi(`/welfare/visitors${inside ? "?inside=true" : ""}`);
  const [f, setF] = useState<Json>({ name: "", phone: "", id_no: "", purpose: "", to_see: "", vehicle_reg: "" });
  const { busy, run } = useAction();
  const add = () => run(() => api("/welfare/visitors", { body: Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v || null])) }), "Signed in").then((r) => { if (r) { setF({ name: "", phone: "", id_no: "", purpose: "", to_see: "", vehicle_reg: "" }); reload(); } });
  return (
    <div className="grid g2">
      <Card title="Sign a visitor in">
        <form className="form" onSubmit={(e) => { e.preventDefault(); add(); }}>
          <div className="form cols">
            <Field label="Name"><input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
            <Field label="ID number"><input value={f.id_no} onChange={(e) => setF({ ...f, id_no: e.target.value })} /></Field>
            <Field label="Phone"><input inputMode="tel" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
            <Field label="Vehicle"><input value={f.vehicle_reg} placeholder="KCA 123A" onChange={(e) => setF({ ...f, vehicle_reg: e.target.value })} /></Field>
          </div>
          <Field label="Purpose"><input required value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} /></Field>
          <Field label="To see"><input value={f.to_see} placeholder="Bursar, a learner, the principal…" onChange={(e) => setF({ ...f, to_see: e.target.value })} /></Field>
          <button className="btn primary" disabled={busy || f.name.trim().length < 2 || f.purpose.trim().length < 2}>Sign in</button>
        </form>
      </Card>
      <Card pad={false} title={inside ? "Inside now" : "Today"} actions={<button className="btn sm" onClick={() => setInside(!inside)}>{inside ? "Show all today" : "Show inside now"}</button>}>
        {!data ? <Loading error={error} /> : data.length === 0 ? <Empty>{inside ? "No visitors inside." : "No visitors today."}</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Visitor</th><th>Purpose</th><th>In</th><th></th></tr></thead>
            <tbody>{data.map((v: Json) => (
              <tr key={v.id}><td>{v.name}<div className="muted small">{[v.id_no, v.phone, v.vehicle_reg].filter(Boolean).join(" · ")}</div></td><td>{v.purpose}{v.to_see && <div className="muted small">to see {v.to_see}</div>}</td><td>{when(v.in_at)}{v.out_at && <div className="muted small">out {when(v.out_at)}</div>}</td>
                <td className="num">{!v.out_at && <button className="btn sm" disabled={busy} onClick={() => run(() => api(`/welfare/visitors/${v.id}/out`, { method: "POST" }), "Signed out").then(reload)}>Sign out</button>}</td></tr>))}</tbody>
          </table></div>
        )}
      </Card>
    </div>
  );
}
