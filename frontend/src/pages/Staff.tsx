import { useState } from "react";
import { api, Json } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Page, Stat, Status, Tabs, useAction, useApi, useForm } from "../components/ui";
import { date, kes, toCents } from "../format";

const BLANK = { full_name: "", phone: "", staff_no: "", employer: "bom", job_title: "", department: "", id_number: "", kra_pin: "", nssf_no: "", shif_no: "", tsc_no: "",
  pay_method: "bank", bank_name: "", bank_branch: "", bank_account: "", mpesa_phone: "", basic: "", contract_type: "permanent", contract_start: "", contract_end: "" };

export default function Staff() {
  const { me } = useAuth();
  const [tab, setTab] = useState<"staff" | "leave">("staff");
  const canEdit = ["director", "principal", "bursar"].includes(me!.active.role);
  return (
    <Page title="Staff & leave" sub="TSC and BOM staff records, contracts, statutory numbers and leave">
      <Tabs value={tab} onChange={setTab} tabs={[["staff", "Staff records"], ["leave", "Leave requests"]]} />
      {tab === "staff" && <StaffList canEdit={canEdit} />}
      {tab === "leave" && <LeaveAdmin />}
    </Page>
  );
}

function StaffList({ canEdit }: { canEdit: boolean }) {
  const { data, reload } = useApi("/hr/staff?include_inactive=true");
  const [edit, setEdit] = useState<Json | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  if (!data) return <Loading />;
  const active = data.filter((s: Json) => s.is_active);
  const expiring = active.filter((s: Json) => s.contract_expiring);
  return (
    <div className="stack">
      <div className="grid g4">
        <Stat k="Active staff" v={active.length} />
        <Stat k="TSC" v={active.filter((s: Json) => s.employer === "tsc").length} s="paid by TSC" />
        <Stat k="School payroll" v={active.filter((s: Json) => s.employer !== "tsc").length} s={canEdit ? kes(active.filter((s: Json) => s.employer !== "tsc").reduce((a: number, s: Json) => a + (s.basic_salary_cents || 0), 0)) + " basic / month" : undefined} />
        <Stat k="Contracts ending in 60 days" v={expiring.length} tone={expiring.length ? "warn" : undefined} />
      </div>
      <Card pad={false} title="Staff" actions={canEdit && <button className="btn primary sm" onClick={() => setEdit({ ...BLANK })}>Add staff</button>}>
        {data.length === 0 ? <Empty>No staff records yet. Add your teachers, cooks, drivers and guards.</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Name</th><th>Title</th><th>Employer</th><th>Contract</th>{canEdit && <th className="num">Basic</th>}<th>KRA PIN</th><th></th></tr></thead>
            <tbody>{data.map((s: Json) => (
              <tr key={s.id} style={{ opacity: s.is_active ? 1 : 0.5 }}>
                <td><strong>{s.full_name}</strong><div className="muted small">{s.staff_no} {s.phone}</div></td>
                <td>{s.job_title || "—"}</td>
                <td><Status s={s.employer} /></td>
                <td>{s.contract_type}{s.contract_end && <div className={`small ${s.contract_expiring ? "owe" : "muted"}`}>ends {date(s.contract_end)}</div>}</td>
                {canEdit && <td className="num">{s.employer === "tsc" ? <span className="muted">TSC</span> : kes(s.basic_salary_cents)}</td>}
                <td>{s.kra_pin || (canEdit && <Badge tone="amber">missing</Badge>)}</td>
                <td>{canEdit && <button className="btn sm" onClick={() => setOpen(s.id)}>Open</button>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>
      {edit && <StaffForm initial={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); reload(); }} />}
      {open && <StaffDetail id={open} onClose={() => { setOpen(null); reload(); }} onEdit={(s) => { setOpen(null); setEdit(s); }} />}
    </div>
  );
}

function StaffForm({ initial, onClose, onSaved }: { initial: Json; onClose: () => void; onSaved: () => void }) {
  const { f, bind } = useForm({ ...BLANK, ...initial, basic: initial.basic_salary_cents ? String(initial.basic_salary_cents / 100) : initial.basic || "" });
  const { busy, run } = useAction();
  const save = () => {
    const body: Json = {};
    for (const k of Object.keys(BLANK)) if (k !== "basic") body[k] = f[k] === "" ? null : f[k];
    body.basic_salary_cents = toCents(f.basic || 0);
    run(() => (initial.id ? api(`/hr/staff/${initial.id}`, { method: "PATCH", body }) : api("/hr/staff", { body })), "Saved").then((r) => r && onSaved());
  };
  return (
    <Modal title={initial.id ? `Edit ${initial.full_name}` : "Add staff member"} onClose={onClose} wide
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !f.full_name} onClick={save}>Save</button></>}>
      <div className="form cols">
        <Field label="Full name"><input {...bind("full_name")} /></Field>
        <Field label="Phone" hint="Links to their login if they have one"><input {...bind("phone")} /></Field>
        <Field label="Staff number"><input {...bind("staff_no")} /></Field>
        <Field label="Employer"><select {...bind("employer")}><option value="bom">BOM / school</option><option value="private">Private school</option><option value="tsc">TSC (paid by TSC)</option></select></Field>
        <Field label="Job title"><input {...bind("job_title")} /></Field>
        <Field label="Department"><input {...bind("department")} /></Field>
        <Field label="ID number"><input {...bind("id_number")} /></Field>
        <Field label="KRA PIN" hint="e.g. A012345678B"><input {...bind("kra_pin")} /></Field>
        <Field label="NSSF number"><input {...bind("nssf_no")} /></Field>
        <Field label="SHIF number"><input {...bind("shif_no")} /></Field>
        {f.employer === "tsc" && <Field label="TSC number"><input {...bind("tsc_no")} /></Field>}
        {f.employer !== "tsc" && <Field label="Basic salary per month (KES)"><input inputMode="decimal" {...bind("basic")} /></Field>}
        <Field label="Contract"><select {...bind("contract_type")}><option>permanent</option><option>contract</option><option>casual</option><option>intern</option></select></Field>
        <Field label="Contract start"><input type="date" {...bind("contract_start")} /></Field>
        <Field label="Contract end"><input type="date" {...bind("contract_end")} /></Field>
        <Field label="Paid by"><select {...bind("pay_method")}><option value="bank">Bank</option><option value="mpesa">M-Pesa</option><option value="cash">Cash</option></select></Field>
        {f.pay_method === "bank" && <><Field label="Bank"><input {...bind("bank_name")} /></Field><Field label="Branch"><input {...bind("bank_branch")} /></Field><Field label="Account number"><input {...bind("bank_account")} /></Field></>}
        {f.pay_method === "mpesa" && <Field label="M-Pesa number"><input {...bind("mpesa_phone")} /></Field>}
      </div>
    </Modal>
  );
}

function StaffDetail({ id, onClose, onEdit }: { id: number; onClose: () => void; onEdit: (s: Json) => void }) {
  const { data: s, reload } = useApi(`/hr/staff/${id}`);
  const { f, bind, reset } = useForm({ kind: "earning", name: "", amount: "", taxable: true });
  const { busy, run } = useAction();
  if (!s) return null;
  const items = s.pay_items.filter((i: Json) => i.is_active);
  return (
    <Modal title={s.full_name} onClose={onClose} wide footer={<>
      {s.is_active ? <button className="btn danger" onClick={() => run(() => api(`/hr/staff/${id}`, { method: "PATCH", body: { is_active: false } }), "Marked as left").then(onClose)}>Mark as left</button>
        : <button className="btn" onClick={() => run(() => api(`/hr/staff/${id}`, { method: "PATCH", body: { is_active: true } }), "Reactivated").then(reload)}>Reactivate</button>}
      <button className="btn primary" onClick={() => onEdit(s)}>Edit details</button></>}>
      <div className="stack">
        <div className="muted">{s.job_title} · {s.employer.toUpperCase()} · {s.contract_type} · KRA {s.kra_pin || "—"} · NSSF {s.nssf_no || "—"}</div>
        {s.employer !== "tsc" && (
          <Card title={`Monthly pay · basic ${kes(s.basic_salary_cents)}`}>
            {items.length === 0 ? <div className="muted small">No allowances or deductions.</div> : (
              <table><tbody>{items.map((i: Json) => (
                <tr key={i.id}><td>{i.kind === "earning" ? "+" : "−"} {i.name}{i.kind === "earning" && !i.taxable && <span className="muted small"> (non-taxable)</span>}</td><td className="num">{kes(i.amount_cents)}</td>
                  <td><button className="btn sm ghost" onClick={() => run(() => api(`/hr/pay-items/${i.id}`, { method: "DELETE" })).then(reload)}>Remove</button></td></tr>
              ))}</tbody></table>
            )}
            <div className="form cols" style={{ marginTop: 10 }}>
              <Field label="Type"><select {...bind("kind")}><option value="earning">Allowance</option><option value="deduction">Deduction (SACCO, advance…)</option></select></Field>
              <Field label="Name"><input {...bind("name")} placeholder="House allowance" /></Field>
              <Field label="Amount per month (KES)"><input {...bind("amount")} /></Field>
              {f.kind === "earning" && <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={f.taxable} {...{ onChange: bind("taxable").onChange }} /> Taxable</label>}
              <div style={{ alignSelf: "end" }}><button className="btn" disabled={busy || !f.name || !f.amount} onClick={() => run(() => api(`/hr/staff/${id}/pay-items`, { body: { kind: f.kind, name: f.name, amount_cents: toCents(f.amount), taxable: f.taxable } }), "Added").then(() => { reset(); reload(); })}>Add</button></div>
            </div>
          </Card>
        )}
        <Card title={`Leave ${new Date().getFullYear()}`} pad={false}>
          <table><thead><tr><th>Type</th><th className="num">Entitled</th><th className="num">Taken</th><th className="num">Left</th></tr></thead>
            <tbody>{s.leave.map((l: Json) => <tr key={l.leave_type_id}><td>{l.name}</td><td className="num">{l.entitled}</td><td className="num">{l.used}</td><td className="num">{l.remaining}</td></tr>)}</tbody></table>
        </Card>
      </div>
    </Modal>
  );
}

function LeaveAdmin() {
  const { me } = useAuth();
  const [status, setStatus] = useState("pending");
  const { data, reload } = useApi(`/hr/leave${status ? `?status=${status}` : ""}`);
  const { data: staff } = useApi("/hr/staff");
  const { data: types } = useApi("/hr/leave-types");
  const { f, bind, reset } = useForm({ staff_id: "", leave_type_id: "", start_date: "", end_date: "", reason: "" });
  const { busy, run } = useAction();
  const approver = ["director", "principal", "deputy"].includes(me!.active.role);
  return (
    <div className="stack">
      {["director", "principal", "bursar"].includes(me!.active.role) && (
        <Card title="Record leave for a staff member">
          <div className="form cols">
            <Field label="Staff"><select {...bind("staff_id")}><option value="">Choose…</option>{staff?.map((s: Json) => <option key={s.id} value={s.id}>{s.full_name}</option>)}</select></Field>
            <Field label="Type"><select {...bind("leave_type_id")}><option value="">Choose…</option>{types?.map((t: Json) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
            <Field label="From"><input type="date" {...bind("start_date")} /></Field>
            <Field label="To"><input type="date" {...bind("end_date")} /></Field>
            <Field label="Reason"><input {...bind("reason")} /></Field>
            <div style={{ alignSelf: "end" }}><button className="btn primary" disabled={busy || !f.staff_id || !f.leave_type_id || !f.start_date || !f.end_date}
              onClick={() => run(() => api("/hr/leave", { body: { ...f, staff_id: Number(f.staff_id), leave_type_id: Number(f.leave_type_id) } }), (r) => `${r.days} working day(s) requested`).then((r) => { if (r) { reset(); reload(); } })}>Add</button></div>
          </div>
        </Card>
      )}
      <Card pad={false} title="Requests" actions={<select value={status} onChange={(e) => setStatus(e.target.value)}><option value="pending">Pending</option><option value="approved">Approved</option><option value="">All</option></select>}>
        {!data ? <Loading /> : data.length === 0 ? <Empty>No {status} leave requests.</Empty> : (
          <table><thead><tr><th>Staff</th><th>Type</th><th>Dates</th><th className="num">Days</th><th>Reason</th><th>Status</th><th></th></tr></thead>
            <tbody>{data.map((r: Json) => (
              <tr key={r.id}><td>{r.staff}</td><td>{r.leave_type}</td><td>{date(r.start_date)} – {date(r.end_date)}</td><td className="num">{r.days}</td><td className="muted">{r.reason}</td><td><Status s={r.status} /></td>
                <td className="row">{approver && r.status === "pending" && <>
                  <button className="btn sm primary" onClick={() => run(() => api(`/hr/leave/${r.id}/decide`, { body: { decision: "approved" } }), "Approved").then(reload)}>Approve</button>
                  <button className="btn sm" onClick={() => run(() => api(`/hr/leave/${r.id}/decide`, { body: { decision: "rejected" } }), "Rejected").then(reload)}>Reject</button></>}</td></tr>
            ))}</tbody></table>
        )}
      </Card>
      {!approver && <Alert tone="info">The head teacher or deputy approves leave.</Alert>}
    </div>
  );
}
