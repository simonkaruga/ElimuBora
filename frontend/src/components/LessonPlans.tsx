import { useState } from "react";
import { api, Json } from "../api";
import { useAuth } from "../auth";
import { date } from "../format";
import { Grade, useLookups } from "../lookups";
import { Card, Empty, Field, Loading, toast, useAction, useApi } from "./ui";

type Step = { minutes: number; teacher: string; learners: string };
type Plan = {
  title: string; outcomes: string[]; key_inquiry_question: string; core_competencies: string[]; values: string[];
  pertinent_issues: string[]; resources: string[]; introduction: Step; development: Step[]; conclusion: Step;
  assessment: string[]; extended_activity: string | null;
};
type Meta = { id?: number; grade_id: string; subject_id: string; strand: string; sub_strand: string; minutes: string; notes: string; lang: string; created_by?: number };

const step = (minutes: number): Step => ({ minutes, teacher: "", learners: "" });
const blank = (title = ""): Plan => ({
  title, outcomes: [], key_inquiry_question: "", core_competencies: [], values: [], pertinent_issues: [], resources: [],
  introduction: step(5), development: [step(15), step(15)], conclusion: step(5), assessment: [], extended_activity: null,
});
const lines = (s: string) => s.split("\n").map((x) => x.trim()).filter(Boolean);

/** CBC lesson plans: drafted by Claude from the grade, learning area and strand, then edited, saved and printed. */
export function LessonPlans({ grades, grade }: { grades: Grade[]; grade: string }) {
  const lk = useLookups();
  const { me } = useAuth();
  const [mine, setMine] = useState(false);
  const [open, setOpen] = useState<{ meta: Meta; plan: Plan | null } | null>(null);
  const q = new URLSearchParams({ ...(grade && { grade_id: grade }), ...(mine && { mine: "true" }) });
  const { data, error, reload } = useApi(`/lms/plans?${q}`, [grade, mine]);
  const { busy, run } = useAction();
  if (open) return <Editor grades={grades} start={open} onClose={() => { setOpen(null); reload(); }} />;
  const newMeta = (): Meta => ({ grade_id: grade, subject_id: "", strand: "", sub_strand: "", minutes: "40", notes: "", lang: "en" });
  const openPlan = (id: number) => run(async () => {
    const p = await api(`/lms/plans/${id}`);
    setOpen({ meta: { id: p.id, grade_id: String(p.grade_id || ""), subject_id: String(p.subject_id || ""), strand: p.strand, sub_strand: p.sub_strand || "", minutes: String(p.minutes), notes: "", lang: "en", created_by: p.created_by }, plan: p.body });
  });
  const name = (list: { id: number; name: string }[] | undefined, id: number | null) => list?.find((x) => x.id === id)?.name || "—";
  return (
    <Card title="Lesson plans" actions={<>
      <label className="row small" style={{ gap: 6 }}><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only mine</label>
      <button className="btn sm primary" onClick={() => setOpen({ meta: newMeta(), plan: null })}>New lesson plan</button>
    </>}>
      {!data ? <Loading error={error} /> : data.length === 0 ? (
        <Empty>No lesson plans yet. Choose <strong>New lesson plan</strong>: pick the grade, learning area and strand, and Claude drafts a CBC plan for you to check.</Empty>
      ) : (
        <table>
          <thead><tr><th>Lesson</th><th>Grade</th><th>Learning area</th><th>By</th><th>Changed</th></tr></thead>
          <tbody>{data.map((p: Json) => (
            <tr key={p.id} className="clickable" onClick={() => !busy && openPlan(p.id)}>
              <td><strong>{p.title}</strong><div className="muted small">{p.strand}{p.sub_strand && `: ${p.sub_strand}`} · {p.minutes} min</div></td>
              <td>{name(grades, p.grade_id)}</td>
              <td>{name(lk?.subjects, p.subject_id)}</td>
              <td>{p.created_by === me?.user.id ? "You" : p.author || "—"}</td>
              <td>{date(p.updated_at)}</td>
            </tr>))}</tbody>
        </table>
      )}
    </Card>
  );
}

function Editor({ grades, start, onClose }: { grades: Grade[]; start: { meta: Meta; plan: Plan | null }; onClose: () => void }) {
  const lk = useLookups();
  const { me } = useAuth();
  const [m, setM] = useState<Meta>(start.meta);
  const [p, setP] = useState<Plan | null>(start.plan);
  const { busy, run } = useAction();
  const g = grades.find((x) => x.id === Number(m.grade_id));
  const subject = lk?.subjects.find((s) => s.id === Number(m.subject_id));
  const canChange = !m.id || m.created_by === me?.user.id || ["director", "principal", "deputy"].includes(me?.active.role || "");
  const set = (k: keyof Meta) => (e: { target: { value: string } }) => setM({ ...m, [k]: e.target.value });
  const ready = !!(m.grade_id && m.subject_id && m.strand.trim().length >= 2);
  const draft = async () => {
    const r = await run(() => api("/lms/plans/draft", { body: { grade_id: Number(m.grade_id), subject_id: Number(m.subject_id), strand: m.strand.trim(), sub_strand: m.sub_strand.trim() || null, minutes: Number(m.minutes) || 40, notes: m.notes.trim() || null, lang: m.lang } }));
    if (r) { setP(r.plan); toast("Draft ready. Check every part before you use it."); }
  };
  const save = () => run(async () => {
    if (!p) return;
    const body = { grade_id: Number(m.grade_id) || null, subject_id: Number(m.subject_id) || null, strand: m.strand.trim(), sub_strand: m.sub_strand.trim() || null, minutes: Number(m.minutes) || 40, title: p.title.trim(), body: p };
    if (m.id) await api(`/lms/plans/${m.id}`, { method: "PUT", body });
    else { const r = await api("/lms/plans", { body }); setM({ ...m, id: r.id, created_by: me?.user.id }); }
  }, "Lesson plan saved");
  const remove = () => m.id && confirm("Delete this lesson plan?") && run(async () => { await api(`/lms/plans/${m.id}`, { method: "DELETE" }); onClose(); }, "Lesson plan deleted");
  const total = p ? p.introduction.minutes + p.development.reduce((a, s) => a + s.minutes, 0) + p.conclusion.minutes : 0;
  return (
    <div className="stack">
      <div className="toolbar no-print">
        <button className="btn" onClick={onClose}>‹ All lesson plans</button>
        {p && canChange && <button className="btn primary" disabled={busy || p.title.trim().length < 2 || !m.strand.trim()} onClick={save}>Save lesson plan</button>}
        {p && <button className="btn" onClick={() => window.print()}>Print</button>}
        {m.id && canChange && <button className="btn ghost danger" disabled={busy} onClick={remove}>Delete</button>}
      </div>
      <div className="no-print"><Card title="The lesson">
        <div className="form no-print">
          <div className="form cols">
            <Field label="Grade"><select value={m.grade_id} onChange={(e) => setM({ ...m, grade_id: e.target.value, subject_id: "" })} disabled={!canChange}><option value="">Choose…</option>{grades.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
            <Field label="Learning area"><select value={m.subject_id} onChange={set("subject_id")} disabled={!canChange}><option value="">Choose…</option>{lk?.subjects.filter((s) => !g || s.levels.includes(g.level)).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
            <Field label="Lesson length (minutes)"><input type="number" min={20} max={120} value={m.minutes} onChange={set("minutes")} disabled={!canChange} /></Field>
            <Field label="Strand"><input value={m.strand} maxLength={200} placeholder="e.g. Numbers" onChange={set("strand")} disabled={!canChange} /></Field>
            <Field label="Sub-strand"><input value={m.sub_strand} maxLength={200} placeholder="e.g. Fractions" onChange={set("sub_strand")} disabled={!canChange} /></Field>
            {!m.id && <Field label="Write it in"><select value={m.lang} onChange={set("lang")}><option value="en">English</option><option value="sw">Kiswahili</option></select></Field>}
          </div>
          {!m.id && <>
            <Field label="Anything Claude should know (optional)" hint="For example: a class of 55, no projector, learners struggled with equivalent fractions"><textarea rows={2} maxLength={600} value={m.notes} onChange={set("notes")} /></Field>
            <div className="toolbar">
              <button className="btn primary" disabled={busy || !ready} onClick={draft}>{busy ? "Drafting…" : p ? "Draft again with AI" : "Draft with AI"}</button>
              {!p && <button className="btn" disabled={busy} onClick={() => setP(blank(m.sub_strand || m.strand))}>Start from a blank plan</button>}
            </div>
            {!ready && <p className="muted small" style={{ margin: 0 }}>Choose the grade and learning area and type the strand to draft a plan.</p>}
          </>}
        </div>
      </Card></div>
      {p && <>
        {canChange && <PlanForm p={p} set={setP} total={total} minutes={Number(m.minutes) || 40} />}
        <div className={canChange ? "print-only" : ""}><PlanSheet p={p} meta={m} grade={g?.name} subject={subject?.name} school={me?.school.name} logo={me?.school.logo} /></div>
      </>}
    </div>
  );
}

function List({ label, value, onChange, hint }: { label: string; value: string[]; onChange: (v: string[]) => void; hint?: string }) {
  const [text, setText] = useState(value.join("\n"));
  return <Field label={label} hint={hint || "One per line"}><textarea rows={Math.max(2, Math.min(6, value.length + 1))} value={text} onChange={(e) => { setText(e.target.value); onChange(lines(e.target.value)); }} /></Field>;
}

function StepFields({ title, s, onChange, onRemove }: { title: string; s: Step; onChange: (s: Step) => void; onRemove?: () => void }) {
  return (
    <div className="plan-step">
      <div className="spread"><strong>{title}</strong>
        <div className="row" style={{ gap: 8 }}>
          <label className="row small" style={{ gap: 6 }}><input type="number" min={1} max={120} value={s.minutes} style={{ width: 70 }} onChange={(e) => onChange({ ...s, minutes: Number(e.target.value) || 0 })} aria-label={`${title} minutes`} /> min</label>
          {onRemove && <button className="btn sm ghost" onClick={onRemove}>Remove</button>}
        </div>
      </div>
      <div className="form cols">
        <Field label="The teacher"><textarea rows={3} value={s.teacher} onChange={(e) => onChange({ ...s, teacher: e.target.value })} /></Field>
        <Field label="The learners"><textarea rows={3} value={s.learners} onChange={(e) => onChange({ ...s, learners: e.target.value })} /></Field>
      </div>
    </div>
  );
}

function PlanForm({ p, set, total, minutes }: { p: Plan; set: (p: Plan) => void; total: number; minutes: number }) {
  const up = (k: keyof Plan) => (v: Json) => set({ ...p, [k]: v });
  return (
    <div className="grid g2 no-print">
      <Card title="Outcomes and focus">
        <div className="form">
          <Field label="Lesson title"><input value={p.title} maxLength={200} onChange={(e) => set({ ...p, title: e.target.value })} /></Field>
          <List label="Specific learning outcomes" hint="By the end of the lesson, the learner should be able to… (one per line)" value={p.outcomes} onChange={up("outcomes")} />
          <Field label="Key inquiry question"><input value={p.key_inquiry_question} onChange={(e) => set({ ...p, key_inquiry_question: e.target.value })} /></Field>
          <List label="Learning resources" value={p.resources} onChange={up("resources")} />
        </div>
      </Card>
      <Card title="Competencies, values and issues">
        <div className="form">
          <List label="Core competencies" value={p.core_competencies} onChange={up("core_competencies")} />
          <List label="Values" value={p.values} onChange={up("values")} />
          <List label="Pertinent and contemporary issues" value={p.pertinent_issues} onChange={up("pertinent_issues")} />
          <List label="Assessment" hint="How you will check each outcome (one per line)" value={p.assessment} onChange={up("assessment")} />
          <Field label="Extended activity (optional)"><textarea rows={2} value={p.extended_activity || ""} onChange={(e) => set({ ...p, extended_activity: e.target.value || null })} /></Field>
        </div>
      </Card>
      <div style={{ gridColumn: "1 / -1" }}>
        <Card title="Organisation of learning" actions={<span className={`small ${total !== minutes ? "warn-text" : "muted"}`}>{total} of {minutes} minutes planned</span>}>
          <div className="stack">
            <StepFields title="Introduction" s={p.introduction} onChange={up("introduction")} />
            {p.development.map((s, i) => (
              <StepFields key={i} title={`Lesson development, step ${i + 1}`} s={s}
                onChange={(x) => set({ ...p, development: p.development.map((y, j) => (j === i ? x : y)) })}
                onRemove={p.development.length > 1 ? () => set({ ...p, development: p.development.filter((_, j) => j !== i) }) : undefined} />
            ))}
            {p.development.length < 6 && <button className="btn sm" style={{ justifySelf: "start" }} onClick={() => set({ ...p, development: [...p.development, step(10)] })}>Add a step</button>}
            <StepFields title="Conclusion" s={p.conclusion} onChange={up("conclusion")} />
          </div>
        </Card>
      </div>
    </div>
  );
}

/** The plan as it prints, and as other teachers read it. */
function PlanSheet({ p, meta, grade, subject, school, logo }: { p: Plan; meta: Meta; grade?: string; subject?: string; school?: string; logo?: string | null }) {
  const ul = (xs: string[]) => xs.length ? <ul>{xs.map((x, i) => <li key={i}>{x}</li>)}</ul> : <p className="muted">—</p>;
  const row = (title: string, s: Step) => <tr><td><strong>{title}</strong><div className="muted small">{s.minutes} min</div></td><td>{s.teacher}</td><td>{s.learners}</td></tr>;
  return (
    <div className="card card-pad plan-sheet">
      <div style={{ textAlign: "center", marginBottom: 12 }}>
        {logo && <img className="doc-logo" src={logo} alt="" />}
        {school && <div className="muted small">{school}</div>}
        <h2 style={{ margin: "4px 0" }}>{p.title}</h2>
        <div className="small">{[grade, subject, `${meta.minutes} minutes`].filter(Boolean).join(" · ")}</div>
        <div className="small">Strand: {meta.strand}{meta.sub_strand && ` · Sub-strand: ${meta.sub_strand}`}</div>
      </div>
      <h3>Specific learning outcomes</h3>
      <p className="small muted" style={{ margin: 0 }}>By the end of the lesson, the learner should be able to:</p>
      {ul(p.outcomes)}
      <h3>Key inquiry question</h3><p>{p.key_inquiry_question || "—"}</p>
      <div className="grid g2">
        <div><h3>Core competencies</h3>{ul(p.core_competencies)}</div>
        <div><h3>Values</h3>{ul(p.values)}</div>
        <div><h3>Pertinent and contemporary issues</h3>{ul(p.pertinent_issues)}</div>
        <div><h3>Learning resources</h3>{ul(p.resources)}</div>
      </div>
      <h3>Organisation of learning</h3>
      <table>
        <thead><tr><th style={{ width: "18%" }}>Stage</th><th>The teacher</th><th>The learners</th></tr></thead>
        <tbody>
          {row("Introduction", p.introduction)}
          {p.development.map((s, i) => <tr key={i}><td><strong>Step {i + 1}</strong><div className="muted small">{s.minutes} min</div></td><td>{s.teacher}</td><td>{s.learners}</td></tr>)}
          {row("Conclusion", p.conclusion)}
        </tbody>
      </table>
      <h3>Assessment</h3>{ul(p.assessment)}
      {p.extended_activity && <><h3>Extended activity</h3><p>{p.extended_activity}</p></>}
      <h3>Reflection</h3>
      <div className="plan-lines" aria-label="Space for the teacher's reflection after the lesson" />
    </div>
  );
}
