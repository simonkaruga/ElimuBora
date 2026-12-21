import { useState } from "react";
import { api, Json } from "../api";
import { LearnerPicker } from "../components/PaymentForms";
import { Card, Empty, Field, Loading, Meter, Page, Stat, useAction, useApi, useForm } from "../components/ui";
import { date } from "../format";

export default function Boarding() {
  const { data, reload } = useApi("/ops/dormitories");
  const [l, setL] = useState<Json | null>(null);
  const { f, bind, reset } = useForm({ name: "", gender: "M", capacity: "40", patron: "" });
  const [dorm, setDorm] = useState("");
  const [bed, setBed] = useState("");
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const beds = data.reduce((s: number, d: Json) => s + d.capacity, 0);
  const used = data.reduce((s: number, d: Json) => s + d.occupied, 0);
  return (
    <Page title="Boarding" sub="Dormitories, bed allocation, and boarding fees on the next invoice">
      <div className="grid g3">
        <Stat k="Boarders" v={used} />
        <Stat k="Beds" v={beds} s={`${beds - used} free`} />
        <Stat k="Dormitories" v={data.length} />
      </div>
      <div className="grid g2">
        <Card title="Allocate a bed">
          <div className="form">
            <Field label="Learner"><LearnerPicker value={l} onChange={setL} /></Field>
            <div className="form cols">
              <Field label="Dormitory"><select value={dorm} onChange={(e) => setDorm(e.target.value)}><option value="">Choose…</option>{data.map((d: Json) => <option key={d.id} value={d.id} disabled={d.free <= 0}>{d.name} ({d.free} free)</option>)}</select></Field>
              <Field label="Bed number"><input value={bed} onChange={(e) => setBed(e.target.value)} placeholder="12B" /></Field>
            </div>
            <button className="btn primary" disabled={busy || !l || !dorm} onClick={() => run(() => api("/ops/beds/allocate", { body: { learner_id: l!.id, dormitory_id: Number(dorm), bed_no: bed || null } }), "Allocated. Boarding fees will be on the next invoice.").then((r) => { if (r) { setL(null); setBed(""); reload(); } })}>Allocate</button>
          </div>
        </Card>
        <Card title="Add a dormitory">
          <div className="form cols">
            <Field label="Name"><input {...bind("name")} /></Field>
            <Field label="For"><select {...bind("gender")}><option value="M">Boys</option><option value="F">Girls</option><option value="mixed">Mixed</option></select></Field>
            <Field label="Beds"><input {...bind("capacity")} /></Field>
            <Field label="Patron / matron"><input {...bind("patron")} /></Field>
            <div style={{ alignSelf: "end" }}><button className="btn" disabled={busy || !f.name} onClick={() => run(() => api("/ops/dormitories", { body: { ...f, capacity: Number(f.capacity), patron: f.patron || null } }), "Added").then(() => { reset(); reload(); })}>Add</button></div>
          </div>
        </Card>
      </div>
      {data.length === 0 ? <Card><Empty>No dormitories yet.</Empty></Card> : data.map((d: Json) => (
        <Card key={d.id} pad={false} title={<>{d.name} <span className="muted small">{d.gender === "M" ? "Boys" : d.gender === "F" ? "Girls" : "Mixed"} · {d.patron || "no patron"} · {d.occupied}/{d.capacity}</span></>}
          actions={<div style={{ width: 160 }}><Meter pct={(d.occupied / d.capacity) * 100} tone={d.free <= 2 ? "amber" : undefined} /></div>}>
          {d.learners.length === 0 ? <Empty>Empty.</Empty> : (
            <table><thead><tr><th>Bed</th><th>Learner</th><th>Class</th><th>Since</th><th></th></tr></thead>
              <tbody>{d.learners.map((x: Json) => (
                <tr key={x.allocation_id}><td>{x.bed_no || "—"}</td><td>{x.name} <span className="muted small">{x.admission_no}</span></td><td>{x.grade} {x.stream}</td><td>{date(x.from_date)}</td>
                  <td><button className="btn sm ghost" onClick={() => confirm(`Release ${x.name}'s bed? They become a day scholar from the next invoice.`) && run(() => api(`/ops/beds/${x.allocation_id}/release`, { method: "POST" }), "Released").then(reload)}>Release</button></td></tr>
              ))}</tbody></table>
          )}
        </Card>
      ))}
    </Page>
  );
}
