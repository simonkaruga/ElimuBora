import { useState } from "react";
import { Link } from "react-router-dom";
import { can, FINANCE, has, useAuth } from "../auth";
import { Card, Loading, Meter, Page, Stat, useApi } from "../components/ui";

/** Getting-started list for a new school; hides itself once everything is done or dismissed. */
function Onboarding() {
  const { data } = useApi("/onboarding");
  const [hidden, setHidden] = useState(localStorage.getItem("eb_onboarding_hidden") === "1");
  if (!data || data.complete || hidden) return null;
  return (
    <Card title={`Getting started: ${data.done} of ${data.total} done`} actions={<button className="btn sm ghost" onClick={() => { localStorage.setItem("eb_onboarding_hidden", "1"); setHidden(true); }}>Hide</button>}>
      <Meter pct={(data.done / data.total) * 100} />
      <ul className="check-list" style={{ marginTop: 10, columns: 2 }}>
        {data.steps.map((s: { key: string; label: string; done: boolean; link: string }) => (
          <li key={s.key} className={s.done ? "done" : ""}><span className="dot">{s.done ? "✓" : ""}</span><span className="t">{s.done ? s.label : <Link to={s.link}>{s.label}</Link>}</span></li>
        ))}
      </ul>
    </Card>
  );
}
import { kes } from "../format";

export default function Dashboard() {
  const { me } = useAuth();
  const { data: d, error } = useApi("/dashboard");
  if (!d) return <Loading error={error} />;
  const finance = can(me, ...FINANCE);
  const max = Math.max(1, ...d.collections_trend.map((x: { amount_cents: number }) => x.amount_cents));
  const cap = d.capitation;
  return (
    <Page title={`Good ${new Date().getHours() < 12 ? "morning" : "afternoon"}, ${me!.user.full_name.split(" ")[0]}`} sub={`${d.term || "No current term"} · ${d.learners} active learners`}>
      <Onboarding />
      {has(me, "fees") && <div className="grid g4">
        <Stat k="Collected today" v={kes(d.collected_today_cents)} tone="good" />
        <Stat k="Collected this term" v={kes(d.collected_term_cents)} />
        <Stat k="Outstanding fees" v={kes(d.outstanding_cents)} s={`${d.learners_owing} learners owing`} tone={d.outstanding_cents ? "warn" : undefined} />
        <Stat k="Payments to match" v={d.unmatched_count} s={finance && d.unmatched_count ? <Link to="/payments?tab=unmatched">Open exceptions queue →</Link> : "All payments matched"} tone={d.unmatched_count ? "bad" : "good"} />
      </div>}
      <div className="grid g3">
        <Card title="Attendance today">
          <div className="stack tight">
            <div className="spread"><span className="muted">Present</span><strong>{d.attendance.rate === null ? "Not marked" : `${d.attendance.rate}%`}</strong></div>
            <Meter pct={d.attendance.rate} />
            <div className="spread small"><span className="muted">Registers marked</span><span>{d.attendance.streams_done} / {d.attendance.streams_total}</span></div>
            <Meter pct={(d.attendance.streams_done / Math.max(1, d.attendance.streams_total)) * 100} tone="amber" />
            <Link to="/attendance" className="small">Open attendance →</Link>
          </div>
        </Card>
        <Card title="Assessment completion">
          <div className="stack tight">
            <div className="spread"><span className="muted">CBE results entered this term</span><strong>{d.assessment_completion === null || d.assessment_completion === undefined ? "No tasks yet" : `${d.assessment_completion}%`}</strong></div>
            <Meter pct={d.assessment_completion} />
            <Link to="/assessment" className="small">Open CBE assessment →</Link>
          </div>
        </Card>
        {has(me, "compliance") && <Card title="Capitation this term">
          {cap && cap.expected_cents ? (
            <div className="stack tight">
              <div className="spread"><span className="muted">Received</span><strong>{kes(cap.received_cents)}</strong></div>
              <Meter pct={(cap.received_cents / cap.expected_cents) * 100} />
              <div className="spread small"><span className="muted">Still owed by government</span><strong className="owe">{kes(cap.shortfall_cents)}</strong></div>
              <Link to="/capitation" className="small">Open capitation tracker →</Link>
            </div>
          ) : (
            <p className="muted" style={{ margin: 0 }}>No capitation rates set for this term. <Link to="/capitation">Set them up</Link> if your school receives capitation.</p>
          )}
        </Card>}
      </div>
      {has(me, "fees") && <Card title="Fee collections, last 14 days" actions={<span className="muted small">SMS spend this term: {kes(d.sms_spend_term_cents)}</span>}>
        <div className="bars">
          {d.collections_trend.map((x: { day: string; amount_cents: number }) => (
            <div key={x.day} title={`${x.day}: ${kes(x.amount_cents)}`} style={{ height: `${(x.amount_cents / max) * 100}%` }} />
          ))}
        </div>
        <div className="bar-labels">
          {d.collections_trend.map((x: { day: string }) => <span key={x.day}>{new Date(x.day).getDate()}</span>)}
        </div>
      </Card>}
    </Page>
  );
}
