import { useEffect, useState } from "react";
import { api, Json } from "../api";
import { Alert, Card, Empty, Field, Loading, Modal, Page, Stat, Status, Tabs, useAction, useApi } from "../components/ui";
import { date, kes, toCents, today } from "../format";
import { useLookups } from "../lookups";

export default function Capitation() {
  const [tab, setTab] = useState<"capitation" | "bills" | "cashflow">("capitation");
  return (
    <Page title="Capitation & cash flow" sub="Know the money before it is short">
      <Tabs value={tab} onChange={setTab} tabs={[["capitation", "Capitation tracker"], ["bills", "Pending bills"], ["cashflow", "Cash-flow forecast"]]} />
      {tab === "capitation" && <Cap />}
      {tab === "bills" && <Bills />}
      {tab === "cashflow" && <Cashflow />}
    </Page>
  );
}

function Cap() {
  const lk = useLookups();
  const [termId, setTermId] = useState<number | null>(null);
  useEffect(() => { if (lk && !termId && lk.currentTerm) setTermId(lk.currentTerm.id); }, [lk, termId]);
  const { data, reload } = useApi(termId ? `/compliance/capitation?term_id=${termId}` : null);
  const [rates, setRates] = useState<Record<number, string>>({});
  const [receipt, setReceipt] = useState(false);
  const { busy, run } = useAction();
  if (!lk || !data) return <Loading />;
  const rateOf = (vh: number) => rates[vh] ?? String((data.vote_heads.find((r: Json) => r.vote_head_id === vh)?.rate_cents || 0) / 100 || "");
  return (
    <div className="stack">
      <div className="toolbar"><select value={termId || ""} onChange={(e) => setTermId(Number(e.target.value))}>{lk.terms.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}</select></div>
      <div className="grid g4">
        <Stat k="Expected from government" v={kes(data.expected_cents)} s={`${data.eligible_learners} eligible × ${kes(data.rate_per_learner_cents)}`} />
        <Stat k="Received" v={kes(data.received_cents)} s={data.percent_received !== null ? `${data.percent_received}% of expected` : undefined} tone="good" />
        <Stat k="Still owed" v={kes(data.shortfall_cents)} tone={data.shortfall_cents > 0 ? "bad" : "good"} />
        <Stat k="Learners at risk" v={data.at_risk_learners} s="No UPI — may not be counted by KEMIS" tone={data.at_risk_learners ? "warn" : "good"} />
      </div>
      <div className="grid g2">
        <Card title="Rate per learner by vote head (KES)" actions={<button className="btn sm primary" disabled={busy || !Object.keys(rates).length} onClick={() => run(() => api("/compliance/capitation/rates", { method: "PUT", body: { term_id: termId, rates: Object.entries(rates).map(([k, v]) => ({ vote_head_id: Number(k), amount_per_learner_cents: toCents(v || 0) })) } }), "Rates saved").then(() => { setRates({}); reload(); })}>Save rates</button>}>
          <table><tbody>{lk.voteHeads.filter((v) => !v.is_optional).map((v) => (
            <tr key={v.id}><td>{v.name}</td><td className="num"><input className="score-input" style={{ width: 100 }} value={rateOf(v.id)} onChange={(e) => setRates({ ...rates, [v.id]: e.target.value })} /></td></tr>
          ))}</tbody></table>
        </Card>
        <Card title="Expected vs received" pad={false} actions={<button className="btn sm" onClick={() => setReceipt(true)}>Record disbursement</button>}>
          {data.vote_heads.length === 0 ? <Empty>Set rates to see what is owed.</Empty> : (
            <table><thead><tr><th>Vote head</th><th className="num">Expected</th><th className="num">Received</th><th className="num">Owed</th></tr></thead>
              <tbody>{data.vote_heads.map((r: Json) => <tr key={r.vote_head_id}><td>{r.vote_head}</td><td className="num">{kes(r.expected_cents)}</td><td className="num">{kes(r.received_cents)}</td><td className={`num ${r.shortfall_cents > 0 ? "owe" : ""}`}>{kes(r.shortfall_cents)}</td></tr>)}</tbody></table>
          )}
          {data.receipts.length > 0 && <div className="card-pad small muted">Disbursements: {data.receipts.map((r: Json) => `${date(r.received_on)} ${kes(r.amount_cents)}${r.reference ? ` (${r.reference})` : ""}`).join(" · ")}</div>}
        </Card>
      </div>
      {receipt && <CapReceipt termId={termId!} onClose={() => setReceipt(false)} onDone={reload} />}
    </div>
  );
}

function CapReceipt({ termId, onClose, onDone }: { termId: number; onClose: () => void; onDone: () => void }) {
  const lk = useLookups()!;
  const [f, setF] = useState<Json>({ vote_head_id: lk.voteHeads[0]?.id, amount: "", received_on: today(), reference: "" });
  const { busy, run } = useAction();
  return (
    <Modal title="Record a capitation disbursement" onClose={onClose} footer={<button className="btn primary" disabled={busy || !f.amount} onClick={() => run(() => api("/compliance/capitation/receipts", { body: { term_id: termId, vote_head_id: Number(f.vote_head_id), amount_cents: toCents(f.amount), received_on: f.received_on, reference: f.reference || null } }), "Recorded").then((r) => { if (r) { onDone(); onClose(); } })}>Save</button>}>
      <div className="form">
        <Field label="Vote head"><select value={f.vote_head_id} onChange={(e) => setF({ ...f, vote_head_id: e.target.value })}>{lk.voteHeads.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></Field>
        <Field label="Amount (KES)"><input value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
        <Field label="Date received"><input type="date" value={f.received_on} onChange={(e) => setF({ ...f, received_on: e.target.value })} /></Field>
        <Field label="Reference"><input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
      </div>
    </Modal>
  );
}

function Bills() {
  const { data, reload } = useApi("/compliance/bills?status=");
  const lk = useLookups();
  const [f, setF] = useState<Json>({ supplier: "", description: "", amount: "", due_on: "", vote_head_id: "" });
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const unpaid = data.filter((b: Json) => b.status === "unpaid");
  return (
    <div className="stack">
      <div className="grid g3">
        <Stat k="Pending bills" v={kes(unpaid.reduce((s: number, b: Json) => s + b.amount_cents, 0))} s={`${unpaid.length} unpaid`} tone="warn" />
        <Stat k="Overdue" v={kes(unpaid.filter((b: Json) => b.overdue).reduce((s: number, b: Json) => s + b.amount_cents, 0))} tone="bad" />
      </div>
      <Card title="Add a bill">
        <div className="form cols">
          <Field label="Supplier"><input value={f.supplier} onChange={(e) => setF({ ...f, supplier: e.target.value })} /></Field>
          <Field label="What for"><input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
          <Field label="Amount (KES)"><input value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
          <Field label="Due"><input type="date" value={f.due_on} onChange={(e) => setF({ ...f, due_on: e.target.value })} /></Field>
          <Field label="Vote head"><select value={f.vote_head_id} onChange={(e) => setF({ ...f, vote_head_id: e.target.value })}><option value="">—</option>{lk?.voteHeads.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></Field>
          <div style={{ alignSelf: "end" }}><button className="btn primary" disabled={busy || !f.supplier || !f.amount} onClick={() => run(() => api("/compliance/bills", { body: { supplier: f.supplier, description: f.description || "-", amount_cents: toCents(f.amount), due_on: f.due_on || null, vote_head_id: f.vote_head_id ? Number(f.vote_head_id) : null } }), "Bill added").then(() => { setF({ supplier: "", description: "", amount: "", due_on: "", vote_head_id: "" }); reload(); })}>Add</button></div>
        </div>
      </Card>
      <Card pad={false} title="Register">
        {data.length === 0 ? <Empty>No bills.</Empty> : (
          <table><thead><tr><th>Supplier</th><th>For</th><th>Due</th><th className="num">Amount</th><th>Status</th><th></th></tr></thead>
            <tbody>{data.map((b: Json) => (
              <tr key={b.id}><td>{b.supplier}</td><td>{b.description}</td><td className={b.overdue && b.status === "unpaid" ? "owe" : ""}>{date(b.due_on)}</td><td className="num">{kes(b.amount_cents)}</td><td><Status s={b.status} /></td>
                <td>{b.status === "unpaid" && <button className="btn sm" onClick={() => run(() => api(`/compliance/bills/${b.id}/paid`, { method: "POST" })).then(reload)}>Mark paid</button>}</td></tr>
            ))}</tbody></table>
        )}
      </Card>
    </div>
  );
}

function Cashflow() {
  const { data } = useApi("/compliance/cashflow?weeks=8");
  if (!data) return <Loading />;
  let running = 0;
  return (
    <div className="stack">
      <div className="grid g4">
        <Stat k="Fees outstanding" v={kes(data.outstanding_fees_cents)} />
        <Stat k="Recent collections / week" v={kes(data.weekly_collection_rate_cents)} s="Average of the last 4 weeks" />
        <Stat k="Capitation owed" v={kes(data.capitation_owed_cents)} tone={data.capitation_owed_cents ? "warn" : undefined} />
        <Stat k="Pending bills" v={kes(data.pending_bills_cents)} tone={data.pending_bills_cents ? "bad" : undefined} />
      </div>
      <Alert tone="info">A simple forecast: fees keep coming in at the recent weekly rate until the outstanding balance is collected, and bills are paid on their due dates (overdue bills fall in week 1). Capitation is not timed because disbursement dates are unpredictable.</Alert>
      <Card pad={false}>
        <table><thead><tr><th>Week starting</th><th className="num">Fees expected</th><th className="num">Bills due</th><th className="num">Net</th><th className="num">Cumulative</th></tr></thead>
          <tbody>{data.weeks.map((w: Json) => { running += w.net_cents; return (
            <tr key={w.week_start}><td>{date(w.week_start)}</td><td className="num">{kes(w.expected_fees_cents)}</td><td className="num">{kes(w.bills_due_cents)}</td>
              <td className={`num ${w.net_cents < 0 ? "owe" : ""}`}>{kes(w.net_cents)}</td><td className={`num ${running < 0 ? "owe" : ""}`}>{kes(running)}</td></tr>); })}</tbody></table>
      </Card>
    </div>
  );
}
