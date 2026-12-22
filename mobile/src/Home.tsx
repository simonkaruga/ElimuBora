import { useCallback, useEffect, useState } from "react";
import { Linking, RefreshControl, ScrollView, Text, View } from "react-native";
import { API_URL, api, date, Json, kes, phone, saveToken } from "./api";
import { Child, Tab as ChildTab } from "./Child";
import { onNotificationTap, registerForPush, unregisterPush } from "./push";
import { c } from "./theme";
import { Card, Empty, Loading, Notice, Row, s, Tabs } from "./ui";

type Tab = "children" | "receipts" | "notices";

export function Home({ onSignedOut }: { onSignedOut: () => void }) {
  const [tab, setTab] = useState<Tab>("children");
  const [home, setHome] = useState<Json | null>(null);
  const [receipts, setReceipts] = useState<Json[] | null>(null);
  const [notices, setNotices] = useState<Json[] | null>(null);
  const [open, setOpen] = useState<Json | null>(null);
  const [start, setStart] = useState<ChildTab | undefined>(undefined);
  const [features, setFeatures] = useState<string[] | null>(null);
  const [tapped, setTapped] = useState<Json | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setError("");
    try {
      const [h, r, n, me] = await Promise.all([api("/parent/children"), api("/parent/receipts"), api("/parent/notices"), api("/auth/me")]);
      setHome(h); setReceipts(r); setNotices(n); setFeatures(me.billing?.features ?? null);
      setOpen((o: Json | null) => (o ? h.children.find((x: Json) => x.id === o.id) ?? null : null));
    } catch (e) { setError((e as Error).message); }
  }, []);
  useEffect(() => { load(); registerForPush(); }, [load]);
  useEffect(() => onNotificationTap(setTapped), []);
  // A tapped notification opens what it is about: the child's homework, attendance or fees, or the notices.
  useEffect(() => {
    if (!tapped || !home) return;
    const child = tapped.learner_id ? home.children.find((ch: Json) => ch.id === tapped.learner_id) : null;
    const tabFor: Record<string, ChildTab> = { homework: "homework", quiz: "homework", absence: "attendance", bus: "bus", transport: "bus", wallet: "wallet" };
    if (child) { setStart(tabFor[tapped.screen] ?? tabFor[tapped.kind] ?? "fees"); setOpen(child); }
    else { setOpen(null); setTab(tapped.kind === "receipt" ? "receipts" : "notices"); }
    setTapped(null);
  }, [tapped, home]);
  const refresh = async () => { setRefreshing(true); await load(); setRefreshing(false); };
  const signOut = async () => { await unregisterPush(); await saveToken(null); onSignedOut(); };

  if (open) return <Child key={`${open.id}${start}`} child={open} features={features} start={start} card={!!home?.school?.card} onBack={() => { setOpen(null); setStart(undefined); }} onChanged={load} />;

  const owed = home ? home.children.reduce((t: number, ch: Json) => t + Math.max(ch.balance_cents, 0), 0) : 0;
  return (
    <ScrollView contentContainerStyle={{ padding: 16, gap: 14, paddingBottom: 40 }} refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}>
      <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
        <View style={{ flex: 1 }}>
          <Text style={s.h1}>{home?.school?.name ?? "ElimuBora"}</Text>
          {home?.school?.paybill ? <Text style={s.muted}>Paybill {home.school.paybill}</Text> : null}
        </View>
        <Text accessibilityRole="button" onPress={signOut} style={{ color: c.brand, fontSize: 15, padding: 8 }}>Sign out</Text>
      </View>
      {error ? <Notice tone="bad">{error}</Notice> : null}
      {home && owed > 0 && (!features || features.includes("fees")) ? <Card style={{ backgroundColor: c.brandSoft, borderColor: c.brandLine }}>
        <Text style={{ color: c.brandDark, fontSize: 15 }}>Total fees owed</Text>
        <Text style={{ color: c.brandDark, fontSize: 26, fontWeight: "800" }}>{kes(owed)}</Text>
      </Card> : null}
      <Tabs value={tab} onChange={setTab} tabs={[["children", "Children"], ["receipts", "Receipts"], ["notices", "Notices"]]} />
      {!home ? (error ? null : <Loading />) : <>
        {tab === "children" && <Card style={{ padding: 0 }}>
          {home.children.length === 0 ? <Empty>No children linked to this number. Ask the school office.</Empty> : home.children.map((ch: Json) => (
            <Row key={ch.id} left={ch.name} sub={`${ch.grade} ${ch.stream}${ch.status !== "active" ? ` · ${ch.status}` : ""}`}
              right={ch.balance_cents > 0 ? kes(ch.balance_cents) : "Paid"} tone={ch.balance_cents > 0 ? "owe" : "credit"} onPress={() => setOpen(ch)} />
          ))}
        </Card>}
        {tab === "receipts" && <Card style={{ padding: 0 }}>
          {!receipts?.length ? <Empty>No payments yet.</Empty> : receipts.map((r) => (
            <Row key={r.id} left={`${r.receipt_no} · ${r.learner}`} sub={`${date(r.received_at)} · ${String(r.method).replace("_", " ").toUpperCase()} ${r.reference || ""}`}
              right={kes(r.amount_cents)} tone="credit" />
          ))}
        </Card>}
        {tab === "notices" && (!notices?.length ? <Card><Empty>No notices from the school.</Empty></Card> : notices.map((n) => (
          <Card key={n.id} style={{ gap: 6 }}>
            <Text style={s.h2}>{n.title}</Text>
            <Text style={s.muted}>{date(n.created_at)}</Text>
            <Text style={{ fontSize: 15, color: c.ink, lineHeight: 22 }}>{n.body}</Text>
          </Card>
        )))}
      </>}
      {home?.school?.phone ? <Text style={[s.muted, { textAlign: "center" }]}>School office: {phone(home.school.phone)}</Text> : null}
      <Text accessibilityRole="link" onPress={() => Linking.openURL(`${API_URL}/privacy#delete`)}
        style={[s.muted, { textAlign: "center", textDecorationLine: "underline", paddingVertical: 8 }]}>Privacy and deleting your account</Text>
    </ScrollView>
  );
}
