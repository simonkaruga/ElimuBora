import { useState } from "react";
import { api, Json } from "../api";
import { LearnerPicker } from "../components/PaymentForms";
import { Card, Empty, Field, Loading, Page, Stat, Status, useAction, useApi } from "../components/ui";
import { dateTime, kes, toCents } from "../format";

export default function PocketMoney() {
  const { data, reload } = useApi("/ops/wallets");
  const [l, setL] = useState<Json | null>(null);
  const { data: w, reload: reloadW } = useApi(l ? `/ops/wallet/${l.id}` : null);
  const [kind, setKind] = useState("deposit");
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState("cash");
  const [note, setNote] = useState("");
  const [reference, setReference] = useState("");
  const { busy, run } = useAction();
  const go = () => run(() => api("/ops/wallet", { body: { learner_id: l!.id, kind, amount_cents: toCents(amount), method, note: note || null, reference: kind === "deposit" && method === "mpesa" ? reference || null : null } }), (r) => `Balance now ${kes(r.balance_cents)}`)
    .then((r) => { if (r) { setAmount(""); setNote(""); setReference(""); reload(); reloadW(); } });
  return (
    <Page title="Pocket money" sub="Money parents leave with the school for a learner, spent at the tuck shop or handed out">
      {data && <div className="grid g3">
        <Stat k="Held for learners" v={kes(data.total_held_cents)} s={data.total_held_cents === data.ledger_cents ? "agrees with the books" : `books say ${kes(data.ledger_cents)}`} tone={data.total_held_cents === data.ledger_cents ? undefined : "bad"} />
        <Stat k="Learners with a balance" v={data.items.filter((i: Json) => i.balance_cents > 0).length} />
      </div>}
      <div className="grid g2">
        <Card title="Deposit, spend or withdraw">
          <div className="form">
            <Field label="Learner"><LearnerPicker value={l} onChange={setL} autoFocus /></Field>
            {w && <div className="muted">Balance: <strong>{kes(w.balance_cents)}</strong></div>}
            <div className="seg">{[["deposit", "Deposit"], ["spend", "Tuck shop"], ["withdraw", "Hand out cash"]].map(([k, v]) => <button key={k} className={kind === k ? "on" : ""} onClick={() => setKind(k)}>{v}</button>)}</div>
            <div className="form cols">
              <Field label="Amount (KES)"><input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>
              {kind !== "spend" && <Field label={kind === "deposit" ? "Received by" : "Paid out from"}><select value={method} onChange={(e) => setMethod(e.target.value)}><option value="cash">Cash</option><option value="mpesa">M-Pesa</option><option value="bank">Bank</option></select></Field>}
            </div>
            {kind === "deposit" && method === "mpesa" && <Field label="M-Pesa code" hint="Parents who top up in the app, or pay to the paybill with account PM + admission number, are added here by themselves"><input value={reference} onChange={(e) => setReference(e.target.value.toUpperCase())} placeholder="e.g. SGH7XK2L9P" /></Field>}
            <Field label="Note"><input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
            <button className="btn primary" disabled={busy || !l || !amount} onClick={go}>Save</button>
          </div>
        </Card>
        <Card pad={false} title={w ? `${w.learner.name} · history` : "History"}>
          {!l ? <Empty>Pick a learner.</Empty> : !w ? <Loading /> : w.txns.length === 0 ? <Empty>No pocket money yet.</Empty> : (
            <table><tbody>{w.txns.map((t: Json) => <tr key={t.id}><td>{dateTime(t.created_at)}</td><td><Status s={t.kind} /></td><td className="muted small">{t.note} {t.reference}</td><td className={`num ${t.amount_cents < 0 ? "owe" : "credit"}`}>{kes(t.amount_cents)}</td></tr>)}</tbody></table>
          )}
        </Card>
      </div>
      <Card pad={false} title="Balances">
        {!data ? <Loading /> : data.items.length === 0 ? <Empty>No balances.</Empty> : (
          <table><thead><tr><th>Learner</th><th>Class</th><th className="num">Balance</th></tr></thead>
            <tbody>{data.items.map((i: Json) => <tr key={i.id} style={{ cursor: "pointer" }} onClick={() => setL({ ...i, full_name: i.name })}><td>{i.name} <span className="muted small">{i.admission_no}</span></td><td>{i.grade} {i.stream}</td><td className="num">{kes(i.balance_cents)}</td></tr>)}</tbody></table>
        )}
      </Card>
    </Page>
  );
}
