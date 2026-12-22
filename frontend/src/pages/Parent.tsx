import { useCallback, useEffect, useState } from "react";
import { api, cachedGet, Json } from "../api";
import { has, useAuth } from "../auth";
import { SignOutOthers } from "../components/SignOutOthers";
import { CardPay, CardResult, PayLogos, StkPush } from "../components/PaymentForms";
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
  const [byCard, setByCard] = useState<Json | null>(null);
  const [returned, setReturned] = useState<Json | null>(null);
  const load = useCallback(() => cachedGet("/parent/children").then(({ data, offline }) => { setData(data); setOffline(offline); }).catch(() => setOffline(true)), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {  // back from the Paystack checkout page: ?trxref=…&reference=…
    const ref = new URLSearchParams(window.location.search).get("reference");
    if (!ref) return;
    window.history.replaceState(null, "", window.location.pathname);
    let tries = 0;
    const ask = () => api(`/parent/card/${encodeURIComponent(ref)}`).then((c) => {
      setReturned(c);
      if (c.status === "pending" && ++tries < 6) setTimeout(ask, 4000); else load();
    }).catch(() => undefined);
    ask();
  }, [load]);
  const fees = has(me, "fees");
  const others = me!.memberships.filter((m) => m.membership_id !== me!.active.membership_id);
  return (
    <div className="parent">
      <div className="parent-top">
        <div className="spread">
          <div className="row"><img src="/brand/mark-64.png" width={28} alt="" /><strong>{data?.school.name || me!.school.name}</strong></div>
          <button className="btn sm" style={{ background: "transparent", color: "#fff", borderColor: "rgba(255,255,255,.3)" }} onClick={signOut}>Sign out</button>
        </div>
        <div style={{ marginTop: 14, opacity: 0.85 }}>Hello, {me!.user.full_name.split(" ")[0]}</div>
      </div>
      <div className="parent-body stack">
        {returned && <CardResult charge={returned} />}
        {offline && <Alert tone="warn">You are offline. Showing the last balances saved on this phone.</Alert>}
        {others.length > 0 && <Alert tone="info">You also have children at {others.map((o) => o.school).join(", ")}. Sign out and in again to switch.</Alert>}
        {child ? (
          <ChildView child={child} paybill={data?.school.paybill} onBack={() => setChild(null)} onPay={() => setPaying(child)} />
        ) : (
          <>
            {data?.children.length === 0 && <Card><Empty>No children linked to your number yet. Ask the school office.</Empty></Card>}
            {data?.children.map((c: Json) => (
              <div className="card child-card" key={c.id}>
                <div className="spread"><div><strong style={{ fontSize: 16 }}>{c.name}</strong><div className="muted small">{c.grade} {c.stream} · Adm {c.admission_no}</div></div></div>
                {fees && <><div className="muted small" style={{ marginTop: 10 }}>Fee balance</div>
                <div className={`bal ${c.balance_cents > 0 ? "owe" : "credit"}`}>{c.balance_cents < 0 ? `${kes(-c.balance_cents)} credit` : c.balance_cents === 0 ? "Fully paid" : kes(c.balance_cents)}</div></>}
                <div className="row wrap" style={fees ? undefined : { marginTop: 10 }}>
                  {fees && c.balance_cents > 0 && <button className="btn primary" onClick={() => setPaying(c)}>Pay with M-Pesa</button>}
                  {fees && c.balance_cents > 0 && data.school.card && <button className="btn pay-card" onClick={() => setByCard(c)}>Pay with <PayLogos size={16} /></button>}
                  <button className="btn" onClick={() => setChild(c)}>{fees ? "Fees, results & attendance" : "Results & attendance"}</button>
                </div>
                {fees && data.school.paybill && <div className="muted small" style={{ marginTop: 10 }}>Or pay via Paybill <strong>{data.school.paybill}</strong>, account <strong>{c.admission_no}</strong></div>}
              </div>
            ))}
            <Notices />
            <div style={{ textAlign: "center", paddingTop: 8 }}><SignOutOthers className="btn sm ghost" /><div className="muted small">If you lost a phone or used someone else's</div></div>
          </>
        )}
      </div>
      {paying && <StkPush learner={paying} endpoint="/parent/pay" onClose={() => { setPaying(null); load(); }} onDone={load} />}
      {byCard && <CardPay learner={byCard} onClose={() => { setByCard(null); load(); }} onDone={load} />}
    </div>
  );
}

function ChildView({ child, paybill, onBack, onPay }: { child: Json; paybill?: string | null; onBack: () => void; onPay: () => void }) {
  const { me } = useAuth();
  const [tab, setTab] = useState<"fees" | "results" | "attendance" | "wallet" | "bus" | "learning" | "timetable">(has(me, "fees") ? "fees" : "results");
  const [learning, setLearning] = useState<Json | null>(null);
  const [week, setWeek] = useState<Json | null | undefined>(undefined);
  const [wallet, setWallet] = useState<Json | null>(null);
  const [bus, setBus] = useState<Json | null>(null);
  const [topUp, setTopUp] = useState(false);
  const [st, setSt] = useState<Json | null>(null);
  const loadWallet = useCallback(() => { cachedGet(`/parent/children/${child.id}/wallet`).then((r) => setWallet(r.data)).catch(() => undefined); }, [child.id]);
  const [cards, setCards] = useState<Json[] | null>(null);
  const [att, setAtt] = useState<Json[] | null>(null);
  useEffect(() => {
    if (has(me, "fees")) cachedGet(`/parent/children/${child.id}/statement`).then((r) => setSt(r.data)).catch(() => undefined);
    cachedGet(`/parent/children/${child.id}/report-cards`).then((r) => setCards(r.data)).catch(() => undefined);
    cachedGet(`/parent/children/${child.id}/attendance`).then((r) => setAtt(r.data)).catch(() => undefined);
    if (has(me, "operations")) {
      loadWallet();
      cachedGet(`/parent/children/${child.id}/bus`).then((r) => setBus(r.data)).catch(() => undefined);
    }
    if (has(me, "learning")) cachedGet(`/lms/child/${child.id}`).then((r) => setLearning(r.data)).catch(() => undefined);
    if (has(me, "timetable")) cachedGet(`/timetable/child/${child.id}`).then((r) => setWeek(r.data.timetable)).catch(() => undefined);
  }, [child.id, me, loadWallet]);
  const tabs = ([["fees", "Fees", "fees"], ["results", "Report cards", ""], ["learning", "Homework", "learning"], ["timetable", "Timetable", "timetable"], ["attendance", "Attendance", ""], ["wallet", "Pocket money", "operations"], ["bus", "School bus", "operations"]] as [typeof tab, string, string][])
    .filter(([k, , f]) => has(me, f) && (k !== "bus" || bus?.route || bus?.trips.length)).map(([k, l]) => [k, l] as [typeof tab, string]);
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
      {tab === "results" && (cards ? cards.length === 0 ? <Card><Empty>No report cards published yet.</Empty></Card> : cards.map((c) => <ReportCardView key={c.id} rc={c} school="" logo={me?.school?.logo} />) : <Empty>Loading…</Empty>)}
      {tab === "attendance" && (att ? (
        <Card pad={false}>{att.length === 0 ? <Empty>No attendance yet.</Empty> : <table><tbody>{att.map((a) => <tr key={a.day}><td>{date(a.day)}</td><td><Status s={a.status} /></td></tr>)}</tbody></table>}</Card>
      ) : <Empty>Loading…</Empty>)}
      {tab === "wallet" && (wallet ? (
        <Card pad={false} title={`Pocket money balance: ${kes(wallet.balance_cents)}`} actions={child.status === "active" && <button className="btn primary sm" onClick={() => setTopUp(true)}>Top up</button>}>
          {wallet.txns.length === 0 ? <Empty>No pocket money held at school.</Empty> : <table><tbody>{wallet.txns.map((t: Json, i: number) => (
            <tr key={i}><td><div>{t.kind === "deposit" ? "Deposit" : t.kind === "spend" ? "Tuck shop" : "Cash given"}</div><div className="muted small">{date(t.txn_date)} {t.note || ""}</div></td>
              <td className={`num ${t.amount_cents < 0 ? "owe" : "credit"}`}>{kes(t.amount_cents)}</td></tr>
          ))}</tbody></table>}
        </Card>
      ) : <Empty>Loading…</Empty>)}
      {tab === "bus" && bus && <Bus bus={bus} />}
      {topUp && <StkPush wallet learner={child} endpoint={`/parent/children/${child.id}/wallet/topup`} onClose={() => { setTopUp(false); loadWallet(); }} onDone={loadWallet}
        note={paybill && wallet ? `Or pay to Paybill ${paybill} with account ${wallet.account}. The PM in front means pocket money, not fees.` : undefined} />}
    </div>
  );
}

const clock = (s: string | null) => (s ? new Date(s).toLocaleTimeString("en-KE", { hour: "2-digit", minute: "2-digit" }) : "");

function Bus({ bus }: { bus: Json }) {
  const said = (t: Json) => t.state === "missed" ? "Was not on the bus"
    : [t.boarded_at && `Got on ${clock(t.boarded_at)}`, t.dropped_at && `${t.direction === "morning" ? "at school" : "got off"} ${clock(t.dropped_at)}`].filter(Boolean).join(", ");
  return (
    <>
    {bus.live && <BusNow live={bus.live} />}
    <Card pad={false} title={bus.route ? `${bus.route.name}${bus.route.vehicle ? ` · ${bus.route.vehicle}` : ""}` : "School bus"}>
      {bus.route?.stop && <div className="muted small" style={{ padding: "10px 20px", borderBottom: "1px solid var(--line-2)" }}>Stop: {bus.route.stop}{bus.route.pickup_time ? `, picked up at ${bus.route.pickup_time}` : ""}</div>}
      {bus.trips.length === 0 ? <Empty>No trips recorded in the last two weeks.</Empty> : <table><tbody>{bus.trips.map((t: Json) => (
        <tr key={t.day + t.direction}><td>{date(t.day)}<div className="muted small">{t.direction === "morning" ? "To school" : "Home"}</div></td><td className={t.state === "missed" ? "owe" : ""}>{said(t)}</td></tr>
      ))}</tbody></table>}
    </Card>
    </>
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


/** Where the bus is: the stop it is nearest, how far from the child's stop, and the route's stops in order. */
function BusNow({ live }: { live: Json }) {
  const seen = new Date(live.seen_at).toLocaleTimeString("en-KE", { hour: "2-digit", minute: "2-digit" });
  const n = live.near;
  return (
    <div className="card card-pad stack tight bus-now">
      <div className="spread">
        <strong>The bus {live.direction === "morning" ? "to school" : "home"}</strong>
        <span className="muted small">seen at {seen}</span>
      </div>
      {n ? <>
        <div>Near <strong>{n.stop}</strong>{n.km_to_yours != null && (n.km_to_yours < 0.3 ? ", at your stop" : `, ${n.stops_away ? `${n.stops_away} stop${n.stops_away > 1 ? "s" : ""} and ` : ""}about ${n.km_to_yours} km from your stop`)}.</div>
        <ol className="bus-stops" aria-label="The route's stops">
          {n.stops.map((s: Json, i: number) => <li key={i} className={`${s.here ? "here" : ""} ${s.yours ? "yours" : ""}`}><span className="dot" aria-hidden="true" />{s.name}{s.here && <span className="tag">bus</span>}{s.yours && <span className="tag mine">your stop</span>}</li>)}
        </ol>
      </> : <div className="muted small">The school has not saved where the stops are yet.</div>}
      <a className="small" href={live.map_url} target="_blank" rel="noreferrer noopener">Open the map</a>
    </div>
  );
}
