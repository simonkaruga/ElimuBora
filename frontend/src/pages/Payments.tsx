import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, download, Json } from "../api";
import { useAuth } from "../auth";
import { LearnerPicker, ReceivePayment } from "../components/PaymentForms";
import { Alert, Badge, Card, Empty, Field, Loading, Page, Status, Tabs, useAction, useApi } from "../components/ui";
import { dateTime, kes, label, toCents } from "../format";

type Tab = "all" | "unmatched" | "import" | "simulate";

export default function Payments() {
  const [sp, setSp] = useSearchParams();
  const tab = (sp.get("tab") as Tab) || "all";
  const [receiving, setReceiving] = useState(false);
  const [key, setKey] = useState(0);
  return (
    <Page title="Payments" sub="Every shilling, from every channel, on the right learner"
      actions={<>
        <button className="btn" onClick={() => download("/finance/exports/payments.csv", "payments.csv")}>Export CSV</button>
        <button className="btn primary" onClick={() => setReceiving(true)}>Receive payment</button>
      </>}>
      <Tabs value={tab} onChange={(t) => setSp({ tab: t })} tabs={[["all", "All payments"], ["unmatched", "Exceptions queue"], ["import", "Import statement"], ["simulate", "M-Pesa test"]]} />
      {tab === "all" && <AllPayments key={key} />}
      {tab === "unmatched" && <Unmatched />}
      {tab === "import" && <ImportStatement />}
      {tab === "simulate" && <Simulate />}
      {receiving && <ReceivePayment onClose={() => setReceiving(false)} onDone={() => setKey(key + 1)} />}
    </Page>
  );
}

function AllPayments() {
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [method, setMethod] = useState("");
  const [status, setStatus] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const p = new URLSearchParams({ limit: "200" });
  if (q) p.set("q", q);
  if (method) p.set("method", method);
  if (status) p.set("status", status);
  if (from) p.set("date_from", from);
  if (to) p.set("date_to", to);
  const { data, error } = useApi(`/finance/payments?${p}`);
  return (
    <>
      <div className="toolbar">
        <input placeholder="Receipt, reference, payer, phone…" value={q} onChange={(e) => setQ(e.target.value)} style={{ minWidth: 240 }} />
        <select value={method} onChange={(e) => setMethod(e.target.value)}>
          <option value="">All channels</option>
          {["mpesa", "card", "airtel", "bank", "eft", "cash", "cheque", "in_kind", "bursary", "grant", "ecitizen"].map((m) => <option key={m} value={m}>{label(m)}</option>)}
        </select>
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">Any status</option><option value="matched">Matched</option><option value="unmatched">Unmatched</option><option value="voided">Voided</option>
        </select>
        <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} title="From" />
        <input type="date" value={to} onChange={(e) => setTo(e.target.value)} title="To" />
      </div>
      <Card pad={false} title={data ? `${data.total} payments · ${kes(data.total_amount_cents)}` : "Payments"}>
        {!data ? <Loading error={error} /> : data.items.length === 0 ? <Empty>No payments match.</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Received</th><th>Receipt</th><th>Channel</th><th>Reference</th><th>Learner</th><th>Payer</th><th>Status</th><th className="num">Amount</th></tr></thead>
            <tbody>{data.items.map((x: Json) => (
              <tr key={x.id} className="click" onClick={() => nav(`/receipts/${x.id}`)}>
                <td>{dateTime(x.received_at)}</td><td>{x.receipt_no}</td><td>{label(x.method)}{x.kind === "refund" && <> <Badge tone="blue">refund</Badge></>}</td>
                <td>{x.reference}</td>
                <td>{x.learner ? <>{x.learner} <span className="muted small">{x.admission_no}</span></> : <span className="muted">typed “{x.bill_ref}”</span>}</td>
                <td>{x.payer_name}<div className="muted small">{x.payer_phone}</div></td>
                <td><Status s={x.status} />{x.match_source === "auto" && <span className="muted small"> auto</span>}</td>
                <td className="num">{kes(x.amount_cents)}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>
    </>
  );
}

function Unmatched() {
  const { data, error, reload } = useApi("/finance/unmatched");
  const { busy, run } = useAction();
  const [manual, setManual] = useState<Record<number, Json | null>>({});
  if (!data) return <Loading error={error} />;
  if (data.length === 0) return <Alert tone="ok">Nothing to match. Every payment has landed on a learner.</Alert>;
  const assign = (pid: number, learner_id: number, from_suggestion: boolean) =>
    run(() => api(`/finance/payments/${pid}/assign`, { body: { learner_id, from_suggestion } }), "Matched — receipt SMS sent").then(reload);
  return (
    <div className="stack">
      <Alert tone="info">These payments arrived with an account number that didn't match a learner. The assistant ranks likely learners and says why; you confirm.</Alert>
      {data.map((p: Json) => (
        <Card key={p.id} title={<>{kes(p.amount_cents)} <span className="muted" style={{ fontWeight: 400 }}>· {label(p.method)} {p.reference} · {dateTime(p.received_at)}</span></>}>
          <div className="stack">
            <div className="muted">Paid by <strong>{p.payer_name || "unknown"}</strong> {p.payer_phone && `(${p.payer_phone})`} · typed account “<strong>{p.bill_ref || "blank"}</strong>”</div>
            {p.suggestions.length === 0 && <div className="muted small">No likely match found. Search for the learner below.</div>}
            {p.suggestions.map((s: Json) => (
              <div className="sugg" key={s.learner_id}>
                <div>
                  <strong>{s.name}</strong> <span className="muted">· {s.admission_no} · {s.grade}</span>
                  <ul>{s.reasons.map((r: string) => <li key={r}>{r}</li>)}</ul>
                </div>
                <div className="row">
                  <span className="conf" style={{ color: s.confidence >= 70 ? "var(--green-700)" : s.confidence >= 40 ? "var(--amber-800)" : "var(--ink-3)" }}>{s.confidence}%</span>
                  <button className="btn primary sm" disabled={busy} onClick={() => assign(p.id, s.learner_id, true)}>Confirm</button>
                </div>
              </div>
            ))}
            <div className="row" style={{ alignItems: "flex-start" }}>
              <div style={{ flex: 1 }}><LearnerPicker value={manual[p.id] || null} onChange={(l) => setManual({ ...manual, [p.id]: l })} /></div>
              {manual[p.id] && <button className="btn" disabled={busy} onClick={() => assign(p.id, manual[p.id]!.id, false)}>Assign</button>}
            </div>
          </div>
        </Card>
      ))}
    </div>
  );
}

function ImportStatement() {
  const [file, setFile] = useState<File | null>(null);
  const [method, setMethod] = useState("mpesa");
  const [res, setRes] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const go = (dry: boolean) => run(async () => {
    const form = new FormData();
    form.append("file", file!);
    form.append("method", method);
    form.append("dry_run", String(dry));
    setRes(await api("/finance/statements/import", { form, method: "POST" }));
  }, dry ? undefined : "Statement imported");
  return (
    <Card title="Import an M-Pesa, bank or eCitizen statement">
      <div className="stack">
        <p className="muted" style={{ margin: 0 }}>Download the statement as CSV or Excel and upload it here. References already receipted are skipped, so loading the M-Pesa statement daily safely catches any payment whose callback was missed.</p>
        <div className="form cols">
          <Field label="Source"><select value={method} onChange={(e) => setMethod(e.target.value)}><option value="mpesa">M-Pesa paybill statement</option><option value="bank">Bank statement</option><option value="ecitizen">eCitizen statement</option></select></Field>
          <Field label="File"><input type="file" accept=".csv,.xlsx" onChange={(e) => { setFile(e.target.files?.[0] || null); setRes(null); }} /></Field>
        </div>
        <div className="toolbar">
          <button className="btn" disabled={!file || busy} onClick={() => go(true)}>Check</button>
          <button className="btn primary" disabled={!file || busy || !res?.dry_run} onClick={() => go(false)}>Import</button>
        </div>
        {res && <Alert tone={res.errors.length ? "warn" : "ok"}>
          {res.dry_run ? "Check only. " : "Imported. "}{res.rows} rows: {res.new} new ({res.matched} matched to learners, {res.unmatched} to the exceptions queue), {res.duplicates} already receipted, {res.skipped} skipped.
          {res.errors.length > 0 && ` ${res.errors.length} rows had errors (first: row ${res.errors[0].row}: ${res.errors[0].error}).`}
          {!res.dry_run && res.unmatched > 0 && <> <Link to="/payments?tab=unmatched">Match them now →</Link></>}
        </Alert>}
      </div>
    </Card>
  );
}

function Simulate() {
  const { me } = useAuth();
  const [f, setF] = useState({ amount: "5000", bill_ref: "", phone: "0712345678", first_name: "JANE", last_name: "WANJIKU" });
  const [res, setRes] = useState<Json | null>(null);
  const { busy, run } = useAction();
  return (
    <Card title="Simulate a parent paying to the paybill">
      <div className="stack">
        <Alert tone="info">Test mode only: this sends a pretend Safaricom confirmation through the same code that handles real payments. Paybill: <strong>{me?.school.paybill || "not set (School setup)"}</strong></Alert>
        <div className="form cols">
          <Field label="Amount (KES)"><input value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
          <Field label="Account number typed by parent" hint="Try a real admission number, a typo, or a name"><input value={f.bill_ref} onChange={(e) => setF({ ...f, bill_ref: e.target.value })} /></Field>
          <Field label="Payer phone"><input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
          <Field label="Payer name (as M-Pesa shows it)"><input value={`${f.first_name} ${f.last_name}`} onChange={(e) => { const [a, ...b] = e.target.value.split(" "); setF({ ...f, first_name: a, last_name: b.join(" ") }); }} /></Field>
        </div>
        <button className="btn primary" style={{ alignSelf: "flex-start" }} disabled={busy || !f.bill_ref} onClick={() => run(async () => setRes(await api("/mpesa/simulate/c2b", { body: { ...f, amount_cents: toCents(f.amount) } })))}>Send test payment</button>
        {res && <Alert tone={res.status === "matched" ? "ok" : "warn"}>{res.trans_id} → receipt {res.receipt_no}: {res.status === "matched" ? <>matched automatically. <Link to={`/learners/${res.learner_id}`}>Open learner →</Link></> : <>sent to the <Link to="/payments?tab=unmatched">exceptions queue</Link>.</>}</Alert>}
      </div>
    </Card>
  );
}
