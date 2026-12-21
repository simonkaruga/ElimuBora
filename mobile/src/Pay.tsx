import { useEffect, useState } from "react";
import { Modal, Platform, ScrollView, StatusBar, Text, View } from "react-native";
import { api, Json, kes } from "./api";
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
