import { useState } from "react";
import { api, Json } from "../api";
import { bellOf, together } from "../components/TimetableGrid";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, useAction, useApi } from "../components/ui";
import { useLookups } from "../lookups";

type Option = { id?: number; subject_id: number | ""; teacher_id: number | null; room_id: number | null };
type Block = { id?: number; name: string; stream_ids: number[]; lessons: number; doubles: number; options: Option[] };

/** Classes taught at the same time: joint lessons (one teacher) and option blocks (learners split by subject). */
export function Blocks({ setup, reload }: { setup: Json; reload: () => void }) {
  const lk = useLookups();
  const [edit, setEdit] = useState<Block | null>(null);
  const [who, setWho] = useState<Json | null>(null);
  const { run } = useAction();
  if (!lk) return <Loading />;
  const subject = (id: number) => lk.subjects.find((s) => s.id === id)?.name || "";
  const label = (id: number) => setup.streams.find((s: Json) => s.id === id)?.label || "";
  const teacher = (id: number | null) => setup.teachers.find((x: Json) => x.id === id)?.name;
  const room = (id: number | null) => setup.rooms.find((x: Json) => x.id === id)?.name;
  const del = (b: Json) => confirm(`Delete ${b.name}? Timetables already made keep it; new ones leave it out.`) && run(() => api(`/timetable/blocks/${b.id}`, { method: "DELETE" }), "Deleted").then((r) => r && reload());
  const start = (options: number) => setEdit({ name: "", stream_ids: [], lessons: options > 1 ? 5 : 1, doubles: 0, options: Array.from({ length: options }, () => ({ subject_id: "", teacher_id: null, room_id: null })) });
  return (
    <>
      <Alert tone="info">A <strong>joint lesson</strong> puts two or more classes with one teacher, such as games. An <strong>option block</strong> runs several subjects at the same time so each learner can go to the one they chose, as in senior school. Take these lessons off the classes' own lists, or they are counted twice.</Alert>
      <Card pad={false} title="Classes taught together" actions={<><button className="btn sm" onClick={() => start(1)}>Add a joint lesson</button><button className="btn sm primary" onClick={() => start(3)}>Add an option block</button></>}>
        {setup.blocks.length === 0 ? <Empty>None yet. Leave this empty if every class is always taught on its own.</Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Name</th><th>Classes</th><th className="num">Lessons</th><th>Subjects</th><th></th></tr></thead>
            <tbody>{setup.blocks.map((b: Json) => {
              const choosing = b.options.length > 1;
              return (
                <tr key={b.id}>
                  <td><strong>{b.name}</strong><div className="muted small">{choosing ? "Option block" : "Joint lesson"}</div></td>
                  <td>{together(b.stream_ids.map(label))}</td>
                  <td className="num">{b.lessons}{b.doubles ? <div className="muted small">{b.doubles} double</div> : null}</td>
                  <td>{b.options.map((o: Json) => <div key={o.id}>{subject(o.subject_id)} <span className="muted small">{teacher(o.teacher_id) || "no teacher yet"}{o.room_id ? ` · ${room(o.room_id)}` : ""}{choosing ? ` · ${o.learners} learner${o.learners === 1 ? "" : "s"}` : ""}</span></div>)}</td>
                  <td className="num">{choosing && <button className="btn sm" onClick={() => setWho(b)}>Who takes what</button>} <button className="btn sm" onClick={() => setEdit(b as Block)}>Change</button> <button className="btn sm ghost" aria-label={`Delete ${b.name}`} onClick={() => del(b)}>✕</button></td>
                </tr>
              );
            })}</tbody></table></div>
        )}
      </Card>
      {edit && <Form block={edit} setup={setup} subjects={lk.subjects} onClose={() => setEdit(null)} onDone={() => { setEdit(null); reload(); }} />}
      {who && <Choices block={who} label={label} subject={subject} onClose={() => setWho(null)} onDone={() => { setWho(null); reload(); }} />}
    </>
  );
}

function Form({ block, setup, subjects, onClose, onDone }: { block: Block; setup: Json; subjects: Json[]; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState<Block>({ ...block, options: block.options.map((o) => ({ ...o })) });
  const { busy, run } = useAction();
  const joint = f.options.length === 1;
  const set = (i: number, p: Partial<Option>) => setF({ ...f, options: f.options.map((o, j) => (j === i ? { ...o, ...p } : o)) });
  // only classes that keep the same lesson times can be put together
  const bell = f.stream_ids.length ? bellOf(setup, f.stream_ids[0]) : null;
  const fits = (id: number) => !f.stream_ids.length || !setup.bells.length || bellOf(setup, id) === bell;
  const grades = [...new Map(setup.streams.map((s: Json) => [s.grade_id, s.grade])).entries()] as [number, string][];
  const toggle = (id: number) => setF({ ...f, stream_ids: f.stream_ids.includes(id) ? f.stream_ids.filter((x) => x !== id) : [...f.stream_ids, id] });
  const body = { name: f.name, stream_ids: f.stream_ids, lessons: f.lessons, doubles: f.doubles || 0, options: f.options.filter((o) => o.subject_id).map(({ id, subject_id, teacher_id, room_id }) => ({ id, subject_id, teacher_id, room_id })) };
  const save = () => run(() => (f.id ? api(`/timetable/blocks/${f.id}`, { method: "PUT", body }) : api("/timetable/blocks", { body })), `${f.name} saved`).then((r) => r && onDone());
  return (
    <Modal wide title={f.id ? block.name : joint ? "New joint lesson" : "New option block"} onClose={onClose} footer={<button className="btn primary" disabled={busy || !f.name.trim() || !f.stream_ids.length || !body.options.length || !f.lessons} onClick={save}>Save</button>}>
      <div className="stack">
        <div className="form cols">
          <Field label="Name"><input value={f.name} placeholder={joint ? "e.g. Grade 10 games" : "e.g. Option block A"} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Lessons a week"><input inputMode="numeric" value={f.lessons || ""} onChange={(e) => setF({ ...f, lessons: Number(e.target.value.replace(/\D/g, "")) })} /></Field>
          <Field label="Of which doubles" hint="Times a week it takes two periods together"><input inputMode="numeric" value={f.doubles || ""} placeholder="0" onChange={(e) => setF({ ...f, doubles: Number(e.target.value.replace(/\D/g, "")) })} /></Field>
        </div>
        <div className="stack tight"><strong className="small">Classes</strong>
          {grades.map(([id, name]) => {
            const mine = setup.streams.filter((s: Json) => s.grade_id === id && (fits(s.id) || f.stream_ids.includes(s.id)));
            return mine.length > 0 && <div key={id} className="row wrap"><span className="small" style={{ width: 76 }}>{name}</span>{mine.map((s: Json) => <label key={s.id} className="check"><input type="checkbox" aria-label={s.label} checked={f.stream_ids.includes(s.id)} onChange={() => toggle(s.id)} /> {s.label.slice(name.length + 1)}</label>)}</div>;
          })}
          {f.stream_ids.length > 0 && <span className="muted small">Classes with other lesson times are hidden: they cannot be taught together with these.</span>}
        </div>
        <div className="table-wrap"><table><thead><tr><th>Subject</th><th>Teacher</th><th>Shared room</th><th></th></tr></thead>
          <tbody>{f.options.map((o, i) => (
            <tr key={o.id ?? `n${i}`}>
              <td><select aria-label="Subject" value={o.subject_id} onChange={(e) => set(i, { subject_id: Number(e.target.value) || "" })}><option value="">Choose…</option>{subjects.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></td>
              <td><select aria-label="Teacher" value={o.teacher_id ?? ""} onChange={(e) => set(i, { teacher_id: Number(e.target.value) || null })}><option value="">No teacher yet</option>{setup.teachers.map((x: Json) => <option key={x.id} value={x.id} disabled={f.options.some((y, j) => j !== i && y.teacher_id === x.id)}>{x.name}</option>)}</select></td>
              <td><select aria-label="Room" value={o.room_id ?? ""} onChange={(e) => set(i, { room_id: Number(e.target.value) || null })}><option value="">{joint ? "None" : "A classroom"}</option>{setup.rooms.map((x: Json) => <option key={x.id} value={x.id} disabled={f.options.some((y, j) => j !== i && y.room_id === x.id)}>{x.name}</option>)}</select></td>
              <td className="num">{f.options.length > 1 && <button className="btn sm ghost" aria-label="Remove subject" onClick={() => setF({ ...f, options: f.options.filter((_, j) => j !== i) })}>✕</button>}</td>
            </tr>
          ))}</tbody></table></div>
        <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setF({ ...f, options: [...f.options, { subject_id: "", teacher_id: null, room_id: null }] })}>Add a subject at the same time</button>
      </div>
    </Modal>
  );
}

function Choices({ block, label, subject, onClose, onDone }: { block: Json; label: (id: number) => string; subject: (id: number) => string; onClose: () => void; onDone: () => void }) {
  const { data, error } = useApi<Json[]>(`/timetable/blocks/${block.id}/learners`);
  const [changed, setChanged] = useState<Record<number, number | null>>({});
  const { busy, run } = useAction();
  const of = (l: Json): number | null => (l.id in changed ? changed[l.id] : l.option_id);
  const save = () => run(() => api(`/timetable/blocks/${block.id}/learners`, { method: "PUT", body: { choices: changed } }), "Choices saved").then((r) => r && onDone());
  const count = (id: number | null) => (data || []).filter((l) => of(l) === id).length;
  return (
    <Modal wide title={`Who takes what · ${block.name}`} onClose={onClose} footer={<button className="btn primary" disabled={busy || !Object.keys(changed).length} onClick={save}>Save choices</button>}>
      {!data ? <Loading error={error} /> : data.length === 0 ? <Empty>There are no learners in these classes yet.</Empty> : (
        <div className="stack">
          <div className="row wrap">{block.options.map((o: Json) => <Badge key={o.id} tone="green">{subject(o.subject_id)} {count(o.id)}</Badge>)}{count(null) > 0 && <Badge tone="amber">Not chosen {count(null)}</Badge>}</div>
          <p className="muted small" style={{ margin: 0 }}>Learners and parents see only the chosen subject in their timetable. Until one is chosen, they see all of them.</p>
          {block.stream_ids.map((s: number) => {
            const mine = data.filter((l) => l.stream_id === s);
            return mine.length > 0 && (
              <div key={s} className="table-wrap"><table><thead><tr><th>{label(s)}</th>{block.options.map((o: Json) => <th key={o.id} style={{ textAlign: "center" }}>{subject(o.subject_id)}</th>)}</tr></thead>
                <tbody>{mine.map((l) => <tr key={l.id}><td>{l.name} <span className="muted small">{l.admission_no}</span></td>{block.options.map((o: Json) => <td key={o.id} style={{ textAlign: "center" }}><input type="radio" aria-label={`${l.name}: ${subject(o.subject_id)}`} name={`l${l.id}`} checked={of(l) === o.id} onClick={() => of(l) === o.id && setChanged({ ...changed, [l.id]: null })} onChange={() => setChanged({ ...changed, [l.id]: o.id })} /></td>)}</tr>)}</tbody></table></div>
            );
          })}
        </div>
      )}
    </Modal>
  );
}
