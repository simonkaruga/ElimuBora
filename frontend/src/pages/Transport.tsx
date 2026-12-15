import { useState } from "react";
import { api, Json } from "../api";
import { LearnerPicker } from "../components/PaymentForms";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Page, Stat, Tabs, useAction, useApi, useForm } from "../components/ui";
import { date, kes, toCents } from "../format";
import { can, useAuth } from "../auth";
import { BusCheckIn } from "./BusCheckIn";

const MANAGE = ["director", "principal", "deputy", "bursar", "staff"];

export default function Transport() {
  const { me } = useAuth();
  const [tab, setTab] = useState<"checkin" | "routes" | "assign" | "vehicles">("checkin");
  return (
    <Page title="Transport" sub="Routes, pick-up points, who rides which bus, and route fees on the invoice">
      <Tabs value={tab} onChange={setTab} tabs={[["checkin", "Bus check-in"], ["routes", "Routes"], ...(can(me, ...MANAGE) ? [["assign", "Assign a learner"]] as ["assign", string][] : []), ["vehicles", "Vehicles"]]} />
      {tab === "checkin" && <BusCheckIn />}
      {tab === "routes" && <Routes />}
      {tab === "assign" && <Assign />}
      {tab === "vehicles" && <Vehicles />}
    </Page>
  );
}

function Routes() {
  const { data, reload } = useApi("/ops/routes");
  const [edit, setEdit] = useState<Json | null>(null);
  const [manifest, setManifest] = useState<number | null>(null);
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <div className="grid g3">
        <Stat k="Routes" v={data.filter((r: Json) => r.is_active).length} />
        <Stat k="Learners on transport" v={data.reduce((s: number, r: Json) => s + r.riders, 0)} />
      </div>
      <Card pad={false} title="Routes" actions={<button className="btn primary sm" onClick={() => setEdit({ name: "", vehicle_id: "", term_fee: "", stops: [{ name: "", pickup_time: "", fee: "" }] })}>Add route</button>}>
        {data.length === 0 ? <Empty>No routes yet.</Empty> : (
          <table><thead><tr><th>Route</th><th>Vehicle</th><th>Stops</th><th className="num">Term fee</th><th className="num">Riders</th><th></th></tr></thead>
            <tbody>{data.map((r: Json) => (
              <tr key={r.id}><td><strong>{r.name}</strong></td><td>{r.vehicle || <span className="muted">—</span>}</td><td className="small">{r.stops.map((s: Json) => s.name + (s.pickup_time ? ` ${s.pickup_time}` : "")).join(" → ")}</td>
                <td className="num">{kes(r.term_fee_cents)}</td><td className="num">{r.riders}{r.capacity ? ` / ${r.capacity}` : ""}</td>
                <td className="row"><button className="btn sm" onClick={() => setManifest(r.id)}>Manifest</button>
                  <button className="btn sm ghost" onClick={() => setEdit({ ...r, vehicle_id: r.vehicle_id ? String(r.vehicle_id) : "", term_fee: String(r.term_fee_cents / 100), stops: r.stops.map((s: Json) => ({ name: s.name, pickup_time: s.pickup_time || "", fee: s.fee_cents !== null ? String(s.fee_cents / 100) : "" })) })}>Edit</button></td></tr>
            ))}</tbody></table>
        )}
      </Card>
      <Alert tone="info">Fees: a learner on a route is billed the stop's fee if it has one, otherwise the route fee, in place of the standard transport line when term invoices are generated.</Alert>
      {edit && <RouteForm r={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); reload(); }} />}
      {manifest && <Manifest id={manifest} onClose={() => setManifest(null)} />}
    </div>
  );
}

function RouteForm({ r, onClose, onSaved }: { r: Json; onClose: () => void; onSaved: () => void }) {
  const { data: vehicles } = useApi("/ops/vehicles");
  const [f, setF] = useState<Json>(r);
  const { busy, run } = useAction();
  const setStop = (i: number, k: string, v: string) => setF({ ...f, stops: f.stops.map((s: Json, j: number) => (j === i ? { ...s, [k]: v } : s)) });
  const save = () => {
    const body = { name: f.name, vehicle_id: f.vehicle_id ? Number(f.vehicle_id) : null, term_fee_cents: toCents(f.term_fee || 0), is_active: true,
      stops: f.stops.filter((s: Json) => s.name).map((s: Json) => ({ name: s.name, pickup_time: s.pickup_time || null, fee_cents: s.fee === "" ? null : toCents(s.fee) })) };
    run(() => (r.id ? api(`/ops/routes/${r.id}`, { method: "PUT", body }) : api("/ops/routes", { body })), "Saved").then((x) => x && onSaved());
  };
  return (
    <Modal title={r.id ? `Edit ${r.name}` : "New route"} onClose={onClose} wide footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>Save</button></>}>
      <div className="form cols">
        <Field label="Route name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label="Vehicle"><select value={f.vehicle_id} onChange={(e) => setF({ ...f, vehicle_id: e.target.value })}><option value="">—</option>{vehicles?.map((v: Json) => <option key={v.id} value={v.id}>{v.reg_no} ({v.capacity} seats)</option>)}</select></Field>
        <Field label="Fee per term (KES)"><input value={f.term_fee} onChange={(e) => setF({ ...f, term_fee: e.target.value })} /></Field>
      </div>
      <table style={{ marginTop: 12 }}><thead><tr><th>Stop (in order)</th><th>Pick-up time</th><th>Own fee (KES, optional)</th><th></th></tr></thead>
        <tbody>{f.stops.map((s: Json, i: number) => (
          <tr key={i}><td><input value={s.name} onChange={(e) => setStop(i, "name", e.target.value)} /></td><td><input style={{ width: 90 }} value={s.pickup_time} placeholder="06:30" onChange={(e) => setStop(i, "pickup_time", e.target.value)} /></td>
            <td><input style={{ width: 110 }} value={s.fee} onChange={(e) => setStop(i, "fee", e.target.value)} /></td><td><button className="btn sm ghost" onClick={() => setF({ ...f, stops: f.stops.filter((_: Json, j: number) => j !== i) })}>✕</button></td></tr>
        ))}</tbody></table>
      <button className="btn sm" style={{ marginTop: 8 }} onClick={() => setF({ ...f, stops: [...f.stops, { name: "", pickup_time: "", fee: "" }] })}>Add stop</button>
    </Modal>
  );
}

function Manifest({ id, onClose }: { id: number; onClose: () => void }) {
  const { data } = useApi(`/ops/routes/${id}/manifest`);
  const [msg, setMsg] = useState("");
  const { busy, run } = useAction();
  return (
    <Modal title={data ? `Manifest · ${data.route.name}` : "Manifest"} onClose={onClose} wide footer={<button className="btn" onClick={() => window.print()}>Print</button>}>
      {!data ? <Loading /> : (
        <div className="stack">
          <div className="muted">{data.route.vehicle || "No vehicle"} · Driver {data.driver || "—"} {data.driver_phone || ""} · {data.learners.length} learners</div>
          {data.learners.length === 0 ? <Empty>No one on this route yet.</Empty> : (
            <table><thead><tr><th>Stop</th><th>Time</th><th>Learner</th><th>Class</th><th>Parent phone</th><th>Trips</th></tr></thead>
              <tbody>{data.learners.map((l: Json) => <tr key={l.id}><td>{l.stop || "—"}</td><td>{l.pickup_time}</td><td>{l.name} <span className="muted small">{l.admission_no}</span></td><td>{l.grade} {l.stream}</td><td>{l.guardian_phone}</td><td>{l.direction}</td></tr>)}</tbody></table>
          )}
          <div className="row no-print"><input style={{ flex: 1 }} value={msg} placeholder="SMS everyone on this route, e.g. Bus running 20 minutes late" onChange={(e) => setMsg(e.target.value)} />
            <button className="btn primary" disabled={busy || msg.length < 5} onClick={() => run(() => api(`/ops/routes/${id}/sms`, { body: { message: msg } }), (r) => `Sent to ${r.sent} parent(s)`).then(() => setMsg(""))}>Send SMS</button></div>
        </div>
      )}
    </Modal>
  );
}

function Assign() {
  const { data: routes } = useApi("/ops/routes");
  const [l, setL] = useState<Json | null>(null);
  const { data: current, reload } = useApi(l ? `/ops/learners/${l.id}/transport` : null);
  const { f, bind } = useForm({ route_id: "", stop_id: "", direction: "both" });
  const { busy, run } = useAction();
  const route = routes?.find((r: Json) => String(r.id) === f.route_id);
  return (
    <Card title="Put a learner on a route">
      <div className="form">
        <Field label="Learner"><LearnerPicker value={l} onChange={setL} autoFocus /></Field>
        {l && current !== undefined && <div className="muted">{current ? <>Now on <strong>{current.route}</strong>{current.stop && ` at ${current.stop}`} · billed {kes(current.fee_cents)} a term</> : "Not on transport."}</div>}
        {l && <div className="form cols">
          <Field label="Route"><select {...bind("route_id")}><option value="">Choose…</option>{routes?.map((r: Json) => <option key={r.id} value={r.id}>{r.name} ({r.riders}{r.capacity ? `/${r.capacity}` : ""})</option>)}</select></Field>
          <Field label="Stop"><select {...bind("stop_id")}><option value="">—</option>{route?.stops.map((s: Json) => <option key={s.id} value={s.id}>{s.name}{s.fee_cents !== null ? ` · ${kes(s.fee_cents)}` : ""}</option>)}</select></Field>
          <Field label="Trips"><select {...bind("direction")}><option value="both">Morning and evening</option><option value="morning">Morning only</option><option value="evening">Evening only</option></select></Field>
        </div>}
        {l && <div className="row">
          <button className="btn primary" disabled={busy || !f.route_id} onClick={() => run(() => api("/ops/routes/assign", { body: { learner_id: l.id, route_id: Number(f.route_id), stop_id: f.stop_id ? Number(f.stop_id) : null, direction: f.direction } }), (r) => `${l.full_name || l.name} is on ${r.route}`).then(reload)}>Assign</button>
          {current && <button className="btn" disabled={busy} onClick={() => run(() => api("/ops/routes/assign", { body: { learner_id: l.id, route_id: null } }), "Taken off transport").then(reload)}>Take off transport</button>}
        </div>}
      </div>
    </Card>
  );
}

function Vehicles() {
  const { data, reload } = useApi("/ops/vehicles");
  const { f, bind, reset } = useForm({ reg_no: "", name: "", capacity: "33", driver_name: "", driver_phone: "", insurance_expiry: "", inspection_expiry: "" });
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <Card title="Add a vehicle">
        <div className="form cols">
          <Field label="Registration"><input {...bind("reg_no")} placeholder="KDA 123A" /></Field><Field label="Name"><input {...bind("name")} placeholder="Bus 1" /></Field>
          <Field label="Seats"><input {...bind("capacity")} /></Field><Field label="Driver"><input {...bind("driver_name")} /></Field><Field label="Driver phone"><input {...bind("driver_phone")} /></Field>
          <Field label="Insurance expires"><input type="date" {...bind("insurance_expiry")} /></Field><Field label="NTSA inspection expires"><input type="date" {...bind("inspection_expiry")} /></Field>
          <div style={{ alignSelf: "end" }}><button className="btn primary" disabled={busy || !f.reg_no} onClick={() => run(() => api("/ops/vehicles", { body: { ...f, capacity: Number(f.capacity), insurance_expiry: f.insurance_expiry || null, inspection_expiry: f.inspection_expiry || null } }), "Added").then(() => { reset(); reload(); })}>Add</button></div>
        </div>
      </Card>
      <Card pad={false} title="Fleet">
        {data.length === 0 ? <Empty>No vehicles.</Empty> : (
          <table><thead><tr><th>Vehicle</th><th className="num">Seats</th><th>Driver</th><th>Insurance</th><th>Inspection</th></tr></thead>
            <tbody>{data.map((v: Json) => (
              <tr key={v.id}><td><strong>{v.reg_no}</strong> <span className="muted">{v.name}</span></td><td className="num">{v.capacity}</td><td>{v.driver_name} <span className="muted small">{v.driver_phone}</span></td>
                <td>{date(v.insurance_expiry)} {v.alerts.includes("insurance") && <Badge tone="red">renew</Badge>}</td><td>{date(v.inspection_expiry)} {v.alerts.includes("inspection") && <Badge tone="red">due</Badge>}</td></tr>
            ))}</tbody></table>
        )}
      </Card>
    </div>
  );
}
