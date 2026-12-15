import { useState } from "react";
import { api, Json } from "../api";
import { Alert, Card, Empty, Field, Loading, Page, Stat, Status, Tabs, useAction, useApi } from "../components/ui";
import { dateTime, kes, label } from "../format";
import { useLookups } from "../lookups";

export default function Messages() {
  const [tab, setTab] = useState<"compose" | "log" | "notices">("compose");
  return (
    <Page title="Messages" sub="SMS and WhatsApp to parents, with the cost shown before you send">
      <Tabs value={tab} onChange={setTab} tabs={[["compose", "Send a message"], ["notices", "Notices"], ["log", "Message log"]]} />
      {tab === "compose" && <Compose />}
      {tab === "notices" && <Notices />}
      {tab === "log" && <Log />}
    </Page>
  );
}

function Compose() {
  const lk = useLookups();
  const [f, setF] = useState<Json>({ body: "", target: "all", grade_id: "", stream_id: "", channel: "sms" });
  const [preview, setPreview] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const body = (dry_run: boolean) => ({ ...f, grade_id: f.grade_id ? Number(f.grade_id) : null, stream_id: f.stream_id ? Number(f.stream_id) : null, dry_run });
  const grade = lk?.grades.find((g) => g.id === Number(f.grade_id));
  const segments = Math.max(1, Math.ceil(f.body.length / 160));
  return (
    <Card>
      <div className="form">
        <div className="form cols">
          <Field label="Send to">
            <select value={f.target} onChange={(e) => { setF({ ...f, target: e.target.value }); setPreview(null); }}>
              <option value="all">All parents</option><option value="grade">One grade</option><option value="stream">One class (stream)</option>
            </select>
          </Field>
          <Field label="Channel"><select value={f.channel} onChange={(e) => setF({ ...f, channel: e.target.value })}><option value="sms">SMS</option><option value="whatsapp">WhatsApp</option></select></Field>
          {f.target !== "all" && <Field label="Grade"><select value={f.grade_id} onChange={(e) => { setF({ ...f, grade_id: e.target.value, stream_id: "" }); setPreview(null); }}><option value="">—</option>{lk?.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select></Field>}
          {f.target === "stream" && <Field label="Stream"><select value={f.stream_id} onChange={(e) => { setF({ ...f, stream_id: e.target.value }); setPreview(null); }}><option value="">—</option>{grade?.streams.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>}
        </div>
        <Field label="Message" hint={`${f.body.length} characters · ${segments} SMS each · placeholders: {learner} {adm} {balance} {school}`}>
          <textarea value={f.body} onChange={(e) => { setF({ ...f, body: e.target.value }); setPreview(null); }} placeholder="Dear parent, school closes on Friday at 1pm for half term. {school}" />
        </Field>
        {preview && <Alert tone="info">{preview.messages} messages, about <strong>{kes(preview.cost_cents)}</strong>. Example: “{preview.preview}”</Alert>}
        <div className="toolbar">
          <button className="btn" disabled={busy || f.body.length < 2} onClick={() => run(async () => setPreview(await api("/messages/bulk", { body: body(true) })))}>Preview cost</button>
          <button className="btn primary" disabled={busy || !preview} onClick={() => run(() => api("/messages/bulk", { body: body(false) }), (r: Json) => `${r.messages} messages sent`).then((r) => r && setF({ ...f, body: "" }))}>Send</button>
        </div>
      </div>
    </Card>
  );
}

function Notices() {
  const lk = useLookups();
  const { data, reload } = useApi("/messages/notices");
  const [f, setF] = useState<Json>({ title: "", body: "", grade_id: "", also_sms: false });
  const { busy, run } = useAction();
  return (
    <div className="grid g2">
      <Card title="Post a notice to the parent app">
        <div className="form">
          <Field label="Title"><input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          <Field label="Notice"><textarea value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} /></Field>
          <Field label="For"><select value={f.grade_id} onChange={(e) => setF({ ...f, grade_id: e.target.value })}><option value="">Whole school</option>{lk?.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select></Field>
          <label className="check"><input type="checkbox" checked={f.also_sms} onChange={(e) => setF({ ...f, also_sms: e.target.checked })} /> Also send by SMS</label>
          <button className="btn primary" disabled={busy || !f.title || !f.body} onClick={() => run(() => api("/messages/notices", { body: { ...f, grade_id: f.grade_id ? Number(f.grade_id) : null } }), "Notice posted").then(() => { setF({ title: "", body: "", grade_id: "", also_sms: false }); reload(); })}>Post</button>
        </div>
      </Card>
      <Card title="Recent notices" pad={false}>
        {!data ? <Loading /> : data.length === 0 ? <Empty>No notices yet.</Empty> : data.map((n: Json) => (
          <div key={n.id} style={{ padding: "12px 20px", borderBottom: "1px solid var(--line-2)" }}><strong>{n.title}</strong> <span className="muted small">{dateTime(n.created_at)}</span><div>{n.body}</div></div>
        ))}
      </Card>
    </div>
  );
}

function Log() {
  const [kind, setKind] = useState("");
  const { data } = useApi(`/messages?limit=200${kind ? `&kind=${kind}` : ""}`);
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <div className="grid g4">
        <Stat k="All-time spend" v={kes(data.spend_cents)} />
        {Object.entries(data.by_status).map(([k, v]) => <Stat key={k} k={label(k)} v={v as number} tone={k === "failed" ? "bad" : undefined} />)}
      </div>
      <div className="toolbar"><select value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All kinds</option>{["receipt", "reminder", "absence", "notice"].map((k) => <option key={k} value={k}>{label(k)}</option>)}</select></div>
      <Card pad={false}>
        <div className="table-wrap"><table>
          <thead><tr><th>When</th><th>To</th><th>Kind</th><th>Message</th><th>Status</th><th className="num">Cost</th></tr></thead>
          <tbody>{data.items.map((m: Json) => (
            <tr key={m.id}><td>{dateTime(m.created_at)}</td><td>{m.to}</td><td>{label(m.kind)}</td><td style={{ maxWidth: 420 }}>{m.body}</td><td><Status s={m.status} />{m.error && <div className="muted small">{m.error}</div>}</td><td className="num">{kes(m.cost_cents)}</td></tr>
          ))}</tbody>
        </table></div>
      </Card>
    </div>
  );
}
