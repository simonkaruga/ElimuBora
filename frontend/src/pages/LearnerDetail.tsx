import { LeavingCertificate, LearnerPhoto } from "../components/Documents";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, Json } from "../api";
import { can, FINANCE, has, useAuth } from "../auth";
import LearnerForm from "../components/LearnerForm";
import { ReceivePayment, StkPush } from "../components/PaymentForms";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Money, Page, Stat, Status, Tabs, useAction, useApi } from "../components/ui";
import { date, kes, label, toCents } from "../format";
import { useLookups } from "../lookups";

export default function LearnerDetail() {
  const { id } = useParams();
  const { me } = useAuth();
  const { data: l, error, reload } = useApi(`/learners/${id}`);
  const { data: st, reload: reloadSt } = useApi(has(me, "fees") ? `/learners/${id}/statement` : null);
  const [tab, setTab] = useState<"statement" | "profile" | "fees" | "attendance">(has(me, "fees") ? "statement" : "profile");
  const [modal, setModal] = useState<string | null>(null);
  if (!l) return <Loading error={error} />;
  const fees = has(me, "fees");
  const fin = can(me, ...FINANCE) && fees;
  const refresh = () => { reload(); reloadSt(); };
  const primary = l.guardians.find((g: Json) => g.is_primary) || l.guardians[0];
  return (
    <Page title={l.full_name} sub={<>{l.admission_no} · {l.grade || "No grade"} {l.stream || ""} {l.pathway && `· ${l.pathway}`} · <Status s={l.status} /></>}
      actions={<>
        <button className="btn" onClick={() => setModal("edit")}>Edit</button>
        {l.status !== "active" && can(me, "director", "principal", "deputy") && <button className="btn" onClick={() => setModal("leaving")}>Leaving certificate</button>}
        {fin && <button className="btn" onClick={() => setModal("stk")}>M-Pesa prompt</button>}
        {fin && <button className="btn primary" onClick={() => setModal("pay")}>Receive payment</button>}
      </>}>
      {modal === "leaving" && <LeavingCertificate learnerId={l.id} onClose={() => setModal(null)} />}
      <div className="grid g4">
        {fees && <><Stat k="Balance" v={l.balance_cents < 0 ? `${kes(-l.balance_cents)} CR` : kes(l.balance_cents)} tone={l.balance_cents > 0 ? "bad" : "good"} />
        <Stat k="Billed (all time)" v={kes(st?.invoiced_cents)} />
        <Stat k="Paid (all time)" v={kes(st?.paid_cents)} /></>}
        <Stat k="Primary contact" v={<span style={{ fontSize: 16 }}>{primary?.full_name || "None"}</span>} s={primary ? `${primary.phone}${primary.has_app_login ? " · uses the app" : ""}` : "Add a guardian so receipts reach the parent"} />
      </div>
      <Tabs value={tab} onChange={setTab} tabs={fees ? [["statement", "Fee statement"], ["profile", "Profile & guardians"], ["fees", "Fee options"], ["attendance", "Attendance"]] : [["profile", "Profile & guardians"], ["attendance", "Attendance"]]} />
      {tab === "statement" && <Statement st={st} fin={fin} learner={l} onChange={refresh} setModal={setModal} />}
      {tab === "profile" && <Profile l={l} onChange={refresh} canPhoto={can(me, "director", "principal", "bursar", "deputy", "staff")} />}
      {tab === "fees" && <FeeOptions l={l} fin={fin} onChange={refresh} />}
      {tab === "attendance" && <AttendanceHistory id={l.id} />}
      {modal === "edit" && <LearnerForm learner={l} onClose={() => setModal(null)} onSaved={() => { setModal(null); refresh(); }} />}
      {modal === "pay" && <ReceivePayment learner={l} onClose={() => setModal(null)} onDone={refresh} />}
      {modal === "stk" && <StkPush learner={l} defaultPhone={primary?.phone || ""} onClose={() => setModal(null)} onDone={refresh} />}
      {modal === "plan" && <PlanModal l={l} onClose={() => setModal(null)} onDone={refresh} />}
      {modal === "refund" && <RefundModal l={l} onClose={() => setModal(null)} onDone={refresh} />}
    </Page>
  );
}

function Statement({ st, fin, learner, onChange, setModal }: { st: Json; fin: boolean; learner: Json; onChange: () => void; setModal: (m: string) => void }) {
  const { run } = useAction();
  if (!st) return <Loading />;
  const voidIt = (e: Json) => {
    const reason = prompt(`Why are you voiding ${e.ref}? (required, kept in the audit log)`);
    if (!reason) return;
    run(() => api(`/finance/${e.type === "invoice" ? "invoices" : "payments"}/${e.id}/void`, { body: { reason } }), "Voided").then(onChange);
  };
  return (
    <div className="stack">
      <Card title="Statement" pad={false} actions={<>
        {fin && <button className="btn sm" onClick={() => setModal("plan")}>Payment plan</button>}
        {fin && learner.balance_cents < 0 && <button className="btn sm" onClick={() => setModal("refund")}>Refund credit</button>}
        <button className="btn sm" onClick={() => window.print()}>Print</button>
      </>}>
        <div className="print-only" style={{ padding: 16 }}><h2>{st.school}</h2><p>Fee statement for {st.learner.full_name} ({st.learner.admission_no}) — {new Date().toLocaleDateString()}</p></div>
        {st.entries.length === 0 ? <Empty>No invoices or payments yet.</Empty> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Date</th><th>Ref</th><th>Description</th><th className="num">Billed</th><th className="num">Paid</th><th className="num">Balance</th><th className="no-print"></th></tr></thead>
              <tbody>
                {st.entries.map((e: Json) => (
                  <tr key={`${e.type}${e.id}`} style={e.status === "voided" || e.status === "void" ? { opacity: 0.5, textDecoration: "line-through" } : undefined}>
                    <td>{date(e.date)}</td>
                    <td>{e.type === "invoice" ? <>{e.ref}{e.etims_no && <div className="muted small">KRA {e.etims_no}</div>}</> : <Link to={`/receipts/${e.id}`}>{e.ref}</Link>}</td>
                    <td>{e.description} {e.status === "voided" && <Badge tone="red">void: {e.void_reason}</Badge>} {e.type === "refund" && <Badge tone="blue">refund</Badge>}</td>
                    <td className="num">{e.debit_cents ? kes(e.debit_cents) : ""}</td>
                    <td className="num">{e.credit_cents ? kes(e.credit_cents) : ""}</td>
                    <td className="num"><Money cents={e.balance_cents} owe /></td>
                    <td className="no-print">{fin && !["voided", "void"].includes(e.status) && e.type !== "refund" && <button className="btn sm ghost danger" onClick={() => voidIt(e)}>Void</button>}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot><tr><td colSpan={5}>Balance</td><td className="num"><Money cents={st.balance_cents} owe /></td><td className="no-print" /></tr></tfoot>
            </table>
          </div>
        )}
      </Card>
      {st.by_vote_head.length > 0 && (
        <Card title="By vote head" pad={false}>
          <table>
            <thead><tr><th>Vote head</th><th className="num">Billed</th><th className="num">Paid</th><th className="num">Outstanding</th></tr></thead>
            <tbody>{st.by_vote_head.map((v: Json) => (
              <tr key={v.vote_head}><td>{v.vote_head}</td><td className="num">{kes(v.billed_cents)}</td><td className="num">{kes(v.paid_cents)}</td><td className="num">{kes(v.billed_cents - v.paid_cents)}</td></tr>
            ))}</tbody>
          </table>
        </Card>
      )}
    </div>
  );
}

function Profile({ l, onChange, canPhoto }: { l: Json; onChange: () => void; canPhoto: boolean }) {
  const [adding, setAdding] = useState(false);
  const [g, setG] = useState({ full_name: "", phone: "", relationship: "", is_primary: false });
  const { busy, run } = useAction();
  return (
    <div className="grid g2">
      <Card title="Details">
        <div style={{ marginBottom: 14 }}><LearnerPhoto learnerId={l.id} has={l.has_photo} canEdit={canPhoto} onChange={onChange} /></div>
        <dl className="grid g2" style={{ margin: 0, rowGap: 10 }}>
          {[["Gender", l.gender === "F" ? "Female" : l.gender === "M" ? "Male" : "—"], ["Date of birth", date(l.dob)], ["UPI", l.upi || "—"],
            ["Birth certificate", l.birth_cert_no || "—"], ["Assessment no.", l.assessment_no || "—"], ["Admitted", date(l.admitted_on)],
            ["Boarder", l.is_boarder ? "Yes" : "No"], ["Counts for capitation", l.is_capitation_eligible ? "Yes" : "No"], ["Medical notes", l.medical_hidden ? "Seen by leaders, teachers and the nurse only" : l.medical_notes || "—"]].map(([k, v]) => (
            <div key={k}><dt className="muted small">{k}</dt><dd style={{ margin: 0 }}>{v}</dd></div>
          ))}
        </dl>
        {l.siblings.length > 0 && (
          <div style={{ marginTop: 16 }}><h3>Siblings</h3>
            {l.siblings.map((s: Json) => <div key={s.id}><Link to={`/learners/${s.id}`}>{s.name}</Link> <span className="muted">· {s.admission_no} · {s.grade}</span></div>)}
          </div>
        )}
      </Card>
      <Card title="Guardians" actions={<button className="btn sm" onClick={() => setAdding(true)}>Add</button>}>
        <div className="stack tight">
          {l.guardians.length === 0 && <Alert tone="warn">No guardian on file. Receipts and reminders cannot reach anyone.</Alert>}
          {l.guardians.map((x: Json) => (
            <div key={x.id} className="spread">
              <div><strong>{x.full_name}</strong> {x.is_primary && <Badge tone="green">primary</Badge>} {x.has_app_login && <Badge tone="blue">app</Badge>}
                <div className="muted small">{x.relationship || "Guardian"} · {x.phone}{x.email ? ` · ${x.email}` : ""}</div></div>
              <button className="btn sm ghost danger" onClick={() => confirm(`Unlink ${x.full_name}?`) && run(() => api(`/learners/${l.id}/guardians/${x.id}`, { method: "DELETE" })).then(onChange)}>Remove</button>
            </div>
          ))}
        </div>
      </Card>
      {adding && (
        <Modal title="Add guardian" onClose={() => setAdding(false)} footer={<button className="btn primary" disabled={busy || !g.phone || !g.full_name} onClick={() => run(() => api(`/learners/${l.id}/guardians`, { body: g }), "Guardian added").then((r) => { if (r) { setAdding(false); onChange(); } })}>Save</button>}>
          <div className="form">
            <Field label="Full name"><input value={g.full_name} onChange={(e) => setG({ ...g, full_name: e.target.value })} /></Field>
            <Field label="Phone"><input value={g.phone} onChange={(e) => setG({ ...g, phone: e.target.value })} /></Field>
            <Field label="Relationship"><input value={g.relationship} onChange={(e) => setG({ ...g, relationship: e.target.value })} /></Field>
            <label className="check"><input type="checkbox" checked={g.is_primary} onChange={(e) => setG({ ...g, is_primary: e.target.checked })} /> Primary contact (gets receipts and reminders)</label>
          </div>
        </Modal>
      )}
    </div>
  );
}

function FeeOptions({ l, fin, onChange }: { l: Json; fin: boolean; onChange: () => void }) {
  const lk = useLookups();
  const { busy, run } = useAction();
  const [opt, setOpt] = useState<number[]>(l.optional_vote_heads);
  const [d, setD] = useState({ name: "Sibling discount", kind: "percent", value: "", vote_head_id: "" });
  if (!lk) return <Loading />;
  const optional = lk.voteHeads.filter((v) => v.is_optional);
  return (
    <div className="grid g2">
      <Card title="Optional services" actions={fin && <button className="btn sm primary" disabled={busy} onClick={() => run(() => api(`/learners/${l.id}/optional-items`, { method: "PUT", body: { vote_head_ids: opt } }), "Saved").then(onChange)}>Save</button>}>
        <p className="muted small" style={{ marginTop: 0 }}>Ticked services are added to this learner's invoice each term.</p>
        {optional.map((v) => (
          <label key={v.id} className="check" style={{ marginBottom: 6 }}>
            <input type="checkbox" disabled={!fin} checked={opt.includes(v.id)} onChange={() => setOpt(opt.includes(v.id) ? opt.filter((x) => x !== v.id) : [...opt, v.id])} /> {v.name}
          </label>
        ))}
      </Card>
      <Card title="Discounts and scholarships">
        <div className="stack tight">
          {l.discounts.filter((x: Json) => x.is_active).map((x: Json) => (
            <div key={x.id} className="spread"><span>{x.name}: <strong>{x.percent ? `${x.percent}%` : kes(x.amount_cents)}</strong> {x.term_id ? "(one term)" : "(every term)"}</span>
              {fin && <button className="btn sm ghost danger" onClick={() => run(() => api(`/learners/${l.id}/discounts/${x.id}`, { method: "DELETE" })).then(onChange)}>Remove</button>}</div>
          ))}
          {fin && (
            <div className="form cols" style={{ marginTop: 8 }}>
              <Field label="Name"><input value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} /></Field>
              <Field label="Type"><select value={d.kind} onChange={(e) => setD({ ...d, kind: e.target.value })}><option value="percent">Percentage</option><option value="amount">Fixed amount (KES)</option></select></Field>
              <Field label={d.kind === "percent" ? "Percent" : "Amount (KES)"}><input inputMode="decimal" value={d.value} onChange={(e) => setD({ ...d, value: e.target.value })} /></Field>
              <Field label="Applies to"><select value={d.vote_head_id} onChange={(e) => setD({ ...d, vote_head_id: e.target.value })}><option value="">Whole invoice</option>{lk.voteHeads.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></Field>
              <button className="btn" disabled={busy || !d.value} onClick={() => run(() => api(`/learners/${l.id}/discounts`, { body: {
                name: d.name, percent: d.kind === "percent" ? Number(d.value) : null, amount_cents: d.kind === "amount" ? toCents(d.value) : null,
                vote_head_id: d.vote_head_id ? Number(d.vote_head_id) : null } }), "Discount added — applies to the next invoices").then(onChange)}>Add discount</button>
            </div>
          )}
        </div>
      </Card>
    </div>
  );
}

function AttendanceHistory({ id }: { id: number }) {
  const { data } = useApi(`/attendance/learner/${id}`);
  if (!data) return <Loading />;
  const absent = data.filter((r: Json) => r.status === "absent").length;
  return (
    <Card title={`Last ${data.length} days marked · ${absent} absent`} pad={false}>
      {data.length === 0 ? <Empty>No attendance marked yet.</Empty> : (
        <table><thead><tr><th>Day</th><th>Status</th><th>Note</th></tr></thead>
          <tbody>{data.map((r: Json) => <tr key={r.day}><td>{date(r.day)}</td><td><Status s={r.status} /></td><td>{r.note}</td></tr>)}</tbody></table>
      )}
    </Card>
  );
}

function PlanModal({ l, onClose, onDone }: { l: Json; onClose: () => void; onDone: () => void }) {
  const [rows, setRows] = useState([{ due_on: "", amount: "" }, { due_on: "", amount: "" }]);
  const [notes, setNotes] = useState("");
  const { busy, run } = useAction();
  const total = rows.reduce((s, r) => s + toCents(r.amount), 0);
  return (
    <Modal title={`Payment plan for ${l.full_name}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !rows.every((r) => r.due_on && toCents(r.amount))} onClick={() => run(() => api("/finance/plans", { body: { learner_id: l.id, notes, instalments: rows.map((r) => ({ due_on: r.due_on, amount_cents: toCents(r.amount) })) } }), "Plan saved").then((r) => { if (r) { onDone(); onClose(); } })}>Save plan</button>
    </>}>
      <div className="stack">
        <p className="muted" style={{ margin: 0 }}>Balance: {kes(l.balance_cents)}. While the family keeps up with the plan, the learner shows as cleared.</p>
        {rows.map((r, i) => (
          <div className="form cols" key={i}>
            <Field label={`Instalment ${i + 1} due`}><input type="date" value={r.due_on} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, due_on: e.target.value } : x)))} /></Field>
            <Field label="Amount (KES)"><input inputMode="decimal" value={r.amount} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, amount: e.target.value } : x)))} /></Field>
          </div>
        ))}
        <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setRows([...rows, { due_on: "", amount: "" }])}>+ Instalment</button>
        <Field label="Notes"><input value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
        <div className="muted">Plan total: <strong>{kes(total)}</strong></div>
      </div>
    </Modal>
  );
}

function RefundModal({ l, onClose, onDone }: { l: Json; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ amount: String(-l.balance_cents / 100), method: "mpesa", reference: "", reason: "" });
  const { busy, run } = useAction();
  return (
    <Modal title="Refund credit" onClose={onClose} footer={<button className="btn primary" disabled={busy || !f.reason} onClick={() => run(() => api("/finance/refunds", { body: { learner_id: l.id, amount_cents: toCents(f.amount), method: f.method, reference: f.reference || null, reason: f.reason } }), "Refund recorded").then((r) => { if (r) { onDone(); onClose(); } })}>Record refund</button>}>
      <div className="form">
        <Field label="Amount (KES)"><input value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
        <Field label="Paid out by"><select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>{["mpesa", "bank", "eft", "cash", "cheque"].map((m) => <option key={m} value={m}>{label(m)}</option>)}</select></Field>
        <Field label="Reference"><input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
        <Field label="Reason"><input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
      </div>
    </Modal>
  );
}
