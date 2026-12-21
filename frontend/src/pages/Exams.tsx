import { useEffect, useState } from "react";
import { api, Json, saveOrQueue } from "../api";
import { can, has, useAuth } from "../auth";
import { Upgrade } from "../components/Upgrade";
import { Badge, Card, Empty, Field, Loading, Modal, Page, Stat, Tabs, toast, useAction, useApi } from "../components/ui";
import { useLookups } from "../lookups";

export default function Exams() {
  const { me } = useAuth();
  const lk = useLookups();
  const [examId, setExamId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const { data: exams, reload } = useApi("/academics/exams");
  if (!lk || !exams) return <Loading />;
  const open = exams.find((e: Json) => e.id === examId);
  if (examId && !has(me, "exam_analysis"))
    return (
      <Page title={open?.name || "Exam"} actions={<button className="btn" onClick={() => { setExamId(null); reload(); }}>Back</button>}>
        <MarkEntry examId={examId} onSaved={() => undefined} />
        <Upgrade feature="exam_analysis" />
      </Page>
    );
  if (examId) return <ExamView examId={examId} onBack={() => { setExamId(null); reload(); }} />;
  return (
    <Page title="Exams & analysis" sub="Mark entry, ranking, subject and stream analysis, top improvers"
      actions={can(me, "director", "principal", "deputy") && <button className="btn primary" onClick={() => setCreating(true)}>New exam</button>}>
      <Card pad={false}>
        {exams.length === 0 ? <Empty>No exams yet.</Empty> : (
          <table><thead><tr><th>Exam</th><th>Grade</th><th>Term</th><th className="num">Marks entered</th></tr></thead>
            <tbody>{exams.map((e: Json) => (
              <tr key={e.id} className="click" onClick={() => setExamId(e.id)}><td><strong>{e.name}</strong></td><td>{e.grade}</td><td>{e.term}</td><td className="num">{e.marks_entered}</td></tr>
            ))}</tbody></table>
        )}
      </Card>
      {creating && <NewExam onClose={() => setCreating(false)} onCreated={(e) => { setCreating(false); setExamId(e.id); }} />}
    </Page>
  );
}

function NewExam({ onClose, onCreated }: { onClose: () => void; onCreated: (e: Json) => void }) {
  const lk = useLookups()!;
  const { data: schemes } = useApi("/setup/grading-schemes");
  const [f, setF] = useState<Json>({ name: "", grade_id: lk.grades[0]?.id, term_id: lk.currentTerm?.id, grading_scheme_id: "", out_of: 100 });
  const { busy, run } = useAction();
  const grade = lk.grades.find((g) => g.id === Number(f.grade_id));
  const scheme = f.grading_scheme_id || schemes?.find((s: Json) => (grade?.level === "legacy" ? s.kind === "844" : s.kind === "cbe"))?.id;
  return (
    <Modal title="New exam" onClose={onClose} footer={<button className="btn primary" disabled={busy || !f.name || !scheme} onClick={() => run(async () => onCreated(await api("/academics/exams", { body: { ...f, grade_id: Number(f.grade_id), term_id: Number(f.term_id), grading_scheme_id: Number(scheme), out_of: Number(f.out_of) } })))}>Create</button>}>
      <div className="form">
        <Field label="Name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="e.g. End of Term 1" autoFocus /></Field>
        <div className="form cols">
          <Field label="Grade"><select value={f.grade_id} onChange={(e) => setF({ ...f, grade_id: e.target.value, grading_scheme_id: "" })}>{lk.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select></Field>
          <Field label="Term"><select value={f.term_id} onChange={(e) => setF({ ...f, term_id: e.target.value })}>{lk.terms.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}</select></Field>
          <Field label="Grading"><select value={scheme || ""} onChange={(e) => setF({ ...f, grading_scheme_id: e.target.value })}>{schemes?.map((s: Json) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
          <Field label="Marked out of"><input value={f.out_of} onChange={(e) => setF({ ...f, out_of: e.target.value })} /></Field>
        </div>
      </div>
    </Modal>
  );
}

function ExamView({ examId, onBack }: { examId: number; onBack: () => void }) {
  const [tab, setTab] = useState<"marks" | "results" | "subjects">("marks");
  const { data: an, reload } = useApi(`/academics/exams/${examId}/analysis`);
  if (!an) return <Loading />;
  return (
    <Page title={an.exam.name} sub={`${an.entries} learners · ${an.exam.scheme}${an.previous_exam ? ` · compared with ${an.previous_exam}` : ""}`} actions={<><button className="btn" onClick={() => window.print()}>Print</button><button className="btn" onClick={onBack}>Back</button></>}>
      <Tabs value={tab} onChange={(t) => { setTab(t); reload(); }} tabs={[["marks", "Enter marks"], ["results", "Merit list"], ["subjects", "Subject & stream analysis"]]} />
      {tab === "marks" && <MarkEntry examId={examId} onSaved={reload} />}
      {tab === "results" && (
        <Card pad={false}>
          {an.learners.length === 0 ? <Empty>No marks yet.</Empty> : (
            <div className="table-wrap"><table>
              <thead><tr><th>#</th><th>Learner</th><th>Stream</th>{an.subjects.map((s: Json) => <th key={s.code} className="num">{s.code}</th>)}<th className="num">Mean</th><th>Grade</th><th className="num">Stream pos.</th><th className="num">Dev.</th></tr></thead>
              <tbody>{an.learners.map((r: Json) => (
                <tr key={r.learner_id}><td>{r.rank}</td><td><strong>{r.name}</strong></td><td>{r.stream}</td>
                  {an.subjects.map((s: Json) => <td key={s.code} className="num">{r.subjects[s.code] ? <>{r.subjects[s.code].score} <span className="muted small">{r.subjects[s.code].grade}</span></> : "—"}</td>)}
                  <td className="num"><strong>{r.mean}</strong></td><td>{r.mean_grade}</td><td className="num">{r.stream_rank}/{r.stream_out_of}</td>
                  <td className="num">{r.deviation === null ? "" : <span className={r.deviation >= 0 ? "credit" : "owe"}>{r.deviation > 0 ? "+" : ""}{r.deviation}</span>}</td></tr>
              ))}</tbody>
            </table></div>
          )}
        </Card>
      )}
      {tab === "subjects" && (
        <>
          <div className="grid g4">
            <Stat k="Overall mean" v={an.mean ?? "—"} />
            <Stat k="Entries" v={an.entries} />
            <Stat k="Best subject" v={an.subjects[0]?.name || "—"} s={an.subjects[0] && `mean ${an.subjects[0].mean}`} tone="good" />
            <Stat k="Weakest subject" v={an.subjects.at(-1)?.name || "—"} s={an.subjects.at(-1) && `mean ${an.subjects.at(-1).mean}`} tone="warn" />
          </div>
          <div className="grid g2">
            <Card title="Subjects" pad={false}><table><thead><tr><th>Subject</th><th className="num">Mean</th><th>Grade</th><th className="num">High</th><th className="num">Low</th><th className="num">Dev.</th></tr></thead>
              <tbody>{an.subjects.map((s: Json) => <tr key={s.code}><td>{s.name}</td><td className="num">{s.mean}</td><td>{s.mean_grade}</td><td className="num">{s.highest}</td><td className="num">{s.lowest}</td><td className="num"><Dev v={s.deviation} /></td></tr>)}</tbody></table></Card>
            <div className="stack">
              <Card title="Streams" pad={false}><table><tbody>{an.streams.map((s: Json) => <tr key={s.stream}><td>{s.stream}</td><td className="num">{s.entries} learners</td><td className="num"><strong>{s.mean}</strong></td></tr>)}</tbody></table></Card>
              <Card title="Grade distribution"><div className="row wrap">{Object.entries(an.grade_distribution).map(([g, n]) => <Badge key={g}>{g}: {n as number}</Badge>)}</div></Card>
              <Card title="Top improvers" pad={false}>{an.top_improvers.length === 0 ? <Empty>Needs an earlier exam for this grade.</Empty> : (
                <table><tbody>{an.top_improvers.map((r: Json) => <tr key={r.learner_id}><td>{r.name}</td><td className="num credit">+{r.deviation}</td></tr>)}</tbody></table>
              )}</Card>
            </div>
          </div>
          <StreamGrid an={an} />
          {an.teachers.length > 0 && (
            <Card title="Teachers" pad={false}>
              <div className="table-wrap"><table>
                <thead><tr><th>#</th><th>Teacher</th><th>Classes</th><th className="num">Entries</th><th className="num">Mean</th><th>Grade</th><th className="num">Dev.</th></tr></thead>
                <tbody>{an.teachers.map((r: Json, i: number) => (
                  <tr key={r.teacher_id}><td>{i + 1}</td><td><strong>{r.name}</strong></td><td className="small">{r.classes.join(", ")}</td>
                    <td className="num">{r.entries}</td><td className="num"><strong>{r.mean}</strong></td><td>{r.mean_grade}</td><td className="num"><Dev v={r.deviation} /></td></tr>
                ))}</tbody>
              </table></div>
            </Card>
          )}
        </>
      )}
    </Page>
  );
}

function Dev({ v }: { v: number | null }) {
  if (v === null || v === undefined) return null;
  return <span className={v >= 0 ? "credit" : "owe"}>{v > 0 ? "+" : ""}{v}</span>;
}

// Streams down the side, subjects across: each cell is that class's mean in that subject, with its teacher.
function StreamGrid({ an }: { an: Json }) {
  if (!an.matrix?.length) return null;
  const streams = [...new Set<string>(an.matrix.map((c: Json) => c.stream))];
  const codes: string[] = an.subjects.map((s: Json) => s.code);
  const cell = (st: string, code: string) => an.matrix.find((c: Json) => c.stream === st && c.code === code);
  return (
    <Card title="Class by subject" pad={false}>
      <div className="table-wrap"><table>
        <thead><tr><th>Stream</th>{codes.map((c) => <th key={c} className="num">{c}</th>)}</tr></thead>
        <tbody>{streams.map((st) => (
          <tr key={st}><td><strong>{st}</strong></td>{codes.map((code) => {
            const c = cell(st, code);
            return <td key={code} className="num" title={c?.teacher ? `Taught by ${c.teacher}` : undefined}>
              {c ? <>{c.mean} <span className="muted small">{c.mean_grade}</span><br /><span className="small"><Dev v={c.deviation} /></span>{c.teacher && <div className="muted small">{c.teacher}</div>}</> : "—"}
            </td>;
          })}</tr>
        ))}</tbody>
      </table></div>
    </Card>
  );
}

function MarkEntry({ examId, onSaved }: { examId: number; onSaved: () => void }) {
  const lk = useLookups()!;
  const { data: exams } = useApi("/academics/exams");
  const exam = exams?.find((e: Json) => e.id === examId);
  const grade = lk.grades.find((g) => g.id === exam?.grade_id);
  const subjects = lk.subjects.filter((s) => !grade || s.levels.includes(grade.level));
  const [subjectId, setSubjectId] = useState<number | null>(null);
  const [streamId, setStreamId] = useState<string>("");
  const [vals, setVals] = useState<Record<number, string>>({});
  const [saving, setSaving] = useState(false);
  const sid = subjectId || subjects[0]?.id;
  const { data, error } = useApi(sid ? `/academics/exams/${examId}/sheet?subject_id=${sid}${streamId ? `&stream_id=${streamId}` : ""}` : null);
  useEffect(() => {
    if (data) setVals(Object.fromEntries(data.learners.map((l: Json) => [l.learner_id, l.score === null ? "" : String(l.score)])));
  }, [data]);
  if (!exam || !data) return <Loading error={error} />;
  const ready = data.subject_id === sid && (data.stream_id ?? null) === (streamId ? Number(streamId) : null); // not the sheet chosen before
  const wrong = (v: string) => v.trim() !== "" && !(Number(v) >= 0 && Number(v) <= exam.out_of);
  const bad = data.learners.filter((l: Json) => wrong(vals[l.learner_id] ?? ""));
  const save = async () => {
    if (bad.length) return toast(`Check the mark for ${bad[0].name}: “${vals[bad[0].learner_id]}” is not a number from 0 to ${exam.out_of}`, true);
    setSaving(true);
    try {
      const r = await saveOrQueue(`/academics/exams/${examId}/marks`, "PUT", { subject_id: sid, marks: Object.entries(vals).map(([k, v]) => ({ learner_id: Number(k), score: v.trim() === "" ? null : Number(v) })) }, `Marks ${exam.name}`);
      toast(r === "saved" ? "Marks saved" : "Saved on this device — will sync when online");
      onSaved();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Card title="Mark entry" actions={<>
      <select value={sid} onChange={(e) => setSubjectId(Number(e.target.value))}>{subjects.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
      <select value={streamId} onChange={(e) => setStreamId(e.target.value)}><option value="">All streams</option>{grade?.streams.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
    </>}>
      {!ready ? <Loading error={error} /> : <div className="stack">
        <table><thead><tr><th>Learner</th><th>Stream</th><th className="num">Score / {exam.out_of}</th></tr></thead>
          <tbody>{data.learners.map((l: Json, i: number) => (
            <tr key={l.learner_id}><td>{l.name} <span className="muted small">{l.admission_no}</span></td><td>{l.stream}</td>
              <td className="num"><input className={`score-input ${wrong(vals[l.learner_id] ?? "") ? "bad" : ""}`} aria-invalid={wrong(vals[l.learner_id] ?? "")} aria-label={`Score for ${l.name}`} inputMode="decimal" value={vals[l.learner_id] ?? ""} data-i={i}
                onChange={(e) => setVals({ ...vals, [l.learner_id]: e.target.value })}
                onKeyDown={(e) => { if (e.key === "Enter") (document.querySelector(`[data-i="${i + 1}"]`) as HTMLInputElement | null)?.focus(); }} /></td></tr>
          ))}</tbody></table>
        <span className="muted small">Press Enter to move to the next learner. Leave blank if absent.</span>
        <button className="btn primary" style={{ alignSelf: "flex-start" }} disabled={saving} onClick={save}>Save marks</button>
      </div>}
    </Card>
  );
}
