import { ReactNode } from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, TextInputProps, View, ViewStyle } from "react-native";
import { c } from "./theme";

export function Card({ children, style }: { children: ReactNode; style?: ViewStyle }) {
  return <View style={[s.card, style]}>{children}</View>;
}

export function Button({ title, onPress, kind = "primary", busy, disabled }: { title: string; onPress: () => void; kind?: "primary" | "plain"; busy?: boolean; disabled?: boolean }) {
  const off = disabled || busy;
  return (
    <Pressable accessibilityRole="button" onPress={onPress} disabled={off}
      style={({ pressed }) => [s.btn, kind === "primary" ? s.btnPrimary : s.btnPlain, off && { opacity: 0.5 }, pressed && { opacity: 0.8 }]}>
      {busy ? <ActivityIndicator color={kind === "primary" ? "#fff" : c.brand} /> :
        <Text style={[s.btnText, kind === "plain" && { color: c.brand }]}>{title}</Text>}
    </Pressable>
  );
}

export function Field({ label, ...props }: { label: string } & TextInputProps) {
  return (
    <View style={{ gap: 6 }}>
      <Text style={s.label}>{label}</Text>
      <TextInput placeholderTextColor={c.ink3} style={s.input} {...props} />
    </View>
  );
}

export function Notice({ tone = "info", children }: { tone?: "info" | "bad" | "good"; children: ReactNode }) {
  const bg = tone === "bad" ? c.badSoft : tone === "good" ? c.goodSoft : c.brandSoft;
  const fg = tone === "bad" ? c.bad : tone === "good" ? c.good : c.brandDark;
  return <View style={[s.notice, { backgroundColor: bg }]}><Text style={{ color: fg, fontSize: 14 }}>{children}</Text></View>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <Text style={s.empty}>{children}</Text>;
}

export function Loading() {
  return <View style={{ padding: 32 }}><ActivityIndicator color={c.brand} /></View>;
}

export function Row({ left, sub, right, tone, onPress }: { left: string; sub?: string; right?: string; tone?: "owe" | "credit"; onPress?: () => void }) {
  const body = (
    <View style={s.row}>
      <View style={{ flex: 1, paddingRight: 12 }}>
        <Text style={s.rowMain}>{left}</Text>
        {sub ? <Text style={s.rowSub}>{sub}</Text> : null}
      </View>
      {right ? <Text style={[s.rowRight, tone === "owe" && { color: c.bad }, tone === "credit" && { color: c.good }]}>{right}</Text> : null}
    </View>
  );
  return onPress ? <Pressable accessibilityRole="button" onPress={onPress} style={({ pressed }) => pressed && { backgroundColor: c.bg }}>{body}</Pressable> : body;
}

export function Tabs<T extends string>({ value, tabs, onChange }: { value: T; tabs: [T, string][]; onChange: (t: T) => void }) {
  return (
    <View style={s.tabs}>
      {tabs.map(([k, label]) => (
        <Pressable key={k} accessibilityRole="tab" accessibilityState={{ selected: k === value }} onPress={() => onChange(k)}
          style={[s.tab, k === value && s.tabOn]}>
          <Text style={[s.tabText, k === value && { color: c.brand, fontWeight: "700" }]}>{label}</Text>
        </Pressable>
      ))}
    </View>
  );
}

export const s = StyleSheet.create({
  card: { backgroundColor: c.card, borderRadius: 14, borderWidth: 1, borderColor: c.line, padding: 16 },
  btn: { minHeight: 48, borderRadius: 10, alignItems: "center", justifyContent: "center", paddingHorizontal: 18 },
  btnPrimary: { backgroundColor: c.brand },
  btnPlain: { backgroundColor: c.card, borderWidth: 1, borderColor: c.brandLine },
  btnText: { color: "#fff", fontSize: 16, fontWeight: "600" },
  label: { fontSize: 14, fontWeight: "600", color: c.ink2 },
  input: { minHeight: 48, borderWidth: 1, borderColor: c.line, borderRadius: 10, paddingHorizontal: 14, fontSize: 17, color: c.ink, backgroundColor: "#fff" },
  notice: { borderRadius: 10, padding: 12 },
  empty: { color: c.ink3, textAlign: "center", padding: 24, fontSize: 15 },
  row: { flexDirection: "row", alignItems: "center", paddingVertical: 14, paddingHorizontal: 16, borderBottomWidth: 1, borderBottomColor: c.line },
  rowMain: { fontSize: 15, color: c.ink },
  rowSub: { fontSize: 13, color: c.ink3, marginTop: 2 },
  rowRight: { fontSize: 15, fontWeight: "600", color: c.ink, fontVariant: ["tabular-nums"] },
  tabs: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  tab: { paddingVertical: 8, paddingHorizontal: 12, borderRadius: 999, borderWidth: 1, borderColor: c.line, backgroundColor: c.card },
  tabOn: { borderColor: c.brand, backgroundColor: c.brandSoft },
  tabText: { fontSize: 14, color: c.ink2 },
  h1: { fontSize: 24, fontWeight: "700", color: c.ink },
  h2: { fontSize: 17, fontWeight: "700", color: c.ink },
  muted: { fontSize: 14, color: c.ink3 },
});
