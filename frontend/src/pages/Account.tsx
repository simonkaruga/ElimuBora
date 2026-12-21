import { useState } from "react";
import { api, Json, session } from "../api";
import { useAuth } from "../auth";
import { SignOutOthers } from "../components/SignOutOthers";
import { QrCode } from "../components/QrCode";
import { Alert, Badge, Card, Field, Loading, Page, useAction, useApi } from "../components/ui";

/** Password, two-step sign-in and (for directors) the school's sign-in rule. */
export default function Account() {
  const { me } = useAuth();
  const { data, error, reload } = useApi("/auth/security");
  if (!data) return <Loading error={error} />;
  const forced = data.required_for_me && data.signed_in_with !== "mfa";
  return (
    <Page title="My account" sub={`${me?.user.full_name} · ${me?.user.phone}`}>
      {forced && (
        <Alert tone="warn">
          {data.school_requires_mfa && !data.mfa_enabled
            ? "Your school requires two-step sign-in for your role. Turn it on below to continue using ElimuBora."
            : "Your school requires two-step sign-in. Sign out and sign in again with your authenticator code."}
        </Alert>
      )}
      <div className="grid g2" style={{ alignItems: "start" }}>
        {!data.phone_confirmed && <ConfirmPhone phone={me?.user.phone} reload={reload} />}
        {data.can_use_mfa && data.phone_confirmed && <TwoStep sec={data} reload={reload} />}
        {data.has_password && <ChangePassword />}
        <Card title="Your devices">
          <div className="stack">
            <p className="muted" style={{ margin: 0 }}>Lost a phone, or used a shared computer? This ends your session everywhere except here. Work saved offline on another device is kept there and sent when you sign in on it again.</p>
            <div><SignOutOthers /></div>
          </div>
        </Card>
        {me?.active.role === "director" && <SchoolRule sec={data} reload={reload} />}
      </div>
    </Page>
  );
}

/** Until the phone is proved, a password only opens the school it was made in. */
function ConfirmPhone({ phone, reload }: { phone?: string; reload: () => void }) {
  const { refresh } = useAuth();
  const { busy, run } = useAction();
  const [sent, setSent] = useState(false);
  const [code, setCode] = useState("");
  return (
    <Card title="Confirm your phone">
      <div className="stack">
        <p className="muted" style={{ margin: 0 }}>We will text a code to {phone}. Once it is confirmed, your password also opens your other schools and your parent account, and you can turn on two-step sign-in.</p>
        {sent && <Field label="Code from the SMS"><input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} /></Field>}
        <div className="row">
          {sent && <button className="btn primary" disabled={busy || code.length < 6} onClick={() => run(() => api("/auth/phone/confirm", { body: { code } }), "Phone confirmed").then((r) => { if (r) { reload(); refresh(); } })}>Confirm</button>}
          <button className={`btn ${sent ? "ghost" : "primary"}`} disabled={busy} onClick={() => run(async () => {
            const r = await api("/auth/phone/request", { method: "POST" });
            if (r.debug_code) setCode(r.debug_code);
            setSent(true);
          }, "Code sent")}>{sent ? "Send another code" : "Send the code"}</button>
        </div>
      </div>
    </Card>
  );
}

function TwoStep({ sec, reload }: { sec: Json; reload: () => void }) {
  const { refresh } = useAuth();
  const { busy, run } = useAction();
  const [password, setPassword] = useState("");
  const [setup, setSetup] = useState<Json | null>(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [off, setOff] = useState({ password: "", code: "" });

  if (codes)
    return (
      <Card title="Save your recovery codes">
        <div className="stack">
          <Alert tone="warn">Write these down or print them and keep them somewhere safe. Each one signs you in once if you lose your phone. They will not be shown again.</Alert>
          <div className="recovery-codes">{codes.map((c) => <code key={c}>{c}</code>)}</div>
          <div className="row">
            <button className="btn" onClick={() => window.print()}>Print</button>
            <button className="btn primary" onClick={() => { setCodes(null); reload(); }}>I have saved them</button>
          </div>
        </div>
      </Card>
    );

  if (sec.mfa_enabled)
    return (
      <Card title={<>Two-step sign-in <Badge tone="green">On</Badge></>}>
        <div className="stack">
          <p className="muted" style={{ margin: 0 }}>
            Signing in needs your password and a code from your authenticator app. {sec.recovery_codes_left} recovery code(s) left.
          </p>
          {sec.signed_in_with !== "mfa" && <Alert tone="info">This session started before two-step sign-in was on. Sign out and back in to use the new protection.</Alert>}
          <Field label="Code from your app (or a recovery code)">
            <input autoCapitalize="none" value={off.code} onChange={(e) => setOff({ ...off, code: e.target.value })} />
          </Field>
          <button className="btn" disabled={busy || off.code.length < 6} onClick={() => run(async () => setCodes((await api("/auth/mfa/recovery-codes", { body: { code: off.code } })).recovery_codes))}>New recovery codes</button>
          {!sec.required_for_me && (
            <details>
              <summary className="small">Turn off two-step sign-in</summary>
              <div className="stack" style={{ marginTop: 8 }}>
                <Field label="Your password"><input type="password" value={off.password} onChange={(e) => setOff({ ...off, password: e.target.value })} /></Field>
                <button className="btn danger" disabled={busy || !off.password || off.code.length < 6} onClick={() => run(() => api("/auth/mfa/disable", { body: off }), "Two-step sign-in is off").then((r) => r && reload())}>Turn off</button>
              </div>
            </details>
          )}
        </div>
      </Card>
    );

  return (
    <Card title={<>Two-step sign-in <Badge tone="amber">Off</Badge></>}>
      {!setup ? (
        <div className="stack">
          <p className="muted" style={{ margin: 0 }}>
            Protect fees, payroll and learner records: after your password, ElimuBora also asks for a code from an authenticator app on your phone (Google Authenticator, Microsoft Authenticator, Authy and others work).
          </p>
          <Field label="Confirm your password"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
          <button className="btn primary" disabled={busy || !password} onClick={() => run(async () => setSetup(await api("/auth/mfa/setup", { body: { password } })))}>Set up</button>
        </div>
      ) : (
        <div className="stack">
          <ol className="steps">
            <li>Open your authenticator app (Google Authenticator, Microsoft Authenticator or similar), add an account and scan this code:<div style={{ margin: "8px 0" }}><QrCode text={setup.otpauth_uri} label="QR code for your authenticator app" /></div>On this phone you can <a href={setup.otpauth_uri}>tap here to add it</a> instead.</li>
            <li>Or choose "enter a setup key" and type this key (time-based):<div className="secret">{setup.secret.match(/.{1,4}/g).join(" ")}</div></li>
            <li>Enter the 6-digit code the app shows.</li>
          </ol>
          <Field label="6-digit code">
            <input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} style={{ fontSize: 20, letterSpacing: 6 }} />
          </Field>
          <div className="row">
            <button className="btn primary" disabled={busy || code.length !== 6} onClick={() => run(async () => {
              const r = await api("/auth/mfa/enable", { body: { code } });
              session.set(r.token); // this session is now a two-step one
              await refresh();
              setCodes(r.recovery_codes);
            }, "Two-step sign-in is on")}>Turn on</button>
            <button className="btn ghost" onClick={() => setSetup(null)}>Cancel</button>
          </div>
        </div>
      )}
    </Card>
  );
}

function ChangePassword() {
  const { busy, run } = useAction();
  const blank = { current_password: "", new_password: "", confirm: "" };
  const [f, setF] = useState(blank);
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <Card title="Change password">
      <form className="form" onSubmit={(e) => {
        e.preventDefault();
        run(async () => {
          if (f.new_password !== f.confirm) throw new Error("The two new passwords do not match");
          const r = await api("/auth/password/change", { body: { current_password: f.current_password, new_password: f.new_password } });
          session.set(r.token);
          return true;
        }, "Password changed. Other devices were signed out.").then((r) => r !== undefined && setF(blank));
      }}>
        <Field label="Current password"><input type="password" autoComplete="current-password" value={f.current_password} onChange={set("current_password")} required /></Field>
        <Field label="New password" hint="At least 8 characters, not a common password"><input type="password" autoComplete="new-password" value={f.new_password} onChange={set("new_password")} required minLength={8} /></Field>
        <Field label="Type it again"><input type="password" autoComplete="new-password" value={f.confirm} onChange={set("confirm")} required /></Field>
        <button className="btn primary" style={{ alignSelf: "flex-start" }} disabled={busy}>Change password</button>
      </form>
    </Card>
  );
}

function SchoolRule({ sec, reload }: { sec: Json; reload: () => void }) {
  const { busy, run } = useAction();
  const on = sec.school_requires_mfa;
  return (
    <Card title="School rule">
      <div className="stack">
        <p className="muted" style={{ margin: 0 }}>
          Require two-step sign-in for directors, principals and bursars: the people who can move money and change fees. They will be asked to set it up the next time they open ElimuBora.
        </p>
        {!on && sec.signed_in_with !== "mfa" && <Alert tone="info">Turn on two-step sign-in for your own account first, and sign in with it.</Alert>}
        <button className={`btn ${on ? "" : "primary"}`} style={{ alignSelf: "flex-start" }} disabled={busy || (!on && sec.signed_in_with !== "mfa")}
          onClick={() => run(() => api("/auth/school-security", { body: { require_mfa: !on } }), on ? "Two-step sign-in is now optional" : "Two-step sign-in is now required").then((r) => r && reload())}>
          {on ? "Make it optional" : "Require two-step sign-in"}
        </button>
      </div>
    </Card>
  );
}
