import { useState } from "react";
import { api, download, Json } from "../api";
import { useAuth } from "../auth";
import { month, PayslipView } from "../components/Payslip";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Page, Stat, Status, useAction, useApi } from "../components/ui";
import { date, kes, today } from "../format";

const REMIT: [string, string][] = [["paye", "PAYE (KRA)"], ["nssf", "NSSF"], ["shif", "SHIF (SHA)"], ["ahl", "Housing levy"], ["other", "Other deductions"]];

export default function Payroll() {
  const { data, reload } = useApi("/hr/payroll/runs");
  const [open, setOpen] = useState<number | null>(null);
  const [period, setPeriod] = useState(today().slice(0, 7));
  const [warnings, setWarnings] = useState<string[]>([]);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  if (open) return <RunView id={open} onBack={() => { setOpen(null); reload(); }} />;
  return (
    <Page title="Payroll" sub="Monthly pay with PAYE, NSSF, SHIF and housing levy worked out for you"
      actions={<><input type="month" value={period} onChange={(e) => setPeriod(e.target.value)} />
        <button className="btn primary" disabled={busy} onClick={() => run(() => api("/hr/payroll/runs", { body: { period: `${period}-01` } }), "Payroll prepared").then((r) => { if (r) { setWarnings(r.warnings); setOpen(r.id); } })}>Prepare payroll</button></>}>
      {warnings.length > 0 && <Alert tone="warn">{warnings.join(" · ")}</Alert>}
      <Card pad={false} title="Payroll runs">
        {data.length === 0 ? <Empty>No payroll yet. Add staff with a basic salary, then prepare this month's payroll.</Empty> : (
          <table><thead><tr><th>Month</th><th className="num">Staff</th><th className="num">Gross</th><th className="num">PAYE</th><th className="num">Net pay</th><th>Status</th><th>Statutory paid</th><th></th></tr></thead>
            <tbody>{data.map((r: Json) => (
              <tr key={r.id}><td><strong>{month(r.period)}</strong></td><td className="num">{r.staff_count}</td><td className="num">{kes(r.totals.gross_cents)}</td><td className="num">{kes(r.totals.paye_cents)}</td><td className="num">{kes(r.totals.net_cents)}</td>
                <td><Status s={r.status} /></td><td className="small">{Object.keys(r.remittances).map((k) => k.toUpperCase()).join(", ") || "—"}</td>
                <td><button className="btn sm" onClick={() => setOpen(r.id)}>Open</button></td></tr>
            ))}</tbody></table>
        )}
      </Card>
      <Rates />
    </Page>
  );
}

function RunView({ id, onBack }: { id: number; onBack: () => void }) {
  const { me } = useAuth();
  const { data: r, reload, setData } = useApi(`/hr/payroll/runs/${id}`);
  const [slip, setSlip] = useState<Json | null>(null);
  const [pay, setPay] = useState<string | null>(null);
  const { busy, run } = useAction();
  if (!r) return <Loading />;
  const t = r.totals;
  const isAdmin = ["director", "principal"].includes(me!.active.role);
  const stamp = r.period.slice(0, 7);
  return (
    <Page title={`Payroll · ${month(r.period)}`} sub={<>Rates: {r.rates_label} <Status s={r.status} /></>}
      actions={<>
        <button className="btn" onClick={onBack}>Back</button>
        {r.status === "draft" && <button className="btn" disabled={busy} onClick={() => run(() => api(`/hr/payroll/runs/${id}/recalculate`, { method: "POST" }), "Recalculated").then((x) => x && setData(x))}>Recalculate</button>}
        {r.status === "draft" && <button className="btn danger" disabled={busy} onClick={() => confirm("Delete this draft payroll?") && run(() => api(`/hr/payroll/runs/${id}`, { method: "DELETE" }), "Deleted").then(onBack)}>Delete</button>}
        {r.status === "draft" && isAdmin && <button className="btn primary" disabled={busy} onClick={() => run(() => api(`/hr/payroll/runs/${id}/approve`, { method: "POST" }), "Approved and posted to the books").then(reload)}>Approve</button>}
        {r.status === "approved" && <button className="btn primary" onClick={() => setPay("net")}>Record salaries paid</button>}
      </>}>
      {r.status === "draft" && !isAdmin && <Alert tone="info">Check the figures, then ask the director or head teacher to approve. Approval locks the payroll and posts it to the books.</Alert>}
      {r.status !== "draft" && <MpesaPayouts runId={id} approved={r.status === "approved"} />}
      <div className="grid g4">
        <Stat k="Gross pay" v={kes(t.gross_cents)} s={`${r.staff_count} staff`} />
        <Stat k="Net pay" v={kes(t.net_cents)} />
        <Stat k="Statutory due by the 9th" v={kes(t.paye_cents + t.nssf_cents + t.employer_nssf_cents + t.shif_cents + t.ahl_cents + t.employer_ahl_cents)} s="PAYE, NSSF, SHIF, levy (both shares)" />
        <Stat k="Cost to school" v={kes(t.gross_cents + t.employer_nssf_cents + t.employer_ahl_cents)} />
      </div>
      <Card pad={false} title="Payslips" actions={<>
        {["bank", "mpesa", "paye", "nssf", "shif", "ahl"].map((k) => <button key={k} className="btn sm" onClick={() => download(`/hr/payroll/runs/${id}/export/${k}.csv`, `${k}-${stamp}.csv`)}>{k === "bank" ? "Bank list" : k === "mpesa" ? "M-Pesa bulk upload" : k.toUpperCase()} CSV</button>)}
      </>}>
        <div className="table-wrap"><table>
          <thead><tr><th>Name</th><th className="num">Gross</th><th className="num">NSSF</th><th className="num">SHIF</th><th className="num">Levy</th><th className="num">PAYE</th><th className="num">Other</th><th className="num">Net</th><th></th></tr></thead>
          <tbody>{r.payslips.map((p: Json) => (
            <tr key={p.id}><td><strong>{p.staff}</strong><div className="muted small">{p.job_title} · {p.pay_method}{!p.kra_pin && <span className="owe"> · no KRA PIN</span>}</div></td>
              <td className="num">{kes(p.gross_cents)}</td><td className="num">{kes(p.nssf_cents)}</td><td className="num">{kes(p.shif_cents)}</td><td className="num">{kes(p.ahl_cents)}</td><td className="num">{kes(p.paye_cents)}</td><td className="num">{kes(p.other_deductions_cents)}</td>
              <td className={`num ${p.net_cents < 0 ? "owe" : ""}`}><strong>{kes(p.net_cents)}</strong></td>
              <td><button className="btn sm" onClick={() => api(`/hr/payslips/${p.id}`).then(setSlip)}>Payslip</button></td></tr>
          ))}</tbody>
          <tfoot><tr><td>Total</td><td className="num">{kes(t.gross_cents)}</td><td className="num">{kes(t.nssf_cents)}</td><td className="num">{kes(t.shif_cents)}</td><td className="num">{kes(t.ahl_cents)}</td><td className="num">{kes(t.paye_cents)}</td><td className="num">{kes(t.other_deductions_cents)}</td><td className="num">{kes(t.net_cents)}</td><td></td></tr></tfoot>
        </table></div>
      </Card>
      {r.status !== "draft" && (
        <Card title="Pay the statutory bodies" pad={false}>
          <table><tbody>{REMIT.map(([k, label]) => {
            const amt = { paye: t.paye_cents, nssf: t.nssf_cents + t.employer_nssf_cents, shif: t.shif_cents, ahl: t.ahl_cents + t.employer_ahl_cents, other: t.other_deductions_cents }[k] as number;
            const done = r.remittances[k];
            return (
              <tr key={k}><td>{label}</td><td className="num">{kes(amt)}</td>
                <td>{done ? <span className="badge green">paid {date(done.date)}{done.reference ? ` · ${done.reference}` : ""}</span> : amt > 0 ? <button className="btn sm" onClick={() => setPay(k)}>Record payment</button> : <span className="muted">nothing due</span>}</td></tr>
            );
          })}</tbody></table>
        </Card>
      )}
      {slip && <Modal title="Payslip" onClose={() => setSlip(null)} footer={<button className="btn" onClick={() => window.print()}>Print</button>}><PayslipView p={slip} /></Modal>}
      {pay && <PayModal runId={id} kind={pay} onClose={() => setPay(null)} onDone={() => { setPay(null); reload(); }} />}
    </Page>
  );
}

const PAYOUT_TONE: Record<string, "green" | "red" | "amber"> = { paid: "green", failed: "red", unknown: "amber", sent: "amber", sending: "amber" };
const PAYOUT_LABEL: Record<string, string> = { paid: "Paid", failed: "Failed", unknown: "Check statement", sent: "Waiting for Safaricom", sending: "Check statement" };

/** Send the salaries of staff paid by M-Pesa straight to their phones, and follow each one. */
function MpesaPayouts({ runId, approved }: { runId: number; approved: boolean }) {
  const { data, reload, setData } = useApi(`/hr/payroll/runs/${runId}/mpesa-payouts`);
  const [settle, setSettle] = useState<Json | null>(null);
  const [receipt, setReceipt] = useState("");
  const { busy, run } = useAction();
  if (!data || (!data.mpesa_staff && !data.payouts.length)) return null;
  const unsent = data.mpesa_staff - new Set(data.payouts.filter((p: Json) => p.status !== "failed").map((p: Json) => p.payslip_id)).size;
  const send = () => confirm(`Send ${kes(data.mpesa_net_cents)} to the phones of ${data.mpesa_staff} staff paid by M-Pesa? Anyone already paid is skipped.${data.simulated ? "\n\n(M-Pesa is simulated on this server: no money moves.)" : ""}`)
    && run(() => api(`/hr/payroll/runs/${runId}/mpesa-payouts`, { method: "POST" }), (x: Json) => `${x.sent} sent${x.failed.length ? `, ${x.failed.length} failed` : ""}${x.skipped.length ? `, ${x.skipped.length} skipped` : ""}`).then((x) => x && setData(x));
  const resolve = (outcome: string) => run(() => api(`/hr/mpesa-payouts/${settle!.id}/resolve`, { body: { outcome, receipt } }), "Saved").then((x) => { if (x) { setSettle(null); setReceipt(""); reload(); } });
  return (
    <Card pad={false} title="M-Pesa salaries" actions={<>
      <button className="btn sm" onClick={reload}>Refresh</button>
      {approved && data.can_send && data.available && unsent > 0 && <button className="btn primary sm" disabled={busy} onClick={send}>Send to {unsent} phone{unsent === 1 ? "" : "s"}</button>}
    </>}>
      {!data.available && <div style={{ padding: "12px 20px" }}><Alert tone="info">Paying straight to phones is not set up on this server. Use the M-Pesa bulk upload CSV below in the M-Pesa business portal.</Alert></div>}
      {approved && data.available && !data.can_send && unsent > 0 && <div style={{ padding: "12px 20px" }} className="muted small">The director or head teacher sends M-Pesa salaries.</div>}
      {data.payouts.length > 0 && <div className="table-wrap"><table>
        <thead><tr><th>Name</th><th>Phone</th><th className="num">Amount</th><th>Status</th><th>Receipt</th><th></th></tr></thead>
        <tbody>{data.payouts.map((p: Json) => (
          <tr key={p.id}><td>{p.name}</td><td>{p.phone}</td><td className="num">{kes(p.amount_cents)}</td>
            <td><Badge tone={PAYOUT_TONE[p.status]}>{PAYOUT_LABEL[p.status]}</Badge>{p.result && p.status !== "paid" && <div className="muted small">{p.result}</div>}</td>
            <td>{p.receipt || "—"}</td>
            <td>{["unknown", "sending"].includes(p.status) && data.can_send && <button className="btn sm" onClick={() => setSettle(p)}>Settle</button>}</td></tr>
        ))}</tbody></table></div>}
      {settle && <Modal title={`Settle ${settle.name}'s salary`} onClose={() => setSettle(null)} footer={<>
        <button className="btn" disabled={busy} onClick={() => resolve("failed")}>Not on the statement</button>
        <button className="btn primary" disabled={busy || !receipt.trim()} onClick={() => resolve("paid")}>It was paid</button></>}>
        <div className="stack tight">
          <p className="muted" style={{ margin: 0 }}>Safaricom never said whether {kes(settle.amount_cents)} reached {settle.phone}. Look for it on the M-Pesa statement before doing anything else: sending again could pay twice.</p>
          <Field label="M-Pesa receipt, if it is on the statement"><input value={receipt} onChange={(e) => setReceipt(e.target.value.toUpperCase())} /></Field>
        </div>
      </Modal>}
    </Card>
  );
}

function PayModal({ runId, kind, onClose, onDone }: { runId: number; kind: string; onClose: () => void; onDone: () => void }) {
  const [method, setMethod] = useState("bank");
  const [ref, setRef] = useState("");
  const [on, setOn] = useState(today());
  const { busy, run } = useAction();
  const go = () => run(() => kind === "net"
    ? api(`/hr/payroll/runs/${runId}/pay`, { body: { method, reference: ref || null, paid_on: on } })
    : api(`/hr/payroll/runs/${runId}/remit`, { body: { kind, method, reference: ref || null, paid_on: on } }), "Recorded").then((r) => r && onDone());
  return (
    <Modal title={kind === "net" ? "Salaries paid" : `Pay ${REMIT.find(([k]) => k === kind)?.[1]}`} onClose={onClose}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy} onClick={go}>Record</button></>}>
      <div className="form">
        <Field label="Paid from"><select value={method} onChange={(e) => setMethod(e.target.value)}><option value="bank">Bank</option><option value="mpesa">M-Pesa</option><option value="cheque">Cheque</option><option value="cash">Cash</option></select></Field>
        <Field label="Reference" hint={kind === "paye" ? "KRA payment registration number" : "Bank or M-Pesa reference"}><input value={ref} onChange={(e) => setRef(e.target.value)} /></Field>
        <Field label="Date"><input type="date" value={on} onChange={(e) => setOn(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}

function Rates() {
  const { data } = useApi("/hr/payroll/rates");
  if (!data) return null;
  const r = data.rates;
  const bands = r.paye_bands.map(([upper, rate]: [number | null, number], i: number, all: [number | null, number][]) => {
    const lower = i === 0 ? 0 : (all[i - 1][0] as number);
    return `${rate}% ${upper ? `${kes(lower)}–${kes(upper)}` : `above ${kes(lower)}`}`;
  });
  return (
    <Card title={`Statutory rates in use · ${r.label}`}>
      <div className="grid g2 small">
        <div><strong>PAYE (monthly)</strong><div className="muted">{bands.join(" · ")}. Personal relief {kes(r.personal_relief_cents)}.</div></div>
        <div><strong>NSSF</strong><div className="muted">{r.nssf_rate}% employee + {r.nssf_rate}% employer. Tier I to {kes(r.nssf_lel_cents)}, Tier II to {kes(r.nssf_uel_cents)}.</div></div>
        <div><strong>SHIF</strong><div className="muted">{r.shif_rate}% of gross, at least {kes(r.shif_min_cents)}.</div></div>
        <div><strong>Housing levy</strong><div className="muted">{r.ahl_rate}% employee + {r.ahl_rate}% employer. NSSF, SHIF and the levy are deducted before PAYE.</div></div>
      </div>
      <div className="muted small" style={{ marginTop: 8 }}>Each payroll keeps the rates it was calculated with. When the law changes, ElimuBora adds the new rates with their start date.</div>
    </Card>
  );
}
