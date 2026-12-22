import { useCallback, useEffect, useState } from "react";
import { Linking, RefreshControl, ScrollView, Text, View } from "react-native";
import { api, date, Json, kes } from "./api";
import { CardPay, Pay, PayLogos } from "./Pay";
import { c } from "./theme";
import { Button, Card, Empty, Loading, Row, s, Tabs } from "./ui";

export type Tab = "fees" | "results" | "homework" | "timetable" | "attendance" | "wallet" | "bus";
const MARK: Record<string, string> = { present: "Present", absent: "Absent", late: "Late", excused: "Excused" };
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
// Which plan feature each tab needs (null: always there). Matches the website's parent page.
const TABS: [Tab, string, string | null][] = [["fees", "Fees", "fees"], ["results", "Report cards", null], ["homework", "Homework", "learning"],
  ["timetable", "Timetable", "timetable"], ["attendance", "Attendance", null], ["wallet", "Pocket money", "operations"], ["bus", "School bus", "operations"]];
const EMPTY = { fees: null, results: null, homework: null, timetable: null, attendance: null, wallet: null, bus: null };
const clock = (s: string) => new Date(s).toLocaleTimeString("en-KE", { hour: "2-digit", minute: "2-digit" });

export function Child({ child, features, start, card, onBack, onChanged }: { child: Json; features: string[] | null; start?: Tab; card?: boolean; onBack: () => void; onChanged: () => void }) {
  const has = (f: string | null) => !f || !features || features.includes(f);
  const [data, setData] = useState<Record<Tab, any>>(EMPTY);
  const tabs = TABS.filter(([k, , f]) => has(f) && (k !== "bus" || data.bus === null || data.bus.route || data.bus.trips.length))
    .map(([k, l]) => [k, l] as [Tab, string]);
  const [tab, setTab] = useState<Tab>(start && tabs.some(([k]) => k === start) ? start : has("fees") ? "fees" : "results");
  const [pay, setPay] = useState<"fees" | "wallet" | "card" | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  const mine = `/parent/children/${child.id}`;
  const path: Record<Tab, string> = { fees: `${mine}/statement`, results: `${mine}/report-cards`, homework: `/lms/child/${child.id}`,
    timetable: `/timetable/child/${child.id}`, attendance: `${mine}/attendance`, wallet: `${mine}/wallet`, bus: `${mine}/bus` };
  const load = useCallback(async (t: Tab) => {
    setError("");
    try {
      const r = await api(path[t]);
      setData((d) => ({ ...d, [t]: r }));
    } catch (e) { setError((e as Error).message); }
  }, [child.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (data[tab] === null) load(tab); }, [tab, data, load]);
  useEffect(() => { if (has("operations")) load("bus"); }, [load]); // eslint-disable-line react-hooks/exhaustive-deps
  const refresh = async () => { setRefreshing(true); await load(tab); setRefreshing(false); };
  const paid = useCallback(() => { load("fees"); load("wallet"); onChanged(); }, [load, onChanged]);

  const d = data[tab];
  return (
    <View style={{ flex: 1 }}>
      <ScrollView contentContainerStyle={{ padding: 16, gap: 14, paddingBottom: 40 }} refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}>
        <Text accessibilityRole="button" onPress={onBack} style={{ color: c.brand, fontSize: 16, paddingVertical: 4 }}>‹ All children</Text>
        <Card style={{ gap: 4 }}>
          <Text style={s.h1}>{child.name}</Text>
          <Text style={s.muted}>{child.grade} {child.stream} · Adm. {child.admission_no}</Text>
          <Text style={{ fontSize: 16, marginTop: 8, fontWeight: "600", color: child.balance_cents > 0 ? c.bad : c.good }}>
            {child.balance_cents > 0 ? `Balance ${kes(child.balance_cents)}` : child.balance_cents < 0 ? `In credit ${kes(-child.balance_cents)}` : "Fees fully paid"}
          </Text>
          {has("fees") && child.balance_cents > 0 && child.status === "active" ? <View style={{ marginTop: 10, gap: 8 }}><Button title="Pay with M-Pesa" onPress={() => setPay("fees")} />{card ? <><Button title="Pay by card or Airtel Money" kind="plain" onPress={() => setPay("card")} /><PayLogos /></> : null}</View> : null}
        </Card>
        <Tabs value={tab} onChange={setTab} tabs={tabs} />
        {error ? <Empty>{error}</Empty> : d === null ? <Loading /> : <>
          {tab === "fees" && <Card style={{ padding: 0 }}>
            {d.entries.length === 0 ? <Empty>No invoices yet.</Empty> : [...d.entries].reverse().map((e: Json) => (
              <View key={`${e.type}${e.id}`} style={e.status === "voided" ? { opacity: 0.5 } : undefined}>
                <Row left={e.description} sub={`${date(e.date)} · ${e.ref}`}
                  right={e.debit_cents ? kes(e.debit_cents) : `−${kes(e.credit_cents)}`} tone={e.debit_cents ? "owe" : "credit"} />
              </View>
            ))}
          </Card>}
          {tab === "results" && (d.length === 0 ? <Card><Empty>No report cards published yet.</Empty></Card> : d.map((rc: Json) => <ReportCard key={rc.id} rc={rc} />))}
          {tab === "homework" && <Homework d={d} />}
          {tab === "timetable" && <Week t={d.timetable} />}
          {tab === "bus" && <Bus b={d} />}
          {tab === "attendance" && <Card style={{ padding: 0 }}>
            {d.length === 0 ? <Empty>No attendance marked yet.</Empty> : d.map((a: Json) => (
              <Row key={a.day} left={date(a.day)} sub={a.note || undefined} right={MARK[a.status] ?? a.status} tone={a.status === "absent" ? "owe" : undefined} />
            ))}
          </Card>}
          {tab === "wallet" && <>
            <Card style={{ gap: 10 }}>
              <Text style={s.h2}>Pocket money: {kes(d.balance_cents)}</Text>
              {d.account ? <Text style={s.muted}>Or pay to the school Paybill with account {d.account}.</Text> : null}
              {child.status === "active" ? <Button title="Top up" kind="plain" onPress={() => setPay("wallet")} /> : null}
            </Card>
            <Card style={{ padding: 0 }}>
              {d.txns.length === 0 ? <Empty>No pocket money held at school.</Empty> : d.txns.map((t: Json, i: number) => (
                <Row key={i} left={t.kind === "deposit" ? "Deposit" : t.kind === "spend" ? "Tuck shop" : "Cash given"}
                  sub={`${date(t.txn_date)} ${t.note || ""}`} right={kes(t.amount_cents)} tone={t.amount_cents < 0 ? "owe" : "credit"} />
              ))}
            </Card>
          </>}
        </>}
      </ScrollView>
      {pay === "card" ? <CardPay child={child} onClose={() => setPay(null)} onDone={paid} /> :
        pay ? <Pay child={child} wallet={pay === "wallet"} onClose={() => setPay(null)} onDone={paid} /> : null}
    </View>
  );
}

function ReportCard({ rc }: { rc: Json }) {
  const d = rc.data || {};
  const exam = d.exam;
  return (
    <Card style={{ gap: 10, padding: 0 }}>
      <View style={{ padding: 16, paddingBottom: 0, gap: 2 }}>
        <Text style={s.h2}>{d.term ? `${d.term.name} ${d.term.year}` : "Report card"}</Text>
        {exam ? <Text style={s.muted}>{exam.name}{exam.mean != null ? ` · Mean ${exam.mean}${exam.mean_grade ? ` (${exam.mean_grade})` : ""}` : ""}
          {exam.rank ? ` · Position ${exam.rank} of ${exam.out_of}` : ""}</Text> : null}
        {d.attendance ? <Text style={s.muted}>Attended {d.attendance.present} of {d.attendance.days} days</Text> : null}
      </View>
      {(exam?.subjects || []).map((sub: Json) => <Row key={sub.code || sub.subject} left={sub.subject} sub={sub.class_mean != null ? `Class mean ${sub.class_mean}` : undefined} right={`${sub.score ?? "–"} ${sub.grade ?? ""}`} />)}
      {(d.cbe || []).map((sub: Json) => <Row key={sub.code || sub.subject} left={sub.subject} right={sub.level_label || sub.level || "–"} />)}
      {rc.teacher_comment || rc.principal_comment ? <View style={{ padding: 16, paddingTop: 4, gap: 6 }}>
        {rc.teacher_comment ? <Text style={{ color: c.ink2 }}>Class teacher: {rc.teacher_comment}</Text> : null}
        {rc.principal_comment ? <Text style={{ color: c.ink2 }}>Head teacher: {rc.principal_comment}</Text> : null}
      </View> : <View style={{ height: 6 }} />}
    </Card>
  );
}

const HW: Record<string, [string, "owe" | "credit" | undefined]> = {
  pending: ["To do", undefined], overdue: ["Late", "owe"], submitted: ["Handed in", "credit"], marked: ["Marked", "credit"],
};

function Homework({ d }: { d: Json }) {
  const items: Json[] = d.homework || [];
  return <>
    <Card style={{ padding: 0 }}>
      {items.length === 0 ? <Empty>No homework set.</Empty> : items.map((h) => {
        const [label, tone] = HW[h.status] ?? [h.status, undefined];
        return <View key={h.id}>
          <Row left={h.title} sub={`${h.for}${h.due_on ? ` · due ${date(h.due_on)}` : ""}`}
            right={h.score != null ? `${h.score}/${h.max_score}` : label} tone={tone} />
          {h.instructions || h.feedback ? <View style={{ paddingHorizontal: 16, paddingBottom: 12, marginTop: -6, gap: 4 }}>
            {h.instructions ? <Text style={s.muted} numberOfLines={4}>{h.instructions}</Text> : null}
            {h.feedback ? <Text style={{ color: c.ink2 }}>Teacher: {h.feedback}</Text> : null}
          </View> : null}
        </View>;
      })}
    </Card>
    {(d.quizzes || []).length > 0 ? <Card style={{ padding: 0 }}>
      <Text style={[s.h2, { padding: 16, paddingBottom: 4 }]}>Quizzes</Text>
      {d.quizzes.map((q: Json) => <Row key={q.id} left={q.title} sub={q.closes_at ? `Closes ${date(q.closes_at)}` : q.for}
        right={q.best_percent != null ? `${q.best_percent}%` : q.attempts_used ? "Started" : "Not taken"} />)}
    </Card> : null}
  </>;
}

function Week({ t }: { t: Json | null }) {
  if (!t || !t.streams?.length) return <Card><Empty>The school has not published a timetable yet.</Empty></Card>;
  const stream = t.streams[0];
  const bell = t.bells.find((b: Json) => b.levels.includes(stream.level));
  const today = (new Date().getDay() + 6) % 7;
  const days = DAYS.filter((_, i) => t.lessons.some((l: Json) => l.day === i));
  return <>{days.map((name) => {
    const i = DAYS.indexOf(name);
    const lessons = t.lessons.filter((l: Json) => l.day === i).sort((a: Json, b: Json) => a.period - b.period);
    return <Card key={name} style={{ padding: 0, ...(i === today ? { borderColor: c.brand } : {}) }}>
      <Text style={[s.h2, { padding: 16, paddingBottom: 4 }]}>{i === today ? `Today, ${name}` : name}</Text>
      {lessons.map((l: Json) => <Row key={l.id} left={t.subjects[l.subject_id]?.name ?? "Lesson"}
        sub={[t.teachers[l.teacher_id], l.room_id ? t.rooms[l.room_id] : null, lessons.some((x: Json) => x !== l && x.period === l.period) ? `one of ${l.block_name}` : null].filter(Boolean).join(" · ") || undefined}
        right={bell?.periods[l.period]?.start} />)}
    </Card>;
  })}</>;
}

/** "Near Donholm, 1 stop and about 2.3 km from your stop." */
function nearText(n: Json): string {
  if (n.km_to_yours == null) return `Near ${n.stop}.`;
  if (n.km_to_yours < 0.3) return `Near ${n.stop}, at your stop.`;
  const stops = n.stops_away ? `${n.stops_away} stop${n.stops_away > 1 ? "s" : ""} and ` : "";
  return `Near ${n.stop}, ${stops}about ${n.km_to_yours} km from your stop.`;
}

function Bus({ b }: { b: Json }) {
  const said = (t: Json) => t.state === "missed" ? "Was not on the bus"
    : [t.boarded_at && `Got on ${clock(t.boarded_at)}`, t.dropped_at && `${t.direction === "morning" ? "At school" : "Got off"} ${clock(t.dropped_at)}`].filter(Boolean).join(", ");
  return <>
    {b.live ? <Card style={{ gap: 10, backgroundColor: c.brandSoft, borderColor: c.brandLine }}>
      <Text style={{ color: c.brandDark, fontSize: 15 }}>The bus ({b.live.direction === "morning" ? "to school" : "home"}) was last seen at {clock(b.live.seen_at)}.</Text>
      {b.live.near ? <Text style={{ color: c.brandDark, fontSize: 15, fontWeight: "600" }}>{nearText(b.live.near)}</Text> : null}
      <Button title="Open the map" kind="plain" onPress={() => Linking.openURL(b.live.map_url)} />
    </Card> : null}
    <Card style={{ padding: 0 }}>
      <View style={{ padding: 16, paddingBottom: 8, gap: 2 }}>
        <Text style={s.h2}>{b.route ? `${b.route.name}${b.route.vehicle ? ` · ${b.route.vehicle}` : ""}` : "School bus"}</Text>
        {b.route?.stop ? <Text style={s.muted}>Stop: {b.route.stop}{b.route.pickup_time ? `, picked up at ${b.route.pickup_time}` : ""}</Text> : null}
      </View>
      {b.trips.length === 0 ? <Empty>No trips in the last two weeks.</Empty> : b.trips.map((t: Json) => (
        <Row key={t.day + t.direction} left={date(t.day)} sub={t.direction === "morning" ? "To school" : "Home"} right={said(t)} tone={t.state === "missed" ? "owe" : undefined} />
      ))}
    </Card>
  </>;
}
