import { useState } from "react";
import { api, Json } from "../api";
import { can, useAuth } from "../auth";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Page, Stat, useAction, useApi } from "../components/ui";
import { date, kes, toCents, today } from "../format";

const CATS = ["land", "buildings", "furniture", "computers", "vehicles", "equipment", "books", "other"];
// Usual useful lives, as a starting point the bursar can change.
const LIFE: Record<string, string> = { land: "", buildings: "40", furniture: "8", computers: "3", vehicles: "5", equipment: "5", books: "4", other: "5" };
const lastMonthEnd = () => { const d = new Date(); d.setDate(0); return d.toISOString().slice(0, 10); };

export default function Assets() {
  const { me } = useAuth();
  const [status, setStatus] = useState("active");
  const { data, error, reload } = useApi(`/accounting/assets?status=${status}`);
  const [adding, setAdding] = useState(false);
  const [disposing, setDisposing] = useState<Json | null>(null);
  const [upto, setUpto] = useState(lastMonthEnd());
  const { busy, run } = useAction();
  const money = can(me, "director", "principal", "bursar");
  return (
    <Page title="Fixed assets" sub="What the school owns, where it is, who looks after it, and its value in the books"
      actions={money && <button className="btn primary" onClick={() => setAdding(true)}>Add asset</button>}>
      {!data ? <Loading error={error} /> : (
        <div className="stack">
          <div className="grid g3">
            <Stat k="Cost" v={kes(data.cost_cents)} />
            <Stat k="Book value" v={kes(data.book_value_cents)} s="after depreciation" />
            {money && <Card><div className="muted small">Charge depreciation to</div><div className="row"><input type="date" value={upto} max={today()} onChange={(e) => setUpto(e.target.value)} /><button className="btn sm" disabled={busy} onClick={() => run(() => api("/accounting/assets/depreciate", { body: { upto } }), (r) => r.total_cents ? `${kes(r.total_cents)} charged on ${r.assets} asset(s)` : "Nothing more to charge").then(reload)}>Run</button></div></Card>}
          </div>
          {data.categories.length > 0 && <div className="row wrap">{data.categories.map((c: Json) => <Badge key={c.category}>{c.category} · {c.count} · {kes(c.book_value_cents)}</Badge>)}</div>}
          <Card pad={false} title="Register" actions={<select value={status} onChange={(e) => setStatus(e.target.value)}><option value="active">In use</option><option value="disposed">Disposed</option><option value="all">All</option></select>}>
            {data.assets.length === 0 ? <Empty>No assets recorded. Start with buildings, vehicles and computers; land too, though it is not depreciated.</Empty> : (
              <div className="table-wrap"><table>
                <thead><tr><th>Tag</th><th>Asset</th><th>Where · who</th><th>Bought</th><th className="num">Cost</th><th className="num">Book value</th><th></th></tr></thead>
                <tbody>{data.assets.map((a: Json) => (
                  <tr key={a.id}>
                    <td><strong>{a.tag}</strong></td>
                    <td>{a.name}<div className="muted small">{a.category}{a.serial_no && ` · ${a.serial_no}`}{a.life_years ? ` · ${a.life_years} years` : a.rate_percent ? ` · ${a.rate_percent}% a year` : ""}</div></td>
                    <td>{a.location || "—"}<div className="muted small">{a.custodian || ""}</div></td>
                    <td>{date(a.acquired_on)}<div className="muted small">{a.funding}</div></td>
                    <td className="num">{kes(a.cost_cents)}</td>
                    <td className="num">{a.status === "disposed" ? <span className="muted">disposed {date(a.disposed_on)}</span> : kes(a.book_value_cents)}</td>
                    <td className="num">{a.status === "active" && money && <button className="btn sm ghost" onClick={() => setDisposing(a)}>Dispose</button>}</td>
                  </tr>))}</tbody>
              </table></div>
            )}
          </Card>
        </div>
      )}
      {adding && <AddAsset onClose={() => setAdding(false)} onDone={() => { setAdding(false); reload(); }} />}
      {disposing && <Dispose a={disposing} onClose={() => setDisposing(null)} onDone={() => { setDisposing(null); reload(); }} />}
    </Page>
  );
}

function AddAsset({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState<Json>({ tag: "", name: "", category: "computers", location: "", custodian: "", serial_no: "", acquired_on: today(), cost: "", salvage: "", life_years: LIFE.computers, method: "straight", rate_percent: "", paid_from: "bank" });
  const { busy, run } = useAction();
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value, ...(k === "category" && { life_years: LIFE[e.target.value] }) });
  const save = () => run(() => api("/accounting/assets", { body: { tag: f.tag, name: f.name, category: f.category, location: f.location || null, custodian: f.custodian || null, serial_no: f.serial_no || null, acquired_on: f.acquired_on, cost_cents: toCents(f.cost), salvage_cents: f.salvage ? toCents(f.salvage) : 0, life_years: f.method === "straight" && f.life_years ? Number(f.life_years) : null, method: f.method, rate_percent: f.method === "reducing" ? Number(f.rate_percent) : null, paid_from: f.paid_from } }), "Asset added").then((r) => r && onDone());
  const land = f.category === "land";
  return (
    <Modal wide title="Add an asset" onClose={onClose} footer={<button className="btn primary" disabled={busy || !f.tag || !f.name || !f.cost} onClick={save}>Add</button>}>
      <div className="form cols">
        <Field label="Tag number"><input value={f.tag} onChange={set("tag")} placeholder="COMP-014" /></Field>
        <Field label="Name"><input value={f.name} onChange={set("name")} /></Field>
        <Field label="Category"><select value={f.category} onChange={set("category")}>{CATS.map((c) => <option key={c}>{c}</option>)}</select></Field>
        <Field label="Serial or registration"><input value={f.serial_no} onChange={set("serial_no")} /></Field>
        <Field label="Location"><input value={f.location} onChange={set("location")} placeholder="Computer lab" /></Field>
        <Field label="Custodian"><input value={f.custodian} onChange={set("custodian")} placeholder="ICT teacher" /></Field>
        <Field label="Date acquired"><input type="date" value={f.acquired_on} onChange={set("acquired_on")} /></Field>
        <Field label="Cost (KES)"><input value={f.cost} onChange={set("cost")} inputMode="decimal" /></Field>
        <Field label="Paid from" hint="Donated and government-provided assets go to capital grants"><select value={f.paid_from} onChange={set("paid_from")}><option value="bank">Bank</option><option value="mpesa">M-Pesa</option><option value="cash">Cash</option><option value="payable">Owed to the supplier</option><option value="donation">Donated</option><option value="government">Provided by government</option><option value="opening">Already owned (opening balance)</option></select></Field>
        {!land && <Field label="Depreciation"><select value={f.method} onChange={set("method")}><option value="straight">Straight line</option><option value="reducing">Reducing balance</option></select></Field>}
        {!land && (f.method === "straight" ? <Field label="Useful life (years)"><input type="number" min={1} value={f.life_years} onChange={set("life_years")} /></Field> : <Field label="Rate per year (%)" hint="KRA wear-and-tear classes: computers 25%, vehicles 25%, furniture 10%"><input type="number" min={1} max={100} value={f.rate_percent} onChange={set("rate_percent")} /></Field>)}
        {!land && <Field label="Value at the end (KES)" hint="Usually 0"><input value={f.salvage} onChange={set("salvage")} inputMode="decimal" /></Field>}
      </div>
      {land && <Alert tone="info">Land is not depreciated.</Alert>}
    </Modal>
  );
}

function Dispose({ a, onClose, onDone }: { a: Json; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ disposed_on: today(), proceeds: "", received_into: "bank", note: "" });
  const { busy, run } = useAction();
  return (
    <Modal title={`Dispose of ${a.tag} · ${a.name}`} onClose={onClose} footer={<button className="btn primary" disabled={busy} onClick={() => run(() => api(`/accounting/assets/${a.id}/dispose`, { body: { disposed_on: f.disposed_on, proceeds_cents: f.proceeds ? toCents(f.proceeds) : 0, received_into: f.received_into, note: f.note || null } }), (r) => r.gain_cents >= 0 ? `Disposed; gain ${kes(r.gain_cents)}` : `Disposed; loss ${kes(-r.gain_cents)}`).then((r) => r && onDone())}>Dispose</button>}>
      <div className="form">
        <p className="muted small" style={{ margin: 0 }}>Book value now {kes(a.book_value_cents)}. Depreciation is brought up to the disposal date first; the rest is a gain or a loss.</p>
        <div className="form cols">
          <Field label="Date"><input type="date" value={f.disposed_on} max={today()} onChange={(e) => setF({ ...f, disposed_on: e.target.value })} /></Field>
          <Field label="Sold for (KES)" hint="0 if written off or stolen"><input value={f.proceeds} inputMode="decimal" onChange={(e) => setF({ ...f, proceeds: e.target.value })} /></Field>
          {f.proceeds && <Field label="Received into"><select value={f.received_into} onChange={(e) => setF({ ...f, received_into: e.target.value })}><option value="bank">Bank</option><option value="mpesa">M-Pesa</option><option value="cash">Cash</option></select></Field>}
        </div>
        <Field label="Note (board minute, police abstract…)"><input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
      </div>
    </Modal>
  );
}
