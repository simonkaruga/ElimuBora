import { useState } from "react";
import { api, Json } from "../api";
import { useAuth } from "../auth";
import { Alert, Card, Empty, Field, Loading, Modal, Page, Stat, Status, Tabs, total, useAction, useApi, useExpenseAccounts, useForm } from "../components/ui";
import { date, kes, label, toCents, today } from "../format";
import { useLookups } from "../lookups";

type Tab = "vouchers" | "bills" | "orders" | "suppliers" | "cash";
const METHODS: [string, string][] = [["bank", "Bank transfer"], ["cheque", "Cheque"], ["mpesa", "M-Pesa"], ["petty_cash", "Petty cash"], ["cash", "Cash"]];

export default function Expenses() {
  const [tab, setTab] = useState<Tab>("vouchers");
  return (
    <Page title="Expenses" sub="Every shilling out: order, bill, voucher, approval by a second person, payment">
      <Tabs value={tab} onChange={setTab} tabs={[["vouchers", "Payment vouchers"], ["bills", "Supplier bills"], ["orders", "LPO / LSO"], ["suppliers", "Suppliers"], ["cash", "Petty cash & transfers"]]} />
      {tab === "vouchers" && <Vouchers />}
      {tab === "bills" && <Bills />}
      {tab === "orders" && <Orders />}
      {tab === "suppliers" && <Suppliers />}
      {tab === "cash" && <Cash />}
    </Page>
  );
}

function VoteHeadSelect(props: { value: string; onChange: (e: Json) => void }) {
  const lk = useLookups();
  return <select {...props}><option value="">— none —</option>{lk?.voteHeads.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select>;
}

function AccountSelect(props: { value: string; onChange: (e: Json) => void; stock?: boolean }) {
  const accts = useExpenseAccounts();
  const { stock, ...rest } = props;
  return <select {...rest}>{stock && <option value="1040">1040 Inventory (goods into stores)</option>}{accts.map((a) => <option key={a.code} value={a.code}>{a.code} {a.name}</option>)}</select>;
}

function Vouchers() {
  const { me } = useAuth();
  const [status, setStatus] = useState("");
  const { data, reload } = useApi(`/accounting/vouchers${status ? `?status=${status}` : ""}`);
  const [creating, setCreating] = useState(false);
  const [paying, setPaying] = useState<Json | null>(null);
  const { run } = useAction();
  const isAdmin = ["director", "principal"].includes(me!.active.role);
  if (!data) return <Loading />;
  const waiting = data.filter((v: Json) => v.status === "prepared");
  const toPay = data.filter((v: Json) => v.status === "approved");
  return (
    <div className="stack">
      <div className="grid g3">
        <Stat k="Waiting for approval" v={waiting.length} s={kes(total(waiting, "amount_cents"))} tone={waiting.length ? "warn" : undefined} />
        <Stat k="Approved, not yet paid" v={toPay.length} s={kes(total(toPay, "amount_cents"))} />
        <Stat k="Paid (shown)" v={kes(total(data.filter((v: Json) => v.status === "paid"), "amount_cents"))} />
      </div>
      <Card pad={false} title="Vouchers" actions={<>
        <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option><option value="prepared">Waiting approval</option><option value="approved">Approved</option><option value="paid">Paid</option><option value="cancelled">Cancelled</option></select>
        <button className="btn primary sm" onClick={() => setCreating(true)}>New voucher</button></>}>
        {data.length === 0 ? <Empty>No vouchers.</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>No.</th><th>Payee</th><th>For</th><th>Method</th><th className="num">Amount</th><th>Status</th><th>Trail</th><th></th></tr></thead>
            <tbody>{data.map((v: Json) => (
              <tr key={v.id}><td>{v.number}</td><td><strong>{v.payee}</strong></td><td>{v.description}{v.bill_id && <span className="muted small"> (bill)</span>}</td><td>{label(v.method)}</td>
                <td className="num">{kes(v.amount_cents)}</td><td><Status s={v.status} /></td>
                <td className="muted small">by {v.prepared_by}{v.approved_by && `, ok ${v.approved_by}`}{v.paid_on && `, paid ${date(v.paid_on)}`}</td>
                <td className="row">
                  {v.status === "prepared" && isAdmin && <button className="btn sm primary" onClick={() => run(() => api(`/accounting/vouchers/${v.id}/approve`, { method: "POST" }), "Approved").then(reload)}>Approve</button>}
                  {v.status === "approved" && <button className="btn sm primary" onClick={() => setPaying(v)}>Pay</button>}
                  {["prepared", "approved"].includes(v.status) && <button className="btn sm ghost" onClick={() => { const reason = prompt("Why cancel?"); if (reason) run(() => api(`/accounting/vouchers/${v.id}/cancel`, { body: { reason } }), "Cancelled").then(reload); }}>Cancel</button>}
                </td></tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>
      {creating && <VoucherForm onClose={() => setCreating(false)} onSaved={() => { setCreating(false); reload(); }} />}
      {paying && <PayVoucher v={paying} onClose={() => setPaying(null)} onDone={() => { setPaying(null); reload(); }} />}
    </div>
  );
}

export function VoucherForm({ bill, onClose, onSaved }: { bill?: Json; onClose: () => void; onSaved: () => void }) {
  const { data: suppliers } = useApi("/accounting/suppliers");
  const { f, bind } = useForm({ payee: "", supplier_id: "", description: bill ? `Pay ${bill.number} ${bill.description}` : "", account_code: "5199", vote_head_id: "", amount: bill ? String(bill.balance_cents / 100) : "", method: "bank", reference: "" });
  const { busy, run } = useAction();
  const save = () => run(() => api("/accounting/vouchers", { body: {
    bill_id: bill?.id ?? null, payee: f.payee || null, supplier_id: f.supplier_id ? Number(f.supplier_id) : null, description: f.description,
    account_code: bill ? null : f.account_code, vote_head_id: f.vote_head_id ? Number(f.vote_head_id) : null, amount_cents: toCents(f.amount), method: f.method, reference: f.reference || null,
  } }), (r) => `${r.number} prepared. It needs approval before payment.`).then((r) => r && onSaved());
  return (
    <Modal title={bill ? `Voucher for ${bill.number} · ${bill.supplier}` : "New payment voucher"} onClose={onClose}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !f.description || !f.amount} onClick={save}>Prepare voucher</button></>}>
      <div className="form cols">
        {!bill && <Field label="Supplier"><select {...bind("supplier_id")}><option value="">— not a supplier —</option>{suppliers?.map((s: Json) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>}
        {!bill && !f.supplier_id && <Field label="Payee"><input {...bind("payee")} placeholder="e.g. Juma Fundi" /></Field>}
        <Field label="What for" full><input {...bind("description")} /></Field>
        {!bill && <Field label="Expense account"><AccountSelect {...bind("account_code")} /></Field>}
        {!bill && <Field label="Vote head"><VoteHeadSelect {...bind("vote_head_id")} /></Field>}
        <Field label="Amount (KES)"><input inputMode="decimal" {...bind("amount")} /></Field>
        <Field label="Pay by"><select {...bind("method")}>{METHODS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
        <Field label="Cheque / reference"><input {...bind("reference")} /></Field>
      </div>
    </Modal>
  );
}

function PayVoucher({ v, onClose, onDone }: { v: Json; onClose: () => void; onDone: () => void }) {
  const [ref, setRef] = useState(v.reference || "");
  const [on, setOn] = useState(today());
  const { busy, run } = useAction();
  return (
    <Modal title={`Pay ${v.number}: ${kes(v.amount_cents)} to ${v.payee}`} onClose={onClose}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy} onClick={() => run(() => api(`/accounting/vouchers/${v.id}/pay`, { body: { reference: ref || null, paid_on: on } }), "Paid and posted").then((r) => r && onDone())}>Mark paid</button></>}>
      <div className="form">
        <div className="muted">From: {label(v.method)}</div>
        <Field label="Reference"><input value={ref} onChange={(e) => setRef(e.target.value)} /></Field>
        <Field label="Date paid"><input type="date" value={on} onChange={(e) => setOn(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}

function Bills() {
  const [status, setStatus] = useState("open");
  const { data, reload } = useApi(`/accounting/bills${status ? `?status=${status}` : ""}`);
  const { data: suppliers } = useApi("/accounting/suppliers");
  const { data: orders } = useApi("/accounting/orders?status=approved");
  const [payBill, setPayBill] = useState<Json | null>(null);
  const blank = { supplier_id: "", po_id: "", supplier_ref: "", etims_invoice_no: "", description: "", account_code: "5199", vote_head_id: "", amount: "", bill_date: today(), due_on: "" };
  const { f, bind, reset, setF } = useForm(blank);
  const { busy, run } = useAction();
  const pickPo = (id: string) => {
    const po = orders?.find((o: Json) => String(o.id) === id);
    setF(po ? { ...blank, po_id: id, supplier_id: String(po.supplier_id), description: po.lines.map((l: Json) => l.description).join(", "),
      account_code: po.account_code, vote_head_id: po.vote_head_id ? String(po.vote_head_id) : "", amount: String(po.total_cents / 100) } : blank);
  };
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <div className="grid g3">
        <Stat k="Owed to suppliers" v={kes(total(data.filter((b: Json) => b.status !== "void"), "balance_cents"))} s={status === "open" ? `${data.length} open bills` : undefined} />
        <Stat k="Overdue" v={kes(total(data.filter((b: Json) => b.overdue), "balance_cents"))} tone={data.some((b: Json) => b.overdue) ? "bad" : undefined} />
      </div>
      <EtimsCheck />
      <Card title="Enter a supplier's invoice">
        <div className="form cols">
          <Field label="Against an approved LPO/LSO"><select value={f.po_id} onChange={(e) => pickPo(e.target.value)}><option value="">— none —</option>{orders?.map((o: Json) => <option key={o.id} value={o.id}>{o.number} · {o.supplier} · {kes(o.total_cents)}</option>)}</select></Field>
          <Field label="Supplier"><select {...bind("supplier_id")}><option value="">Choose…</option>{suppliers?.map((s: Json) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
          <Field label="Their invoice no."><input {...bind("supplier_ref")} /></Field>
          <Field label="eTIMS invoice no." hint="Without it KRA does not allow the expense"><input {...bind("etims_invoice_no")} /></Field>
          <Field label="What for"><input {...bind("description")} /></Field>
          <Field label="Expense account"><AccountSelect stock {...bind("account_code")} /></Field>
          <Field label="Vote head"><VoteHeadSelect {...bind("vote_head_id")} /></Field>
          <Field label="Amount (KES)"><input {...bind("amount")} /></Field>
          <Field label="Invoice date"><input type="date" {...bind("bill_date")} /></Field>
          <Field label="Due" hint="Default 30 days"><input type="date" {...bind("due_on")} /></Field>
          <div style={{ alignSelf: "end" }}><button className="btn primary" disabled={busy || !f.supplier_id || !f.amount || !f.description}
            onClick={() => run(() => api("/accounting/bills", { body: { supplier_id: Number(f.supplier_id), po_id: f.po_id ? Number(f.po_id) : null, supplier_ref: f.supplier_ref || null, etims_invoice_no: f.etims_invoice_no || null, description: f.description, account_code: f.account_code, vote_head_id: f.vote_head_id ? Number(f.vote_head_id) : null, amount_cents: toCents(f.amount), bill_date: f.bill_date, due_on: f.due_on || null } }), (r) => `${r.number} recorded`).then((r) => { if (r) { reset(); reload(); } })}>Record bill</button></div>
        </div>
      </Card>
      <Card pad={false} title="Bills" actions={<select value={status} onChange={(e) => setStatus(e.target.value)}><option value="open">Unpaid</option><option value="paid">Paid</option><option value="void">Void</option><option value="">All</option></select>}>
        {data.length === 0 ? <Empty>No bills.</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>No.</th><th>Supplier</th><th>For</th><th>Due</th><th className="num">Amount</th><th className="num">Balance</th><th>Status</th><th></th></tr></thead>
            <tbody>{data.map((b: Json) => (
              <tr key={b.id}><td>{b.number}<div className="muted small">{b.supplier_ref}</div>{b.status !== "void" && (b.etims_invoice_no ? <div className="muted small">eTIMS {b.etims_invoice_no}</div> : <button className="btn sm ghost" style={{ padding: 0 }} onClick={() => { const no = prompt("Supplier's eTIMS invoice number"); if (no) run(() => api(`/accounting/bills/${b.id}/etims`, { body: { etims_invoice_no: no } }), "Saved").then(reload); }}><span className="owe small">no eTIMS: add</span></button>)}</td><td>{b.supplier}</td><td>{b.description}</td><td className={b.overdue ? "owe" : ""}>{date(b.due_on)}</td>
                <td className="num">{kes(b.amount_cents)}</td><td className="num">{kes(b.balance_cents)}</td><td><Status s={b.status} /></td>
                <td className="row">{["unpaid", "part_paid"].includes(b.status) && <button className="btn sm" onClick={() => setPayBill(b)}>Pay</button>}
                  {b.status === "unpaid" && <button className="btn sm ghost" onClick={() => { const reason = prompt("Why void this bill?"); if (reason) run(() => api(`/accounting/bills/${b.id}/void`, { body: { reason } }), "Voided").then(reload); }}>Void</button>}</td></tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>
      {payBill && <VoucherForm bill={payBill} onClose={() => setPayBill(null)} onSaved={() => { setPayBill(null); reload(); }} />}
    </div>
  );
}

function Orders() {
  const { me } = useAuth();
  const { data, reload } = useApi("/accounting/orders");
  const { data: suppliers } = useApi("/accounting/suppliers");
  const [lines, setLines] = useState<Json[]>([{ description: "", qty: "1", unit: "" }]);
  const { f, bind, reset } = useForm({ kind: "lpo", supplier_id: "", account_code: "5100", vote_head_id: "" });
  const [view, setView] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const isAdmin = ["director", "principal"].includes(me!.active.role);
  const sum = lines.reduce((s, l) => s + (parseFloat(l.qty) || 0) * toCents(l.unit || 0), 0);
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <Card title="Raise an order">
        <div className="form cols">
          <Field label="Type"><select {...bind("kind")}><option value="lpo">LPO (goods)</option><option value="lso">LSO (services)</option></select></Field>
          <Field label="Supplier"><select {...bind("supplier_id")}><option value="">Choose…</option>{suppliers?.map((s: Json) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
          <Field label="Charge to"><AccountSelect stock {...bind("account_code")} /></Field>
          <Field label="Vote head"><VoteHeadSelect {...bind("vote_head_id")} /></Field>
        </div>
        <table style={{ marginTop: 10 }}><thead><tr><th>Item</th><th className="num">Qty</th><th className="num">Unit price (KES)</th><th className="num">Total</th><th></th></tr></thead>
          <tbody>{lines.map((l, i) => (
            <tr key={i}><td><input value={l.description} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, description: e.target.value } : x)))} /></td>
              <td><input style={{ width: 80 }} value={l.qty} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, qty: e.target.value } : x)))} /></td>
              <td><input style={{ width: 120 }} value={l.unit} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, unit: e.target.value } : x)))} /></td>
              <td className="num">{kes((parseFloat(l.qty) || 0) * toCents(l.unit || 0))}</td>
              <td>{lines.length > 1 && <button className="btn sm ghost" onClick={() => setLines(lines.filter((_, j) => j !== i))}>✕</button>}</td></tr>
          ))}</tbody>
          <tfoot><tr><td colSpan={3}><button className="btn sm" onClick={() => setLines([...lines, { description: "", qty: "1", unit: "" }])}>Add line</button></td><td className="num">{kes(sum)}</td><td></td></tr></tfoot></table>
        <div style={{ marginTop: 10 }}><button className="btn primary" disabled={busy || !f.supplier_id || !sum || lines.some((l) => !l.description)}
          onClick={() => run(() => api("/accounting/orders", { body: { kind: f.kind, supplier_id: Number(f.supplier_id), account_code: f.account_code, vote_head_id: f.vote_head_id ? Number(f.vote_head_id) : null, lines: lines.map((l) => ({ description: l.description, qty: parseFloat(l.qty), unit_cents: toCents(l.unit) })) } }), (r) => `${r.number} raised; needs approval`).then((r) => { if (r) { reset(); setLines([{ description: "", qty: "1", unit: "" }]); reload(); } })}>Raise order</button></div>
      </Card>
      <Card pad={false} title="Orders">
        {data.length === 0 ? <Empty>No orders yet.</Empty> : (
          <table><thead><tr><th>No.</th><th>Supplier</th><th>Date</th><th className="num">Total</th><th>Status</th><th></th></tr></thead>
            <tbody>{data.map((o: Json) => (
              <tr key={o.id}><td>{o.number}</td><td>{o.supplier}</td><td>{date(o.order_date)}</td><td className="num">{kes(o.total_cents)}</td><td><Status s={o.status} /></td>
                <td className="row"><button className="btn sm" onClick={() => setView(o)}>Print</button>
                  {o.status === "draft" && isAdmin && <button className="btn sm primary" onClick={() => run(() => api(`/accounting/orders/${o.id}/approve`, { method: "POST" }), "Approved").then(reload)}>Approve</button>}
                  {["draft", "approved"].includes(o.status) && <button className="btn sm ghost" onClick={() => run(() => api(`/accounting/orders/${o.id}/cancel`, { method: "POST" }), "Cancelled").then(reload)}>Cancel</button>}</td></tr>
            ))}</tbody></table>
        )}
      </Card>
      {view && <OrderPrint o={view} onClose={() => setView(null)} />}
    </div>
  );
}

function OrderPrint({ o, onClose }: { o: Json; onClose: () => void }) {
  const { me } = useAuth();
  return (
    <Modal title={o.number} onClose={onClose} wide footer={<button className="btn" onClick={() => window.print()}>Print</button>}>
      <div className="receipt">
        <div style={{ textAlign: "center" }}><strong style={{ fontSize: 16 }}>{me!.school.name}</strong><div style={{ fontWeight: 600, marginTop: 4 }}>{o.kind === "lpo" ? "LOCAL PURCHASE ORDER" : "LOCAL SERVICE ORDER"} · {o.number}</div></div>
        <p>To: <strong>{o.supplier}</strong> · Date: {date(o.order_date)} · Status: {o.status}</p>
        <table><thead><tr><th>Item</th><th className="num">Qty</th><th className="num">Unit</th><th className="num">Total</th></tr></thead>
          <tbody>{o.lines.map((l: Json, i: number) => <tr key={i}><td>{l.description}</td><td className="num">{l.qty}</td><td className="num">{kes(l.unit_cents)}</td><td className="num">{kes(Math.round(l.qty * l.unit_cents))}</td></tr>)}</tbody>
          <tfoot><tr><td colSpan={3}>Total</td><td className="num">{kes(o.total_cents)}</td></tr></tfoot></table>
        <p className="muted small" style={{ marginTop: 24 }}>Authorised by ____________________ &nbsp; Date __________ &nbsp; Stamp</p>
      </div>
    </Modal>
  );
}

function Suppliers() {
  const { data, reload } = useApi("/accounting/suppliers");
  const { f, bind, reset } = useForm({ name: "", phone: "", email: "", kra_pin: "", payment_details: "" });
  const [stmt, setStmt] = useState<Json | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <Card title="Add supplier">
        <div className="form cols">
          <Field label="Name"><input {...bind("name")} /></Field><Field label="Phone"><input {...bind("phone")} /></Field>
          <Field label="KRA PIN"><input {...bind("kra_pin")} /></Field><Field label="Bank / paybill details"><input {...bind("payment_details")} /></Field>
          <div style={{ alignSelf: "end" }}><button className="btn primary" disabled={busy || !f.name} onClick={() => run(() => api("/accounting/suppliers", { body: { ...f, email: f.email || null } }), "Added").then(() => { reset(); reload(); })}>Add</button></div>
        </div>
      </Card>
      <Card pad={false} title="Suppliers">
        {data.length === 0 ? <Empty>No suppliers yet.</Empty> : (
          <table><thead><tr><th>Name</th><th>Phone</th><th>KRA PIN</th><th>Pay to</th><th className="num">Owed</th><th></th></tr></thead>
            <tbody>{data.map((s: Json) => (
              <tr key={s.id}><td><strong>{s.name}</strong></td><td>{s.phone}</td><td>{s.kra_pin}</td><td className="muted">{s.payment_details}</td><td className="num">{kes(s.owed_cents)}</td>
                <td><button className="btn sm" onClick={() => api(`/accounting/suppliers/${s.id}/statement`).then(setStmt)}>Statement</button></td></tr>
            ))}</tbody></table>
        )}
      </Card>
      {stmt && (
        <Modal title={`Statement · ${stmt.supplier.name}`} onClose={() => setStmt(null)} wide footer={<button className="btn" onClick={() => window.print()}>Print</button>}>
          {stmt.rows.length === 0 ? <Empty>Nothing yet.</Empty> : (
            <table><thead><tr><th>Date</th><th>Ref</th><th>Detail</th><th className="num">Billed</th><th className="num">Paid</th><th className="num">Balance</th></tr></thead>
              <tbody>{stmt.rows.map((r: Json, i: number) => <tr key={i}><td>{date(r.date)}</td><td>{r.ref}</td><td>{r.description}</td><td className="num">{r.billed_cents ? kes(r.billed_cents) : ""}</td><td className="num">{r.paid_cents ? kes(r.paid_cents) : ""}</td><td className="num">{kes(r.balance_cents)}</td></tr>)}</tbody></table>
          )}
        </Modal>
      )}
    </div>
  );
}

function Cash() {
  const { data, reload } = useApi("/accounting/cash-position");
  const { f, bind, reset } = useForm({ from_account: "1020", to_account: "1005", amount: "", memo: "" });
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <div className="grid g4">{data.map((a: Json) => <Stat key={a.code} k={a.name} v={kes(a.balance_cents)} tone={a.balance_cents < 0 ? "bad" : undefined} />)}</div>
      <Card title="Move money between the school's accounts">
        <div className="form cols">
          <Field label="From"><select {...bind("from_account")}>{data.map((a: Json) => <option key={a.code} value={a.code}>{a.name}</option>)}</select></Field>
          <Field label="To"><select {...bind("to_account")}>{data.map((a: Json) => <option key={a.code} value={a.code}>{a.name}</option>)}</select></Field>
          <Field label="Amount (KES)"><input {...bind("amount")} /></Field>
          <Field label="Note"><input {...bind("memo")} placeholder="Petty cash top-up" /></Field>
          <div style={{ alignSelf: "end" }}><button className="btn primary" disabled={busy || !f.amount} onClick={() => run(() => api("/accounting/transfers", { body: { from_account: f.from_account, to_account: f.to_account, amount_cents: toCents(f.amount), memo: f.memo || null } }), "Moved").then((r) => { if (r) { reset(); reload(); } })}>Move</button></div>
        </div>
      </Card>
      <Alert tone="info">Petty cash is spent through vouchers paid by "Petty cash". The petty cash book is ledger account 1005 under Books → Cashbook &amp; ledgers.</Alert>
    </div>
  );
}

/** Bills this year without the supplier's eTIMS invoice: KRA will not allow them as expenses. */
function EtimsCheck() {
  const y = new Date().getFullYear();
  const { data } = useApi(`/accounting/etims-check?start=${y}-01-01&end=${y}-12-31`);
  if (!data || (!data.missing.length && !data.suppliers_without_pin.length && data.school_pin)) return null;
  return (
    <Alert tone="warn">
      <strong>eTIMS:</strong> {data.missing.length > 0 && <>{data.missing.length} bill(s) this year worth {kes(data.missing_cents)} have no eTIMS invoice from the supplier, so KRA will not allow them as expenses. Ask the suppliers for one. </>}
      {data.suppliers_without_pin.length > 0 && <>No KRA PIN for: {data.suppliers_without_pin.map((x: Json) => x.name).join(", ")}. </>}
      {!data.school_pin && <>Add your school's KRA PIN under Setup › School so suppliers can quote it on their invoices.</>}
    </Alert>
  );
}
