import { useCallback, useEffect, useState } from "react";
import { cachedGet, Json } from "../api";
import { has, useAuth } from "../auth";
import { StkPush } from "../components/PaymentForms";
import { Alert, Card, Empty, Status, Tabs } from "../components/ui";
import { date, dateTime, kes } from "../format";
import { ClassWeek } from "../components/TimetableGrid";
import { HomeworkList, QuizList } from "./LearnerApp";
import { ReportCardView } from "./ReportCards";

export default function ParentApp() {
  const { me, signOut } = useAuth();
  const [data, setData] = useState<Json | null>(null);
  const [offline, setOffline] = useState(false);
  const [child, setChild] = useState<Json | null>(null);
  const [paying, setPaying] = useState<Json | null>(null);
  const load = useCallback(() => cachedGet("/parent/children").then(({ data, offline }) => { setData(data); setOffline(offline); }).catch(() => setOffline(true)), []);
  useEffect(() => { load(); }, [load]);
  const fees = has(me, "fees");
  const others = me!.memberships.filter((m) => m.membership_id !== me!.active.membership_id);
  return (
    <div className="parent">
      <div className="parent-top">
        <div className="spread">
          <div className="row"><img src="/icon.svg" width={28} alt="" /><strong>{data?.school.name || me!.school.name}</strong></div>
          <button className="btn sm" style={{ background: "transparent", color: "#fff", borderColor: "rgba(255,255,255,.3)" }} onClick={signOut}>Sign out</button>
        </div>
        <div style={{ marginTop: 14, opacity: 0.85 }}>Hello, {me!.user.full_name.split(" ")[0]}</div>
      </div>
      <div className="parent-body stack">
        {offline && <Alert tone="warn">You are offline. Showing the last balances saved on this phone.</Alert>}
        {others.length > 0 && <Alert tone="info">You also have children at {others.map((o) => o.school).join(", ")}. Sign out and in again to switch.</Alert>}
        {child ? (
          <ChildView child={child} onBack={() => setChild(null)} onPay={() => setPaying(child)} />
        ) : (
          <>
            {data?.children.length === 0 && <Card><Empty>No children linked to your number yet. Ask the school office.</Empty></Card>}
            {data?.children.map((c: Json) => (
              <div className="card child-card" key={c.id}>
                <div className="spread"><div><strong style={{ fontSize: 16 }}>{c.name}</strong><div className="muted small">{c.grade} {c.stream} · Adm {c.admission_no}</div></div></div>
                {fees && <><div className="muted small" style={{ marginTop: 10 }}>Fee balance</div>
                <div className={`bal ${c.balance_cents > 0 ? "owe" : "credit"}`}>{c.balance_cents < 0 ? `${kes(-c.balance_cents)} credit` : c.balance_cents === 0 ? "Fully paid" : kes(c.balance_cents)}</div></>}
                <div className="row" style={fees ? undefined : { marginTop: 10 }}>
                  {fees && c.balance_cents > 0 && <button className="btn primary" onClick={() => setPaying(c)}>Pay with M-Pesa</button>}
                  <button className="btn" onClick={() => setChild(c)}>{fees ? "Statement & results" : "Results & attendance"}</button>
                </div>
                {fees && data.school.paybill && <div className="muted small" style={{ marginTop: 10 }}>Or pay via Paybill <strong>{data.school.paybill}</strong>, account <strong>{c.admission_no}</strong></div>}
              </div>
            ))}
            <Notices />
          </>
        )}
      </div>
      {paying && <StkPush learner={paying} endpoint="/parent/pay" onClose={() => { setPaying(null); load(); }} onDone={load} />}
    </div>
  );
}

function ChildView({ child, onBack, onPay }: { child: Json; onBack: () => void; onPay: () => void }) {
  const { me } = useAuth();
  const [tab, setTab] = useState<"fees" | "results" | "attendance" | "wallet" | "learning" | "timetable">(has(me, "fees") ? "fees" : "results");
  const [learning, setLearning] = useState<Json | null>(null);
  const [week, setWeek] = useState<Json | null | undefined>(undefined);
  const [wallet, setWallet] = useState<Json | null>(null);
  const [st, setSt] = useState<Json | null>(null);
  const [cards, setCards] = useState<Json[] | null>(null);
  const [att, setAtt] = useState<Json[] | null>(null);
  useEffect(() => {
    if (has(me, "fees")) cachedGet(`/parent/children/${child.id}/statement`).then((r) => setSt(r.data)).catch(() => undefined);
    cachedGet(`/parent/children/${child.id}/report-cards`).then((r) => setCards(r.data)).catch(() => undefined);
    cachedGet(`/parent/children/${child.id}/attendance`).then((r) => setAtt(r.data)).catch(() => undefined);
    if (has(me, "operations")) cachedGet(`/parent/children/${child.id}/wallet`).then((r) => setWallet(r.data)).catch(() => undefined);
    if (has(me, "learning")) cachedGet(`/lms/child/${child.id}`).then((r) => setLearning(r.data)).catch(() => undefined);
    if (has(me, "timetable")) cachedGet(`/timetable/child/${child.id}`).then((r) => setWeek(r.data.timetable)).catch(() => undefined);
  }, [child.id, me]);
  const tabs = ([["fees", "Fees", "fees"], ["results", "Report cards", ""], ["learning", "Homework", "learning"], ["timetable", "Timetable", "timetable"], ["attendance", "Attendance", ""], ["wallet", "Pocket money", "operations"]] as [typeof tab, string, string][])
    .filter(([, , f]) => has(me, f)).map(([k, l]) => [k, l] as [typeof tab, string]);
  return (
    <div className="stack">
      <div className="spread"><button className="btn sm" onClick={onBack}>← Back</button>{has(me, "fees") && child.balance_cents > 0 && <button className="btn primary sm" onClick={onPay}>Pay</button>}</div>
      <Card><strong style={{ fontSize: 16 }}>{child.name}</strong><div className="muted small">{child.grade} {child.stream}</div></Card>
      <Tabs value={tab} onChange={setTab} tabs={tabs} />
      {tab === "learning" && (learning ? <div className="stack"><HomeworkList items={learning.homework} readOnly />{learning.quizzes.length > 0 && <><strong>Quizzes</strong><QuizList items={learning.quizzes} /></>}</div> : <Empty>Loading…</Empty>)}
      {tab === "timetable" && <ClassWeek t={week} />}
      {tab === "fees" && (st ? (
        <Card pad={false}>
          <table><tbody>{[...st.entries].reverse().map((e: Json) => (
            <tr key={`${e.type}${e.id}`} style={e.status === "voided" ? { opacity: 0.5 } : undefined}>
              <td><div>{e.description}</div><div className="muted small">{date(e.date)} · {e.ref}</div></td>
              <td className="num">{e.debit_cents ? <span className="owe">{kes(e.debit_cents)}</span> : <span className="credit">−{kes(e.credit_cents)}</span>}</td>
            </tr>
          ))}</tbody></table>
        </Card>
      ) : <Empty>Loading…</Empty>)}
      {tab === "results" && (cards ? cards.length === 0 ? <Card><Empty>No report cards published yet.</Empty></Card> : cards.map((c) => <ReportCardView key={c.id} rc={c} school="" />) : <Empty>Loading…</Empty>)}
      {tab === "attendance" && (att ? (
        <Card pad={false}>{att.length === 0 ? <Empty>No attendance yet.</Empty> : <table><tbody>{att.map((a) => <tr key={a.day}><td>{date(a.day)}</td><td><Status s={a.status} /></td></tr>)}</tbody></table>}</Card>
      ) : <Empty>Loading…</Empty>)}
      {tab === "wallet" && (wallet ? (
        <Card pad={false} title={`Pocket money balance: ${kes(wallet.balance_cents)}`}>
          {wallet.txns.length === 0 ? <Empty>No pocket money held at school.</Empty> : <table><tbody>{wallet.txns.map((t: Json, i: number) => (
            <tr key={i}><td><div>{t.kind === "deposit" ? "Deposit" : t.kind === "spend" ? "Tuck shop" : "Cash given"}</div><div className="muted small">{date(t.txn_date)} {t.note || ""}</div></td>
              <td className={`num ${t.amount_cents < 0 ? "owe" : "credit"}`}>{kes(t.amount_cents)}</td></tr>
          ))}</tbody></table>}
        </Card>
      ) : <Empty>Loading…</Empty>)}
    </div>
  );
}

function Notices() {
  const [n, setN] = useState<Json[] | null>(null);
  useEffect(() => { cachedGet("/parent/notices").then((r) => setN(r.data)).catch(() => undefined); }, []);
  if (!n || n.length === 0) return null;
  return (
    <Card title="Notices" pad={false}>
      {n.map((x) => <div key={x.id} style={{ padding: "12px 20px", borderBottom: "1px solid var(--line-2)" }}><strong>{x.title}</strong> <span className="muted small">{dateTime(x.created_at)}</span><div>{x.body}</div></div>)}
    </Card>
  );
}
