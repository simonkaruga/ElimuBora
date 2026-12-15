import { useState } from "react";
import { Link } from "react-router-dom";
import { api, Json } from "../api";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Page, Stat, Status, Tabs, useAction, useApi } from "../components/ui";
import { date, kes, toCents } from "../format";
import { useLookups } from "../lookups";

const AGE_LABELS: Record<string, string> = { current: "Not yet due", "1_30": "1–30 days", "31_90": "31–90 days", "91_365": "91–365 days", over_365: "Over a year" };

export default function Arrears() {
  const [tab, setTab] = useState<"ageing" | "clearance" | "plans" | "pledges">("ageing");
  return (
    <Page title="Arrears" sub="Who owes, for how long, and what is being done about it">
      <Tabs value={tab} onChange={setTab} tabs={[["ageing", "Ageing & reminders"], ["clearance", "Clearance list"], ["plans", "Payment plans"], ["pledges", "Pledges"]]} />
      {tab === "ageing" && <Ageing />}
      {tab === "clearance" && <Clearance />}
      {tab === "plans" && <Plans />}
      {tab === "pledges" && <Pledges />}
    </Page>
  );
}

function Ageing() {
  const lk = useLookups();
  const [grade, setGrade] = useState("");
  const [min, setMin] = useState("1");
  const [selected, setSelected] = useState<number[]>([]);
  const [remind, setRemind] = useState(false);
  const q = new URLSearchParams({ min_balance_cents: String(toCents(min)) });
  if (grade) q.set("grade_id", grade);
  const { data, error } = useApi(`/finance/arrears?${q}`);
  if (!data) return <Loading error={error} />;
  const toggle = (id: number) => setSelected(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  return (
    <div className="stack">
      <div className="grid g4">
        <Stat k="Total owed" v={kes(data.total_cents)} s={`${data.count} learners`} tone="bad" />
        <Stat k="Not yet due" v={kes(data.ageing_totals.current)} />
        <Stat k="Overdue under 90 days" v={kes(data.ageing_totals["1_30"] + data.ageing_totals["31_90"])} tone="warn" />
        <Stat k="Older than 90 days" v={kes(data.ageing_totals["91_365"] + data.ageing_totals.over_365)} tone="bad" s="Hardest to collect" />
      </div>
      <div className="spread">
        <div className="toolbar">
          <select value={grade} onChange={(e) => setGrade(e.target.value)}><option value="">All grades</option>{lk?.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>
          <label className="row small">Owing at least KES <input style={{ width: 100 }} value={min} onChange={(e) => setMin(e.target.value)} /></label>
        </div>
        <button className="btn primary" onClick={() => setRemind(true)} disabled={data.count === 0}>Send SMS reminders{selected.length ? ` (${selected.length})` : ` (all ${data.count})`}</button>
      </div>
      <Card pad={false}>
        {data.items.length === 0 ? <Empty>No arrears.</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th><input type="checkbox" checked={selected.length === data.items.length} onChange={(e) => setSelected(e.target.checked ? data.items.map((r: Json) => r.learner_id) : [])} /></th><th>Learner</th><th>Grade</th>
              {Object.values(AGE_LABELS).map((l) => <th key={l} className="num">{l}</th>)}<th className="num">Total</th><th>Plan</th></tr></thead>
            <tbody>{data.items.map((r: Json) => (
              <tr key={r.learner_id}>
                <td><input type="checkbox" checked={selected.includes(r.learner_id)} onChange={() => toggle(r.learner_id)} /></td>
                <td><Link to={`/learners/${r.learner_id}`}>{r.name}</Link> <span className="muted small">{r.admission_no}</span></td>
                <td>{r.grade} {r.stream}</td>
                {Object.keys(AGE_LABELS).map((k) => <td key={k} className="num">{r.ageing[k] ? kes(r.ageing[k]) : ""}</td>)}
                <td className="num"><strong>{kes(r.balance_cents)}</strong></td>
                <td>{r.plan ? <Badge tone={r.plan.on_track ? "green" : "red"}>{r.plan.on_track ? "on track" : "behind"}</Badge> : ""}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>
      {remind && <ReminderModal grade={grade} min={toCents(min)} ids={selected} onClose={() => setRemind(false)} />}
    </div>
  );
}

function ReminderModal({ grade, min, ids, onClose }: { grade: string; min: number; ids: number[]; onClose: () => void }) {
  const { data: school } = useApi("/setup/school");
  const [template, setTemplate] = useState<string | null>(null);
  const [preview, setPreview] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const t = template ?? school?.settings?.reminder_template ?? "";
  const body = (dry_run: boolean) => ({ grade_id: grade ? Number(grade) : null, min_balance_cents: Math.max(min, 1), learner_ids: ids.length ? ids : null, template: t, dry_run });
  return (
    <Modal title="Send fee reminders" onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn" disabled={busy} onClick={() => run(async () => setPreview(await api("/finance/reminders", { body: body(true) })))}>Preview cost</button>
      <button className="btn primary" disabled={busy || !preview} onClick={() => run(() => api("/finance/reminders", { body: body(false) }), (r: Json) => `${r.messages} reminders sent (${kes(r.cost_cents)})`).then((r) => r && onClose())}>Send</button>
    </>}>
      <div className="stack">
        <Field label="Message" hint="Placeholders: {learner} {adm} {balance} {school} {paybill}"><textarea value={t} onChange={(e) => { setTemplate(e.target.value); setPreview(null); }} /></Field>
        {preview && <Alert tone="info">{preview.messages} SMS to the parents of {preview.learners} learners, costing about <strong>{kes(preview.cost_cents)}</strong>.<br />Example: “{preview.preview[0]?.text}”</Alert>}
      </div>
    </Modal>
  );
}

function Clearance() {
  const lk = useLookups();
  const [grade, setGrade] = useState("");
  const [threshold, setThreshold] = useState("0");
  const q = new URLSearchParams({ threshold_cents: String(toCents(threshold)) });
  if (grade) q.set("grade_id", grade);
  const { data } = useApi(`/finance/clearance?${q}`);
  if (!data) return <Loading />;
  const cleared = data.filter((r: Json) => r.cleared).length;
  return (
    <div className="stack">
      <div className="toolbar no-print">
        <select value={grade} onChange={(e) => setGrade(e.target.value)}><option value="">All grades</option>{lk?.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>
        <label className="row small">Allow balances up to KES <input style={{ width: 100 }} value={threshold} onChange={(e) => setThreshold(e.target.value)} /></label>
        <button className="btn" onClick={() => window.print()}>Print gate list</button>
      </div>
      <Alert tone="info">{cleared} of {data.length} learners cleared. Learners on a payment plan that is on track count as cleared.</Alert>
      <Card pad={false}><div className="table-wrap"><table>
        <thead><tr><th>Adm no.</th><th>Learner</th><th>Grade</th><th className="num">Balance</th><th>Status</th><th>Reason</th></tr></thead>
        <tbody>{data.map((r: Json) => (
          <tr key={r.learner_id}><td>{r.admission_no}</td><td>{r.name}</td><td>{r.grade}</td><td className="num">{kes(r.balance_cents)}</td>
            <td>{r.cleared ? <Badge tone="green">cleared</Badge> : <Badge tone="red">not cleared</Badge>}</td><td className="muted">{r.reason}</td></tr>
        ))}</tbody>
      </table></div></Card>
    </div>
  );
}

function Plans() {
  const { data, reload } = useApi("/finance/plans");
  const { run } = useAction();
  if (!data) return <Loading />;
  return (
    <Card pad={false} title="Payment plans" actions={<span className="muted small">Create a plan from a learner's statement</span>}>
      {data.length === 0 ? <Empty>No payment plans yet.</Empty> : (
        <table><thead><tr><th>Learner</th><th>Instalments</th><th className="num">Total</th><th>Status</th><th></th></tr></thead>
          <tbody>{data.map((p: Json) => (
            <tr key={p.id}><td><Link to={`/learners/${p.learner_id}`}>{p.learner}</Link> <span className="muted small">{p.admission_no}</span></td>
              <td className="small">{p.instalments.map((i: Json) => `${date(i.due_on)}: ${kes(i.amount_cents)}`).join(" · ")}</td>
              <td className="num">{kes(p.total_cents)}</td><td><Status s={p.status} /></td>
              <td>{p.status === "active" && <button className="btn sm ghost danger" onClick={() => run(() => api(`/finance/plans/${p.id}/cancel`, { method: "POST" })).then(reload)}>Cancel</button>}</td></tr>
          ))}</tbody></table>
      )}
    </Card>
  );
}

function Pledges() {
  const { data, reload } = useApi("/finance/pledges");
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState<Json>({ learner_id: "", amount: "", due_on: "", pledged_by: "", notes: "" });
  const [search, setSearch] = useState<Json[]>([]);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <Card pad={false} title="Pledges" actions={<button className="btn sm primary" onClick={() => setAdding(true)}>Record pledge</button>}>
      {data.length === 0 ? <Empty>No pledges recorded.</Empty> : (
        <table><thead><tr><th>Learner</th><th>Pledged by</th><th>Due</th><th className="num">Pledged</th><th className="num">Paid since</th><th>Status</th></tr></thead>
          <tbody>{data.map((p: Json) => (
            <tr key={p.id}><td><Link to={`/learners/${p.learner_id}`}>{p.learner}</Link></td><td>{p.pledged_by}</td><td>{date(p.due_on)}</td>
              <td className="num">{kes(p.amount_cents)}</td><td className="num">{kes(p.fulfilled_cents)}</td><td><Status s={p.status} /></td></tr>
          ))}</tbody></table>
      )}
      {adding && (
        <Modal title="Record a pledge" onClose={() => setAdding(false)} footer={<button className="btn primary" disabled={busy || !f.learner_id || !f.amount || !f.due_on} onClick={() => run(() => api("/finance/pledges", { body: { learner_id: Number(f.learner_id), amount_cents: toCents(f.amount), due_on: f.due_on, pledged_by: f.pledged_by || null, notes: f.notes || null } }), "Pledge saved").then((r) => { if (r) { setAdding(false); reload(); } })}>Save</button>}>
          <div className="form">
            <Field label="Learner (search)"><input onChange={async (e) => setSearch(e.target.value.length > 1 ? (await api(`/learners?q=${encodeURIComponent(e.target.value)}&limit=6`)).items : [])} /></Field>
            {search.map((l) => <label key={l.id} className="check"><input type="radio" name="pl" onChange={() => setF({ ...f, learner_id: l.id })} /> {l.full_name} · {l.admission_no}</label>)}
            <Field label="Amount (KES)"><input value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
            <Field label="Will pay by"><input type="date" value={f.due_on} onChange={(e) => setF({ ...f, due_on: e.target.value })} /></Field>
            <Field label="Pledged by"><input value={f.pledged_by} onChange={(e) => setF({ ...f, pledged_by: e.target.value })} /></Field>
          </div>
        </Modal>
      )}
    </Card>
  );
}
