import { useState } from "react";
import { Link } from "react-router-dom";
import { api, Json } from "../api";
import { Alert, Badge, Card, Empty, Loading, Page, Tabs, useAction, useApi } from "../components/ui";
import { date, kes } from "../format";
import { useLookups } from "../lookups";

type Tab = "ask" | "warnings" | "trends";

export default function Insights() {
  const [tab, setTab] = useState<Tab>("ask");
  return (
    <Page title="Insights" sub="Ask questions about your school in plain words, see who needs help early, and watch the trends">
      <Tabs value={tab} onChange={setTab} tabs={[["ask", "Ask the data"], ["warnings", "Early warnings"], ["trends", "Trends"]]} />
      {tab === "ask" && <Ask />}
      {tab === "warnings" && <Warnings />}
      {tab === "trends" && <Trends />}
    </Page>
  );
}

const EXAMPLES = [
  "Grade 7 learners below 40% in maths",
  "Who owes more than KES 10,000 and has not paid in 30 days?",
  "Attendance below 80%",
  "Top girls in English",
  "Wanafunzi wenye deni zaidi ya 5000",
  "Day scholars in Grade 8 who are struggling in science",
];

export function LearnerTable({ rows, subject }: { rows: Json[]; subject?: boolean }) {
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Learner</th><th>Class</th>{subject && <th className="num">Subject</th>}<th className="num">Mean</th><th className="num">Attendance</th><th className="num">Balance</th><th>Last paid</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={r.id}>
          <td><Link to={`/learners/${r.id}`}>{r.name}</Link> <span className="muted small">{r.admission_no}</span></td>
          <td>{r.grade} {r.stream}</td>
          {subject && <td className="num">{r.subject_score ?? "—"}{r.subject_score !== null && r.subject_score !== undefined && "%"}</td>}
          <td className="num">{r.mean === null ? "—" : `${r.mean}%`}{r.prev_mean !== null && r.mean !== null && <span className={`small ${r.mean < r.prev_mean ? "owe" : "credit"}`}> {r.mean >= r.prev_mean ? "▲" : "▼"}</span>}</td>
          <td className="num">{r.attendance === null ? "—" : `${r.attendance}%`}</td>
          <td className="num"><span className={r.balance_cents > 0 ? "owe" : ""}>{kes(r.balance_cents)}</span></td>
          <td>{date(r.last_paid)}</td>
        </tr>))}</tbody>
    </table></div>
  );
}

function Ask() {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const ask = (text = q) => { setQ(text); run(() => api("/insights/ask", { body: { question: text } })).then((r) => r && setRes(r)); };
  return (
    <div className="stack">
      <Card>
        <form className="row" onSubmit={(e) => { e.preventDefault(); ask(); }}>
          <input autoFocus placeholder="Ask about marks, fees or attendance…" value={q} onChange={(e) => setQ(e.target.value)} style={{ fontSize: 15, padding: "10px 12px" }} />
          <button className="btn primary lg" disabled={busy || q.trim().length < 3}>Ask</button>
        </form>
        <div className="row wrap" style={{ marginTop: 10 }}>
          <span className="muted small">Try:</span>
          {EXAMPLES.map((x) => <button key={x} className="btn sm ghost" onClick={() => ask(x)}>{x}</button>)}
        </div>
      </Card>
      {res && (
        <Card pad={false} title={<>{res.count} learner{res.count === 1 ? "" : "s"} <span className="muted small" style={{ fontWeight: 400 }}>· {res.understood.join(" · ")}{res.by === "claude" && " · understood by Claude, check the filters"}</span></>}
          actions={res.total_balance_cents > 0 && <span className="muted small">Owing in total <strong className="owe">{kes(res.total_balance_cents)}</strong></span>}>
          {res.count === 0 ? <Empty>No learners match.</Empty> : <LearnerTable rows={res.learners} subject={!!res.filters.subject_id} />}
        </Card>
      )}
      <p className="muted small">Answers come from your own records: the latest exam for marks, the last 30 days for attendance, and the live fee ledger for balances. Nothing leaves ElimuBora.</p>
    </div>
  );
}

const KIND: Record<string, "red" | "amber" | "blue"> = { attendance: "amber", low_marks: "red", falling: "amber", fees: "blue" };

function Warnings() {
  const lk = useLookups();
  const [grade, setGrade] = useState("");
  const [min, setMin] = useState("2");
  const { data } = useApi(`/insights/early-warnings?min_signals=${min}${grade ? `&grade_id=${grade}` : ""}`);
  return (
    <div className="stack">
      {data && <Alert tone="info">A learner is flagged when {min === "1" ? "any" : "two or more"} of these show at once: attendance under {data.rules.attendance_below}% in 30 days, latest mean under {data.rules.mean_below}%, a drop of {data.rules.drop_points}+ points since the last exam, or a fee balance with no payment for {data.rules.no_payment_days} days.</Alert>}
      <Card pad={false} title={data ? `${data.count} learner${data.count === 1 ? "" : "s"} to follow up` : "Early warnings"} actions={<>
        <select value={grade} onChange={(e) => setGrade(e.target.value)}><option value="">All grades</option>{lk?.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>
        <select value={min} onChange={(e) => setMin(e.target.value)}><option value="2">2+ signs</option><option value="3">3+ signs</option><option value="1">Any sign</option></select>
      </>}>
        {!data ? <Loading /> : data.count === 0 ? <Empty>Nobody flagged. </Empty> : (
          <table><thead><tr><th>Learner</th><th>Class</th><th>Why</th><th>Level</th></tr></thead>
            <tbody>{data.learners.map((r: Json) => (
              <tr key={r.id}>
                <td><Link to={`/learners/${r.id}`}>{r.name}</Link><div className="muted small">{r.admission_no}</div></td>
                <td>{r.grade} {r.stream}</td>
                <td>{r.reasons.map((x: Json) => <span key={x.kind} className="reason"><Badge tone={KIND[x.kind]}>{x.text}</Badge></span>)}</td>
                <td><Badge tone={r.level === "high" ? "red" : r.level === "medium" ? "amber" : undefined}>{r.level}</Badge></td>
              </tr>))}</tbody></table>
        )}
      </Card>
    </div>
  );
}

function Bars({ items, value, fmt, max }: { items: Json[]; value: (x: Json) => number | null; fmt: (v: number) => string; max?: number }) {
  const vals = items.map(value);
  const top = max ?? Math.max(1, ...vals.map((v) => v || 0));
  return (
    <>
      <div className="bars">{items.map((x, i) => <div key={i} title={`${x.label}: ${vals[i] === null ? "no data" : fmt(vals[i]!)}`} style={{ height: `${((vals[i] || 0) / top) * 100}%`, opacity: vals[i] === null ? 0.2 : 1 }} />)}</div>
      <div className="bar-labels">{items.map((x, i) => <span key={i}>{x.label}</span>)}</div>
    </>
  );
}

function Trends() {
  const { data, error } = useApi("/insights/trends");
  if (!data) return <Loading error={error} />;
  const lmsTotal = data.lms.reduce((s: number, w: Json) => s + w.submissions + w.quiz_attempts, 0);
  return (
    <div className="grid g2">
      <Card title="Fees collected per month"><Bars items={data.collections} value={(x) => x.cents} fmt={(v) => kes(v)} /></Card>
      <Card title="Attendance per week"><Bars items={data.attendance} value={(x) => x.percent} fmt={(v) => `${v}%`} max={100} /></Card>
      <Card title="Exam means">{data.exam_means.length === 0 ? <Empty>No exams yet.</Empty> : <Bars items={data.exam_means} value={(x) => x.percent} fmt={(v) => `${v}%`} max={100} />}</Card>
      <Card title="Learners enrolled per term">{data.enrolment.length === 0 ? <Empty>No terms yet.</Empty> : <Bars items={data.enrolment} value={(x) => x.learners} fmt={(v) => String(v)} />}</Card>
      <Card title={`Online learning (${lmsTotal} hand-ins and quiz attempts in 8 weeks)`}><Bars items={data.lms} value={(x) => x.submissions + x.quiz_attempts} fmt={(v) => String(v)} /></Card>
    </div>
  );
}
