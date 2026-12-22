import { ReactNode, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, Json } from "../api";
import { kes, toCents, today } from "../format";
import { Alert, Field, Modal, useAction } from "./ui";

const METHODS: [string, string][] = [
  ["cash", "Cash"], ["mpesa", "M-Pesa (manual)"], ["card", "Card"], ["airtel", "Airtel Money"], ["bank", "Bank deposit"], ["eft", "EFT / RTGS"], ["cheque", "Cheque"],
  ["in_kind", "Payment in kind"], ["bursary", "Bursary"], ["grant", "Grant"], ["ecitizen", "eCitizen"],
];

export function LearnerPicker({ value, onChange, autoFocus }: { value: Json | null; onChange: (l: Json | null) => void; autoFocus?: boolean }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Json[]>([]);
  useEffect(() => {
    if (q.length < 2) return setHits([]);
    const t = setTimeout(() => api(`/learners?q=${encodeURIComponent(q)}&limit=8`).then((r) => setHits(r.items)).catch(() => undefined), 250);
    return () => clearTimeout(t);
  }, [q]);
  if (value)
    return (
      <div className="spread card" style={{ padding: "8px 12px" }}>
        <span><strong>{value.full_name || value.name}</strong> <span className="muted">· {value.admission_no} · {value.grade}</span></span>
        <button className="btn sm ghost" onClick={() => onChange(null)}>Change</button>
      </div>
    );
  return (
    <div className="stack tight">
      <input placeholder="Type a name, admission number or parent phone" value={q} onChange={(e) => setQ(e.target.value)} autoFocus={autoFocus} />
      {hits.map((h) => (
        <button key={h.id} className="btn" style={{ justifyContent: "space-between" }} onClick={() => onChange(h)}>
          <span>{h.full_name} <span className="muted">· {h.admission_no}</span></span><span className="muted">{h.grade} {h.stream}</span>
        </button>
      ))}
    </div>
  );
}

export function ReceivePayment({ learner, onClose, onDone }: { learner?: Json; onClose: () => void; onDone: () => void }) {
  const nav = useNavigate();
  const [l, setL] = useState<Json | null>(learner || null);
  const [f, setF] = useState({ amount: "", method: "cash", reference: "", payer_name: "", received_on: today(), notes: "", in_kind_description: "", send_sms: true });
  const { busy, run } = useAction();
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const needsRef = ["mpesa", "bank", "eft", "cheque"].includes(f.method);
  const save = () => run(async () => {
    const r = await api("/finance/payments", { body: {
      learner_id: l?.id, amount_cents: toCents(f.amount), method: f.method, reference: f.reference || null,
      payer_name: f.payer_name || null, received_on: f.received_on, notes: f.notes || null,
      in_kind_description: f.in_kind_description || null, send_sms: f.send_sms,
    } });
    onDone();
    nav(`/receipts/${r.id}`);
    return r;
  }, (r: Json) => `Receipt ${r.receipt_no} saved`);
  return (
    <Modal title="Receive a payment" onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !l || !toCents(f.amount) || (needsRef && !f.reference)} onClick={save}>Save and print receipt</button>
    </>}>
      <div className="form">
        <Field label="Learner"><LearnerPicker value={l} onChange={setL} autoFocus /></Field>
        {l?.balance_cents !== undefined && l?.balance_cents !== null && <div className="muted small">Current balance: {kes(l.balance_cents)}</div>}
        <div className="form cols">
          <Field label="Amount (KES)"><input inputMode="decimal" value={f.amount} onChange={set("amount")} /></Field>
          <Field label="Received as"><select value={f.method} onChange={set("method")}>{METHODS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
          <Field label={f.method === "cheque" ? "Cheque number" : "Reference"}><input value={f.reference} onChange={set("reference")} placeholder={needsRef ? "Required" : "Optional"} /></Field>
          <Field label="Date received"><input type="date" value={f.received_on} onChange={set("received_on")} /></Field>
          {f.method === "in_kind" && <Field label="What was received" full hint="e.g. 4 bags of maize at KES 4,500 each"><input value={f.in_kind_description} onChange={set("in_kind_description")} /></Field>}
          {["bursary", "grant"].includes(f.method) && <Field label="Sponsor" full><input value={f.payer_name} onChange={set("payer_name")} placeholder="e.g. CDF Naivasha" /></Field>}
          <Field label="Notes" full><input value={f.notes} onChange={set("notes")} /></Field>
        </div>
        <label className="check"><input type="checkbox" checked={f.send_sms} onChange={(e) => setF({ ...f, send_sms: e.target.checked })} /> SMS the receipt and new balance to the parent</label>
      </div>
    </Modal>
  );
}

/** M-Pesa prompt for fees, or with `wallet` for a learner's pocket money. */
export function StkPush({ learner, onClose, onDone, endpoint = "/mpesa/stk", defaultPhone = "", wallet, note }: { learner: Json; onClose: () => void; onDone: () => void; endpoint?: string; defaultPhone?: string; wallet?: boolean; note?: string }) {
  const parent = endpoint.startsWith("/parent");
  const [phone, setPhone] = useState(defaultPhone);
  const [amount, setAmount] = useState(!wallet && learner.balance_cents > 0 ? String(learner.balance_cents / 100) : "");
  const [req, setReq] = useState<Json | null>(null);
  const [status, setStatus] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const statusPath = parent ? "/parent/pay/" : "/mpesa/stk/";
  useEffect(() => {
    if (!req || (status && status.status !== "pending")) return;
    const t = setInterval(async () => {
      const s = await api(`${statusPath}${req.checkout_request_id}`).catch(() => null);
      if (s) setStatus(s);
      if (s && s.status !== "pending") onDone();
    }, 3000);
    return () => clearInterval(t);
  }, [req, status, statusPath, onDone]);
  const send = () => run(async () => {
    const body: Json = { learner_id: learner.id, amount_cents: toCents(amount) };
    if (phone) body.phone = phone;
    setReq(await api(endpoint, { body }));
  });
  const simulate = (success: boolean) => run(async () => {
    setStatus(await api(`/mpesa/simulate/stk/${req!.checkout_request_id}?success=${success}`, { method: "POST" }));
    onDone();
  });
  return (
    <Modal title={wallet ? "Top up pocket money" : "Pay with M-Pesa"} onClose={onClose} footer={!req ? <>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !toCents(amount) || (!parent && !phone)} onClick={send}>Send payment request</button>
    </> : <button className="btn" onClick={onClose}>Close</button>}>
      {!req ? (
        <div className="form">
          <p className="muted" style={{ margin: 0 }}>A prompt appears on the phone; the payer enters their M-Pesa PIN. Any amount from KES 1 is accepted.</p>
          <Field label="For"><input value={`${learner.full_name || learner.name} (${learner.admission_no})`} disabled /></Field>
          <Field label="Safaricom number" hint={parent ? "Leave blank to use your login number" : undefined}><input inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="0712 345 678" /></Field>
          <Field label="Amount (KES)"><input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>
          {note && <div className="muted small">{note}</div>}
        </div>
      ) : (
        <div className="stack">
          {(!status || status.status === "pending") && <Alert tone="info">Waiting for the PIN on the phone… this page updates by itself.</Alert>}
          {status?.status === "success" && <Alert tone="ok">{wallet ? `Received. ${learner.first_name || learner.name} now has ${kes(status.wallet_balance_cents)}.` : `Paid. Receipt ${status.receipt_no}. An SMS confirmation has been sent.`}</Alert>}
          {status?.status === "failed" && <Alert tone="error">Not paid: {status.result_desc}</Alert>}
          {req.simulated && (!status || status.status === "pending") && (
            <div className="row">
              <span className="muted small">Demo mode (no real M-Pesa):</span>
              <button className="btn sm primary" disabled={busy} onClick={() => simulate(true)}>Simulate PIN entered</button>
              <button className="btn sm" disabled={busy} onClick={() => simulate(false)}>Simulate cancelled</button>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

/** A parent pays by Visa/Mastercard or Airtel Money on the school's Paystack checkout page. */
export function CardPay({ learner, onClose, onDone }: { learner: Json; onClose: () => void; onDone: () => void }) {
  const [amount, setAmount] = useState(learner.balance_cents > 0 ? String(learner.balance_cents / 100) : "");
  const [charge, setCharge] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const start = () => run(async () => {
    const c = await api("/parent/card", { body: { learner_id: learner.id, amount_cents: toCents(amount) } });
    if (c.simulated) setCharge(c);
    else window.location.assign(c.authorization_url);
  });
  const simulate = (success: boolean, channel: string) => run(async () => {
    setCharge(await api(`/paystack/simulate/${charge!.reference}?success=${success}&channel=${channel}`, { method: "POST" }));
    onDone();
  });
  return (
    <Modal title="Pay by card or Airtel Money" onClose={onClose} footer={!charge ? <>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !toCents(amount)} onClick={start}>Continue to payment</button>
    </> : <button className="btn" onClick={onClose}>Close</button>}>
      {!charge ? (
        <div className="form">
          <PayLogos size={24} />
          <p className="muted" style={{ margin: 0 }}>You go to the school's secure Paystack page to pay by Visa, Mastercard or Airtel Money, then come back here. Your card details are never seen by the school or ElimuBora.</p>
          <Field label="For"><input value={`${learner.full_name || learner.name} (${learner.admission_no})`} disabled /></Field>
          <Field label="Amount (KES)"><input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>
        </div>
      ) : <CardResult charge={charge}>
        {charge.status === "pending" && <div className="row">
          <span className="muted small">Demo mode (no real money):</span>
          <button className="btn sm primary" disabled={busy} onClick={() => simulate(true, "card")}>Simulate card paid</button>
          <button className="btn sm" disabled={busy} onClick={() => simulate(true, "airtel")}>Simulate Airtel paid</button>
          <button className="btn sm" disabled={busy} onClick={() => simulate(false, "card")}>Simulate declined</button>
        </div>}
      </CardResult>}
    </Modal>
  );
}

export function CardResult({ charge, children }: { charge: Json; children?: ReactNode }) {
  return (
    <div className="stack">
      {charge.status === "pending" && <Alert tone="info">{charge.simulated ? "Waiting for the payment." : "The payment is not finished yet. If you paid, it shows here within a few minutes."}</Alert>}
      {charge.status === "success" && <Alert tone="ok">Paid {kes(charge.amount_cents)}{charge.method === "airtel" ? " by Airtel Money" : " by card"}. Receipt {charge.receipt_no}. An SMS confirmation has been sent.</Alert>}
      {(charge.status === "failed" || charge.status === "abandoned") && <Alert tone="error">Not paid: {charge.result_desc || "the payment did not go through"}. No money was taken.</Alert>}
      {children}
    </div>
  );
}

/** The official Visa, Mastercard and Airtel Money marks, from files Avinaya puts in public/pay/ (each brand's own
 *  artwork, unchanged). A brand whose file is not there yet shows its name instead. */
const PAY_BRANDS: [string, string][] = [["visa", "Visa"], ["mastercard", "Mastercard"], ["airtel-money", "Airtel Money"]];

export function PayLogos({ size = 20, mpesa = false }: { size?: number; mpesa?: boolean }) {
  const brands: [string, string][] = mpesa ? [["m-pesa", "M-Pesa"], ...PAY_BRANDS] : PAY_BRANDS;
  return (
    <span className="pay-logos" aria-label={brands.map(([, n]) => n).join(", ")}>
      {brands.map(([file, name]) => <PayLogo key={file} file={file} name={name} size={size} />)}
    </span>
  );
}

function PayLogo({ file, name, size }: { file: string; name: string; size: number }) {
  const [missing, setMissing] = useState(false);
  const img = useRef<HTMLImageElement>(null);
  useEffect(() => {  // on a prerendered page the image may have failed before React was listening
    if (img.current?.complete && img.current.naturalWidth === 0) setMissing(true);
  }, []);
  return missing ? <span className="pay-logo-text">{name}</span>
    : <img ref={img} src={`/pay/${file}.png`} alt={name} height={size} onError={() => setMissing(true)} />;
}
