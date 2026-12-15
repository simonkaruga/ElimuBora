import { useState } from "react";
import { api, Json } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, toast, useAction, useApi } from "../components/ui";
import { date, today } from "../format";

const longDay = (d: string) => new Date(`${d}T12:00`).toLocaleDateString("en-KE", { weekday: "long", day: "numeric", month: "long" });

/** The lessons the person signed in is covering. Shows nothing when there are none. */
export function MyCovers() {
  const { data } = useApi<Json[]>("/timetable/cover/my");
  if (!data?.length) return null;
  return (
    <div className="no-print"><Card pad={false} title="You are covering">
      <table><tbody>{data.map((c) => (
        <tr key={c.id}><td style={{ whiteSpace: "nowrap" }}>{c.day === today() ? <strong>Today</strong> : longDay(c.day)}<div className="muted small">{c.start}–{c.end}</div></td>
          <td><strong>{c.classes}</strong> {c.subject}<div className="muted small">for {c.absent}{c.room ? ` · ${c.room}` : ""}{c.note ? ` · ${c.note}` : ""}</div></td></tr>
      ))}</tbody></table>
    </Card></div>
  );
}

/** Who is away on a day, the lessons that leaves open, and who takes them. */
export function Cover() {
  const { me } = useAuth();
  const [day, setDay] = useState(today());
  const [adding, setAdding] = useState(false);
  const { data, error, reload } = useApi(`/timetable/cover?day=${day}`);
  const { busy, run } = useAction();
  const d = data?.day === day ? data : null;
  const over = day < today();
  const open = d?.lessons.filter((x: Json) => !x.cover).length || 0;
  const untold = d?.lessons.filter((x: Json) => x.cover?.cover_id && !x.cover.notified_at).length || 0;
  const fill = () => run(() => api("/timetable/cover/fill", { body: { day } })).then((r) => {
    if (!r) return;
    const left = r.lessons.filter((x: Json) => !x.cover).length;
    toast(left ? `${r.filled} filled; nobody is free for ${left}` : `${r.filled} lesson${r.filled === 1 ? "" : "s"} filled`, left > 0);
    reload();
  });
  const tell = () => run(() => api("/timetable/cover/notify", { body: { day } })).then((r) => {
    if (!r) return;
    toast(r.failed.length ? `Could not text ${r.failed.join(", ")}` : `${r.sent} teacher${r.sent === 1 ? "" : "s"} told by SMS`, r.failed.length > 0);
    reload();
  });
  const back = (a: Json) => confirm(`Remove this absence of ${a.name}?`) && run(() => api(`/timetable/absences/${a.id}`, { method: "DELETE" })).then(() => reload());
  const clear = (c: Json) => run(() => api(`/timetable/cover/${c.id}`, { method: "DELETE" })).then(() => reload());
  return (
    <>
      <div className="toolbar no-print">
        <input aria-label="Day" type="date" style={{ width: "auto" }} value={day} onChange={(e) => e.target.value && setDay(e.target.value)} />
        <button className="btn primary" onClick={() => setAdding(true)} disabled={!d}>Mark a teacher away</button>
        {d && !over && open > 0 && <button className="btn" disabled={busy} onClick={fill}>Fill {open} open lesson{open > 1 ? "s" : ""}</button>}
        {!over && untold > 0 && <button className="btn" disabled={busy} onClick={tell}>Text the covering teachers</button>}
        {d?.lessons.length > 0 && <button className="btn" onClick={() => window.print()}>Print</button>}
      </div>
      {!d ? <Loading error={error} /> : (
        <>
          {!d.timetable && <Alert tone="warn">Publish a timetable first: cover is worked out from the live one.</Alert>}
          <div className="no-print"><Card pad={false} title={`Away on ${longDay(day)}`}>
            {d.absences.length === 0 ? <Empty>Nobody is marked away.</Empty> : (
              <table><tbody>{d.absences.map((a: Json) => (
                <tr key={`${a.source}${a.id}${a.user_id}`}><td><strong>{a.name}</strong></td><td>{a.start ? `${a.start}–${a.end}` : "All day"}{a.start_date !== a.end_date && <span className="muted small"> · {date(a.start_date)} to {date(a.end_date)}</span>}</td><td className="muted">{a.reason}</td>
                  <td className="num">{a.id ? <button className="btn sm ghost" onClick={() => back(a)}>Remove</button> : <span className="muted small">from Staff &amp; leave</span>}</td></tr>
              ))}</tbody></table>
            )}
          </Card></div>
          {d.not_needed.length > 0 && <div className="no-print"><Card pad={false} title="Cover no longer needed">
            <table><tbody>{d.not_needed.map((c: Json) => <tr key={c.id}><td>{c.start}</td><td>{c.classes} {c.subject}</td><td>{c.cover || c.note}</td><td className="num"><button className="btn sm" disabled={busy} onClick={() => clear(c)}>{c.notified_at ? "Clear and tell them" : "Clear"}</button></td></tr>)}</tbody></table>
          </Card></div>}
          {d.absences.length > 0 && d.timetable && <div className="no-print"><Card pad={false} title="Lessons to cover">
            {d.lessons.length === 0 ? <Empty>They have no lessons on {d.weekday}.</Empty> : (
              <div className="table-wrap"><table><thead><tr><th>Time</th><th>Class</th><th>Teacher away</th><th style={{ minWidth: 300 }}>Covered by</th><th></th></tr></thead>
                <tbody>{d.lessons.map((x: Json) => <Row key={`${x.absent_id}${x.start}${x.cover?.id || ""}${x.cover?.cover_id || ""}`} x={x} day={day} over={over} reload={reload} />)}</tbody></table></div>
            )}
          </Card></div>}
          <div className="print-only cover-sheet">
            <h1>Cover list</h1><p>{me!.school.name} · {longDay(day)}</p>
            <table><thead><tr><th>Time</th><th>Class</th><th>Subject</th><th>Room</th><th>Teacher away</th><th>Covered by</th></tr></thead>
              <tbody>{d.lessons.map((x: Json) => <tr key={`${x.absent_id}${x.start}`}><td>{x.start}–{x.end}</td><td>{x.classes}</td><td>{x.subject}</td><td>{x.room}</td><td>{x.absent}</td><td>{x.cover ? [x.cover.cover, x.cover.note].filter(Boolean).join(": ") : ""}</td></tr>)}</tbody></table>
          </div>
        </>
      )}
      {adding && d && <Away teachers={d.teachers} day={day} onClose={() => setAdding(false)} onDone={() => { setAdding(false); reload(); }} />}
    </>
  );
}

function Row({ x, day, over, reload }: { x: Json; day: string; over: boolean; reload: () => void }) {
  const c = x.cover;
  const [work, setWork] = useState(!!c && !c.cover_id);
  const [note, setNote] = useState(c?.note || "");
  const { busy, run } = useAction();
  const save = (cover_id: number | null, text = note) => run(() => api("/timetable/cover", { method: "PUT", body: { day, absent_id: x.absent_id, start: x.start, cover_id, note: text || null } }), "Saved").then((r) => r && reload());
  const choose = (v: string) => {
    if (v === "work") return setWork(true);
    setWork(false);
    if (v) save(Number(v));
    else if (c) run(() => api(`/timetable/cover/${c.id}`, { method: "DELETE" })).then(() => reload());
  };
  const saveNote = () => note !== (c?.note || "") && (c?.cover_id || note) && save(work ? null : c?.cover_id ?? null);
  return (
    <tr>
      <td style={{ whiteSpace: "nowrap" }}>{x.start}<div className="muted small">{x.end}</div></td>
      <td><strong>{x.classes}</strong><div className="muted small">{x.subject}{x.room ? ` · ${x.room}` : ""}</div></td>
      <td>{x.absent}</td>
      <td>{over ? c?.cover || c?.note || <span className="muted">Not covered</span> : <div className="stack tight">
        <select aria-label={`Cover for ${x.classes} at ${x.start}`} disabled={busy} value={work ? "work" : c?.cover_id || ""} onChange={(e) => choose(e.target.value)}>
          <option value="">{x.free.length ? "Choose…" : "Nobody is free"}</option>
          {c?.cover_id && !x.free.some((f: Json) => f.id === c.cover_id) && <option value={c.cover_id}>{c.cover}</option>}
          {x.free.map((f: Json) => <option key={f.id} value={f.id}>{f.name} ({f.caution || f.why})</option>)}
          <option value="work">No teacher: leave the class with work</option>
        </select>
        {(c || work) && <input aria-label="Note" autoFocus={work && !c} placeholder={work ? "What the class will do" : "Note for the teacher (optional)"} value={note} onChange={(e) => setNote(e.target.value)} onBlur={saveNote} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()} />}
      </div>}</td>
      <td className="num">{c?.problem ? <Badge tone="red">{c.problem}</Badge> : c?.notified_at ? <Badge tone="green">told</Badge> : c ? <Badge tone="blue">arranged</Badge> : <Badge tone="amber">open</Badge>}</td>
    </tr>
  );
}

function Away({ teachers, day, onClose, onDone }: { teachers: Json[]; day: string; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ user_id: "", start_date: day, end_date: day, part: false, start: "08:00", end: "12:00", reason: "" });
  const { busy, run } = useAction();
  const save = () => run(() => api("/timetable/absences", { body: { user_id: Number(f.user_id), start_date: f.start_date, end_date: f.end_date, reason: f.reason || null, ...(f.part ? { start: f.start, end: f.end } : {}) } }), "Marked away").then((r) => r && onDone());
  return (
    <Modal title="Mark a teacher away" onClose={onClose} footer={<button className="btn primary" disabled={busy || !f.user_id} onClick={save}>Save</button>}>
      <div className="form">
        <Field label="Teacher"><select autoFocus value={f.user_id} onChange={(e) => setF({ ...f, user_id: e.target.value })}><option value="">Choose…</option>{teachers.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
        <div className="form cols">
          <Field label="From"><input type="date" value={f.start_date} onChange={(e) => setF({ ...f, start_date: e.target.value, end_date: e.target.value > f.end_date ? e.target.value : f.end_date })} /></Field>
          <Field label="To"><input type="date" min={f.start_date} value={f.end_date} onChange={(e) => setF({ ...f, end_date: e.target.value })} /></Field>
        </div>
        <label className="check"><input type="checkbox" checked={f.part} onChange={(e) => setF({ ...f, part: e.target.checked })} /> Only part of the day</label>
        {f.part && <div className="form cols"><Field label="Leaves at"><input type="time" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></Field><Field label="Back at"><input type="time" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></Field></div>}
        <Field label="Reason (optional)"><input value={f.reason} placeholder="e.g. Workshop" onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
        <p className="muted small" style={{ margin: 0 }}>Approved leave of staff with a login is picked up by itself.</p>
      </div>
    </Modal>
  );
}
