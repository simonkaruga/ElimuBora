import { useEffect, useState } from "react";
import { api, Json } from "../api";
import { can, useAuth } from "../auth";
import { Alert, Badge, Card, Empty, Field, Loading, Page, useAction, useApi, bulk } from "../components/ui";
import { kes } from "../format";
import { useLookups } from "../lookups";

export default function ReportCards() {
  const { me } = useAuth();
  const lk = useLookups();
  const [gradeId, setGradeId] = useState<number | null>(null);
  const [examId, setExamId] = useState("");
  const [printing, setPrinting] = useState(false);
  useEffect(() => {
    if (lk && !gradeId && lk.grades.length) setGradeId(lk.grades.find((g) => g.learners > 0)?.id || lk.grades[0].id);
  }, [lk, gradeId]);
  const term = lk?.currentTerm;
  const { data: exams } = useApi(term && gradeId ? `/academics/exams?term_id=${term.id}&grade_id=${gradeId}` : null);
  const { data: cards, reload } = useApi(term && gradeId ? `/academics/report-cards?term_id=${term.id}&grade_id=${gradeId}` : null);
  const { busy, run } = useAction();
  if (!lk || !term) return <Loading />;
  const admin = can(me, "director", "principal", "deputy");
  const teaching = can(me, "director", "principal", "deputy", "teacher");
  const approved = cards?.filter((c: Json) => c.comment_status === "approved").length || 0;
  const published = cards?.filter((c: Json) => c.is_published).length || 0;
  if (printing && cards) return (
    <div>
      <div className="toolbar no-print" style={{ marginBottom: 16 }}><button className="btn primary" onClick={() => window.print()}>Print all</button><button className="btn" onClick={() => setPrinting(false)}>Back</button></div>
      {cards.map((c: Json) => <div key={c.id} className="page-break"><ReportCardView rc={c} school={me!.school.name} logo={me!.school.logo} /></div>)}
    </div>
  );
  return (
    <Page title="Report cards" sub={`${term.label} · comments are drafted for you; a teacher edits and approves each one`}
      actions={<>
        <select value={gradeId || ""} onChange={(e) => setGradeId(Number(e.target.value))}>{lk.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>
        <select value={examId} onChange={(e) => setExamId(e.target.value)}><option value="">CBE only (no exam)</option>{exams?.map((e: Json) => <option key={e.id} value={e.id}>{e.name}</option>)}</select>
        {teaching && <button className="btn" disabled={busy} onClick={() => run(() => bulk("/academics/report-cards/generate", { term_id: term.id, grade_id: gradeId, exam_id: examId ? Number(examId) : null }), (r: Json) => `${r.generated} report cards generated`).then(reload)}>Generate</button>}
      </>}>
      {cards && cards.length > 0 && (
        <Alert tone={approved === cards.length ? "ok" : "info"}>
          {cards.length} report cards · {approved} comments approved · {published} published to parents.
          <span className="row" style={{ marginTop: 8 }}>
            <button className="btn sm" onClick={() => setPrinting(true)}>Print all</button>
            {admin && <button className="btn sm primary" disabled={busy || approved !== cards.length || published === cards.length} onClick={() => run(() => api("/academics/report-cards/publish", { body: { term_id: term.id, grade_id: gradeId, notify: true } }), (r: Json) => `Published ${r.published}; ${r.sms} parents notified`).then(reload)}>Publish to parents</button>}
          </span>
        </Alert>
      )}
      {!cards ? <Loading /> : cards.length === 0 ? <Card><Empty>No report cards yet. Choose an exam (optional) and press Generate.</Empty></Card> : (
        cards.map((c: Json) => <CommentCard key={c.id} rc={c} onChange={reload} canEdit={teaching} />)
      )}
    </Page>
  );
}

function CommentCard({ rc, onChange, canEdit }: { rc: Json; onChange: () => void; canEdit: boolean }) {
  const [text, setText] = useState(rc.teacher_comment || "");
  const [by, setBy] = useState("");
  const { busy, run } = useAction();
  const d = rc.data;
  return (
    <Card title={<>{d.learner.name} <span className="muted" style={{ fontWeight: 400 }}>· {d.learner.admission_no} · {d.learner.stream}</span></>}
      actions={<>{rc.is_published ? <Badge tone="blue">published</Badge> : rc.comment_status === "approved" ? <Badge tone="green">approved</Badge> : <Badge tone="amber">draft</Badge>}</>}>
      <div className="grid g2">
        <div className="small">
          {d.exam && <div><strong>{d.exam.name}:</strong> mean {d.exam.mean} ({d.exam.mean_grade}), position {d.exam.rank}/{d.exam.out_of}, stream {d.exam.stream_rank}/{d.exam.stream_out_of}</div>}
          {d.cbe.length > 0 && <div style={{ marginTop: 4 }}>{d.cbe.map((s: Json) => <Badge key={s.code}>{s.code} {s.level}</Badge>)}</div>}
          <div className="muted" style={{ marginTop: 4 }}>Attendance {d.attendance.present}/{d.attendance.days} days</div>
        </div>
        <div className="stack tight">
          <Field label="Class teacher's comment" hint={by === "claude" ? "Drafted by Claude from the results. Read it and change anything that is not right before you approve." : undefined}><textarea value={text} disabled={rc.is_published || !canEdit} onChange={(e) => setText(e.target.value)} style={{ minHeight: 64 }} /></Field>
          {!rc.is_published && canEdit && (
            <div className="toolbar">
              <button className="btn sm" disabled={busy} onClick={() => run(async () => { const r = await api(`/academics/report-cards/${rc.id}/draft-comment`, { body: { lang: "sw" } }); setText(r.draft); setBy(r.by); })}>Draft in Kiswahili</button>
              <button className="btn sm" disabled={busy} onClick={() => run(async () => { const r = await api(`/academics/report-cards/${rc.id}/draft-comment`, { body: { lang: "en" } }); setText(r.draft); setBy(r.by); })}>Draft in English</button>
              <button className="btn sm primary" disabled={busy} onClick={() => run(() => api(`/academics/report-cards/${rc.id}`, { method: "PATCH", body: { teacher_comment: text, approve: true } }), "Approved").then(onChange)}>Approve</button>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}

export function ReportCardView({ rc, school, logo }: { rc: Json; school: string; logo?: string | null }) {
  const d = rc.data;
  return (
    <div className="card card-pad report-card" style={{ marginBottom: 16 }}>
      <div style={{ textAlign: "center", marginBottom: 12 }}>
        {logo && <img className="doc-logo" src={logo} alt="" />}
        <h2>{school}</h2>
        <div>Learner progress report · {d.term.name} {d.term.year}</div>
      </div>
      <div className="grid g2 small" style={{ marginBottom: 12 }}>
        <div><strong>{d.learner.name}</strong><br />Adm {d.learner.admission_no} · UPI {d.learner.upi || "—"}</div>
        <div style={{ textAlign: "right" }}>{d.learner.grade} {d.learner.stream} {d.learner.pathway && `· ${d.learner.pathway}`}<br />Attendance {d.attendance.present}/{d.attendance.days} days</div>
      </div>
      {d.exam && (
        <>
          <h3>{d.exam.name}</h3>
          <table style={{ marginBottom: 12 }}>
            <thead><tr><th>Subject</th><th className="num">Score</th><th>Level</th><th className="num">Class mean</th></tr></thead>
            <tbody>{d.exam.subjects.map((s: Json) => <tr key={s.code}><td>{s.subject}</td><td className="num">{s.score}</td><td>{s.grade}</td><td className="num">{s.class_mean}</td></tr>)}</tbody>
            <tfoot><tr><td>Mean {d.exam.mean} ({d.exam.mean_grade})</td><td colSpan={3} className="num">Position {d.exam.rank} of {d.exam.out_of} · Stream {d.exam.stream_rank} of {d.exam.stream_out_of}</td></tr></tfoot>
          </table>
        </>
      )}
      {d.cbe.length > 0 && (
        <>
          <h3>Competency-based assessment</h3>
          <table style={{ marginBottom: 12 }}>
            <thead><tr><th>Learning area</th><th className="num">Tasks</th><th>Performance level</th></tr></thead>
            <tbody>{d.cbe.map((s: Json) => <tr key={s.code}><td>{s.subject}</td><td className="num">{s.tasks}</td><td>{s.level} — {s.level_label}</td></tr>)}</tbody>
          </table>
        </>
      )}
      <p><strong>Class teacher:</strong> {rc.teacher_comment}</p>
      {rc.principal_comment && <p><strong>Head teacher:</strong> {rc.principal_comment}</p>}
      {d.fee_balance_cents > 0 && <p className="small muted">Fee balance at the time of this report: {kes(d.fee_balance_cents)}</p>}
    </div>
  );
}
