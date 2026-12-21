import { useEffect, useMemo, useState } from "react";
import { api, Json } from "../api";
import { ADMIN, can, useAuth } from "../auth";
import { bellOf, DAYS, Mark, TimetableGrid } from "../components/TimetableGrid";
import { Alert, Badge, bulk, Card, Empty, Field, Loading, Modal, Page, Tabs, toast, useAction, useApi } from "../components/ui";
import { label } from "../format";
import { useLookups } from "../lookups";
import { Blocks } from "./TimetableBlocks";
import { Cover, MyCovers } from "./TimetableCover";

type Tab = "timetable" | "cover" | "classes" | "blocks" | "teachers" | "day";

export default function Timetable() {
  const { me } = useAuth();
  return can(me, ...ADMIN, "deputy") ? <Manage /> : <Published />;
}

function Manage() {
  const [tab, setTab] = useState<Tab>("timetable");
  const { data: setup, error, reload } = useApi("/timetable/setup");
  if (!setup) return <Loading error={error} />;
  return (
    <Page title="Timetable" sub="Set the school day, say what each class takes and who teaches it, and the timetable is made without clashes">
      <Tabs value={tab} onChange={setTab} tabs={[["timetable", "Timetables"], ["cover", "Cover"], ["day", "1. School day"], ["classes", "2. Classes & lessons"], ["blocks", "3. Joint lessons & options"], ["teachers", "4. Teachers & rooms"]]} />
      {tab === "timetable" && <MyCovers />}
      {tab === "cover" && <Cover />}
      {tab === "blocks" && <Blocks setup={setup} reload={reload} />}
      {tab === "timetable" && <Timetables setup={setup} go={setTab} />}
      {tab === "day" && <SchoolDay setup={setup} reload={reload} />}
      {tab === "classes" && <Classes setup={setup} reload={reload} />}
      {tab === "teachers" && <Teachers setup={setup} reload={reload} />}
    </Page>
  );
}

// ------------------------------------------------------------------ looking at a timetable

/** Choose a class or a teacher, see the week, print one or all. */
function Viewer({ t, startTeacher, grid }: { t: Json; startTeacher?: number; grid?: (streamId: number) => React.ReactNode }) {
  const { me } = useAuth();
  const teachers = useMemo(() => Object.entries(t.teachers as Record<string, string>).map(([id, name]) => ({ id: Number(id), name })).sort((a, b) => a.name.localeCompare(b.name)), [t]);
  const streams = t.streams.filter((s: Json) => t.lessons.some((l: Json) => l.stream_id === s.id));
  const [by, setBy] = useState<"class" | "teacher">(startTeacher && t.teachers[startTeacher] ? "teacher" : "class");
  const [stream, setStream] = useState<number>(streams[0]?.id);
  const [teacher, setTeacher] = useState<number>(startTeacher && t.teachers[startTeacher] ? startTeacher : teachers[0]?.id);
  const [printing, setPrinting] = useState<"" | "one" | "classes" | "teachers">("");
  useEffect(() => {
    if (!printing) return;
    const timer = window.setTimeout(() => { window.print(); setPrinting(""); }, 100); // after the sheets are drawn
    return () => window.clearTimeout(timer);
  }, [printing]);
  if (!streams.length) return <Card><Empty>No lessons in this timetable.</Empty></Card>;
  const sheet = (title: string, node: React.ReactNode, key: string | number) => (
    <div key={key} className="tt-sheet"><div className="tt-head"><h1>{title}</h1><span>{me!.school.name} · {t.name}</span></div>{node}</div>
  );
  const cls = (s: Json) => sheet(s.label, <TimetableGrid t={t} streamId={s.id} />, `s${s.id}`);
  const tch = (x: { id: number; name: string }) => sheet(x.name, <TimetableGrid t={t} teacherId={x.id} />, `t${x.id}`);
  const s = streams.find((x: Json) => x.id === stream) || streams[0];
  const who = teachers.find((x) => x.id === teacher) || teachers[0];
  return (
    <>
      <div className="no-print">
        <Card pad={false} title={by === "class" ? s.label : who?.name} actions={<>
          <div className="seg"><button className={by === "class" ? "on" : ""} onClick={() => setBy("class")}>Class</button><button className={by === "teacher" ? "on" : ""} onClick={() => setBy("teacher")}>Teacher</button></div>
          {by === "class" ? <select aria-label="Class" value={s.id} onChange={(e) => setStream(Number(e.target.value))}>{streams.map((x: Json) => <option key={x.id} value={x.id}>{x.label}</option>)}</select>
            : <select aria-label="Teacher" value={who?.id} onChange={(e) => setTeacher(Number(e.target.value))}>{teachers.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>}
          <select aria-label="Print" style={{ minWidth: 0 }} value="" onChange={(e) => setPrinting(e.target.value as typeof printing)}>
            <option value="">Print…</option><option value="one">This {by}</option><option value="classes">All classes</option><option value="teachers">All teachers</option>
          </select>
        </>}>
          {by === "class" ? (grid ? grid(s.id) : <TimetableGrid t={t} streamId={s.id} />) : who && <TimetableGrid t={t} teacherId={who.id} />}
        </Card>
      </div>
      {printing && <div className="print-only">{printing === "classes" ? streams.map(cls) : printing === "teachers" ? teachers.map(tch) : by === "class" ? cls(s) : who && tch(who)}</div>}
    </>
  );
}

/** Teachers and other staff: the live timetable, opening on their own week. */
function Published() {
  const { me } = useAuth();
  const { data, error } = useApi("/timetable/current");
  return (
    <Page title="Timetable" sub={data?.timetable?.name}>
      <MyCovers />
      {!data ? <Loading error={error} /> : !data.timetable ? <Card><Empty>No timetable has been published yet.</Empty></Card> : <Viewer t={data.timetable} startTeacher={me!.user.id} />}
    </Page>
  );
}

// ------------------------------------------------------------------ making and changing

function Timetables({ setup, go }: { setup: Json; go: (t: Tab) => void }) {
  const list = useApi<Json[]>("/timetable");
  const [chosen, setChosen] = useState<number | null>(null);
  const [making, setMaking] = useState(false);
  const id = chosen ?? list.data?.find((x) => x.is_published)?.id ?? list.data?.[0]?.id ?? null;
  const { data: t, reload } = useApi(id ? `/timetable/${id}` : null);
  const { busy, run } = useAction();
  const entered = setup.loads.length + setup.blocks.length > 0;
  const ready = setup.bells.length > 0 && entered;
  if (!list.data) return <Loading error={list.error} />;
  const row = list.data.find((x) => x.id === id);
  const publish = (on: boolean) => run(() => api(`/timetable/${id}/publish?publish=${on}`, { method: "POST" }), on ? "Live: staff, learners and parents see this timetable" : "Hidden").then(() => list.reload());
  const remove = () => confirm(`Delete "${row!.name}"?`) && run(() => api(`/timetable/${id}`, { method: "DELETE" }), "Deleted").then((r) => { if (r) { setChosen(null); list.reload(); } });
  return (
    <>
      <div className="toolbar no-print">
        {list.data.length > 0 && <select aria-label="Timetable" value={id ?? ""} onChange={(e) => setChosen(Number(e.target.value))}>{list.data.map((x) => <option key={x.id} value={x.id}>{x.name}{x.is_published ? " (live)" : ""} · {new Date(x.created_at).toLocaleDateString("en-KE", { day: "numeric", month: "short" })}</option>)}</select>}
        {row && (row.is_published ? <><Badge tone="green">live</Badge><button className="btn" disabled={busy} onClick={() => publish(false)}>Hide</button></> : <><button className="btn primary" disabled={busy} onClick={() => publish(true)}>Publish</button><button className="btn ghost danger" disabled={busy} onClick={remove}>Delete</button></>)}
        {ready && <button className={`btn ${row ? "" : "primary"}`} onClick={() => setMaking(true)}>Make a new timetable</button>}
      </div>
      {!ready && <Card><div className="stack tight">
        <strong>Before the first timetable</strong>
        <div>{setup.bells.length ? "✓" : "1."} Set lesson times and breaks. <button className="btn sm" onClick={() => go("day")}>School day</button></div>
        <div>{entered ? "✓" : "2."} Enter each class's subjects, lessons a week and teachers. <button className="btn sm" onClick={() => go("classes")}>Classes & lessons</button></div>
        <div>3. Optional: classes taught together, and option blocks in senior school. <button className="btn sm" onClick={() => go("blocks")}>Joint lessons & options</button></div>
        <div>4. Optional: teachers' days away, daily limits and shared rooms. <button className="btn sm" onClick={() => go("teachers")}>Teachers & rooms</button></div>
      </div></Card>}
      {id && (!t || t.id !== id ? <Loading /> : <Editor key={t.id} t={t} setup={setup} reload={reload} />)}
      {ready && !id && <Card><Empty>Everything is ready. Make your first timetable.</Empty></Card>}
      {making && <Generate from={t} onClose={() => setMaking(false)} onDone={(newId) => { setMaking(false); list.reload(); setChosen(newId); }} go={(x) => { setMaking(false); go(x); }} />}
    </>
  );
}

const TONE = { error: "error", warn: "warn", info: "info" } as const;

function Generate({ from, onClose, onDone, go }: { from: Json | null; onClose: () => void; onDone: (id: number) => void; go: (t: Tab) => void }) {
  const { data: check, error } = useApi("/timetable/check");
  const locked = from?.lessons.filter((l: Json) => l.locked).length || 0;
  const [name, setName] = useState(`Timetable ${new Date().getFullYear()}`);
  const [keep, setKeep] = useState(true);
  const { busy, run } = useAction();
  const make = () => run(() => bulk("/timetable/generate", { name, keep_locked_from: keep && locked ? from!.id : null })).then((r) => {
    if (!r) return;
    const gone = r.locks_dropped ? ` ${r.locks_dropped} locked lesson(s) no longer fitted.` : "";
    toast(r.placed === r.lessons ? `All ${r.lessons} lessons placed with no clashes.${gone}` : `${r.placed} of ${r.lessons} lessons placed; the rest are listed under the timetable.${gone}`, r.placed !== r.lessons);
    onDone(r.id);
  });
  return (
    <Modal title="Make a new timetable" onClose={onClose} footer={<button className="btn primary" disabled={busy || !check?.can_generate || !name.trim()} onClick={make}>{busy ? "Working…" : "Make timetable"}</button>}>
      {!check ? <Loading error={error} /> : (
        <div className="stack">
          <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          {locked > 0 && <label className="check"><input type="checkbox" checked={keep} onChange={(e) => setKeep(e.target.checked)} /> Keep the {locked} locked lesson{locked > 1 ? "s" : ""} of “{from!.name}” where they are</label>}
          {check.problems.length === 0 ? <Alert tone="ok">{check.lessons} lessons a week, and everything adds up.</Alert>
            : <div className="stack tight" style={{ maxHeight: 300, overflowY: "auto" }}>{check.problems.map((p: { level: keyof typeof TONE; text: string }, i: number) => <Alert key={i} tone={TONE[p.level]}>{p.text}</Alert>)}</div>}
          {check.problems.some((p: Json) => p.level === "error") && <div className="muted small">You can still make it: what cannot fit is listed so you can fix it. <button className="btn sm" onClick={() => go("classes")}>Change lessons</button> <button className="btn sm" onClick={() => go("teachers")}>Change teachers</button></div>}
          <p className="muted small" style={{ margin: 0 }}>This makes a draft. The live timetable does not change until you publish. Most schools take a second; a very full week can take up to twenty.</p>
        </div>
      )}
    </Modal>
  );
}

type Pick = { lesson?: Json; stream_id: number; subject_id: number | null; block_id?: number | null; name?: string | null };

function Editor({ t, setup, reload }: { t: Json; setup: Json; reload: () => void }) {
  const lk = useLookups();
  const [pick, setPick] = useState<Pick | null>(null);
  const [marks, setMarks] = useState<Record<string, Mark> | undefined>();
  const [teacher, setTeacher] = useState<Json | null>(null); // the lesson whose teacher is being changed
  const { busy, run } = useAction();
  const clear = () => { setPick(null); setMarks(undefined); setTeacher(null); };
  const what = (p: Pick) => (p.block_id ? { block_id: p.block_id } : { stream_id: p.stream_id, subject_id: p.subject_id });
  const choose = async (p: Pick) => {
    if (p.lesson && pick?.lesson?.id === p.lesson.id) return clear();
    setPick(p);
    setMarks(undefined);
    setTeacher(null);
    const r = await run(() => api<Json[]>(p.lesson ? `/timetable/${t.id}/lessons/${p.lesson.id}/options` : `/timetable/${t.id}/options?${new URLSearchParams(Object.entries(what(p)).map(([k, v]) => [k, String(v)]))}`));
    if (r) setMarks(Object.fromEntries(r.map((o) => [`${o.day}-${o.period}`, o as unknown as Mark])));
  };
  // dragging picks the lesson up (showing where it can go) without the click's second-press-cancels
  const drag = (x: Json) => { if (pick?.lesson?.id !== x.id) choose({ lesson: x, stream_id: x.stream_id, subject_id: x.subject_id }); };
  const done = (r: Json | undefined, msg: string) => { if (r) { toast(r.note ? `${msg}. Note: ${r.note}.` : msg, !!r.note); clear(); reload(); } };
  const patch = (body: Json, msg: string, id = pick!.lesson!.id) => run(() => api(`/timetable/${t.id}/lessons/${id}`, { method: "PATCH", body })).then((r) => done(r, msg));
  const slot = (day: number, period: number) => {
    const swap = marks?.[`${day}-${period}`]?.state === "swap";
    if (pick!.lesson) patch({ day, period }, swap ? "Swapped" : "Moved");
    else run(() => api(`/timetable/${t.id}/lessons`, { body: { ...what(pick!), day, period } })).then((r) => done(r, "Placed"));
  };
  const remove = () => run(() => api(`/timetable/${t.id}/lessons/${pick!.lesson!.id}`, { method: "DELETE" })).then((r) => done(r, "Taken out; it is listed below the timetable"));
  const subject = (id: number | null) => lk?.subjects.find((s) => s.id === id)?.name || (id && t.subjects[id]?.name) || "";
  const stream = (id: number) => t.streams.find((s: Json) => s.id === id)?.label;
  const l = pick?.lesson;
  // every option the class has at that time: one for an ordinary lesson
  const options: Json[] = l ? t.lessons.filter((x: Json) => x.stream_id === l.stream_id && x.day === l.day && x.period === l.period) : [];
  const shared: Json[] = l?.block_id ? t.streams.filter((s: Json) => s.id !== l.stream_id && t.lessons.some((x: Json) => x.stream_id === s.id && x.block_id === l.block_id && x.day === l.day && x.period === l.period)) : [];
  const grid = (streamId: number) => (
    <>
      {pick && pick.stream_id === streamId && (
        <div className="toolbar" style={{ padding: "10px 16px", background: "var(--brand-50)", borderBottom: "1px solid var(--line)" }}>
          <strong>{pick.name || l?.block_name || subject(pick.subject_id)}</strong>
          {shared.length > 0 && <span className="muted small">Moves together with {shared.map((s) => s.label).join(", ")}.</span>}
          <span className="muted small">{l ? `${DAYS[l.day]}. Drag it, or click, to a green period (free) or a blue one (swap). Point at a grey one to see why not.` : "Choose a green period."}</span>
          {l && <>
            <button className="btn sm" disabled={busy} onClick={() => patch({ locked: !l.locked }, l.locked ? "Unlocked" : "Locked: it stays here when you make the timetable again")}>{l.locked ? "Unlock" : "Lock here"}</button>
            {teacher ? <select aria-label="Teacher for this lesson" autoFocus value={teacher.teacher_id || ""} onChange={(e) => patch({ teacher_id: e.target.value ? Number(e.target.value) : null }, "Teacher changed for this lesson", teacher.id)}><option value="">No teacher</option>{setup.teachers.map((x: Json) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>
              : options.length > 1 ? <select aria-label="Change teacher" style={{ width: "auto" }} value="" onChange={(e) => setTeacher(options.find((x) => String(x.id) === e.target.value) || null)}><option value="">Change teacher of…</option>{options.map((x) => <option key={x.id} value={x.id}>{subject(x.subject_id)}</option>)}</select>
              : <button className="btn sm" onClick={() => setTeacher(l)}>Change teacher</button>}
            <button className="btn sm" disabled={busy} onClick={remove}>Take out</button>
          </>}
          <button className="btn sm ghost" onClick={clear}>Cancel</button>
        </div>
      )}
      <TimetableGrid t={t} streamId={streamId} picked={l?.id} marks={pick?.stream_id === streamId ? marks : undefined} onSlot={slot}
        onLesson={(x) => choose({ lesson: x, stream_id: x.stream_id, subject_id: x.subject_id })} onDrag={drag} />
      <Missing items={t.missing.filter((m: Json) => m.stream_ids.includes(streamId)).map((m: Json) => ({ ...m, stream_id: streamId }))} subject={subject} onPlace={choose} />
    </>
  );
  const total = t.missing.reduce((n: number, m: Json) => n + m.lessons, 0);
  return (
    <>
      {total > 0 && <div className="no-print"><Alert tone="warn">{total} lesson{total > 1 ? "s are" : " is"} not in this timetable: {t.missing.slice(0, 6).map((m: Json) => `${m.name || `${stream(m.stream_id)} ${subject(m.subject_id)}`} (${m.lessons})`).join(", ")}{t.missing.length > 6 ? ` and ${t.missing.length - 6} more` : ""}. Open the class to place {total > 1 ? "them" : "it"} by hand, or change the lessons and make a new one.</Alert></div>}
      <Viewer t={t} grid={grid} />
    </>
  );
}

function Missing({ items, subject, onPlace }: { items: Json[]; subject: (id: number | null) => string; onPlace: (p: Pick) => void }) {
  if (!items.length) return null;
  return (
    <div className="toolbar" style={{ padding: "12px 16px" }}><strong className="small">Not placed:</strong>
      {items.map((m) => <button key={m.block_id ? `b${m.block_id}` : m.subject_id} className="btn sm" onClick={() => onPlace({ stream_id: m.stream_id, subject_id: m.subject_id, block_id: m.block_id, name: m.name })}>{m.name || subject(m.subject_id)} × {m.lessons}</button>)}
    </div>
  );
}

// ------------------------------------------------------------------ 1. school day

const LEVELS = ["pre_primary", "primary", "junior", "senior", "legacy"];
const mins = (s: string) => Number(s.slice(0, 2)) * 60 + Number(s.slice(3));
const hhmm = (n: number) => `${String(Math.floor(n / 60) % 24).padStart(2, "0")}:${String(n % 60).padStart(2, "0")}`;

function SchoolDay({ setup, reload }: { setup: Json; reload: () => void }) {
  const used = new Set(setup.streams.map((s: Json) => s.level));
  const levels = LEVELS.filter((l) => used.has(l));
  const [bells, setBells] = useState<Json[]>(setup.bells.length ? setup.bells : setup.presets.map((b: Json) => ({ ...b, levels: b.levels.filter((l: string) => used.has(l)) })).filter((b: Json) => b.levels.length));
  const { busy, run } = useAction();
  const set = (i: number, patch: Json) => setBells(bells.map((b, j) => (j === i ? { ...b, ...patch } : b)));
  const setP = (i: number, k: number, patch: Json) => set(i, { periods: bells[i].periods.map((p: Json, j: number) => (j === k ? { ...p, ...patch } : p)) });
  const add = (i: number, brk: boolean) => {
    const ps = bells[i].periods, last = ps[ps.length - 1];
    const length = brk ? 20 : ps.filter((p: Json) => !p.break).slice(-1).map((p: Json) => mins(p.end) - mins(p.start))[0] || 40;
    const start = last?.end || "08:00";
    set(i, { periods: [...ps, { name: brk ? "Break" : String(ps.filter((p: Json) => !p.break).length + 1), start, end: hhmm(mins(start) + length), break: brk }] });
  };
  const save = () => run(() => api("/timetable/bells", { method: "PUT", body: bells }), "School day saved").then((r) => r && reload());
  return (
    <>
      <Alert tone="info">{setup.bells.length ? "Timetables already made keep the times they were made with; make a new one to use changes." : "These are the usual CBE lesson lengths (30, 35 and 40 minutes). Change the times to match your school, then save."}</Alert>
      {bells.map((b, i) => (
        <Card key={i} title={<input aria-label="Schedule name" value={b.name} onChange={(e) => set(i, { name: e.target.value })} style={{ fontWeight: 600 }} />} actions={<button className="btn sm ghost danger" onClick={() => setBells(bells.filter((_, j) => j !== i))}>Remove</button>}>
          <div className="stack">
            <div className="row wrap">
              {levels.map((l) => <label key={l} className="check"><input type="checkbox" checked={b.levels.includes(l)} onChange={(e) => setBells(bells.map((x, j) => ({ ...x, levels: j === i ? (e.target.checked ? [...x.levels, l] : x.levels.filter((y: string) => y !== l)) : e.target.checked ? x.levels.filter((y: string) => y !== l) : x.levels })))} /> {label(l)}</label>)}
              <select aria-label="Days" style={{ width: "auto" }} value={b.days} onChange={(e) => set(i, { days: Number(e.target.value) })}><option value={5}>Monday to Friday</option><option value={6}>Monday to Saturday</option></select>
              <span className="muted small">{b.periods.filter((p: Json) => !p.break).length * b.days} lessons a week</span>
            </div>
            <div className="table-wrap"><table><thead><tr><th>Name</th><th>From</th><th>To</th><th className="num">Minutes</th><th></th></tr></thead>
              <tbody>{b.periods.map((p: Json, k: number) => (
                <tr key={k} style={p.break ? { background: "#f8f9fa" } : undefined}>
                  <td><input aria-label="Period name" value={p.name} onChange={(e) => setP(i, k, { name: e.target.value })} /></td>
                  <td><input aria-label="From" type="time" value={p.start} onChange={(e) => setP(i, k, { start: e.target.value })} /></td>
                  <td><input aria-label="To" type="time" value={p.end} onChange={(e) => setP(i, k, { end: e.target.value })} /></td>
                  <td className="num">{mins(p.end) - mins(p.start)}</td>
                  <td className="num"><label className="check" style={{ display: "inline-flex" }}><input type="checkbox" checked={p.break} onChange={(e) => setP(i, k, { break: e.target.checked })} /> break</label> <button className="btn sm ghost" aria-label="Remove period" onClick={() => set(i, { periods: b.periods.filter((_: Json, j: number) => j !== k) })}>✕</button></td>
                </tr>
              ))}</tbody></table></div>
            <div className="toolbar"><button className="btn sm" onClick={() => add(i, false)}>Add lesson</button><button className="btn sm" onClick={() => add(i, true)}>Add break</button></div>
          </div>
        </Card>
      ))}
      <div className="toolbar"><button className="btn" onClick={() => setBells([...bells, { name: "New schedule", levels: [], days: 5, periods: [] }])}>Add another schedule</button><button className="btn primary" disabled={busy} onClick={save}>Save school day</button></div>
    </>
  );
}

// ------------------------------------------------------------------ 2. classes and lessons

/** Lessons a week a teacher has in joint lessons and option blocks. */
const blockLessons = (setup: Json, id: number) => setup.blocks.filter((b: Json) => b.options.some((o: Json) => o.teacher_id === id)).reduce((n: number, b: Json) => n + b.lessons, 0);

type Row = { subject_id: number | ""; teacher_id: number | null; room_id: number | null; lessons: number; doubles: number };

function Classes({ setup, reload }: { setup: Json; reload: () => void }) {
  const lk = useLookups();
  const [stream, setStream] = useState<number>(setup.streams[0]?.id);
  const saved = (id: number): Row[] => setup.loads.filter((l: Json) => l.stream_id === id).map((l: Json) => ({ subject_id: l.subject_id, teacher_id: l.teacher_id, room_id: l.room_id, lessons: l.lessons, doubles: l.doubles }));
  const [rows, setRows] = useState<Row[]>(() => saved(setup.streams[0]?.id));
  const [dirty, setDirty] = useState(false);
  const { busy, run } = useAction();
  if (!lk) return <Loading />;
  if (!setup.streams.length) return <Card><Empty>Add grades and streams in School setup first.</Empty></Card>;
  const open = (id: number) => { if (dirty && !confirm("Leave without saving this class?")) return; setStream(id); setRows(saved(id)); setDirty(false); };
  const edit = (r: Row[]) => { setRows(r); setDirty(true); };
  const set = (i: number, p: Partial<Row>) => edit(rows.map((r, j) => (j === i ? { ...r, ...p } : r)));
  const here = setup.streams.find((s: Json) => s.id === stream);
  const bell = bellOf({ streams: setup.streams, bells: setup.bells }, stream);
  const have = bell ? bell.periods.filter((p: Json) => !p.break).length * bell.days : null;
  const blocks: Json[] = setup.blocks.filter((b: Json) => b.stream_ids.includes(stream));
  const total = rows.reduce((n, r) => n + (r.lessons || 0), 0) + blocks.reduce((n, b) => n + b.lessons, 0);
  const teacherLoad = (id: number) => blockLessons(setup, id) + setup.loads.filter((l: Json) => l.teacher_id === id && l.stream_id !== stream).reduce((n: number, l: Json) => n + l.lessons, 0) + rows.filter((r) => r.teacher_id === id).reduce((n, r) => n + (r.lessons || 0), 0);
  const usual = () => run(() => api<Row[]>(`/timetable/loads/usual/${stream}`)).then((r) => {
    if (!r) return;
    if (!r.length) return toast("There is no standard week for this grade; enter the subjects it takes", true);
    edit([...rows, ...r.filter((x) => !rows.some((y) => y.subject_id === x.subject_id))]);
  });
  const copy = (id: number) => edit(saved(id).map((r) => ({ ...r })));
  const save = () => run(() => api(`/timetable/loads/${stream}`, { method: "PUT", body: rows.filter((r) => r.subject_id) }), `${here.label} saved`).then((r) => { if (r) { setDirty(false); reload(); } });
  const filled = (id: number) => setup.loads.some((l: Json) => l.stream_id === id);
  return (
    <Card pad={false} title="What the class takes each week" actions={<>
      <select aria-label="Class" value={stream} onChange={(e) => open(Number(e.target.value))}>{setup.streams.map((s: Json) => <option key={s.id} value={s.id}>{s.label}{filled(s.id) ? "" : " (empty)"}</option>)}</select>
      <button className="btn sm" disabled={busy} onClick={usual} title="Lessons a week from the CBE timetabling guidelines">Fill the usual lessons</button>
      <select aria-label="Copy from" style={{ minWidth: 0 }} value="" onChange={(e) => (rows.length === 0 || confirm("Replace what is listed here?")) && copy(Number(e.target.value))}><option value="">Copy from…</option>{setup.streams.filter((s: Json) => s.id !== stream && filled(s.id)).map((s: Json) => <option key={s.id} value={s.id}>{s.label}</option>)}</select>
      <button className="btn primary sm" disabled={busy || !dirty} onClick={save}>Save</button>
    </>}>
      {rows.length === 0 ? <Empty>Nothing yet. “Fill the usual lessons” starts from the CBE guidelines; then choose the teachers.</Empty> : (
        <div className="table-wrap"><table><thead><tr><th>Subject</th><th>Teacher</th><th style={{ width: 90 }}>Lessons</th><th style={{ width: 90 }} title="How many times a week the subject takes two periods together">Doubles</th><th>Shared room</th><th></th></tr></thead>
          <tbody>{rows.map((r, i) => (
            <tr key={i}>
              <td><select aria-label="Subject" value={r.subject_id} onChange={(e) => set(i, { subject_id: Number(e.target.value) })}><option value="">Choose…</option>{lk.subjects.filter((s) => s.id === r.subject_id || !rows.some((x) => x.subject_id === s.id)).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></td>
              <td><select aria-label="Teacher" value={r.teacher_id ?? ""} onChange={(e) => set(i, { teacher_id: e.target.value ? Number(e.target.value) : null })}><option value="">No teacher yet</option>{setup.teachers.map((x: Json) => <option key={x.id} value={x.id}>{x.name} ({teacherLoad(x.id)})</option>)}{r.teacher_id && !setup.teachers.some((x: Json) => x.id === r.teacher_id) && <option value={r.teacher_id}>No longer teaches here</option>}</select></td>
              <td><input aria-label="Lessons" inputMode="numeric" value={r.lessons || ""} onChange={(e) => set(i, { lessons: Number(e.target.value.replace(/\D/g, "")) })} /></td>
              <td><input aria-label="Doubles" inputMode="numeric" value={r.doubles || ""} placeholder="0" onChange={(e) => set(i, { doubles: Number(e.target.value.replace(/\D/g, "")) })} /></td>
              <td><select aria-label="Room" value={r.room_id ?? ""} onChange={(e) => set(i, { room_id: e.target.value ? Number(e.target.value) : null })}><option value="">Own classroom</option>{setup.rooms.map((x: Json) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></td>
              <td className="num"><button className="btn sm ghost" aria-label="Remove subject" onClick={() => edit(rows.filter((_, j) => j !== i))}>✕</button></td>
            </tr>
          ))}</tbody></table></div>
      )}
      <div className="spread" style={{ padding: "12px 20px" }}>
        <button className="btn sm" onClick={() => edit([...rows, { subject_id: "", teacher_id: null, room_id: null, lessons: 1, doubles: 0 }])}>Add subject</button>
        <span className="loads-total">{blocks.length > 0 && <span className="muted">With {blocks.map((b) => `${b.name} (${b.lessons})`).join(", ")}: </span>}{total} lessons{have !== null ? <> of {have} periods {total > have && <Badge tone="red">{total - have} too many</Badge>}{total < have && total > 0 && <Badge>{have - total} free</Badge>}</> : <span className="muted"> · set the school day to compare with the periods</span>}</span>
      </div>
      <p className="muted small" style={{ padding: "0 20px 12px", margin: 0 }}>The number after a teacher's name is their lessons a week across all classes.</p>
    </Card>
  );
}

// ------------------------------------------------------------------ 4. teachers and rooms

function Teachers({ setup, reload }: { setup: Json; reload: () => void }) {
  const [edit, setEdit] = useState<Json | null>(null);
  const [room, setRoom] = useState("");
  const { busy, run } = useAction();
  const lessons = (id: number) => blockLessons(setup, id) + setup.loads.filter((l: Json) => l.teacher_id === id).reduce((n: number, l: Json) => n + l.lessons, 0);
  const away = (u: Json[]) => u.map((x) => `${DAYS[x.day].slice(0, 3)} ${x.start === "00:00" && x.end === "23:59" ? "all day" : `${x.start}–${x.end}`}`).join(", ");
  const addRoom = () => run(() => api("/timetable/rooms", { body: { name: room } }), "Room added").then((r) => { if (r) { setRoom(""); reload(); } });
  const del = (r: Json) => confirm(`Remove ${r.name}? Lessons that use it go back to the classroom.`) && run(() => api(`/timetable/rooms/${r.id}`, { method: "DELETE" })).then(() => reload());
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0, 1fr)" }}>
      <Card pad={false} title="Teachers">
        <div className="table-wrap"><table><thead><tr><th>Teacher</th><th className="num">Lessons a week</th><th className="num">Most in a day</th><th>Away</th><th></th></tr></thead>
          <tbody>{setup.teachers.map((x: Json) => (
            <tr key={x.id}><td>{x.name}</td><td className="num">{lessons(x.id)}</td><td className="num">{x.max_per_day || "—"}</td><td>{away(x.unavailable) || <span className="muted">—</span>}</td><td className="num"><button className="btn sm" onClick={() => setEdit(x)}>Change</button></td></tr>
          ))}</tbody></table></div>
      </Card>
      <Card title="Shared rooms">
        <div className="stack tight">
          <p className="muted small" style={{ margin: 0 }}>Laboratories, workshops, the computer room, the field: places only one class can use at a time. Classrooms do not need to be listed.</p>
          <div className="files">{setup.rooms.map((r: Json) => <span key={r.id} className="file"><span>{r.name}</span><button aria-label={`Remove ${r.name}`} onClick={() => del(r)}>✕</button></span>)}</div>
          <div className="toolbar"><input aria-label="Room name" placeholder="Room name" value={room} onChange={(e) => setRoom(e.target.value)} onKeyDown={(e) => e.key === "Enter" && room.trim() && addRoom()} /><button className="btn" disabled={busy || !room.trim()} onClick={addRoom}>Add room</button></div>
        </div>
      </Card>
      {edit && <Limits teacher={edit} onClose={() => setEdit(null)} onDone={() => { setEdit(null); reload(); }} />}
    </div>
  );
}

function Limits({ teacher, onClose, onDone }: { teacher: Json; onClose: () => void; onDone: () => void }) {
  const [max, setMax] = useState(teacher.max_per_day ? String(teacher.max_per_day) : "");
  const [off, setOff] = useState<Json[]>(teacher.unavailable.map((x: Json) => ({ ...x, all: x.start === "00:00" && x.end === "23:59" })));
  const { busy, run } = useAction();
  const set = (i: number, p: Json) => setOff(off.map((x, j) => (j === i ? { ...x, ...p } : x)));
  const save = () => run(() => api(`/timetable/teachers/${teacher.id}`, { method: "PUT", body: { max_per_day: max ? Number(max) : null, unavailable: off.map((x) => (x.all ? { day: x.day } : { day: x.day, start: x.start, end: x.end })) } }), "Saved").then((r) => r && onDone());
  return (
    <Modal title={teacher.name} onClose={onClose} footer={<button className="btn primary" disabled={busy} onClick={save}>Save</button>}>
      <div className="stack">
        <Field label="Most lessons in a day" hint="Blank: no limit"><input inputMode="numeric" value={max} onChange={(e) => setMax(e.target.value.replace(/\D/g, ""))} /></Field>
        <div className="stack tight"><strong className="small">Not available</strong>
          {off.map((x, i) => (
            <div key={i} className="row wrap">
              <select aria-label="Day" style={{ width: "auto" }} value={x.day} onChange={(e) => set(i, { day: Number(e.target.value) })}>{DAYS.map((d, n) => <option key={d} value={n}>{d}</option>)}</select>
              <label className="check"><input type="checkbox" checked={x.all} onChange={(e) => set(i, { all: e.target.checked, ...(e.target.checked ? {} : { start: "08:00", end: "12:00" }) })} /> all day</label>
              {!x.all && <><input aria-label="From" type="time" style={{ width: "auto" }} value={x.start} onChange={(e) => set(i, { start: e.target.value })} /> to <input aria-label="To" type="time" style={{ width: "auto" }} value={x.end} onChange={(e) => set(i, { end: e.target.value })} /></>}
              <button className="btn sm ghost" aria-label="Remove" onClick={() => setOff(off.filter((_, j) => j !== i))}>✕</button>
            </div>
          ))}
          <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setOff([...off, { day: 0, all: true }])}>Add a time away</button>
        </div>
      </div>
    </Modal>
  );
}
