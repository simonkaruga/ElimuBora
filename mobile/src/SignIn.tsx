import { useState } from "react";
import { Image, KeyboardAvoidingView, Platform, ScrollView, Text, View } from "react-native";
import { api, Json, saveToken } from "./api";
import { c, school } from "./theme";
import { Button, Card, Field, Notice, Row, s } from "./ui";

// Parents sign in with a one-time code sent to the phone number the school has on record.
export function SignIn({ onSignedIn }: { onSignedIn: () => void }) {
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState<Json | null>(null);
  const [pick, setPick] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError("");
    try { await fn(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const finish = async (res: Json) => {
    if (res.token) { await saveToken(res.token); onSignedIn(); return; }
    if (!res.pick_token) return;
    // A school's own app goes straight into that school when the parent has children elsewhere too.
    const mine = school.tenantId ? res.memberships.find((m: Json) => m.tenant_id === school.tenantId) : null;
    if (mine) await finish(await api(`/auth/use/${mine.membership_id}`, { method: "POST", token: res.pick_token }));
    else setPick(res);
  };
  const request = () => run(async () => { setSent(await api("/auth/otp/request", { body: { phone: phone.trim() } })); setCode(""); });
  const verify = () => run(async () => finish(await api("/auth/otp/verify", { body: { phone: phone.trim(), code: code.trim() } })));
  const choose = (m: Json) => run(async () => finish(await api(`/auth/use/${m.membership_id}`, { method: "POST", token: pick!.pick_token })));

  return (
    <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : undefined} style={{ flex: 1, backgroundColor: c.bg }}>
      <ScrollView contentContainerStyle={{ padding: 20, paddingTop: 72, gap: 20 }} keyboardShouldPersistTaps="handled">
        <View style={{ gap: 6 }}>
          {!school.name && <Image source={require("../assets/logo.png")} style={{ width: 64, height: 64, marginBottom: 6 }} accessibilityIgnoresInvertColors />}
          <Text style={{ fontSize: 30, fontWeight: "800", color: c.brand }}>{school.name || "ElimuBora"}</Text>
          <Text style={s.muted}>Fees, results and school news for parents.</Text>
        </View>
        {pick ? (
          <Card style={{ padding: 0 }}>
            <Text style={[s.h2, { padding: 16 }]}>Choose a school</Text>
            {pick.memberships.map((m: Json) => <Row key={m.membership_id} left={m.school} sub="Parent" right="Open" onPress={() => choose(m)} />)}
          </Card>
        ) : (
          <Card style={{ gap: 16 }}>
            {!sent ? <>
              <Field label="Phone number" value={phone} onChangeText={setPhone} keyboardType="phone-pad" autoComplete="tel"
                placeholder="0712 345 678" returnKeyType="send" onSubmitEditing={request} />
              <Text style={s.muted}>Use the number you gave the school. We'll send you a code.</Text>
              <Button title="Send code" onPress={request} busy={busy} disabled={phone.trim().length < 9} />
            </> : <>
              <Text style={s.muted}>We sent a code to {phone} by {(sent.channels?.length ? sent.channels : ["sms"]).map((x: string) => (x === "sms" ? "SMS" : x === "whatsapp" ? "WhatsApp" : x)).join(" and ")}.</Text>
              {sent.debug_code ? <Notice>Demo mode: your code is {sent.debug_code}</Notice> : null}
              <Field label="Code" value={code} onChangeText={setCode} keyboardType="number-pad" autoComplete="sms-otp"
                textContentType="oneTimeCode" maxLength={8} returnKeyType="done" onSubmitEditing={verify} />
              <Button title="Sign in" onPress={verify} busy={busy} disabled={code.trim().length < 4} />
              <Button title="Use another number" kind="plain" onPress={() => { setSent(null); setError(""); }} />
            </>}
          </Card>
        )}
        {error ? <Notice tone="bad">{error}</Notice> : null}
        <Text style={[s.muted, { textAlign: "center" }]}>Help: Avinaya, 0797 033 513</Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}
