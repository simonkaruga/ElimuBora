import { useState } from "react";
import { Link } from "react-router-dom";
import { api, Json } from "../api";
import { can, useAuth } from "../auth";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Page, Tabs, useAction, useApi } from "../components/ui";
import { date } from "../format";
import { useLookups } from "../lookups";

const TONE: Record<string, "green" | "amber" | "red" | "blue" | undefined> = { submitted: "amber", reviewing: "blue", offered: "blue", accepted: "green", admitted: "green", declined: "red" };
type Tab = "open" | "admitted" | "declined" | "settings";

export default function Admissions() {
  const { me } = useAuth();
  const [tab, setTab] = useState<Tab>("open");
  const admin = can(me, "director", "principal");
  return (
    <Page title="Admissions" sub="Applications from your online form and the office, through offer to admission">
      <Tabs value={tab} onChange={setTab} tabs={[["open", "Open applications"], ["admitted", "Admitted"], ["declined", "Declined & withdrawn"], ["settings", "Online form"]]} />
      {tab === "settings" ? <FormSettings admin={admin} /> : <List status={tab} />}
    </Page>
  );
}

function List({ status }: { status: string }) {
  const [search, setSearch] = useState("");
  const [openId, setOpen] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);
  const q = new URLSearchParams({ ...(status !== "declined" && { status }), ...(search && { search }) });
  const { data, error, reload } = useApi(`/admissions?${q}`);
  const open = openId ? data?.applications.find((a: Json) => a.id === openId) : null;
  const rows = data?.applications.filter((a: Json) => status !== "declined" || ["declined", "withdrawn"].includes(a.status));
  return (
    <>
      <Card pad={false} title={data ? `${rows.length} application${rows.length === 1 ? "" : "s"}` : "Applications"}
        actions={<><input placeholder="Name, reference or phone" value={search} onChange={(e) => setSearch(e.target.value)} style={{ width: 220 }} />{status === "open" && <button className="btn primary sm" onClick={() => setAdding(true)}>Add at the office</button>}</>}>
        {!data ? <Loading error={error} /> : rows.length === 0 ? <Empty>No applications here.{status === "open" && " Open the online form (Online form tab) and share its link, or add one taken at the office."}</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Reference</th><th>Applicant</th><th>For</th><th>Parent</th><th>Received</th><th>Status</th></tr></thead>
            <tbody>{rows.map((a: Json) => (
              <tr key={a.id} className="clickable" onClick={() => setOpen(a.id)}>
                <td><strong>{a.ref}</strong>{a.source === "office" && <div className="muted small">office</div>}</td>
                <td>{a.name}<div className="muted small">{a.previous_school || ""}</div></td>
                <td>{a.grade}{a.pathway && <div className="muted small">{a.pathway}</div>}</td>
                <td>{a.guardian_name}<div className="muted small">{a.guardian_phone}</div></td>
                <td>{date(a.created_at)}</td>
                <td><Badge tone={TONE[a.status]}>{a.status}</Badge>{a.learner_id && <div><Link className="small" to={`/learners/${a.learner_id}`} onClick={(e) => e.stopPropagation()}>Open learner</Link></div>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      {open && <Review key={`${open.id}-${open.status}`} a={open} onClose={() => setOpen(null)} onDone={() => { setOpen(null); reload(); }} />}
      {adding && <OfficeForm onClose={() => setAdding(false)} onDone={() => { setAdding(false); reload(); }} />}
    </>
  );
}

function Review({ a, onClose, onDone }: { a: Json; onClose: () => void; onDone: () => void }) {
  const lk = useLookups();
  const [note, setNote] = useState(a.staff_note || "");
  const [interview, setInterview] = useState("");
  const [adm, setAdm] = useState({ admission_no: "", stream_id: "" });
  const { busy, run } = useAction();
  const decide = (status: string) => run(() => api(`/admissions/${a.id}/decide`, { body: { status, staff_note: note, interview_on: interview ? new Date(interview).toISOString() : null } }), (r) => `Marked ${status}${r.sms ? "; the parent was sent an SMS" : ""}`).then((r) => r && onDone());
  const admit = () => run(() => api(`/admissions/${a.id}/admit`, { body: { admission_no: adm.admission_no || null, stream_id: adm.stream_id ? Number(adm.stream_id) : null } }), (r) => `Admitted as ${r.admission_no}`).then((r) => r && onDone());
  const streams = lk?.grades.find((g) => g.id === a.grade_id)?.streams || [];
  const can = (s: string) => ({ submitted: ["reviewing", "offered", "declined"], reviewing: ["offered", "declined"], offered: ["accepted", "declined", "withdrawn"], accepted: ["withdrawn"], declined: ["reviewing"], withdrawn: ["reviewing"] } as Record<string, string[]>)[a.status]?.includes(s);
  const row = (k: string, v: Json) => v ? <div><span className="muted">{k}:</span> {String(v)}</div> : null;
  return (
    <Modal wide title={`${a.ref} · ${a.name}`} onClose={onClose}>
      <div className="stack">
        <div className="grid g2 small">
          <div className="stack tight">
            {row("Applying for", `${a.grade || "—"} ${a.intake_year}`)}{row("Pathway", a.pathway)}{row("Gender", a.gender === "F" ? "Girl" : a.gender === "M" ? "Boy" : "")}{row("Date of birth", a.dob && date(a.dob))}
            {row("Previous school", a.previous_school)}{row("Assessment number", a.assessment_no)}{row("UPI", a.upi)}{row("Birth certificate", a.birth_cert_no)}{row("Boarding", a.is_boarder ? "Yes" : "")}
          </div>
          <div className="stack tight">
            {row("Parent or guardian", `${a.guardian_name}${a.guardian_relationship ? ` (${a.guardian_relationship})` : ""}`)}{row("Phone", a.guardian_phone)}{row("Email", a.guardian_email)}
            {row("Health notes", a.medical_notes)}{row("Parent's note", a.note)}{row("Interview", a.interview_on && new Date(a.interview_on).toLocaleString())}
          </div>
        </div>
        {a.status !== "admitted" && (
          <>
            <Field label="Office note (not shown to the parent)"><textarea value={note} onChange={(e) => setNote(e.target.value)} /></Field>
            {can("reviewing") && <Field label="Interview date and time (optional, sent by SMS)"><input type="datetime-local" value={interview} onChange={(e) => setInterview(e.target.value)} /></Field>}
            <div className="toolbar">
              {can("reviewing") && <button className="btn" disabled={busy} onClick={() => decide("reviewing")}>Review{interview && " and invite"}</button>}
              {can("offered") && <button className="btn primary" disabled={busy} onClick={() => decide("offered")}>Offer a place</button>}
              {can("accepted") && <button className="btn" disabled={busy} onClick={() => decide("accepted")}>Parent accepted</button>}
              {can("declined") && <button className="btn ghost" disabled={busy} onClick={() => decide("declined")}>Decline</button>}
              {can("withdrawn") && <button className="btn ghost" disabled={busy} onClick={() => decide("withdrawn")}>Withdrawn</button>}
            </div>
          </>
        )}
        {["offered", "accepted"].includes(a.status) && (
          <Card title="Admit">
            <div className="form cols">
              <Field label="Admission number" hint="Leave empty for the next number"><input value={adm.admission_no} onChange={(e) => setAdm({ ...adm, admission_no: e.target.value })} /></Field>
              <Field label="Stream"><select value={adm.stream_id} onChange={(e) => setAdm({ ...adm, stream_id: e.target.value })}><option value="">Later</option>{streams.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
            </div>
            <button className="btn primary" style={{ marginTop: 12 }} disabled={busy} onClick={admit}>Admit {a.first_name}</button>
            <p className="muted small">Creates the learner with the parent as primary guardian. Invoices follow the grade's fee structure the next time you generate them.</p>
          </Card>
        )}
      </div>
    </Modal>
  );
}

export function ApplicationFields({ f, set, grades, pathways }: { f: Json; set: (k: string, v: Json) => void; grades: { id: number; name: string; senior?: boolean; level?: string }[]; pathways: string[] }) {
  const g = grades.find((x) => x.id === Number(f.grade_id));
  const senior = g && (g.senior || g.level === "senior");
  const inp = (k: string, label: string, props: Json = {}) => <Field label={label}><input value={f[k] || ""} onChange={(e) => set(k, e.target.value)} {...props} /></Field>;
  return (
    <div className="stack">
      <h3 style={{ margin: 0 }}>The learner</h3>
      <div className="form cols">
        {inp("first_name", "First name", { required: true, maxLength: 80 })}{inp("middle_name", "Middle name", { maxLength: 80 })}{inp("last_name", "Surname", { required: true, maxLength: 80 })}
        <Field label="Gender"><select value={f.gender || ""} onChange={(e) => set("gender", e.target.value || null)}><option value="">—</option><option value="F">Girl</option><option value="M">Boy</option></select></Field>
        {inp("dob", "Date of birth", { type: "date" })}
        <Field label="Applying for"><select required value={f.grade_id || ""} onChange={(e) => set("grade_id", Number(e.target.value))}><option value="">Choose…</option>{grades.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
        {senior && <Field label="Pathway"><select value={f.pathway || ""} onChange={(e) => set("pathway", e.target.value || null)}><option value="">Not decided</option>{pathways.map((p) => <option key={p}>{p}</option>)}</select></Field>}
        {inp("previous_school", "Previous school", { maxLength: 200 })}{inp("assessment_no", "KNEC assessment number", { maxLength: 30 })}{inp("upi", "UPI (NEMIS/KEMIS)", { maxLength: 20 })}{inp("birth_cert_no", "Birth certificate number", { maxLength: 30 })}
        <Field label="Boarding"><select value={f.is_boarder ? "1" : ""} onChange={(e) => set("is_boarder", !!e.target.value)}><option value="">Day scholar</option><option value="1">Boarder</option></select></Field>
      </div>
      <Field label="Health needs or allergies the school should know"><textarea value={f.medical_notes || ""} maxLength={2000} onChange={(e) => set("medical_notes", e.target.value)} /></Field>
      <h3 style={{ margin: 0 }}>Parent or guardian</h3>
      <div className="form cols">
        {inp("guardian_name", "Full name", { required: true, maxLength: 200 })}{inp("guardian_phone", "Phone (M-Pesa number)", { required: true, inputMode: "tel", placeholder: "07…" })}
        {inp("guardian_relationship", "Relationship", { placeholder: "Mother, father, guardian…", maxLength: 40 })}{inp("guardian_email", "Email (optional)", { type: "email", maxLength: 200 })}
      </div>
      <Field label="Anything else (optional)"><textarea value={f.note || ""} maxLength={2000} onChange={(e) => set("note", e.target.value)} /></Field>
    </div>
  );
}

export const cleanApplication = (f: Json) => Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v === "" ? null : v]));

function OfficeForm({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const lk = useLookups();
  const { data: rules } = useApi("/senior/rules");
  const [f, setF] = useState<Json>({});
  const { busy, run } = useAction();
  if (!lk) return null;
  const ok = f.first_name && f.last_name && f.grade_id && f.guardian_name && f.guardian_phone;
  return (
    <Modal wide title="Application taken at the office" onClose={onClose} footer={<button className="btn primary" disabled={busy || !ok} onClick={() => run(() => api("/admissions", { body: cleanApplication(f) }), (r) => `Saved as ${r.ref}`).then((r) => r && onDone())}>Save application</button>}>
      <ApplicationFields f={f} set={(k, v) => setF({ ...f, [k]: v })} grades={lk.grades} pathways={rules?.pathways || []} />
    </Modal>
  );
}

function FormSettings({ admin }: { admin: boolean }) {
  const lk = useLookups();
  const { data, reload } = useApi("/admissions/settings");
  const [f, setF] = useState<Json | null>(null);
  const { busy, run } = useAction();
  if (!data || !lk) return <Loading />;
  const v = f || data;
  const link = `${location.origin}/apply/${data.slug}`;
  const toggle = (id: number) => setF({ ...v, grade_ids: v.grade_ids.includes(id) ? v.grade_ids.filter((x: number) => x !== id) : [...v.grade_ids, id] });
  return (
    <div className="grid g2">
      <Card title="Online application form" actions={admin && <button className="btn primary sm" disabled={busy || !f} onClick={() => run(() => api("/admissions/settings", { method: "PUT", body: { open: v.open, grade_ids: v.grade_ids, intake_year: v.intake_year ? Number(v.intake_year) : null, message: v.message, adm_prefix: v.adm_prefix } }), "Saved").then(() => { setF(null); reload(); })}>Save</button>}>
        <div className="form">
          <label className="row"><input type="checkbox" checked={v.open} disabled={!admin} onChange={(e) => setF({ ...v, open: e.target.checked })} /> Taking applications online</label>
          <Field label="Grades open for applications" hint="None ticked: every grade">
            <div className="row wrap">{lk.grades.map((g) => <label key={g.id} className="row small"><input type="checkbox" disabled={!admin} checked={v.grade_ids.includes(g.id)} onChange={() => toggle(g.id)} />{g.name}</label>)}</div>
          </Field>
          <div className="form cols">
            <Field label="Intake year" hint="Empty: next year from September"><input type="number" value={v.intake_year || ""} disabled={!admin} onChange={(e) => setF({ ...v, intake_year: e.target.value })} /></Field>
            <Field label="Admission number prefix" hint="e.g. S gives S0001, S0002…"><input value={v.adm_prefix} disabled={!admin} maxLength={10} onChange={(e) => setF({ ...v, adm_prefix: e.target.value })} /></Field>
          </div>
          <Field label="Message on the form" hint="Fees, documents to bring, deadlines"><textarea value={v.message} disabled={!admin} maxLength={1000} onChange={(e) => setF({ ...v, message: e.target.value })} /></Field>
        </div>
      </Card>
      <Card title="Share the form">
        {data.open ? (
          <div className="stack tight">
            <Alert tone="ok">Parents can apply at this link. Put it on your website, WhatsApp groups and posters.</Alert>
            <code style={{ wordBreak: "break-all" }}>{link}</code>
            <div className="row"><button className="btn sm" onClick={() => navigator.clipboard?.writeText(link)}>Copy link</button><a className="btn sm" href={link} target="_blank" rel="noreferrer">Open the form</a></div>
            <p className="muted small">Each application gets a reference sent to the parent by SMS. Parents check progress on the same page with the reference and their phone number.</p>
          </div>
        ) : <Empty>The form is closed. Tick "Taking applications online" and save.</Empty>}
      </Card>
    </div>
  );
}
