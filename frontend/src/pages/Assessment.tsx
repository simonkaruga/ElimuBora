import { useEffect, useState } from "react";
import { api, Json, saveOrQueue } from "../api";
import { Card, Empty, Field, Loading, Modal, Page, toast, useAction, useApi } from "../components/ui";
import { date, label } from "../format";
import { useLookups } from "../lookups";

export default function Assessment() {
  const lk = useLookups();
  const [gradeId, setGradeId] = useState<number | null>(null);
  const [subjectId, setSubjectId] = useState<string>("");
  const [taskId, setTaskId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  useEffect(() => {
    if (lk && !gradeId && lk.grades.length) setGradeId(lk.grades.find((g) => g.learners > 0)?.id || lk.grades[0].id);
  }, [lk, gradeId]);
  const term = lk?.currentTerm;
  const q = new URLSearchParams();
  if (term) q.set("term_id", String(term.id));
  if (gradeId) q.set("grade_id", String(gradeId));
  if (subjectId) q.set("subject_id", subjectId);
  const { data: tasks, reload } = useApi(gradeId ? `/academics/tasks?${q}` : null);
  if (!lk) return <Loading />;
  const grade = lk.grades.find((g) => g.id === gradeId);
  const subjects = lk.subjects.filter((s) => !grade || s.levels.includes(grade.level));
  if (taskId) return <TaskSheet taskId={taskId} onBack={() => { setTaskId(null); reload(); }} />;
  return (
    <Page title="CBE assessment" sub="Formative and summative tasks rated on the rubric; feeds report cards"
      actions={<button className="btn primary" onClick={() => setCreating(true)} disabled={!term}>New assessment task</button>}>
      <div className="toolbar">
        <select value={gradeId || ""} onChange={(e) => setGradeId(Number(e.target.value))}>{lk.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>
        <select value={subjectId} onChange={(e) => setSubjectId(e.target.value)}><option value="">All learning areas</option>{subjects.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
        <span className="muted">{term?.label}</span>
      </div>
      <Card pad={false}>
        {!tasks ? <Loading /> : tasks.length === 0 ? <Empty>No assessment tasks yet for this grade and term.</Empty> : (
          <table><thead><tr><th>Date</th><th>Task</th><th>Learning area</th><th>Strand / sub-strand</th><th>Type</th><th className="num">Rated</th></tr></thead>
            <tbody>{tasks.map((t: Json) => (
              <tr key={t.id} className="click" onClick={() => setTaskId(t.id)}>
                <td>{date(t.task_date)}</td><td><strong>{t.name}</strong></td><td>{t.subject}</td><td className="muted">{t.strand ? `${t.strand} › ${t.sub_strand}` : "—"}</td>
                <td>{label(t.kind)}</td><td className="num">{t.results_entered} / {grade?.learners}</td>
              </tr>
            ))}</tbody></table>
        )}
      </Card>
      {creating && term && grade && <NewTask termId={term.id} grade={grade} subjects={subjects} onClose={() => setCreating(false)} onCreated={(t) => { setCreating(false); setTaskId(t.id); }} />}
    </Page>
  );
}

function NewTask({ termId, grade, subjects, onClose, onCreated }: { termId: number; grade: Json; subjects: Json[]; onClose: () => void; onCreated: (t: Json) => void }) {
  const { data: rubrics } = useApi("/setup/rubrics");
  const [f, setF] = useState<Json>({ name: "", subject_id: subjects[0]?.id, kind: "formative", scheme_id: "", sub_strand_id: "" });
  const { data: curriculum } = useApi(f.subject_id ? `/setup/curriculum/${f.subject_id}?grade_id=${grade.id}` : null, [f.subject_id]);
  const { busy, run } = useAction();
  const active = rubrics?.filter((r: Json) => r.is_active) || [];
  const scheme = f.scheme_id || active.find((r: Json) => (["junior", "senior"].includes(grade.level) ? r.levels.length === 8 : r.levels.length === 4))?.id || active[0]?.id;
  return (
    <Modal title={`New task · ${grade.name}`} onClose={onClose} footer={<button className="btn primary" disabled={busy || !f.name} onClick={() => run(async () => onCreated(await api("/academics/tasks", { body: {
      term_id: termId, grade_id: grade.id, subject_id: Number(f.subject_id), scheme_id: Number(scheme), name: f.name, kind: f.kind, sub_strand_id: f.sub_strand_id ? Number(f.sub_strand_id) : null } })))}>Create and rate learners</button>}>
      <div className="form">
        <Field label="Task name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="e.g. Separating mixtures — practical" autoFocus /></Field>
        <Field label="Learning area"><select value={f.subject_id} onChange={(e) => setF({ ...f, subject_id: e.target.value, sub_strand_id: "" })}>{subjects.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        <Field label="Sub-strand (optional)" hint={curriculum && curriculum.length === 0 ? "No strands set up for this learning area yet (School setup › Curriculum)" : undefined}>
          <select value={f.sub_strand_id} onChange={(e) => setF({ ...f, sub_strand_id: e.target.value })}>
            <option value="">—</option>
            {curriculum?.map((st: Json) => <optgroup key={st.id} label={st.name}>{st.sub_strands.map((ss: Json) => <option key={ss.id} value={ss.id}>{ss.name}</option>)}</optgroup>)}
          </select>
        </Field>
        <div className="form cols">
          <Field label="Type"><select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="formative">Formative</option><option value="summative">Summative</option><option value="sba">School-based assessment (SBA)</option></select></Field>
          <Field label="Rubric"><select value={scheme || ""} onChange={(e) => setF({ ...f, scheme_id: e.target.value })}>{active.map((r: Json) => <option key={r.id} value={r.id}>{r.name} v{r.version}</option>)}</select></Field>
        </div>
      </div>
    </Modal>
  );
}

function TaskSheet({ taskId, onBack }: { taskId: number; onBack: () => void }) {
  const { data } = useApi(`/academics/tasks/${taskId}/sheet`);
  const [vals, setVals] = useState<Record<number, number | null>>({});
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (data) setVals(Object.fromEntries(data.learners.map((l: Json) => [l.learner_id, l.rubric_level_id])));
  }, [data]);
  if (!data) return <Loading />;
  const save = async () => {
    setSaving(true);
    try {
      const r = await saveOrQueue(`/academics/tasks/${taskId}/results`, "PUT", { results: Object.entries(vals).map(([k, v]) => ({ learner_id: Number(k), rubric_level_id: v })) }, `CBE ${data.task.name}`);
      toast(r === "saved" ? "Ratings saved" : "Saved on this device — will sync when online");
      onBack();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Page title={data.task.name} sub={`${data.task.subject}${data.task.sub_strand ? ` · ${data.task.strand} › ${data.task.sub_strand}` : ""}`} actions={<button className="btn" onClick={onBack}>Back</button>}>
      <Card pad={false}>
        <div className="table-wrap"><table>
          <thead><tr><th>Learner</th>{data.levels.map((lv: Json) => <th key={lv.id} style={{ textAlign: "center" }} title={lv.label}>{lv.code}</th>)}</tr></thead>
          <tbody>{data.learners.map((l: Json) => (
            <tr key={l.learner_id}>
              <td><strong>{l.name}</strong> <span className="muted small">{l.admission_no} {l.stream}</span></td>
              {data.levels.map((lv: Json) => (
                <td key={lv.id} style={{ textAlign: "center" }}>
                  <input type="radio" name={`l${l.learner_id}`} checked={vals[l.learner_id] === lv.id} onChange={() => setVals({ ...vals, [l.learner_id]: lv.id })} aria-label={`${l.name} ${lv.label}`} />
                </td>
              ))}
            </tr>
          ))}</tbody>
        </table></div>
      </Card>
      <div className="muted small">{data.levels.map((lv: Json) => `${lv.code} = ${lv.label}`).join(" · ")}</div>
      <button className="btn primary lg" style={{ alignSelf: "flex-start" }} disabled={saving} onClick={save}>Save ratings</button>
    </Page>
  );
}
