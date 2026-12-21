import { ReactNode } from "react";
import { Json } from "../api";
import { Card, Empty } from "./ui";

export const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
export type Mark = { state: "free" | "swap" | "no" | "here"; why?: string; note?: string; with?: string };

export const bellOf = (t: Json, streamId: number) => {
  const level = t.streams.find((s: Json) => s.id === streamId)?.level;
  return t.bells.find((b: Json) => b.levels.includes(level));
};

/** "Grade 10 East, West" for classes taught together. */
export const together = (labels: string[]) => labels.map((x, i) => {
  const grade = x.slice(0, x.lastIndexOf(" ") + 1);
  return i && labels[i - 1].startsWith(grade) ? x.slice(grade.length) : x;
}).join(", ");

/** One class's week, or one teacher's. Marks colour the periods a picked lesson can go to.
    With onDrag, lessons can also be dragged: picking one up shows where it can go, dropping it moves or swaps it. */
export function TimetableGrid({ t, streamId, teacherId, picked, marks, onLesson, onSlot, onDrag }: {
  t: Json; streamId?: number; teacherId?: number; picked?: number; marks?: Record<string, Mark>;
  onLesson?: (l: Json) => void; onSlot?: (day: number, period: number) => void; onDrag?: (l: Json) => void;
}) {
  const lessons: Json[] = t.lessons.filter((l: Json) => (streamId ? l.stream_id === streamId : l.teacher_id === teacherId));
  // a teacher may work in classes that keep different bells: show every time they need, in order
  const bells: Json[] = streamId ? [bellOf(t, streamId)].filter(Boolean) : t.bells.filter((b: Json) => lessons.some((l) => bellOf(t, l.stream_id) === b));
  if (!bells.length) return <Empty>No lessons.</Empty>;
  const rows = new Map<string, { start: string; end: string; name: string; brk: boolean; slots: [Json, number][] }>();
  bells.forEach((b) => b.periods.forEach((p: Json, i: number) => {
    const key = `${p.start}-${p.end}-${p.break}`;
    const row = rows.get(key) || { start: p.start, end: p.end, name: p.name, brk: p.break, slots: [] as [Json, number][] };
    row.slots.push([b, i]);
    rows.set(key, row);
  }));
  const list = [...rows.values()].filter((r) => bells.length === 1 || !r.brk).sort((a, b) => a.start.localeCompare(b.start) || a.end.localeCompare(b.end));
  const days = Math.max(...bells.map((b) => b.days));
  const cell = (r: (typeof list)[number], day: number): ReactNode => {
    // several when a class has an option block then, or a teacher a joint lesson
    const all = lessons.filter((x) => x.day === day && r.slots.some(([b, i]) => i === x.period && bellOf(t, x.stream_id) === b));
    const l = all[0];
    const options = streamId && all.length > 1;
    const period = r.slots[0][1];
    const mark = marks?.[`${day}-${period}`];
    const cls = `${l ? "lesson" : "free"} ${mark ? `m-${mark.state}` : ""} ${all.some((x) => x.id === picked) ? "picked" : ""} ${l?.block_id ? "block" : ""}`;
    const act = mark && mark.state !== "no" && mark.state !== "here" && onSlot ? () => onSlot(day, period) : l && onLesson ? () => onLesson(l) : undefined;
    const sub = l && t.subjects[l.subject_id];
    const open = !!mark && (mark.state === "free" || mark.state === "swap") && !!onSlot; // a drop is allowed here
    return (
      <td key={day} className={cls} title={mark?.why || mark?.note}
        onDragOver={onDrag ? (e) => { if (open) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; } } : undefined}
        onDrop={onDrag ? (e) => { e.preventDefault(); if (open) onSlot!(day, period); } : undefined}>
        {l || act ? (
          <button type="button" disabled={!act} onClick={act}
            draggable={!!(onDrag && l && !options)}
            onDragStart={onDrag && l ? (e) => { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(l.id)); onDrag(l); } : undefined}>
            {l ? <>
              <strong>{options ? l.block_name : streamId ? <><span className="full">{sub.name}</span><span className="code">{sub.code}</span></> : together(all.map((x) => t.streams.find((s: Json) => s.id === x.stream_id)?.label || ""))}</strong>
              {options ? all.map((x) => <span key={x.id}>{t.subjects[x.subject_id].name}{t.teachers[x.teacher_id] ? ` · ${t.teachers[x.teacher_id]}` : ""}</span>)
                : <span>{streamId ? t.teachers[l.teacher_id] || "No teacher" : sub.name}</span>}
              {!options && l.room_id && <span>{t.rooms[l.room_id]}</span>}
              {l.locked && onLesson && <i title="Locked: stays here when the timetable is made again">🔒</i>}
            </> : <span>{!mark ? "" : mark.state === "swap" ? `Swap with ${mark.with}` : "Move here"}</span>}
          </button>
        ) : null}
      </td>
    );
  };
  return (
    <div className="table-wrap">
      <table className="tt">
        <thead><tr><th></th>{DAYS.slice(0, days).map((d) => <th key={d}><span className="full">{d}</span><span className="code">{d.slice(0, 3)}</span></th>)}</tr></thead>
        <tbody>{list.map((r) => r.brk
          ? <tr key={r.start + r.end} className="brk"><th>{r.start}</th><td colSpan={days}>{r.name}</td></tr>
          : <tr key={r.start + r.end}><th>{bells.length === 1 && <b>{r.name}</b>} {r.start}<br />{r.end}</th>{DAYS.slice(0, days).map((_, d) => cell(r, d))}</tr>)}</tbody>
      </table>
    </div>
  );
}

/** For learners and parents: the class's published week, starting with today. */
export function ClassWeek({ t }: { t: Json | null | undefined }) {
  if (t === undefined) return <Card><Empty>Loading…</Empty></Card>;
  if (!t || !t.streams.length) return <Card><Empty>The school has not published a timetable yet.</Empty></Card>;
  const s = t.streams[0];
  const bell = bellOf(t, s.id);
  const day = (new Date().getDay() + 6) % 7;
  const todays = t.lessons.filter((l: Json) => l.day === day);
  return (
    <div className="stack">
      {bell && todays.length > 0 && (
        <Card pad={false} title={`Today, ${DAYS[day]}`}>
          <table><tbody>{todays.map((l: Json) => (
            <tr key={l.id}><td className="muted" style={{ whiteSpace: "nowrap" }}>{bell.periods[l.period].start}</td><td><strong>{t.subjects[l.subject_id].name}</strong>{todays.some((x: Json) => x !== l && x.period === l.period) && <span className="muted small"> · one of {l.block_name}</span>}<div className="muted small">{t.teachers[l.teacher_id]}{l.room_id ? ` · ${t.rooms[l.room_id]}` : ""}</div></td></tr>
          ))}</tbody></table>
        </Card>
      )}
      <Card pad={false} title={`${s.label} · week`}><TimetableGrid t={t} streamId={s.id} /></Card>
    </div>
  );
}
