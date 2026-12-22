import { useEffect, useState } from "react";
import { Image, Linking, Modal, Platform, ScrollView, StatusBar, Text, View } from "react-native";
import { API_URL, api, Json, kes } from "./api";
import { c } from "./theme";
import { Button, Field, Notice, s } from "./ui";

// M-Pesa: the school's Paybill sends a PIN prompt to the parent's phone, then we wait for the result.
export function Pay({ child, wallet, onClose, onDone }: { child: Json; wallet?: boolean; onClose: () => void; onDone: () => void }) {
  const [amount, setAmount] = useState(!wallet && child.balance_cents > 0 ? String(child.balance_cents / 100) : "");
  const [phone, setPhone] = useState("");
  const [req, setReq] = useState<Json | null>(null);
  const [status, setStatus] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const cents = Math.round(Number(amount.replace(/,/g, "")) * 100) || 0;

  useEffect(() => {
    if (!req || (status && status.status !== "pending")) return;
    const t = setInterval(async () => {
      const st = await api(`/parent/pay/${req.checkout_request_id}`).catch(() => null);
      if (st) setStatus(st);
      if (st && st.status !== "pending") onDone();
    }, 3000);
    return () => clearInterval(t);
  }, [req, status, onDone]);

  const send = async () => {
    setBusy(true); setError("");
    try {
      const body: Json = { amount_cents: cents };
      if (phone.trim()) body.phone = phone.trim();
      if (wallet) setReq(await api(`/parent/children/${child.id}/wallet/topup`, { body }));
      else setReq(await api("/parent/pay", { body: { ...body, learner_id: child.id } }));
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };

  const done = status && status.status !== "pending";
  return (
    <Modal visible animationType="slide" presentationStyle="pageSheet" onRequestClose={onClose}>
      <ScrollView contentContainerStyle={{ padding: 20, paddingTop: 20 + (Platform.OS === "android" ? StatusBar.currentHeight ?? 24 : 0), gap: 16, backgroundColor: c.bg, flexGrow: 1 }} keyboardShouldPersistTaps="handled">
        <Text style={s.h1}>{wallet ? "Top up pocket money" : "Pay fees"}</Text>
        <Text style={s.muted}>{child.name}{!wallet && child.balance_cents > 0 ? ` owes ${kes(child.balance_cents)}` : ""}</Text>
        {!req ? <>
          <Field label="Amount (KES)" value={amount} onChangeText={setAmount} keyboardType="numeric" />
          <Field label="M-Pesa number (leave blank to use yours)" value={phone} onChangeText={setPhone} keyboardType="phone-pad" placeholder="07…" />
          {error ? <Notice tone="bad">{error}</Notice> : null}
          <Button title="Send payment request" onPress={send} busy={busy} disabled={cents < 100} />
          <Button title="Cancel" kind="plain" onPress={onClose} />
        </> : <>
          {!done ? <Notice>Check your phone and enter your M-Pesa PIN. This screen updates by itself.</Notice> :
            status.status === "success" ? <Notice tone="good">{wallet ? "Pocket money topped up." : `Paid. Receipt ${status.receipt_no || ""} is in Receipts.`}</Notice> :
              <Notice tone="bad">{status.result_desc || "The payment did not go through. You were not charged."}</Notice>}
          <View style={{ flex: 1 }} />
          <Button title="Close" kind={done ? "primary" : "plain"} onPress={onClose} />
        </>}
      </ScrollView>
    </Modal>
  );
}

// Visa/Mastercard or Airtel Money: the school's Paystack page opens in the browser; we check back until it is paid.
export function CardPay({ child, onClose, onDone }: { child: Json; onClose: () => void; onDone: () => void }) {
  const [amount, setAmount] = useState(child.balance_cents > 0 ? String(child.balance_cents / 100) : "");
  const [charge, setCharge] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const cents = Math.round(Number(amount.replace(/,/g, "")) * 100) || 0;

  useEffect(() => {
    if (!charge || charge.status !== "pending" || charge.simulated) return;
    const t = setInterval(async () => {
      const st = await api(`/parent/card/${encodeURIComponent(charge.reference)}`).catch(() => null);
      if (st && st.status !== "pending") { setCharge(st); onDone(); }
    }, 4000);
    return () => clearInterval(t);
  }, [charge, onDone]);

  const start = async () => {
    setBusy(true); setError("");
    try {
      const c = await api("/parent/card", { body: { learner_id: child.id, amount_cents: cents } });
      setCharge(c);
      if (!c.simulated) await Linking.openURL(c.authorization_url);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const simulate = async () => {
    setBusy(true);
    try { setCharge(await api(`/paystack/simulate/${charge!.reference}`, { method: "POST" })); onDone(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <Modal visible animationType="slide" presentationStyle="pageSheet" onRequestClose={onClose}>
      <ScrollView contentContainerStyle={{ padding: 20, paddingTop: 20 + (Platform.OS === "android" ? StatusBar.currentHeight ?? 24 : 0), gap: 16, backgroundColor: c.bg, flexGrow: 1 }} keyboardShouldPersistTaps="handled">
        <Text style={s.h1}>Pay by card or Airtel Money</Text>
        <Text style={s.muted}>{child.name}{child.balance_cents > 0 ? ` owes ${kes(child.balance_cents)}` : ""}</Text>
        {!charge ? <>
          <PayLogos height={24} />
          <Text style={s.muted}>The school's secure Paystack page opens. Pay by Visa, Mastercard or Airtel Money, then come back to the app.</Text>
          <Field label="Amount (KES)" value={amount} onChangeText={setAmount} keyboardType="numeric" />
          {error ? <Notice tone="bad">{error}</Notice> : null}
          <Button title="Continue to payment" onPress={start} busy={busy} disabled={cents < 100} />
          <Button title="Cancel" kind="plain" onPress={onClose} />
        </> : <>
          {charge.status === "pending" ? <Notice>{charge.simulated ? "Demo mode: no real money moves." : "Finish paying on the Paystack page. This screen updates by itself."}</Notice> :
            charge.status === "success" ? <Notice tone="good">{`Paid ${kes(charge.amount_cents)}. Receipt ${charge.receipt_no || ""} is in Receipts.`}</Notice> :
              <Notice tone="bad">{charge.result_desc || "The payment did not go through. You were not charged."}</Notice>}
          {charge.status === "pending" && charge.simulated ? <Button title="Simulate paid" onPress={simulate} busy={busy} /> : null}
          {charge.status === "pending" && !charge.simulated ? <Button title="Open the payment page again" kind="plain" onPress={() => Linking.openURL(charge.authorization_url)} /> : null}
          <View style={{ flex: 1 }} />
          <Button title="Close" kind={charge.status === "pending" ? "plain" : "primary"} onPress={onClose} />
        </>}
      </ScrollView>
    </Modal>
  );
}

// The official Visa, Mastercard and Airtel Money marks, served by the website from /pay/ (each brand's own
// artwork). A brand whose file is not there yet shows its name instead.
const BRANDS: [string, string, number][] = [["visa", "Visa", 3.1], ["mastercard", "Mastercard", 1.6], ["airtel-money", "Airtel Money", 1]];

export function PayLogos({ height = 20 }: { height?: number }) {
  return (
    <View accessibilityLabel="Visa, Mastercard or Airtel Money" style={{ flexDirection: "row", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
      {BRANDS.map(([file, name, ratio]) => <PayLogo key={file} file={file} name={name} height={height} ratio={ratio} />)}
    </View>
  );
}

function PayLogo({ file, name, height, ratio }: { file: string; name: string; height: number; ratio: number }) {
  const [missing, setMissing] = useState(false);
  if (missing) return <Text style={[s.muted, { fontSize: 12, fontWeight: "600" }]}>{name}</Text>;
  return <Image source={{ uri: `${API_URL}/pay/${file}.png` }} accessibilityLabel={name} resizeMode="contain"
    style={{ height, width: height * ratio }} onError={() => setMissing(true)} />;
}
