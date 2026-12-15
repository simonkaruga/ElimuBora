import { useState } from "react";
import { api, Json } from "../api";
import { useLookups } from "../lookups";
import { Alert, Badge, Card, Empty, Field, Loading, Modal, toast, useAction, useApi } from "./ui";

export type Q = { kind: string; prompt: string; options: string[]; answer: Json[]; points: number; explanation: string };
export const blankQ = (): Q => ({ kind: "single", prompt: "", options: ["", ""], answer: [0], points: 1, explanation: "" });
/** API question → form (accepted short answers become one line separated by |), and back. */
export const toForm = (q: Json): Q => ({ kind: q.kind, prompt: q.prompt, options: q.options, points: q.points, explanation: q.explanation || "", answer: q.kind === "short" ? [q.answer.join(" | ")] : q.answer });
export const toApi = (q: Q) => ({ ...q, points: Number(q.points), explanation: q.explanation || null, answer: q.kind === "short" ? String(q.answer[0]).split("|").map((s) => s.trim()).filter(Boolean) : q.answer });
const KIND: Record<string, string> = { single: "One answer", multi: "Several answers", truefalse: "True / false", short: "Short answer" };

/** Edit one question; `title` and `extra` sit in its header. */
export function QuestionEditor({ q, set, title, extra }: { q: Q; set: (patch: Partial<Q>) => void; title?: React.ReactNode; extra?: React.ReactNode }) {
  const kind = (k: string) => set(k === "truefalse" ? { kind: k, options: ["True", "False"], answer: [0] } : k === "short" ? { kind: k, options: [], answer: [""] } : { kind: k, options: q.options.length >= 2 && q.kind !== "truefalse" ? q.options : ["", ""], answer: [0] });
  const toggle = (o: number) => set({ answer: q.kind === "multi" ? (q.answer.includes(o) ? q.answer.filter((x) => x !== o) : [...q.answer, o]) : [o] });
  return (
    <div className="stack tight">
      <div className="spread">{title || <span />}
        <div className="toolbar">
          <select aria-label="Question type" value={q.kind} onChange={(e) => kind(e.target.value)} style={{ minWidth: 0 }}>{Object.entries(KIND).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          <input aria-label="Points" style={{ width: 70, minWidth: 0 }} inputMode="decimal" value={q.points} onChange={(e) => set({ points: Number(e.target.value) || 0 })} title="Points" />
          {extra}
        </div>
      </div>
      <textarea style={{ minHeight: 50 }} placeholder="Question" value={q.prompt} onChange={(e) => set({ prompt: e.target.value })} />
      {q.kind === "short" ? (
        <Field label="Accepted answers" hint="Separate alternatives with |. Case and spaces are ignored; numbers match by value (0.75 = .75)."><input value={q.answer[0]} onChange={(e) => set({ answer: [e.target.value] })} /></Field>
      ) : (
        <div className="stack tight">
          {q.options.map((o, oi) => (
            <div key={oi} className="row">
              <input type={q.kind === "multi" ? "checkbox" : "radio"} checked={q.answer.includes(oi)} onChange={() => toggle(oi)} title="Correct" />
              <input value={o} disabled={q.kind === "truefalse"} placeholder={`Option ${oi + 1}`} onChange={(e) => set({ options: q.options.map((x, j) => (j === oi ? e.target.value : x)) })} />
              {q.kind !== "truefalse" && q.options.length > 2 && <button className="btn sm ghost" onClick={() => set({ options: q.options.filter((_, j) => j !== oi), answer: q.answer.filter((a) => a !== oi).map((a) => (a > oi ? a - 1 : a)) })}>✕</button>}
            </div>
          ))}
          {q.kind !== "truefalse" && q.options.length < 8 && <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => set({ options: [...q.options, ""] })}>Add option</button>}
        </div>
      )}
      <input placeholder="Explanation shown after submitting (optional)" value={q.explanation} onChange={(e) => set({ explanation: e.target.value })} />
    </div>
  );
}

const TONE: Record<string, "green" | "amber" | "red"> = { easy: "green", medium: "amber", hard: "red" };
const answerText = (q: Json) => (q.kind === "short" ? q.answer.join(" / ") : q.answer.map((i: number) => q.options[i]).join(", "));

type Filter = { topic: string; difficulty: string; search: string };
function useBank(subject: string, grade: string, f: Filter) {
  const qs = new URLSearchParams(Object.entries({ subject_id: subject, grade_id: grade, ...f }).filter(([, v]) => v) as [string, string][]);
  return useApi(`/lms/bank?${qs}`);
}

function Filters({ f, setF, topics }: { f: Filter; setF: (f: Filter) => void; topics: string[] }) {
  return (
    <>
      <select aria-label="Topic" value={f.topic} onChange={(e) => setF({ ...f, topic: e.target.value })}><option value="">All topics</option>{topics.map((t) => <option key={t}>{t}</option>)}</select>
      <select aria-label="Difficulty" value={f.difficulty} onChange={(e) => setF({ ...f, difficulty: e.target.value })}><option value="">Any difficulty</option><option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option></select>
      <input aria-label="Search" placeholder="Search questions" value={f.search} onChange={(e) => setF({ ...f, search: e.target.value })} />
    </>
  );
}

/** Inside the quiz builder: tick questions from the bank, or let it draw some at random. */
export function BankPicker({ subject, grade, onAdd, onClose }: { subject: string; grade: string; onAdd: (qs: Q[]) => void; onClose: () => void }) {
  const [f, setF] = useState<Filter>({ topic: "", difficulty: "", search: "" });
  const [picked, setPicked] = useState<Record<number, Json>>({});
  const [n, setN] = useState({ easy: "", medium: "", hard: "" });
  const { data, error } = useBank(subject, grade, f);
  const { busy, run } = useAction();
  const draw = () => run(() => api(`/lms/bank/draw?${new URLSearchParams({ subject_id: subject, ...(grade && { grade_id: grade }), ...(f.topic && { topic: f.topic }), easy: n.easy || "0", medium: n.medium || "0", hard: n.hard || "0" })}`))
    .then((r) => { if (r) { onAdd(r.questions.map(toForm)); toast(r.short.length ? `Added ${r.questions.length}. The bank had only ${r.short.join(", ")}.` : `Added ${r.questions.length} questions`, r.short.length > 0); } });
  const chosen = Object.values(picked);
  return (
    <div className="card card-pad stack tight" style={{ background: "var(--green-50)" }}>
      <div className="spread"><strong>From the question bank</strong><button className="btn sm ghost" onClick={onClose}>Close</button></div>
      {!subject ? <Alert>Choose the subject above first.</Alert> : (
        <>
          <div className="toolbar"><Filters f={f} setF={setF} topics={data?.topics || []} /></div>
          <div className="toolbar small">Draw at random:
            {(["easy", "medium", "hard"] as const).map((k) => <label key={k} className="row" style={{ gap: 4 }}><input style={{ width: 56, minWidth: 0 }} inputMode="numeric" value={n[k]} onChange={(e) => setN({ ...n, [k]: e.target.value.replace(/\D/g, "") })} />{k}</label>)}
            <button className="btn sm" disabled={busy || !(Number(n.easy) + Number(n.medium) + Number(n.hard))} onClick={draw}>Add</button>
          </div>
          {!data ? <Loading error={error} /> : data.questions.length === 0 ? <div className="muted small">No questions match.</div> : (
            <div style={{ maxHeight: 260, overflowY: "auto", background: "#fff", borderRadius: 8 }}>
              {data.questions.map((q: Json) => (
                <label key={q.id} className="row" style={{ padding: "7px 12px", borderBottom: "1px solid var(--line-2)", alignItems: "flex-start" }}>
                  <input type="checkbox" checked={!!picked[q.id]} onChange={() => setPicked((p) => { const c = { ...p }; if (c[q.id]) delete c[q.id]; else c[q.id] = q; return c; })} />
                  <span>{q.prompt} <Badge tone={TONE[q.difficulty]}>{q.difficulty}</Badge><div className="muted small">{q.topic ? `${q.topic} · ` : ""}{answerText(q)}</div></span>
                </label>
              ))}
            </div>
          )}
          {data?.total > data?.questions.length && <div className="muted small">Showing the newest {data.questions.length} of {data.total}. Filter to see others.</div>}
          <button className="btn primary sm" style={{ alignSelf: "flex-start" }} disabled={!chosen.length} onClick={() => { onAdd(chosen.map(toForm)); setPicked({}); toast(`Added ${chosen.length} questions`); }}>Add {chosen.length || ""} selected</button>
        </>
      )}
    </div>
  );
}

/** The bank itself: search, add, edit, remove. */
export function Bank({ grade, canEdit }: { grade: string; canEdit: boolean }) {
  const lk = useLookups();
  const [subject, setSubject] = useState("");
  const [f, setF] = useState<Filter>({ topic: "", difficulty: "", search: "" });
  const [edit, setEdit] = useState<Json | null>(null);
  const { data, error, reload } = useBank(subject, grade, f);
  const { run } = useAction();
  if (!lk) return <Loading />;
  const name = (list: { id: number; name: string }[], id: number | null) => list.find((x) => x.id === id)?.name;
  const del = (q: Json) => confirm("Remove this question from the bank? Quizzes that use it keep their copy.") && run(() => api(`/lms/bank/${q.id}`, { method: "DELETE" }), "Removed").then(() => reload());
  return (
    <>
      <Card pad={false} title={data ? `Question bank · ${data.total}` : "Question bank"} actions={canEdit && <button className="btn primary sm" onClick={() => setEdit({ subject_id: subject, grade_id: grade, topic: f.topic, difficulty: "medium" })}>Add question</button>}>
        <div className="toolbar" style={{ padding: "12px 20px" }}>
          <select aria-label="Subject" value={subject} onChange={(e) => { setSubject(e.target.value); setF({ ...f, topic: "" }); }}><option value="">All subjects</option>{lk.subjects.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
          <Filters f={f} setF={setF} topics={data?.topics || []} />
        </div>
        {!data ? <Loading error={error} /> : data.questions.length === 0 ? <Empty>No questions here yet. Add them one by one, or open a quiz's results and save its questions to the bank.</Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Question</th><th>Subject</th><th>Topic</th><th>Level</th><th></th></tr></thead>
            <tbody>{data.questions.map((q: Json) => (
              <tr key={q.id}>
                <td>{q.prompt}<div className="muted small">{KIND[q.kind]} · {answerText(q)}</div></td>
                <td>{name(lk.subjects, q.subject_id)}<div className="muted small">{name(lk.grades, q.grade_id) || "Any grade"}</div></td>
                <td>{q.topic || "—"}</td><td><Badge tone={TONE[q.difficulty]}>{q.difficulty}</Badge></td>
                <td className="num">{canEdit && <><button className="btn sm" onClick={() => setEdit(q)}>Edit</button> <button className="btn sm ghost" onClick={() => del(q)}>Remove</button></>}</td>
              </tr>
            ))}</tbody></table></div>
        )}
        {data?.total > data?.questions.length && <p className="muted small" style={{ padding: "0 20px" }}>Showing the newest {data.questions.length}. Filter to see others.</p>}
      </Card>
      {edit && <EditBank q={edit} topics={data?.topics || []} onClose={() => setEdit(null)} onSaved={(again) => { reload(); if (again) setEdit({ ...again }); else setEdit(null); }} />}
    </>
  );
}

function EditBank({ q: start, topics, onClose, onSaved }: { q: Json; topics: string[]; onClose: () => void; onSaved: (again?: Json) => void }) {
  const lk = useLookups()!;
  const [q, setQ] = useState<Q>(start.prompt ? toForm(start) : blankQ());
  const [m, setM] = useState({ subject_id: String(start.subject_id || ""), grade_id: String(start.grade_id || ""), topic: start.topic || "", difficulty: start.difficulty });
  const { busy, run } = useAction();
  const save = (another: boolean) => run(() => api(start.id ? `/lms/bank/${start.id}` : "/lms/bank", { method: start.id ? "PUT" : "POST", body: { ...toApi(q), ...m, subject_id: Number(m.subject_id), grade_id: m.grade_id ? Number(m.grade_id) : null, topic: m.topic || null } }), "Saved")
    .then((r) => { if (r) { onSaved(another ? m : undefined); if (another) setQ(blankQ()); } });
  const bad = busy || !m.subject_id || !q.prompt.trim();
  return (
    <Modal wide title={start.id ? "Edit question" : "Add to the question bank"} onClose={onClose} footer={<>{!start.id && <button className="btn" disabled={bad} onClick={() => save(true)}>Save and add another</button>}<button className="btn primary" disabled={bad} onClick={() => save(false)}>Save</button></>}>
      <div className="stack">
        <div className="form cols">
          <Field label="Subject / learning area"><select value={m.subject_id} onChange={(e) => setM({ ...m, subject_id: e.target.value })}><option value="">Choose…</option>{lk.subjects.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
          <Field label="Grade"><select value={m.grade_id} onChange={(e) => setM({ ...m, grade_id: e.target.value })}><option value="">Any grade</option>{lk.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select></Field>
          <Field label="Topic"><input list="bank-topics" value={m.topic} onChange={(e) => setM({ ...m, topic: e.target.value })} /><datalist id="bank-topics">{topics.map((t) => <option key={t} value={t} />)}</datalist></Field>
          <Field label="Difficulty"><select value={m.difficulty} onChange={(e) => setM({ ...m, difficulty: e.target.value })}><option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option></select></Field>
        </div>
        <QuestionEditor q={q} set={(p) => setQ({ ...q, ...p })} />
      </div>
    </Modal>
  );
}
