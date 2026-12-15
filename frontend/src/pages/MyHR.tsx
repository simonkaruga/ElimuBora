import { useState } from "react";
import { api, Json } from "../api";
import { month, PayslipView } from "../components/Payslip";
import { Alert, Card, Empty, Field, Loading, Modal, Page, Status, useAction, useApi, useForm } from "../components/ui";
import { date, kes } from "../format";

export default function MyHR() {
  const { data, reload } = useApi("/hr/me");
  const { data: types } = useApi("/hr/leave-types");
  const { data: mine, reload: reloadMine } = useApi("/hr/leave?mine=true");
  const { f, bind, reset } = useForm({ leave_type_id: "", start_date: "", end_date: "", reason: "" });
  const { busy, run } = useAction();
  const [slip, setSlip] = useState<Json | null>(null);
  if (!data) return <Loading />;
  if (!data.profile) return <Page title="My HR"><Alert tone="info">No staff record is linked to your account yet. Ask the bursar to add you under Staff &amp; leave using your phone number.</Alert></Page>;
  return (
    <Page title="My HR" sub={`${data.profile.full_name} · ${data.profile.job_title || ""}`}>
      <div className="grid g2">
        <Card title="Leave balance" pad={false}>
          <table><thead><tr><th>Type</th><th className="num">Entitled</th><th className="num">Taken</th><th className="num">Left</th></tr></thead>
            <tbody>{data.profile.leave.map((l: Json) => <tr key={l.leave_type_id}><td>{l.name}</td><td className="num">{l.entitled}</td><td className="num">{l.used}</td><td className="num"><strong>{l.remaining}</strong></td></tr>)}</tbody></table>
        </Card>
        <Card title="Apply for leave">
          <div className="form">
            <Field label="Type"><select {...bind("leave_type_id")}><option value="">Choose…</option>{types?.map((t: Json) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
            <div className="form cols"><Field label="From"><input type="date" {...bind("start_date")} /></Field><Field label="To"><input type="date" {...bind("end_date")} /></Field></div>
            <Field label="Reason"><input {...bind("reason")} /></Field>
            <button className="btn primary" disabled={busy || !f.leave_type_id || !f.start_date || !f.end_date}
              onClick={() => run(() => api("/hr/leave", { body: { ...f, leave_type_id: Number(f.leave_type_id) } }), (r) => `Sent: ${r.days} working day(s)`).then((r) => { if (r) { reset(); reload(); reloadMine(); } })}>Send request</button>
          </div>
        </Card>
      </div>
      <Card title="My leave requests" pad={false}>
        {!mine?.length ? <Empty>None yet.</Empty> : (
          <table><tbody>{mine.map((r: Json) => (
            <tr key={r.id}><td>{r.leave_type}</td><td>{date(r.start_date)} – {date(r.end_date)}</td><td className="num">{r.days} day(s)</td><td><Status s={r.status} /></td>
              <td>{["pending", "approved"].includes(r.status) && <button className="btn sm ghost" onClick={() => run(() => api(`/hr/leave/${r.id}/decide`, { body: { decision: "cancelled" } }), "Cancelled").then(() => { reload(); reloadMine(); })}>Cancel</button>}</td></tr>
          ))}</tbody></table>
        )}
      </Card>
      <Card title="My payslips" pad={false}>
        {!data.payslips.length ? <Empty>No payslips yet. TSC staff get theirs from TSC.</Empty> : (
          <table><tbody>{data.payslips.map((p: Json) => (
            <tr key={p.id}><td>{month(p.period)}</td><td className="num">Gross {kes(p.gross_cents)}</td><td className="num"><strong>Net {kes(p.net_cents)}</strong></td>
              <td><button className="btn sm" onClick={() => api(`/hr/payslips/${p.id}`).then(setSlip)}>View</button></td></tr>
          ))}</tbody></table>
        )}
      </Card>
      {slip && <Modal title="Payslip" onClose={() => setSlip(null)} footer={<button className="btn" onClick={() => window.print()}>Print</button>}><PayslipView p={slip} /></Modal>}
    </Page>
  );
}
