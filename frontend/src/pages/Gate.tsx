import { FormEvent, useEffect, useRef, useState } from "react";
import { api, ApiError, Json, outbox } from "../api";
import { can, useAuth } from "../auth";
import { AuthImg } from "../components/Documents";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, Page, Tabs, useAction, useApi } from "../components/ui";
import { date, today } from "../format";

type Tab = "scan" | "log" | "staff" | "setup";
const OFFICE = ["director", "principal", "deputy"];
const clock = (s: string) => new Date(s).toLocaleTimeString("en-KE", { hour: "2-digit", minute: "2-digit" });
const METHOD: Record<string, string> = { fingerprint: "Fingerprint", face: "Face", card: "Card", pin: "PIN", typed: "Typed", other: "Scanner" };

export default function Gate() {
  const { me } = useAuth();
  const office = can(me, ...OFFICE);
  const [tab, setTab] = useState<Tab>("scan");
  const tabs: [Tab, string][] = [["scan", "Gate scanner"], ["log", "Today at the gate"],
    ...(can(me, ...OFFICE, "bursar") ? [["staff", "Staff clock-in"]] as [Tab, string][] : []),
    ...(can(me, ...OFFICE, "staff") ? [["setup", "Scanners & cards"]] as [Tab, string][] : [])];
  return (
    <Page title="Gate & scanners" sub="Fingerprint, face and card scanners mark learners present and clock staff in. The gate scanner below works with a USB card reader, or by typing an admission number, even offline.">
      <Tabs value={tab} onChange={setTab} tabs={tabs} />
      {tab === "scan" && <Scanner />}
      {tab === "log" && <Log />}
      {tab === "staff" && <StaffReport />}
      {tab === "setup" && <Setup office={office} />}
    </Page>
  );
}

/** A short sound, so the guard knows without looking: one high beep for a match, two low ones for a problem. */
function beep(ok: boolean) {
  try {
    const ctx = new AudioContext();
    (ok ? [0] : [0, 0.18]).forEach((t) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = ok ? 1320 : 330;
      g.gain.value = 0.08;
      o.connect(g).connect(ctx.destination);
      o.start(ctx.currentTime + t);
      o.stop(ctx.currentTime + t + 0.12);
    });
    setTimeout(() => ctx.close(), 600);
  } catch { /* no sound on this device */ }
}

const initials = (n?: string) => (n || "").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();

type Result = { ok: boolean; id?: number; has_photo?: boolean; queued?: boolean; name?: string; detail?: string; number?: string; direction?: string; at?: string; message?: string; kind?: string; boarder?: boolean };

function Scanner() {
  const [code, setCode] = useState("");
  const [dir, setDir] = useState("auto");
  const [last, setLast] = useState<Result | null>(null);
  const [recent, setRecent] = useState<Result[]>([]);
  const ref = useRef<HTMLInputElement>(null);
  const keys = useRef<number[]>([]);
  useEffect(() => { ref.current?.focus(); }, []);
  const show = (r: Result) => { setLast(r); setRecent((x) => [r, ...x].slice(0, 12)); beep(r.ok); };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const value = code.trim();
    const k = keys.current;
    const typed = !(k.length >= 4 && k[k.length - 1] - k[0] < 400); // a card reader types the whole number at once
    setCode(""); keys.current = [];
    if (!value) return;
    const body = { code: value, direction: dir, typed, at: new Date().toISOString() };
    const queue = () => {
      outbox.add({ path: "/gate/scan", method: "POST", body, label: `Gate scan ${value}` });
      show({ ok: true, queued: true, number: value, message: "Saved on this device. It is sent when the connection returns." });
    };
    if (!navigator.onLine) return queue();
    try {
      const r = await api("/gate/scan", { body });
      show({ ok: true, ...r, message: r.repeat ? "Already scanned" : undefined });
    } catch (ex) {
      if (!(ex instanceof ApiError)) return queue();
      show({ ok: false, number: value, message: ex.message });
    } finally { ref.current?.focus(); }
  };
  return (
    <div className="grid g2">
      <Card title="Scan">
        <form className="form" onSubmit={submit}>
          <div className="seg" style={{ justifySelf: "start" }}>
            {[["auto", "In or out"], ["in", "Only in"], ["out", "Only out"]].map(([k, l]) => <button type="button" key={k} className={dir === k ? "on" : ""} onClick={() => { setDir(k); ref.current?.focus(); }}>{l}</button>)}
          </div>
          <input ref={ref} className="gate-input" value={code} autoComplete="off" inputMode="text" aria-label="Card number or admission number"
            placeholder="Tap a card or type a number"
            onKeyDown={(e) => { if (e.key !== "Enter") keys.current.push(e.timeStamp); }}
            onChange={(e) => setCode(e.target.value)} onBlur={() => setTimeout(() => { if (!document.querySelector(".overlay")) ref.current?.focus(); }, 200)} />
          <p className="muted small" style={{ margin: 0 }}>"In or out" counts a person's first scan of the day as in, the next as out, and so on.</p>
        </form>
        {last && (
          <div className={`gate-result ${!last.ok ? "bad" : last.queued ? "wait" : last.direction}`} role="status" aria-live="assertive">
            {last.ok && !last.queued ? <>
              {last.kind === "learner" && last.id && (last.has_photo
                ? <AuthImg className="gate-photo" path={`/learners/${last.id}/photo`} alt={`Photo of ${last.name}`} />
                : <div className="gate-photo none" aria-hidden="true">{initials(last.name)}</div>)}
              <div className="gate-dir">{last.direction === "in" ? "IN" : "OUT"} <span>{last.at && clock(last.at)}</span></div>
              <div className="gate-name">{last.name}</div>
              <div>{[last.number, last.detail, last.kind === "staff" ? "Staff" : last.boarder ? "Boarder" : null].filter(Boolean).join(" · ")}</div>
              {last.message && <div className="small">{last.message}</div>}
            </> : <>
              <div className="gate-name">{last.number}</div>
              <div>{last.message}</div>
            </>}
          </div>
        )}
      </Card>
      <Card title="Scanned here">
        {recent.length === 0 ? <Empty>Scans from this screen show here.</Empty> : (
          <table><tbody>{recent.map((r, i) => (
            <tr key={i}>
              <td>{r.ok && !r.queued ? <strong>{r.name}</strong> : r.number}<div className="muted small">{r.ok && !r.queued ? r.number : r.message}</div></td>
              <td className="num">{r.queued ? <Badge tone="amber">waiting</Badge> : !r.ok ? <Badge tone="red">not found</Badge> : <Badge tone={r.direction === "in" ? "green" : "blue"}>{r.direction} {r.at && clock(r.at)}</Badge>}</td>
            </tr>))}</tbody></table>
        )}
      </Card>
    </div>
  );
}

function Log() {
  const [day, setDay] = useState(today());
  const [who, setWho] = useState("all");
  const { data, error, reload } = useApi(`/gate/log?day=${day}&who=${who}`, [day, who]);
  useEffect(() => { const t = setInterval(reload, 30000); return () => clearInterval(t); }, [reload]);
  return (
    <Card title={data ? `${data.scans.length} scans · ${data.learners_in} learners in school` : "Scans"} actions={<>
      <select value={who} onChange={(e) => setWho(e.target.value)} style={{ width: "auto" }}>
        <option value="all">Everyone</option><option value="learners">Learners</option><option value="staff">Staff</option><option value="unknown">Not linked</option>
      </select>
      <input type="date" value={day} max={today()} onChange={(e) => setDay(e.target.value)} style={{ width: "auto" }} />
    </>}>
      {!data ? <Loading error={error} /> : <>
        {data.unknown.length > 0 && <Alert tone="warn">These cards or scanner IDs matched nobody: {data.unknown.join(", ")}. Link them under Scanners & cards.</Alert>}
        {data.scans.length === 0 ? <Empty>No scans on {date(day)}.</Empty> : (
          <table>
            <thead><tr><th>Time</th><th>Who</th><th>In / out</th><th>How</th><th>Where</th></tr></thead>
            <tbody>{data.scans.map((s: Json) => (
              <tr key={s.id}>
                <td>{clock(s.at)}</td>
                <td>{s.name ? <><strong>{s.name}</strong><div className="muted small">{[s.number, s.detail, s.kind === "staff" ? "Staff" : null].filter(Boolean).join(" · ")}</div></> : <span className="muted">{s.number} (not linked)</span>}</td>
                <td><Badge tone={s.direction === "in" ? "green" : "blue"}>{s.direction}</Badge></td>
                <td>{METHOD[s.method] || s.method}</td>
                <td>{s.device || "—"}</td>
              </tr>))}</tbody>
          </table>
        )}
      </>}
    </Card>
  );
}

function StaffReport() {
  const first = new Date(); first.setDate(1);
  const [range, setRange] = useState({ start: first.toISOString().slice(0, 10), end: today() });
  const { data, error } = useApi(`/gate/staff-report?start=${range.start}&end=${range.end}`, [range.start, range.end]);
  return (
    <Card title="Staff clock-in" actions={<>
      <input type="date" value={range.start} onChange={(e) => setRange({ ...range, start: e.target.value })} style={{ width: "auto" }} aria-label="From" />
      <input type="date" value={range.end} max={today()} onChange={(e) => setRange({ ...range, end: e.target.value })} style={{ width: "auto" }} aria-label="To" />
      <button className="btn sm no-print" onClick={() => window.print()}>Print</button>
    </>}>
      {!data ? <Loading error={error} /> : data.length === 0 ? <Empty>No staff scans in these dates. Staff are matched by their staff number, or by a card linked to them.</Empty> : (
        <table>
          <thead><tr><th>Day</th><th>Name</th><th>First in</th><th>Last out</th><th></th></tr></thead>
          <tbody>{data.map((r: Json) => (
            <tr key={`${r.staff_id}-${r.day}`}>
              <td>{date(r.day)}</td><td>{r.name}{r.staff_no && <span className="muted small"> {r.staff_no}</span>}</td>
              <td>{r.first_in || "—"}</td><td>{r.last_out || "—"}</td>
              <td>{r.late && <Badge tone="amber">late</Badge>}</td>
            </tr>))}</tbody>
        </table>
      )}
    </Card>
  );
}

function Setup({ office }: { office: boolean }) {
  return (
    <div className="stack">
      {office && <Devices />}
      <Cards />
      {office && <GateSettings />}
    </div>
  );
}

function Devices() {
  const { data, error, reload } = useApi("/gate/devices");
  const [edit, setEdit] = useState<Json | null>(null);
  const [key, setKey] = useState<string | null>(null);
  const { busy, run } = useAction();
  const save = () => run(async () => {
    const body = { name: edit.name, kind: edit.kind, serial_no: edit.serial_no || null, direction: edit.direction, allowed_ip: edit.allowed_ip || null, is_active: edit.is_active };
    const r = await api(edit.id ? `/gate/devices/${edit.id}` : "/gate/devices", { method: edit.id ? "PUT" : "POST", body });
    setEdit(null); reload();
    if (r.key) setKey(r.key);
  }, "Scanner saved");
  const host = location.hostname;
  return (
    <Card title="Scanners" actions={<button className="btn sm primary" onClick={() => setEdit({ name: "", kind: "zkteco", serial_no: "", direction: "auto", allowed_ip: "", is_active: true })}>Add a scanner</button>}>
      {!data ? <Loading error={error} /> : data.length === 0 ? (
        <Empty>No scanners yet. Fingerprint and face scanners that support ZKTeco's push ("ADMS" or "Cloud server") work with ElimuBora. Enrol each learner on the scanner with their admission number as the user ID, and each member of staff with their staff number, and the scans match them with no more setup.</Empty>
      ) : (
        <table>
          <thead><tr><th>Name</th><th>Kind</th><th>In / out</th><th>Last heard from</th><th></th></tr></thead>
          <tbody>{data.map((d: Json) => (
            <tr key={d.id}>
              <td><strong>{d.name}</strong>{d.serial_no && <div className="muted small">Serial {d.serial_no}</div>}
                {d.kind === "zkteco" && !d.allowed_ip && (
                  <div className="small" style={{ marginTop: 4 }}>
                    <Badge tone="amber">open to any address</Badge> Anyone who copies the serial number could send false scans.{" "}
                    {d.last_ip
                      ? <button className="btn sm" disabled={busy} onClick={() => confirm(`Accept scans for ${d.name} only from ${d.last_ip}? If the school's internet address changes, the scanner stops until you edit this.`) && run(async () => { await api(`/gate/devices/${d.id}`, { method: "PUT", body: { name: d.name, kind: d.kind, serial_no: d.serial_no, direction: d.direction, allowed_ip: d.last_ip, is_active: d.is_active } }); reload(); }, "Scanner locked to its address")}>Accept only {d.last_ip}</button>
                      : <span className="muted">Once it has sent its first scan you can lock it to the school's address.</span>}
                  </div>)}
              </td>
              <td>{d.kind === "zkteco" ? "Fingerprint / face (ZKTeco)" : "Card reader / other system"}</td>
              <td>{d.direction === "auto" ? "In or out" : `Only ${d.direction}`}</td>
              <td>{!d.is_active ? <Badge tone="red">off</Badge> : d.last_seen_at ? <>{new Date(d.last_seen_at).toLocaleString("en-KE")}</> : <Badge tone="amber">not yet</Badge>}</td>
              <td className="num" style={{ whiteSpace: "nowrap" }}>
                <button className="btn sm" onClick={() => setEdit({ ...d, serial_no: d.serial_no || "", allowed_ip: d.allowed_ip || "" })}>Edit</button>{" "}
                {d.kind === "reader" && <button className="btn sm" disabled={busy} onClick={() => confirm("Make a new key? The reader stops working until it has the new one.") && run(async () => setKey((await api(`/gate/devices/${d.id}/new-key`, { method: "POST" })).key))}>New key</button>}{" "}
                <button className="btn sm ghost" disabled={busy} onClick={() => confirm(`Remove ${d.name}? Its past scans stay.`) && run(async () => { await api(`/gate/devices/${d.id}`, { method: "DELETE" }); reload(); }, "Scanner removed")}>Remove</button>
              </td>
            </tr>))}</tbody>
        </table>
      )}
      {edit && (
        <Modal title={edit.id ? "Edit scanner" : "Add a scanner"} onClose={() => setEdit(null)}
          footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn primary" disabled={busy || edit.name.trim().length < 2} onClick={save}>Save scanner</button></>}>
          <div className="form">
            <Field label="Name"><input value={edit.name} placeholder="Main gate" onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></Field>
            {!edit.id && <Field label="Kind"><select value={edit.kind} onChange={(e) => setEdit({ ...edit, kind: e.target.value })}>
              <option value="zkteco">Fingerprint or face scanner (ZKTeco push)</option>
              <option value="reader">Card reader or another attendance system (sends with a key)</option>
            </select></Field>}
            {edit.kind === "zkteco" && <>
              <Field label="Serial number" hint="On the label, or on the scanner under Menu › System Info"><input value={edit.serial_no} onChange={(e) => setEdit({ ...edit, serial_no: e.target.value })} /></Field>
              <Alert tone="info">On the scanner, open Comm. › Cloud Server Setting and set the server address to <strong>{host}</strong>, port 443 with HTTPS on. Use a scanner that supports HTTPS: ElimuBora does not accept attendance sent unencrypted.</Alert>
            </>}
            {edit.kind === "reader" && !edit.id && <Alert tone="info">After saving you see the reader's key once. The reader sends scans to <strong>https://{host}/api/gate/punch</strong> with the key in the X-Device-Key header.</Alert>}
            <Field label="Counts scans as"><select value={edit.direction} onChange={(e) => setEdit({ ...edit, direction: e.target.value })}>
              <option value="auto">In or out (first scan of the day in, next out)</option><option value="in">Always in (an entrance)</option><option value="out">Always out (an exit)</option>
            </select></Field>
            <Field label="Only accept scans from this internet address (optional)" hint="The school's fixed public IP, if it has one: scans from elsewhere are refused"><input value={edit.allowed_ip} onChange={(e) => setEdit({ ...edit, allowed_ip: e.target.value })} /></Field>
            {edit.id && <label className="row" style={{ gap: 8 }}><input type="checkbox" checked={edit.is_active} onChange={(e) => setEdit({ ...edit, is_active: e.target.checked })} /> Scanner is on</label>}
          </div>
        </Modal>
      )}
      {key && (
        <Modal title="The reader's key" onClose={() => setKey(null)} footer={<button className="btn primary" onClick={() => setKey(null)}>I have copied it</button>}>
          <p>Put this key in the reader's settings now. It is not shown again: if it is lost, make a new one.</p>
          <p className="secret" style={{ userSelect: "all" }}>{key}</p>
        </Modal>
      )}
    </Card>
  );
}

function Cards() {
  const [q, setQ] = useState("");
  const { data, error, reload } = useApi(`/gate/tags${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ""}`, [q]);
  const [linking, setLinking] = useState(false);
  const { busy, run } = useAction();
  return (
    <Card title="Cards and scanner IDs" actions={<>
      <input placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 180 }} aria-label="Search cards" />
      <button className="btn sm primary" onClick={() => setLinking(true)}>Link a card</button>
    </>}>
      <p className="muted small" style={{ marginTop: 0 }}>A scanner ID that is an admission number or a staff number needs no link. Link cards, and any other IDs, here.</p>
      {!data ? <Loading error={error} /> : data.length === 0 ? <Empty>No cards linked{q ? " match" : " yet"}.</Empty> : (
        <table><tbody>{data.map((t: Json) => (
          <tr key={t.id}>
            <td><code>{t.code}</code></td>
            <td><strong>{t.name}</strong> <span className="muted small">{t.number}{t.kind === "staff" && " · staff"}</span></td>
            <td className="num"><button className="btn sm ghost" disabled={busy} onClick={() => confirm(`Unlink card ${t.code} from ${t.name}?`) && run(async () => { await api(`/gate/tags/${t.id}`, { method: "DELETE" }); reload(); }, "Card unlinked")}>Unlink</button></td>
          </tr>))}</tbody></table>
      )}
      {linking && <LinkCard onClose={() => setLinking(false)} onDone={reload} />}
    </Card>
  );
}

function LinkCard({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [q, setQ] = useState("");
  const [person, setPerson] = useState<Json | null>(null);
  const [code, setCode] = useState("");
  const { data } = useApi(q.trim().length >= 2 && !person ? `/gate/people?q=${encodeURIComponent(q.trim())}` : null, [q, person]);
  const { busy, run } = useAction();
  const cardRef = useRef<HTMLInputElement>(null);
  useEffect(() => { if (person) cardRef.current?.focus(); }, [person]);
  const save = (e?: FormEvent) => {
    e?.preventDefault();
    if (!person || !code.trim()) return;
    run(async () => {
      await api("/gate/tags", { body: { code: code.trim(), [person.kind === "learner" ? "learner_id" : "staff_id"]: person.id } });
      onDone(); setPerson(null); setQ(""); setCode("");
    }, "Card linked. Link the next one, or close.");
  };
  return (
    <Modal title="Link a card" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Close</button><button className="btn primary" disabled={busy || !person || !code.trim()} onClick={() => save()}>Link card</button></>}>
      <div className="form">
        {!person ? <>
          <Field label="Learner or member of staff"><input autoFocus value={q} placeholder="Name, admission or staff number" onChange={(e) => setQ(e.target.value)} /></Field>
          {data && (data.length === 0 ? <p className="muted small">Nobody found.</p> : (
            <div className="stack tight">{data.map((p: Json) => (
              <button key={`${p.kind}-${p.id}`} className="btn" style={{ justifyContent: "space-between" }} onClick={() => setPerson(p)}>
                <span>{p.name}</span><span className="muted small">{p.number}{p.kind === "staff" && " · staff"}</span>
              </button>))}</div>
          ))}
        </> : <>
          <div className="spread"><strong>{person.name} <span className="muted small">{person.number}</span></strong><button className="btn sm ghost" onClick={() => setPerson(null)}>Change</button></div>
          <form onSubmit={save}><Field label="Card number" hint="Tap the card on the USB reader, or type the number printed on it"><input ref={cardRef} value={code} autoComplete="off" onChange={(e) => setCode(e.target.value)} /></Field></form>
        </>}
      </div>
    </Modal>
  );
}

function GateSettings() {
  const { data, reload } = useApi("/gate/settings");
  const [f, setF] = useState<Json | null>(null);
  const { busy, run } = useAction();
  useEffect(() => { if (data) setF({ late_after: data.late_after || "", tell_parents: data.tell_parents }); }, [data]);
  if (!f) return null;
  return (
    <Card title="Gate rules" actions={<button className="btn sm primary" disabled={busy} onClick={() => run(async () => { await api("/gate/settings", { method: "PUT", body: { late_after: f.late_after || null, tell_parents: f.tell_parents } }); reload(); }, "Gate rules saved")}>Save</button>}>
      <div className="form cols">
        <Field label="Late after" hint="A learner who first scans in after this time is marked late. Leave blank to never mark late."><input type="time" value={f.late_after} onChange={(e) => setF({ ...f, late_after: e.target.value })} /></Field>
        <Field label="Tell parents when their child arrives and leaves" hint="Once in and once out a day. SMS is charged per message.">
          <select value={f.tell_parents} onChange={(e) => setF({ ...f, tell_parents: e.target.value })}>
            <option value="off">No</option><option value="app">In the parent app only (free)</option><option value="sms">In the app and by SMS</option>
          </select>
        </Field>
      </div>
      <p className="muted small" style={{ marginBottom: 0 }}>A learner's first scan in marks them present for the day. If a teacher has already marked the register, the teacher's mark stands.</p>
    </Card>
  );
}

