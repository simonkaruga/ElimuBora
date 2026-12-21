import { useState } from "react";
import { api, Json } from "../api";
import { Badge, Card, Empty, Field, Loading, Modal, Page, Stat, Status, useAction, useApi, useExpenseAccounts, useForm } from "../components/ui";
import { date, kes, toCents } from "../format";
import { useLookups } from "../lookups";

export default function Stores() {
  const { data, reload } = useApi("/ops/stock");
  const [act, setAct] = useState<{ kind: "receive" | "issue" | "count" | "history"; item: Json } | null>(null);
  const accts = useExpenseAccounts();
  const { f, bind, reset } = useForm({ name: "", unit: "kg", category: "", expense_account: "5100", reorder_level: "0" });
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const low = data.filter((i: Json) => i.low);
  return (
    <Page title="Stores" sub="Food and supplies in and out, at weighted average cost, posted to the books">
      <div className="grid g3">
        <Stat k="Value in store" v={kes(data.reduce((s: number, i: Json) => s + i.value_cents, 0))} />
        <Stat k="Items at or below re-order level" v={low.length} tone={low.length ? "warn" : undefined} s={low.map((i: Json) => i.name).join(", ")} />
      </div>
      <Card title="Add an item">
        <div className="form cols">
          <Field label="Item"><input {...bind("name")} /></Field><Field label="Unit"><input {...bind("unit")} /></Field>
          <Field label="Category"><input {...bind("category")} placeholder="Food, stationery…" /></Field>
          <Field label="Charged to when issued"><select {...bind("expense_account")}>{accts.map((a) => <option key={a.code} value={a.code}>{a.code} {a.name}</option>)}</select></Field>
          <Field label="Re-order level"><input {...bind("reorder_level")} /></Field>
          <div style={{ alignSelf: "end" }}><button className="btn primary" disabled={busy || !f.name} onClick={() => run(() => api("/ops/stock", { body: { ...f, reorder_level: Number(f.reorder_level) || 0, category: f.category || null } }), "Added").then(() => { reset(); reload(); })}>Add</button></div>
        </div>
      </Card>
      <Card pad={false} title="Stock">
        {data.length === 0 ? <Empty>No items yet.</Empty> : (
          <table><thead><tr><th>Item</th><th className="num">In store</th><th className="num">Avg cost</th><th className="num">Value</th><th></th></tr></thead>
            <tbody>{data.map((i: Json) => (
              <tr key={i.id}><td><strong>{i.name}</strong> <span className="muted small">{i.category}</span> {i.low && <Badge tone="amber">re-order</Badge>}</td>
                <td className="num">{i.qty_on_hand} {i.unit}</td><td className="num">{kes(i.avg_cost_cents)}</td><td className="num">{kes(i.value_cents)}</td>
                <td className="row">
                  <button className="btn sm" onClick={() => setAct({ kind: "receive", item: i })}>Receive</button>
                  <button className="btn sm" disabled={i.qty_on_hand <= 0} onClick={() => setAct({ kind: "issue", item: i })}>Issue</button>
                  <button className="btn sm ghost" onClick={() => setAct({ kind: "count", item: i })}>Count</button>
                  <button className="btn sm ghost" onClick={() => setAct({ kind: "history", item: i })}>History</button></td></tr>
            ))}</tbody></table>
        )}
      </Card>
      {act && act.kind !== "history" && <Move kind={act.kind} item={act.item} onClose={() => setAct(null)} onDone={() => { setAct(null); reload(); }} />}
      {act?.kind === "history" && <History id={act.item.id} onClose={() => setAct(null)} />}
    </Page>
  );
}

function Move({ kind, item, onClose, onDone }: { kind: "receive" | "issue" | "count"; item: Json; onClose: () => void; onDone: () => void }) {
  const lk = useLookups();
  const { data: suppliers } = useApi(kind === "receive" ? "/accounting/suppliers" : null);
  const { f, bind } = useForm({ qty: "", cost: "", how: "credit", supplier_id: "", paid_from: "petty_cash", supplier_ref: "", issued_to: "Kitchen", vote_head_id: "", counted: String(item.qty_on_hand), note: "" });
  const { busy, run } = useAction();
  const go = () => {
    const req = kind === "receive"
      ? api(`/ops/stock/${item.id}/receive`, { body: { qty: Number(f.qty), total_cost_cents: toCents(f.cost), supplier_id: f.how === "credit" ? Number(f.supplier_id) : null, paid_from: f.how === "cash" ? f.paid_from : null, supplier_ref: f.supplier_ref || null, note: f.note || null } })
      : kind === "issue"
        ? api(`/ops/stock/${item.id}/issue`, { body: { qty: Number(f.qty), issued_to: f.issued_to, vote_head_id: f.vote_head_id ? Number(f.vote_head_id) : null, note: f.note || null } })
        : api(`/ops/stock/${item.id}/count`, { body: { counted_qty: Number(f.counted), note: f.note || null } });
    run(() => req, "Saved").then((r) => r && onDone());
  };
  const titles = { receive: `Receive ${item.name}`, issue: `Issue ${item.name}`, count: `Count ${item.name}` };
  return (
    <Modal title={titles[kind]} onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy} onClick={go}>Save</button></>}>
      <div className="form">
        {kind === "count" ? (
          <><div className="muted">Books say {item.qty_on_hand} {item.unit}. Any difference is written off (or back) at average cost.</div><Field label={`Counted (${item.unit})`}><input {...bind("counted")} /></Field></>
        ) : <Field label={`Quantity (${item.unit})`} hint={kind === "issue" ? `${item.qty_on_hand} in store` : undefined}><input {...bind("qty")} /></Field>}
        {kind === "receive" && <>
          <Field label="Total cost (KES)"><input {...bind("cost")} /></Field>
          <Field label="Bought"><select {...bind("how")}><option value="credit">On credit from a supplier</option><option value="cash">Paid already</option></select></Field>
          {f.how === "credit" ? <div className="form cols"><Field label="Supplier"><select {...bind("supplier_id")}><option value="">Choose…</option>{suppliers?.map((s: Json) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field><Field label="Delivery / invoice no."><input {...bind("supplier_ref")} /></Field></div>
            : <Field label="Paid from"><select {...bind("paid_from")}><option value="petty_cash">Petty cash</option><option value="cash">Cash</option><option value="mpesa">M-Pesa</option><option value="bank">Bank</option></select></Field>}
        </>}
        {kind === "issue" && <div className="form cols">
          <Field label="Issued to"><input {...bind("issued_to")} /></Field>
          <Field label="Vote head"><select {...bind("vote_head_id")}><option value="">—</option>{lk?.voteHeads.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></Field>
        </div>}
        <Field label="Note"><input {...bind("note")} /></Field>
      </div>
    </Modal>
  );
}

function History({ id, onClose }: { id: number; onClose: () => void }) {
  const { data } = useApi(`/ops/stock/${id}/movements`);
  return (
    <Modal title={data ? `${data.item.name} · stock card` : "Stock card"} onClose={onClose} wide footer={<button className="btn" onClick={() => window.print()}>Print</button>}>
      {!data ? <Loading /> : data.movements.length === 0 ? <Empty>No movements.</Empty> : (
        <table><thead><tr><th>Date</th><th>Type</th><th className="num">Qty</th><th className="num">Value</th><th>To / note</th></tr></thead>
          <tbody>{data.movements.map((m: Json) => <tr key={m.id}><td>{date(m.move_date)}</td><td><Status s={m.kind} /></td><td className="num">{m.qty > 0 ? "+" : ""}{m.qty}</td><td className="num">{kes(m.value_cents)}</td><td>{m.issued_to} <span className="muted small">{m.note}</span></td></tr>)}</tbody></table>
      )}
    </Modal>
  );
}
