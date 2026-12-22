import { useState } from "react";
import { Link } from "react-router-dom";
import { Json } from "../api";
import { can, FINANCE, has, useAuth } from "../auth";
import { Bars, ChartCard, Columns, Line, Point, Spark } from "../components/Charts";
import { Card, Loading, Meter, Page, Stat, useApi } from "../components/ui";
import { kes, kesShort } from "../format";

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

/** The school's own photo across the top of the dashboard; a classroom photo until the school adds one. */
function SchoolBanner() {
  const { me } = useAuth();
  const s = me!.school;
  const own = s.cover;
  const head = can(me, "director", "principal");
  const date = new Date().toLocaleDateString("en-KE", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  return (
    <div className="school-banner">
      {own
        ? <img src={own} alt="" />
        : <img src="/landing/class-writing-960.jpg" srcSet="/landing/class-writing-960.jpg 960w, /landing/class-writing-1920.jpg 1920w" sizes="(max-width: 900px) 100vw, 1100px" alt="" />}
      <div className="school-banner-text">
        {s.logo && <img className="school-banner-logo" src={s.logo} alt="" />}
        <div>
          <strong>{s.name}</strong>
          <span>{date}</span>
        </div>
      </div>
      {!own && head && <Link className="btn sm school-banner-add" to="/setup?tab=site">Use a photo of your school</Link>}
    </div>
  );
}

const METHOD: Record<string, string> = { mpesa: "M-Pesa", card: "Card", airtel: "Airtel Money", bank: "Bank deposit", eft: "Bank transfer", cash: "Cash", cheque: "Cheque", in_kind: "In kind", bursary: "Bursary", grant: "Grant", ecitizen: "eCitizen" };
const short = (d: string) => new Date(d).toLocaleDateString("en-KE", { day: "numeric", month: "short" });
const long = (d: string) => new Date(d).toLocaleDateString("en-KE", { weekday: "long", day: "numeric", month: "long" });
const pct = (v: number) => `${Math.round(v)}%`;

export default function Dashboard() {
  const { me } = useAuth();
  const { data: d, error } = useApi("/dashboard");
  if (!d) return <Loading error={error} />;
  const fees = has(me, "fees") && !!d.money; // the school's money: leaders and the bursar only
  const finance = can(me, ...FINANCE);
  const hour = new Date().getHours();
  const trend: Point[] = d.collections_trend.map((x: Json) => ({ key: x.day, label: short(x.day), value: x.amount_cents, tip: long(x.day) }));
  const att: Point[] = (d.attendance_trend || []).map((x: Json) => ({ key: x.day, label: short(x.day), value: x.rate, tip: `${long(x.day)} · ${x.marked} marked` }));
  const month = trend.reduce((a, x) => a + (x.value || 0), 0);
  const paid = d.collected_term_cents || 0, owed = d.outstanding_cents || 0, whole = Math.max(1, paid + owed);
  const cap = d.capitation;

  return (
    <Page title={`Good ${hour < 12 ? "morning" : hour < 17 ? "afternoon" : "evening"}, ${me!.user.full_name.split(" ")[0]}`} sub={<>{d.term || "No current term"}, {d.learners.toLocaleString()} learners</>}>
      <SchoolBanner />
      <Onboarding />

      {fees && <div className="card hero">
        <div className="hero-figures">
          <div>
            <div className="lbl">Collected this term</div>
            <div className="big">{kes(paid)}</div>
          </div>
          <div className="stack tight">
            <div className="hero-split" role="img" aria-label={`${pct((paid / whole) * 100)} collected, ${pct((owed / whole) * 100)} still owed`}>
              <i className="paid" style={{ width: `${(paid / whole) * 100}%` }} /><i className="owed" style={{ width: `${(owed / whole) * 100}%` }} />
            </div>
            <div className="hero-key">
              <span className="sw" style={{ background: "#fff" }} /><span>Paid this term</span><span className="num">{pct((paid / whole) * 100)}</span>
              <span className="sw" style={{ background: "var(--brand-600)" }} /><span>Still owed, {d.learners_owing} learners</span><span className="num">{kesShort(owed)}</span>
            </div>
          </div>
          <div className="lbl" style={{ marginTop: "auto" }}>Today so far: <strong style={{ color: "#fff" }}>{kes(d.collected_today_cents)}</strong></div>
        </div>
        <div className="hero-chart">
          <div className="spread" style={{ marginBottom: 6 }}>
            <div><h2>Collected each day</h2><div className="muted small">Last 30 days: {kes(month)}</div></div>
            {finance && <Link className="btn sm" to="/payments">Payments</Link>}
          </div>
          <Columns data={trend} fmt={kes} axisFmt={kesShort} height={210} />
        </div>
      </div>}

      <div className="grid g4">
        {fees && <Stat k="Payments to match" v={d.unmatched_count} tone={d.unmatched_count ? "bad" : "good"}
          s={finance && d.unmatched_count ? <Link to="/payments?tab=unmatched">Open the exceptions queue</Link> : "All payments matched"} />}
        {fees && <Stat k="Outstanding fees" v={kesShort(owed)} tone={owed ? "warn" : undefined} s={<>{d.learners_owing} learners owing{finance && <> · <Link to="/arrears">Arrears</Link></>}</>} />}
        <div className="card stat">
          <div className="k">Present today</div>
          <div className="v">{d.attendance.rate === null ? "Not marked" : `${d.attendance.rate}%`}</div>
          <div className="s">{d.attendance.streams_done} of {d.attendance.streams_total} registers marked</div>
          <Spark values={att.map((x) => x.value).filter((v): v is number => v !== null)} />
        </div>
        <div className="card stat">
          <div className="k">CBE results entered</div>
          <div className="v">{d.assessment_completion === null || d.assessment_completion === undefined ? "No tasks" : `${d.assessment_completion}%`}</div>
          <div className="s"><Link to="/assessment">Open CBE assessment</Link></div>
          <div className="spark"><Meter pct={d.assessment_completion} /></div>
        </div>
      </div>

      {fees && <div className="grid g2 top">
        <ChartCard title="Owed by grade" sub="Unpaid balances of active learners, all terms"
          cols={["Grade", "Learners owing", "Owed"]} rows={(d.owing_by_grade || []).map((g: Json) => [g.grade, g.learners, kes(g.amount_cents)])}>
          {(d.owing_by_grade || []).length === 0 ? <p className="muted" style={{ margin: 0 }}>Nobody owes fees. </p>
            : <Bars data={d.owing_by_grade.slice(0, 8).map((g: Json) => ({ key: g.grade, label: g.grade, value: g.amount_cents, tip: `${g.learners} learners owing` }))} fmt={kesShort}
              note={(p) => `${d.owing_by_grade.find((g: Json) => g.grade === p.key)?.learners} learners`} />}
          {(d.owing_by_grade || []).length > 8 && <div className="muted small" style={{ marginTop: 10 }}>The 8 grades owing most. Table shows all.</div>}
        </ChartCard>
        <ChartCard title="How parents paid" sub="This term, by method"
          cols={["Method", "Payments", "Amount"]} rows={(d.by_method || []).map((m: Json) => [METHOD[m.method] || m.method, m.count, kes(m.amount_cents)])}>
          {(d.by_method || []).length === 0 ? <p className="muted" style={{ margin: 0 }}>No payments this term yet.</p>
            : <Bars data={d.by_method.map((m: Json) => ({ key: m.method, label: METHOD[m.method] || m.method, value: m.amount_cents, tip: `${m.count} payments` }))} fmt={kesShort}
              note={(p) => `${d.by_method.find((m: Json) => m.method === p.key)?.count} payments`} />}
        </ChartCard>
      </div>}

      <div className={has(me, "compliance") && cap ? "grid g-wide top" : "stack"}>
        <ChartCard title="Attendance" sub="Learners present or late, each school day, last 4 weeks"
          cols={["Day", "Marked", "Present"]} rows={(d.attendance_trend || []).map((x: Json) => [long(x.day), x.marked, x.rate === null ? "—" : `${x.rate}%`])}
          actions={<Link className="btn sm" to="/attendance">Registers</Link>}>
          {att.length === 0 ? <p className="muted" style={{ margin: 0 }}>No registers marked in the last 4 weeks.</p> : <Line data={att} fmt={pct} height={200} />}
        </ChartCard>
        {has(me, "compliance") && cap && <Card title="Capitation this term">
          {cap.expected_cents ? (
            <div className="stack tight">
              <div className="spread"><span className="muted">Received</span><strong>{kes(cap.received_cents)}</strong></div>
              <Meter pct={(cap.received_cents / cap.expected_cents) * 100} />
              <div className="spread small"><span className="muted">Expected</span><span>{kes(cap.expected_cents)}</span></div>
              <div className="spread small"><span className="muted">Still owed by government</span><strong className="owe">{kes(cap.shortfall_cents)}</strong></div>
              <Link to="/capitation" className="small">Open the capitation tracker</Link>
            </div>
          ) : (
            <p className="muted" style={{ margin: 0 }}>No capitation rates set for this term. <Link to="/capitation">Set them up</Link> if your school receives capitation.</p>
          )}
        </Card>}
      </div>
      {fees && <div className="muted small">SMS spent this term: {kes(d.sms_spend_term_cents)}</div>}
    </Page>
  );
}
