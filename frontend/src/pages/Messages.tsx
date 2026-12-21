import { useState } from "react";
import { api, Json } from "../api";
import { Alert, Card, Empty, Field, Loading, Page, Stat, Status, Tabs, useAction, useApi, bulk } from "../components/ui";
import { has, useAuth } from "../auth";
import { Gate } from "../components/Upgrade";
import { dateTime, kes, label } from "../format";
import { useLookups } from "../lookups";

export default function Messages() {
  const { me } = useAuth();
  const [tab, setTab] = useState<"compose" | "log" | "notices" | "assistant">(has(me, "messaging") ? "compose" : "notices");
  return (
    <Page title="Messages" sub="SMS and WhatsApp to parents, with the cost shown before you send">
      <Tabs value={tab} onChange={setTab} tabs={[["compose", "Send a message"], ["notices", "Notices"], ["log", "Message log"], ["assistant", "Parent assistant"]]} />
      {tab === "compose" && <Gate feature="messaging"><Compose /></Gate>}
      {tab === "notices" && <Notices />}
      {tab === "log" && <Log />}
      {tab === "assistant" && <Gate feature="assistant"><Assistant /></Gate>}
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
          <button className="btn primary" disabled={busy || !preview} onClick={() => run(() => bulk("/messages/bulk", body(false)), (r: Json) => `${r.messages} messages sent`).then((r) => r && setF({ ...f, body: "" }))}>Send</button>
        </div>
      </div>
    </Card>
  );
}

function Notices() {
  const { me } = useAuth();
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
          {has(me, "messaging") && <label className="check"><input type="checkbox" checked={f.also_sms} onChange={(e) => setF({ ...f, also_sms: e.target.checked })} /> Also send by SMS</label>}
          <button className="btn primary" disabled={busy || !f.title || !f.body} onClick={() => run(() => api("/messages/notices", { body: { ...f, grade_id: f.grade_id ? Number(f.grade_id) : null } }), (r: Json) => r.job ? "Notice posted; the SMS are going out now" : "Notice posted").then(() => { setF({ title: "", body: "", grade_id: "", also_sms: false }); reload(); })}>Post</button>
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

/** Try the WhatsApp / SMS parent assistant as a parent would, and see how parents use it. */
function Assistant() {
  const { data: stats } = useApi("/assistant/stats");
  const { data: log, reload } = useApi<Json[]>("/assistant/log?limit=40");
  const [phone, setPhone] = useState("");
  const [text, setText] = useState("");
  const [chat, setChat] = useState<{ dir: "in" | "out"; text: string; intent?: string }[]>([]);
  const { busy, run } = useAction();
  const send = (t = text) => {
    if (!t.trim()) return;
    setChat((c) => [...c, { dir: "in", text: t }]);
    setText("");
    run(() => api("/assistant/try", { body: { phone, text: t } })).then((r) => {
      if (r) { setChat((c) => [...c, { dir: "out", text: r.reply, intent: r.intent }]); reload(); }
    });
  };
  const intents = stats ? Object.entries(stats.by_intent as Record<string, number>).sort((a, b) => b[1] - a[1]) : [];
  return (
    <div className="stack">
      <Alert tone="info">Parents can text the school's WhatsApp number or SMS shortcode in English, Swahili or Sheng: "balance", "nilipe 2000", "matokeo", "homework". The assistant answers from your live records and can send an M-Pesa prompt. {stats && !stats.whatsapp_live && "WhatsApp is not connected yet: set ELIMU_WHATSAPP_TOKEN and point Meta's webhook at /api/whatsapp/webhook."}</Alert>
      <div className="grid g2">
        <Card title="Try it as a parent">
          <div className="stack tight">
            <Field label="Parent's phone (must be on file for a learner here)"><input inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="0722 000 001" /></Field>
            <div className="chat">
              {chat.length === 0 && <div className="muted small" style={{ textAlign: "center" }}>Say "hi" to start. Nothing is sent and no M-Pesa prompt goes out from here.</div>}
              {chat.map((m, i) => <div key={i} className={`msg ${m.dir}`}>{m.text}{m.intent && <div className="meta">{label(m.intent)}</div>}</div>)}
            </div>
            <form className="row" onSubmit={(e) => { e.preventDefault(); send(); }}>
              <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Type a message" disabled={!phone} />
              <button className="btn primary" disabled={busy || !phone || !text.trim()}>Send</button>
            </form>
            <div className="row wrap">{["Hi", "balance", "salio", "pay 2000", "matokeo", "homework", "attendance"].map((x) => <button key={x} className="btn sm" disabled={!phone || busy} onClick={() => send(x)}>{x}</button>)}</div>
          </div>
        </Card>
        <div className="stack">
          {stats && <div className="grid g2">
            <Stat k={`Messages, last ${stats.days} days`} v={stats.messages} />
            <Stat k="Parents who used it" v={stats.parents} />
          </div>}
          <Card title="What parents ask">
            {intents.length === 0 ? <Empty>No conversations yet.</Empty> : intents.map(([k, n]) => (
              <div key={k} className="spread small" style={{ padding: "4px 0" }}><span>{label(k)}</span><strong>{n}</strong></div>
            ))}
          </Card>
        </div>
      </div>
      <Card pad={false} title="Recent conversations">
        {!log ? <Loading /> : log.length === 0 ? <Empty>None yet.</Empty> : (
          <table><thead><tr><th>When</th><th>Phone</th><th>Channel</th><th>Parent said</th><th>Reply</th></tr></thead>
            <tbody>{log.map((l) => <tr key={l.id}><td className="small">{dateTime(l.at)}</td><td>{l.phone}</td><td><Status s={l.channel} /></td><td>{l.text_in}</td><td className="small" style={{ maxWidth: 380, whiteSpace: "pre-wrap" }}>{l.text_out}</td></tr>)}</tbody></table>
        )}
      </Card>
    </div>
  );
}
