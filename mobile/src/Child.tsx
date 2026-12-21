import { useCallback, useEffect, useState } from "react";
import { RefreshControl, ScrollView, Text, View } from "react-native";
import { api, date, Json, kes } from "./api";
import { Pay } from "./Pay";
import { c } from "./theme";
import { Button, Card, Empty, Loading, Row, s, Tabs } from "./ui";

type Tab = "fees" | "results" | "attendance" | "wallet";
const MARK: Record<string, string> = { present: "Present", absent: "Absent", late: "Late", excused: "Excused" };

export function Child({ child, onBack, onChanged }: { child: Json; onBack: () => void; onChanged: () => void }) {
  const [tab, setTab] = useState<Tab>("fees");
  const [data, setData] = useState<Record<Tab, any>>({ fees: null, results: null, attendance: null, wallet: null });
  const [pay, setPay] = useState<"fees" | "wallet" | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  const path: Record<Tab, string> = { fees: "statement", results: "report-cards", attendance: "attendance", wallet: "wallet" };
  const load = useCallback(async (t: Tab) => {
    setError("");
    try {
      const r = await api(`/parent/children/${child.id}/${path[t]}`);
      setData((d) => ({ ...d, [t]: r }));
    } catch (e) { setError((e as Error).message); }
  }, [child.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (data[tab] === null) load(tab); }, [tab, data, load]);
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
          {child.balance_cents > 0 && child.status === "active" ? <View style={{ marginTop: 10 }}><Button title="Pay with M-Pesa" onPress={() => setPay("fees")} /></View> : null}
        </Card>
        <Tabs value={tab} onChange={setTab} tabs={[["fees", "Fees"], ["results", "Report cards"], ["attendance", "Attendance"], ["wallet", "Pocket money"]]} />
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
      {pay ? <Pay child={child} wallet={pay === "wallet"} onClose={() => setPay(null)} onDone={paid} /> : null}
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
