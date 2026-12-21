import { useState } from "react";
import { api, Json } from "../api";
import { ACADEMIC, can, useAuth } from "../auth";
import { LessonPlans } from "../components/LessonPlans";
import { Files, PickFiles, upload, UploadButton } from "../components/Files";
import { Bank, BankPicker, blankQ, Q, QuestionEditor, toApi, toForm } from "../components/Questions";
import { Alert, Badge, Card, Empty, Field, Loading, Meter, Modal, Page, Stat, Tabs, toast, useAction, useApi, useForm } from "../components/ui";
import { date, dateTime, fileSize, today } from "../format";
import { allStreams, Grade, useLookups } from "../lookups";

type Tab = "homework" | "quizzes" | "plans" | "bank" | "notes" | "logins" | "space";

/** Grade / stream / subject picker used by every LMS form. */
function Scope({ grades, f, set }: { grades: Grade[]; f: Json; set: (k: string, v: Json) => void }) {
  const lk = useLookups();
  const g = grades.find((x) => x.id === Number(f.grade_id));
  return (
    <div className="form cols">
      <Field label="Grade">
        <select value={f.grade_id || ""} onChange={(e) => { set("grade_id", e.target.value); set("stream_id", ""); }} required>
          <option value="">Choose…</option>
          {grades.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </select>
      </Field>
      <Field label="Stream" hint="Leave blank for the whole grade">
        <select value={f.stream_id || ""} onChange={(e) => set("stream_id", e.target.value)}>
          <option value="">All streams</option>
          {g?.streams.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
      </Field>
      <Field label="Subject / learning area">
        <select value={f.subject_id || ""} onChange={(e) => set("subject_id", e.target.value)}>
          <option value="">—</option>
          {lk?.subjects.filter((s) => !g || s.levels.includes(g.level)).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
      </Field>
    </div>
  );
}

const scopeBody = (f: Json) => ({ grade_id: Number(f.grade_id), stream_id: f.stream_id ? Number(f.stream_id) : null, subject_id: f.subject_id ? Number(f.subject_id) : null });

export default function Lms() {
  const [tab, setTab] = useState<Tab>("homework");
  const lk = useLookups();
  const [grade, setGrade] = useState("");
  const { me } = useAuth();
  if (!lk) return <Loading />;
  return (
    <Page title="Learning" sub="Homework, online quizzes and notes for learners; parents see them too"
      actions={<select value={grade} onChange={(e) => setGrade(e.target.value)}><option value="">All grades</option>{lk.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>}>
      <Tabs value={tab} onChange={setTab} tabs={[["homework", "Homework"], ["quizzes", "Quizzes"], ...(can(me, ...ACADEMIC) ? [["plans", "Lesson plans"] as [Tab, string]] : []), ["bank", "Question bank"], ["notes", "Notes & files"], ["logins", "Learner logins"], ["space", "File space"]]} />
      {tab === "homework" && <Homework grades={lk.grades} grade={grade} />}
      {tab === "quizzes" && <Quizzes grades={lk.grades} grade={grade} />}
      {tab === "plans" && can(me, ...ACADEMIC) && <LessonPlans grades={lk.grades} grade={grade} />}
      {tab === "bank" && <Bank grade={grade} canEdit={can(me, ...ACADEMIC)} />}
      {tab === "notes" && <Notes grades={lk.grades} grade={grade} />}
      {tab === "logins" && <Logins grades={lk.grades} />}
      {tab === "space" && <FileSpace />}
    </Page>
  );
}

// ------------------------------------------------------------------ file space

const monthsAgo = (n: number) => {
  const d = new Date();
  d.setMonth(d.getMonth() - n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

function FileSpace() {
  const [before, setBefore] = useState(monthsAgo(6));
  const { data, error, reload } = useApi(`/lms/storage?before=${before}`, [before]);
  const { busy, run } = useAction();
  if (!data) return <Loading error={error} />;
  const kinds: [string, string][] = [["handed_in", "Work handed in by learners"], ["homework", "Attached to homework"], ["notes", "Notes and shared files"]];
  return (
    <div className="grid g2" style={{ alignItems: "start" }}>
      <Card title={`${fileSize(data.used_bytes)} of ${fileSize(data.limit_bytes)} used`}>
        <div className="stack">
          <Meter pct={data.pct} tone={data.pct >= 80 ? "amber" : undefined} />
          {data.pct >= 80 && <Alert tone={data.pct >= 95 ? "error" : "warn"}>{data.pct >= 100 ? "File space is full: new files are refused until some is cleared." : "File space is nearly full."} Clear old work, delete notes you no longer need, or ask ElimuBora for more.</Alert>}
          <table><tbody>{kinds.map(([k, l]) => (
            <tr key={k}><td>{l}</td><td className="num">{data.by_kind[k]?.files || 0} files</td><td className="num">{fileSize(data.by_kind[k]?.bytes || 0)}</td></tr>))}</tbody></table>
          {data.largest.length > 0 && <details><summary className="small">Largest files</summary>
            <table><tbody>{data.largest.map((f: Json) => (
              <tr key={f.id}><td style={{ overflowWrap: "anywhere" }}>{f.name}<div className="muted small">{f.shared ? "shared by staff" : "handed in by a learner"} · {date(f.created_at)}</div></td><td className="num">{fileSize(f.size)}</td></tr>))}</tbody></table></details>}
        </div>
      </Card>
      <Card title="Clear old work">
        <div className="stack">
          <p className="muted" style={{ margin: 0 }}>Delete the files learners handed in for marked homework due before a day. Work still waiting for a mark is kept for a year. Marks, comments and written answers stay, and so does everything teachers shared.</p>
          <Field label="Homework due before"><input type="date" value={before} max={monthsAgo(1)} onChange={(e) => e.target.value && setBefore(e.target.value)} /></Field>
          <div>{data.old.before !== before ? "Counting…" : data.old.files ? <>This deletes <strong>{data.old.files} file(s)</strong> and frees <strong>{fileSize(data.old.bytes)}</strong>.</> : "There is nothing that old to clear."}</div>
          {data.can_clear ? (
            <button className="btn danger" style={{ alignSelf: "flex-start" }} disabled={busy || !data.old.files || data.old.before !== before} onClick={() => confirm(`Delete ${data.old.files} handed-in file(s) for good? This cannot be undone.`) &&
              run(() => api("/lms/storage/clear", { body: { before } }), (r: Json) => `${r.files} file(s) deleted`).then(reload)}>Delete these files</button>
          ) : <p className="muted small" style={{ margin: 0 }}>A director or principal can do this.</p>}
        </div>
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------ homework

function Homework({ grades, grade }: { grades: Grade[]; grade: string }) {
  const { me } = useAuth();
  const { data, reload } = useApi<Json[]>(`/lms/assignments${grade ? `?grade_id=${grade}` : ""}`);
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const teach = can(me, ...ACADEMIC);
  return (
    <>
      <Card pad={false} title="Homework" actions={teach && <button className="btn primary sm" onClick={() => setAdding(true)}>Set homework</button>}>
        {!data ? <Loading /> : data.length === 0 ? <Empty>No homework yet.</Empty> : (
          <table><thead><tr><th>Title</th><th>For</th><th>Due</th><th className="num">Handed in</th><th className="num">Marked</th></tr></thead>
            <tbody>{data.map((a) => (
              <tr key={a.id} className="click" onClick={() => setOpen(a.id)}>
                <td><strong>{a.title}</strong>{a.files.length > 0 && <span className="muted small"> 📎 {a.files.length}</span>}</td><td>{a.for}</td>
                <td>{date(a.due_on)} {a.due_on < today() && <Badge>closed</Badge>}</td>
                <td className="num">{a.submitted}/{a.class_size}</td><td className="num">{a.marked}</td>
              </tr>))}</tbody></table>
        )}
      </Card>
      {adding && <NewHomework grades={grades} onClose={() => setAdding(false)} onDone={() => { setAdding(false); reload(); }} />}
      {open && <MarkHomework id={open} canMark={teach} onClose={() => { setOpen(null); reload(); }} />}
    </>
  );
}

function NewHomework({ grades, onClose, onDone }: { grades: Grade[]; onClose: () => void; onDone: () => void }) {
  const { f, setF, bind } = useForm<Json>({ grade_id: "", stream_id: "", subject_id: "", title: "", instructions: "", due_on: today(), max_score: "10", sms_parents: false });
  const { busy, run } = useAction();
  const [attached, setAttached] = useState<File[]>([]);
  const create = (body: Json) => api("/lms/assignments", { body }).then(async (r) => {
    if (attached.length) {
      try {
        await upload(`/lms/assignments/${r.id}/files`, attached);
      } catch (e) { // the homework is set: say what is missing instead of letting it be set twice
        toast(`Homework set, but the files were not attached: ${(e as Error).message}. Open it to attach them.`, true);
        return { ...r, partly: true };
      }
    }
    return r;
  });
  const save = () => run(() => create({ ...scopeBody(f), title: f.title, instructions: f.instructions || null, due_on: f.due_on, max_score: Number(f.max_score), sms_parents: f.sms_parents }))
    .then((r) => { if (r) { if (!r.partly) toast(r.sms_sent ? `Homework set; ${r.sms_sent} parents told by SMS` : "Homework set"); onDone(); } });
  return (
    <Modal title="Set homework" onClose={onClose} footer={<button className="btn primary" disabled={busy || !f.grade_id || !f.title} onClick={save}>Save</button>}>
      <div className="form">
        <Scope grades={grades} f={f} set={(k, v) => setF((p: Json) => ({ ...p, [k]: v }))} />
        <Field label="Title"><input {...bind("title")} autoFocus /></Field>
        <Field label="Instructions"><textarea {...bind("instructions")} /></Field>
        <PickFiles files={attached} onChange={setAttached} label="Attach a worksheet" />
        <div className="form cols">
          <Field label="Due"><input type="date" {...bind("due_on")} /></Field>
          <Field label="Marked out of"><input inputMode="decimal" {...bind("max_score")} /></Field>
        </div>
        <label className="check"><input type="checkbox" checked={!!f.sms_parents} onChange={(e) => setF({ ...f, sms_parents: e.target.checked })} /> SMS parents about it</label>
      </div>
    </Modal>
  );
}

function MarkHomework({ id, canMark, onClose }: { id: number; canMark: boolean; onClose: () => void }) {
  const { data, reload } = useApi(`/lms/assignments/${id}`);
  const [edits, setEdits] = useState<Record<number, { score: string; feedback: string }>>({});
  const { busy, run } = useAction();
  if (!data) return <Modal title="Homework" onClose={onClose}><Loading /></Modal>;
  const a = data.assignment;
  const val = (r: Json) => edits[r.learner_id] ?? { score: r.score ?? "", feedback: r.feedback ?? "" };
  const set = (r: Json, k: "score" | "feedback", v: string) => setEdits({ ...edits, [r.learner_id]: { ...val(r), [k]: v } });
  const save = () => run(() => api(`/lms/assignments/${id}/mark`, { body: Object.entries(edits).map(([lid, e]) => ({ learner_id: Number(lid), score: e.score === "" ? null : Number(e.score), feedback: e.feedback || null })) }), "Marks saved")
    .then((r) => { if (r) { setEdits({}); reload(); } });
  const remove = () => confirm("Delete this homework and all submissions?") && run(() => api(`/lms/assignments/${id}`, { method: "DELETE" }), "Deleted").then((r) => r && onClose());
  return (
    <Modal wide title={a.title} onClose={onClose} footer={canMark && <><button className="btn danger" onClick={remove}>Delete</button><button className="btn primary" disabled={busy || !Object.keys(edits).length} onClick={save}>Save marks</button></>}>
      <div className="stack">
        <div className="muted">{a.for} · due {date(a.due_on)} · out of {a.max_score}{a.instructions && <div style={{ whiteSpace: "pre-wrap", marginTop: 6, color: "var(--ink)" }}>{a.instructions}</div>}</div>
        {(canMark || a.files.length > 0) && <div className="row wrap"><Files files={a.files} onDelete={canMark ? (f) => confirm(`Remove ${f.name}?`) && run(() => api(`/lms/files/${f.id}`, { method: "DELETE" }), "Removed").then(() => reload()) : undefined} />{canMark && a.files.length < 5 && <UploadButton path={`/lms/assignments/${id}/files`} label="Attach a file" onDone={reload} />}</div>}
        <div className="table-wrap"><table><thead><tr><th>Learner</th><th>Answer</th><th style={{ width: 90 }}>Score</th><th>Feedback</th></tr></thead>
          <tbody>{data.roster.map((r: Json) => (
            <tr key={r.learner_id}>
              <td>{r.name}<div className="muted small">{r.admission_no}</div></td>
              <td style={{ maxWidth: 320 }}>{r.submitted_at ? <>{r.answer && <div style={{ whiteSpace: "pre-wrap" }}>{r.answer}</div>}<Files files={r.files} /><div className="muted small">{dateTime(r.submitted_at)} {r.late && <Badge tone="amber">late</Badge>}</div></> : <span className="muted">Not handed in online</span>}</td>
              <td>{canMark ? <input inputMode="decimal" value={val(r).score} onChange={(e) => set(r, "score", e.target.value)} /> : r.score ?? "—"}</td>
              <td>{canMark ? <input value={val(r).feedback} onChange={(e) => set(r, "feedback", e.target.value)} /> : r.feedback}</td>
            </tr>))}</tbody></table></div>
        <p className="muted small">Work handed in on paper can be marked here too.</p>
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------ quizzes

function Quizzes({ grades, grade }: { grades: Grade[]; grade: string }) {
  const { me } = useAuth();
  const { data, reload } = useApi<Json[]>(`/lms/quizzes${grade ? `?grade_id=${grade}` : ""}`);
  const [edit, setEdit] = useState<Json | null>(null);
  const [results, setResults] = useState<number | null>(null);
  const { run } = useAction();
  const teach = can(me, ...ACADEMIC);
  const publish = (z: Json, on: boolean, sms = false) => run(() => api(`/lms/quizzes/${z.id}/publish?publish=${on}&sms_parents=${sms}`, { method: "POST" }), on ? "Published: learners can take it now" : "Hidden from learners").then(() => reload());
  const open = async (z: Json) => setEdit(await api(`/lms/quizzes/${z.id}`));
  return (
    <>
      <Card pad={false} title="Quizzes" actions={teach && <button className="btn primary sm" onClick={() => setEdit({})}>New quiz</button>}>
        {!data ? <Loading /> : data.length === 0 ? <Empty>No quizzes yet. Questions can be multiple choice, true/false or short answer; marking is automatic.</Empty> : (
          <table><thead><tr><th>Quiz</th><th>For</th><th className="num">Questions</th><th>Time</th><th className="num">Taken</th><th></th></tr></thead>
            <tbody>{data.map((z) => (
              <tr key={z.id}>
                <td><strong>{z.title}</strong> {z.is_published ? <Badge tone="green">open</Badge> : <Badge>draft</Badge>}</td>
                <td>{z.for}</td><td className="num">{z.pick_count ? `${z.paper_size} of ${z.question_count}` : z.question_count}{(z.pick_count || z.shuffle_questions || z.shuffle_options) && <div className="muted small">mixed</div>}</td>
                <td>{z.time_limit_minutes ? `${z.time_limit_minutes} min` : "No limit"}{z.closes_at && <div className="muted small">closes {dateTime(z.closes_at)}</div>}</td>
                <td className="num">{z.taken_by}/{z.class_size}</td>
                <td className="num"><div className="toolbar" style={{ justifyContent: "flex-end" }}>
                  <button className="btn sm" onClick={() => setResults(z.id)}>Results</button>
                  {teach && !z.taken_by && <button className="btn sm" onClick={() => open(z)}>Edit</button>}
                  {teach && (z.is_published ? <button className="btn sm" onClick={() => publish(z, false)}>Close</button>
                    : <><button className="btn sm primary" onClick={() => publish(z, true)}>Publish</button><button className="btn sm" title="Publish and SMS parents" onClick={() => publish(z, true, true)}>+ SMS</button></>)}
                </div></td>
              </tr>))}</tbody></table>
        )}
      </Card>
      {edit && <QuizBuilder grades={grades} quiz={edit} onClose={() => setEdit(null)} onDone={() => { setEdit(null); reload(); }} />}
      {results && <QuizResults id={results} onClose={() => setResults(null)} />}
    </>
  );
}

function QuizBuilder({ grades, quiz, onClose, onDone }: { grades: Grade[]; quiz: Json; onClose: () => void; onDone: () => void }) {
  // the input shows local time: shift by the time zone before cutting the ISO string
  const local = (d: string | null) => (d ? new Date(new Date(d).getTime() - new Date(d).getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "");
  const [bank, setBank] = useState(false);
  const [f, setF] = useState<Json>({
    grade_id: quiz.grade_id || "", stream_id: quiz.stream_id || "", subject_id: quiz.subject_id || "", title: quiz.title || "", instructions: quiz.instructions || "",
    time_limit_minutes: quiz.time_limit_minutes || "", closes_at: local(quiz.closes_at), max_attempts: quiz.max_attempts || 1, show_answers: quiz.show_answers ?? true,
    pick_count: quiz.pick_count || "", shuffle_questions: quiz.shuffle_questions ?? false, shuffle_options: quiz.shuffle_options ?? false,
  });
  const [qs, setQs] = useState<Q[]>(quiz.questions?.map(toForm) || [blankQ()]);
  const { busy, run } = useAction();
  const setQ = (i: number, patch: Partial<Q>) => setQs(qs.map((q, j) => (j === i ? { ...q, ...patch } : q)));
  const uneven = !!f.pick_count && new Set(qs.map((q) => Number(q.points))).size > 1;
  const save = () => {
    const body = {
      ...scopeBody(f), title: f.title, instructions: f.instructions || null, time_limit_minutes: f.time_limit_minutes ? Number(f.time_limit_minutes) : null,
      closes_at: f.closes_at ? new Date(f.closes_at).toISOString() : null, max_attempts: Number(f.max_attempts), show_answers: f.show_answers,
      pick_count: f.pick_count ? Number(f.pick_count) : null, shuffle_questions: f.shuffle_questions, shuffle_options: f.shuffle_options,
      questions: qs.map(toApi),
    };
    return run(() => api(quiz.id ? `/lms/quizzes/${quiz.id}` : "/lms/quizzes", { method: quiz.id ? "PUT" : "POST", body }), "Quiz saved").then((r) => r && onDone());
  };
  return (
    <Modal wide title={quiz.id ? "Edit quiz" : "New quiz"} onClose={onClose} footer={<><span className="muted small" style={{ marginRight: "auto" }}>{f.pick_count ? `${f.pick_count} of ${qs.length} questions for each learner` : `${qs.length} questions · ${qs.reduce((s, q) => s + Number(q.points || 0), 0)} points`}</span><button className="btn primary" disabled={busy || !f.grade_id || !f.title} onClick={save}>Save quiz</button></>}>
      <div className="stack">
        <Scope grades={grades} f={f} set={(k, v) => setF((p: Json) => ({ ...p, [k]: v }))} />
        <div className="form cols">
          <Field label="Title" full><input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          <Field label="Time limit (minutes)" hint="Blank: no limit"><input inputMode="numeric" value={f.time_limit_minutes} onChange={(e) => setF({ ...f, time_limit_minutes: e.target.value })} /></Field>
          <Field label="Closes"><input type="datetime-local" value={f.closes_at} onChange={(e) => setF({ ...f, closes_at: e.target.value })} /></Field>
          <Field label="Attempts allowed"><input inputMode="numeric" value={f.max_attempts} onChange={(e) => setF({ ...f, max_attempts: e.target.value })} /></Field>
          <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={f.show_answers} onChange={(e) => setF({ ...f, show_answers: e.target.checked })} /> Show correct answers after submitting</label>
          <Field label="Questions for each learner" hint={uneven ? "Every question must carry the same points for this" : "Blank: everyone gets all of them. A number: each learner gets that many, drawn at random."}><input inputMode="numeric" value={f.pick_count} onChange={(e) => setF({ ...f, pick_count: e.target.value.replace(/\D/g, "") })} /></Field>
          <div className="stack tight" style={{ alignSelf: "end" }}>
            <label className="check"><input type="checkbox" checked={f.shuffle_questions} onChange={(e) => setF({ ...f, shuffle_questions: e.target.checked })} /> Mix the order of questions</label>
            <label className="check"><input type="checkbox" checked={f.shuffle_options} onChange={(e) => setF({ ...f, shuffle_options: e.target.checked })} /> Mix the order of options</label>
          </div>
        </div>
        {qs.map((q, i) => (
          <div key={i} className="card card-pad">
            <QuestionEditor q={q} set={(p) => setQ(i, p)} title={<strong>Question {i + 1}</strong>} extra={<button className="btn sm ghost" disabled={qs.length === 1} onClick={() => setQs(qs.filter((_, j) => j !== i))}>Remove</button>} />
          </div>
        ))}
        {bank ? <BankPicker subject={String(f.subject_id)} grade={String(f.grade_id)} onClose={() => setBank(false)} onAdd={(more) => setQs((now) => [...now.filter((q) => q.prompt.trim()), ...more])} />
          : <div className="toolbar"><button className="btn" onClick={() => setQs([...qs, blankQ()])}>Add question</button><button className="btn" onClick={() => setBank(true)}>Add from the question bank</button></div>}
      </div>
    </Modal>
  );
}

function QuizResults({ id, onClose }: { id: number; onClose: () => void }) {
  const { data } = useApi(`/lms/quizzes/${id}/results`);
  const { me } = useAuth();
  const { busy, run } = useAction();
  const [topic, setTopic] = useState("");
  const toBank = () => run(() => api(`/lms/bank/from-quiz/${id}?topic=${encodeURIComponent(topic)}`, { method: "POST" }), (r) => `${r.added} question(s) added to the bank${r.skipped ? `; ${r.skipped} were already there` : ""}`);
  return (
    <Modal wide title={data ? `Results: ${data.quiz.title}` : "Results"} onClose={onClose} footer={data && can(me, ...ACADEMIC) && <><input style={{ width: 200 }} placeholder="Topic (optional)" value={topic} onChange={(e) => setTopic(e.target.value)} /><button className="btn" disabled={busy} onClick={toBank}>Save questions to the bank</button></>}>
      {!data ? <Loading /> : (
        <div className="stack">
          <div className="grid g3">
            <Stat k="Taken" v={`${data.taken} of ${data.class_size}`} />
            <Stat k="Class mean" v={data.mean_percent === null ? "—" : `${data.mean_percent}%`} />
            <Stat k="Total points" v={data.quiz.total_points} />
          </div>
          <Card pad={false} title="By question">
            <table><tbody>{data.items.map((q: Json, i: number) => (
              <tr key={q.question_id}><td>{i + 1}. {q.prompt}</td><td className="num" style={{ width: 160 }}>{q.percent === null ? "—" : <span className={q.percent < 50 ? "owe" : ""}>{q.percent}% right</span>}{data.quiz.pick_count && q.answered > 0 && <div className="muted small">{q.correct} of {q.answered} who had it</div>}</td></tr>
            ))}</tbody></table>
          </Card>
          <Card pad={false} title="Learners (best attempt)">
            <table><thead><tr><th>Learner</th><th className="num">Score</th><th className="num">Attempts</th><th>Submitted</th></tr></thead>
              <tbody>{data.roster.map((r: Json) => (
                <tr key={r.learner_id}><td>{r.name} <span className="muted small">{r.admission_no}</span></td>
                  <td className="num">{r.score === null ? <span className="muted">not taken</span> : `${r.score} (${r.percent}%)`}</td>
                  <td className="num">{r.attempts}</td><td>{r.submitted_at ? dateTime(r.submitted_at) : ""} {r.late && <Badge tone="amber">time ran out</Badge>}</td></tr>
              ))}</tbody></table>
          </Card>
        </div>
      )}
    </Modal>
  );
}

// ------------------------------------------------------------------ notes

function Notes({ grades, grade }: { grades: Grade[]; grade: string }) {
  const { me } = useAuth();
  const { data, reload } = useApi<Json[]>(`/lms/resources${grade ? `?grade_id=${grade}` : ""}`);
  const { f, setF, bind, reset } = useForm<Json>({ grade_id: "", stream_id: "", subject_id: "", kind: "note", title: "", body: "", url: "" });
  const { busy, run } = useAction();
  const teach = can(me, ...ACADEMIC);
  const [attached, setAttached] = useState<File[]>([]);
  const send = () => (f.kind === "file" ? upload("/lms/resources/file", attached, { grade_id: f.grade_id, stream_id: f.stream_id, subject_id: f.subject_id, title: f.title, body: f.body }) : api("/lms/resources", { body: { ...scopeBody(f), kind: f.kind, title: f.title, body: f.body || null, url: f.url || null } }));
  const save = () => run(send, "Shared with learners").then((r) => { if (r) { reset(); setAttached([]); reload(); } });
  const del = (id: number) => confirm("Remove this?") && run(() => api(`/lms/resources/${id}`, { method: "DELETE" })).then(() => reload());
  return (
    <div className="grid g2">
      {teach && <Card title="Share notes, files or a link">
        <div className="form">
          <Scope grades={grades} f={f} set={(k, v) => setF((p: Json) => ({ ...p, [k]: v }))} />
          <div className="seg" style={{ justifySelf: "start" }}>{[["note", "Notes"], ["file", "Files"], ["link", "Link"], ["video", "Video"]].map(([k, l]) => <button key={k} className={f.kind === k ? "on" : ""} onClick={() => setF({ ...f, kind: k })}>{l}</button>)}</div>
          <Field label="Title"><input {...bind("title")} /></Field>
          {f.kind === "note" ? <Field label="Notes"><textarea style={{ minHeight: 140 }} {...bind("body")} /></Field>
            : f.kind === "file" ? <><PickFiles files={attached} onChange={setAttached} label="Choose files" /><Field label="Note for learners (optional)"><input {...bind("body")} /></Field></>
            : <><Field label="Link" hint="https://…"><input {...bind("url")} /></Field><Field label="Note for learners (optional)"><input {...bind("body")} /></Field></>}
          <button className="btn primary" disabled={busy || !f.grade_id || !f.title || (f.kind === "file" && !attached.length)} onClick={save}>Share</button>
        </div>
      </Card>}
      <Card pad={false} title="Shared">
        {!data ? <Loading /> : data.length === 0 ? <Empty>Nothing shared yet.</Empty> : data.map((r) => (
          <div key={r.id} style={{ padding: "12px 20px", borderBottom: "1px solid var(--line-2)" }}>
            <div className="spread"><div><Badge tone={r.kind === "note" ? undefined : "blue"}>{r.kind}</Badge> <strong>{r.title}</strong></div>{teach && <button className="btn sm ghost" onClick={() => del(r.id)}>Remove</button>}</div>
            <div className="muted small">{r.for} · {date(r.created_at)}</div>
            {r.url && <a href={r.url} target="_blank" rel="noreferrer" className="small">{r.url}</a>}
            <Files files={r.files} />
            {r.body && <div className="small" style={{ whiteSpace: "pre-wrap", marginTop: 4 }}>{r.body.length > 240 ? `${r.body.slice(0, 240)}…` : r.body}</div>}
          </div>
        ))}
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------ learner logins

function Logins({ grades }: { grades: Grade[] }) {
  const streams = allStreams(grades);
  const [stream, setStream] = useState<string>(streams[0] ? String(streams[0].id) : "");
  const { data, reload } = useApi<Json[]>(stream ? `/lms/learner-accounts?stream_id=${stream}` : null);
  const [slips, setSlips] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const issue = (body: Json) => run(() => api("/lms/learner-accounts", { body })).then((r) => { if (r) { setSlips(r); reload(); } });
  const without = (data || []).filter((l) => !l.has_login || l.locked);
  return (
    <div className="stack">
      <Alert tone="info">Learners sign in with the school code, their admission number and a 6-digit PIN. PINs are shown once: print the slips and hand them out. Issuing again replaces the old PIN and unlocks a locked account.</Alert>
      <Card pad={false} title="Class" actions={<>
        <select value={stream} onChange={(e) => setStream(e.target.value)}>{streams.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}</select>
        {without.length > 0 && <button className="btn sm" disabled={busy} onClick={() => issue({ learner_ids: without.map((l) => l.learner_id) })}>Issue {without.length} missing</button>}
        <button className="btn primary sm" disabled={busy || !stream} onClick={() => confirm("Issue new PINs for the whole class? Old PINs stop working.") && issue({ stream_id: Number(stream) })}>New PINs for class</button>
      </>}>
        {!data ? <Loading /> : data.length === 0 ? <Empty>No learners in this stream.</Empty> : (
          <table><thead><tr><th>Learner</th><th>Adm</th><th>Login</th><th></th></tr></thead>
            <tbody>{data.map((l) => (
              <tr key={l.learner_id}><td>{l.name}</td><td>{l.admission_no}</td>
                <td>{l.locked ? <Badge tone="red">locked</Badge> : l.has_login ? <Badge tone="green">active</Badge> : <Badge>none</Badge>}</td>
                <td className="num"><button className="btn sm" disabled={busy} onClick={() => issue({ learner_ids: [l.learner_id] })}>{l.has_login ? "Reset PIN" : "Issue PIN"}</button></td></tr>
            ))}</tbody></table>
        )}
      </Card>
      {slips && (
        <Modal wide title="PIN slips" onClose={() => setSlips(null)} footer={<button className="btn primary" onClick={() => window.print()}>Print</button>}>
          <Alert tone="warn">These PINs will not be shown again.</Alert>
          <div className="pin-slips">
            {slips.accounts.map((a: Json) => (
              <div key={a.learner_id} className="pin-slip">
                <strong>{a.name}</strong><div className="muted small">{a.grade} {a.stream}</div>
                <div className="small" style={{ marginTop: 6 }}>Go to <strong>{location.host}/login</strong> → Learner</div>
                <div className="small">School code: <strong>{slips.school_code}</strong></div>
                <div className="small">Admission no: <strong>{a.admission_no}</strong></div>
                <div style={{ fontSize: 20, letterSpacing: 4, fontWeight: 700, marginTop: 4 }}>{a.pin}</div>
              </div>
            ))}
          </div>
        </Modal>
      )}
    </div>
  );
}
