import { FormEvent, InputHTMLAttributes, ReactNode, useState } from "react";
import { api, ApiError, Json } from "../api";
import { useAuth } from "../auth";
import { Alert, Field } from "../components/ui";

type Role = "parent" | "learner" | "staff";
type Mode = Role | "signup" | "reset" | null;

const ROLES: { id: Role; name: string; needs: string }[] = [
  { id: "parent", name: "Parent or guardian", needs: "Your phone number. We text you a code." },
  { id: "learner", name: "Learner", needs: "School code, admission number and PIN." },
  { id: "staff", name: "School staff", needs: "Phone or email and your password." },
];
const HELP = "0797 033 513";

function firstMode(): Mode {
  if (new URLSearchParams(location.search).get("mode") === "signup") return "signup";
  const last = localStorage.getItem("eb_role");
  return last === "parent" || last === "learner" || last === "staff" ? last : null;
}

export default function Login() {
  const { signIn } = useAuth();
  const [mode, setModeRaw] = useState<Mode>(firstMode);
  const [err, setErr] = useState<string | null>(null);
  const [bye, setBye] = useState(() => !!sessionStorage.getItem("eb_bye"));
  const [busy, setBusy] = useState(false);
  const [pick, setPick] = useState<Json | null>(null);
  const [mfaToken, setMfaToken] = useState<string | null>(null);

  const setMode = (m: Mode) => {
    setErr(null);
    if (m === "parent" || m === "learner" || m === "staff") localStorage.setItem("eb_role", m); // straight to it next time
    setModeRaw(m);
  };

  const wrap = (fn: () => Promise<void>) => async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    setBye(false);
    sessionStorage.removeItem("eb_bye"); // not on load: the page can load twice on the way here
    setBusy(true);
    try {
      await fn();
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const finish = async (res: Json) => {
    if (res.mfa_required) setMfaToken(res.mfa_token);
    else if (!(await signIn(res))) setPick(res);
  };

  const back = (to: Mode, label = "Change") => (
    <button type="button" className="signin-back" onClick={() => setMode(to)}>‹ {label}</button>
  );

  let body: ReactNode;
  if (pick) body = <PickSchool res={pick} onPicked={signIn} />;
  else if (mfaToken) body = (
    <>
      {err && <Alert tone="error">{err}</Alert>}
      <MfaStep token={mfaToken} wrap={wrap} finish={finish} busy={busy} cancel={() => { setMfaToken(null); setErr(null); }} />
    </>
  );
  else if (mode === null) body = (
    <>
      <div>
        <h1 className="signin-title">Karibu.</h1>
        <p className="signin-lead">Who's signing in?</p>
      </div>
      <div className="role-list">
        {ROLES.map((r) => (
          <button key={r.id} type="button" className="role" onClick={() => setMode(r.id)}>
            <span><strong>{r.name}</strong><span>{r.needs}</span></span>
            <span className="role-go" aria-hidden>›</span>
          </button>
        ))}
      </div>
      <p className="signin-new">Opening a new school on ElimuBora? <button type="button" className="linkish" onClick={() => setMode("signup")}>Create a school account</button></p>
    </>
  );
  else body = (
    <>
      {mode === "reset" ? back("staff", "Back to sign in") : mode === "signup" ? back(null, "Back") : back(null)}
      {err && <Alert tone="error">{err}</Alert>}
      {mode === "parent" && <ParentLogin wrap={wrap} finish={finish} busy={busy} />}
      {mode === "learner" && <LearnerLogin wrap={wrap} finish={finish} busy={busy} />}
      {mode === "staff" && <StaffLogin wrap={wrap} finish={finish} busy={busy} forgot={() => setMode("reset")} />}
      {mode === "reset" && <ResetPassword wrap={wrap} busy={busy} done={() => setMode("staff")} />}
      {mode === "signup" && <Signup wrap={wrap} finish={finish} busy={busy} />}
    </>
  );

  return (
    <div className="signin">
      <div className="signin-photo">
        <picture>
          <source media="(max-width: 900px)" srcSet="/landing/class-writing-960.jpg" />
          <img src="/landing/class-writing-1920.jpg" alt="Pupils writing in a Kenyan classroom" />
        </picture>
        <a href="/" className="signin-brand"><img src="/icon.svg" alt="" width={30} height={30} /> ElimuBora</a>
      </div>
      <main className="signin-panel">
        <a href="/" className="signin-home">‹ Home</a>
        <div className="signin-box">
          {bye && <Alert tone="info">Your session has ended. Sign in again to continue.</Alert>}
          {body}
        </div>
        <footer className="signin-foot">
          <span>Need help? Call or WhatsApp Avinaya on <a href="tel:+254797033513">{HELP}</a></span>
          <span><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/platform">Partner portal</a></span>
        </footer>
      </main>
    </div>
  );
}

// A password box with a Show button: on a phone keyboard it is easy to mistype a password you cannot see.
function Secret(props: InputHTMLAttributes<HTMLInputElement>) {
  const [shown, setShown] = useState(false);
  return (
    <span className="pw-box">
      <input {...props} type={shown ? "text" : "password"} />
      <button type="button" onClick={() => setShown(!shown)} aria-pressed={shown}
        aria-label={shown ? "Hide password" : "Show password"}>{shown ? "Hide" : "Show"}</button>
    </span>
  );
}

type P = { wrap: (fn: () => Promise<void>) => (e: FormEvent) => void; finish: (r: Json) => Promise<void>; busy: boolean };

function ParentLogin({ wrap, finish, busy }: P) {
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState<Json | null>(null);
  if (!sent)
    return (
      <form className="form" onSubmit={wrap(async () => setSent(await api("/auth/otp/request", { body: { phone } })))}>
        <h2>Sign in with your phone</h2>
        <Field label="Phone number registered with the school">
          <input inputMode="tel" autoComplete="tel" autoFocus placeholder="0712 345 678" value={phone} onChange={(e) => setPhone(e.target.value)} required />
        </Field>
        <button className="btn primary lg" disabled={busy}>Send me a code</button>
        <p className="muted small">We send a 6-digit code by SMS{" "}(and WhatsApp where available). No password needed.</p>
      </form>
    );
  return (
    <form className="form" onSubmit={wrap(async () => finish(await api("/auth/otp/verify", { body: { phone, code } })))}>
      <h2>Enter the code</h2>
      <p className="muted" style={{ margin: 0 }}>Sent to {phone} by {sent.channels.join(" and ")}.</p>
      {sent.debug_code && <Alert tone="info">Demo mode: your code is <strong>{sent.debug_code}</strong></Alert>}
      <Field label="6-digit code">
        <input inputMode="numeric" autoComplete="one-time-code" autoFocus maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} required style={{ fontSize: 20, letterSpacing: 6 }} />
      </Field>
      <button className="btn primary lg" disabled={busy}>Sign in</button>
      <button type="button" className="btn ghost" onClick={() => setSent(null)}>Use a different number / resend</button>
    </form>
  );
}

function LearnerLogin({ wrap, finish, busy }: P) {
  const [f, setF] = useState({ school_code: localStorage.getItem("eb_school_code") || "", admission_no: "", pin: "" });
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <form className="form" onSubmit={wrap(async () => { localStorage.setItem("eb_school_code", f.school_code); await finish(await api("/auth/learner-login", { body: f })); })}>
      <h2>Learner sign in</h2>
      <Field label="School code" hint="On the slip from your teacher"><input autoCapitalize="none" value={f.school_code} onChange={set("school_code")} required /></Field>
      <Field label="Admission number"><input autoFocus={!!f.school_code} value={f.admission_no} onChange={set("admission_no")} required /></Field>
      <Field label="PIN"><input inputMode="numeric" type="password" maxLength={6} value={f.pin} onChange={set("pin")} required style={{ letterSpacing: 6 }} /></Field>
      <button className="btn primary lg" disabled={busy}>Sign in</button>
    </form>
  );
}

function StaffLogin({ wrap, finish, busy, forgot }: P & { forgot: () => void }) {
  const [identifier, setId] = useState("");
  const [password, setPw] = useState("");
  return (
    <form className="form" onSubmit={wrap(async () => finish(await api("/auth/login", { body: { identifier, password } })))}>
      <h2>Staff sign in</h2>
      <Field label="Phone or email"><input autoFocus autoComplete="username" value={identifier} onChange={(e) => setId(e.target.value)} required /></Field>
      <Field label="Password"><Secret autoComplete="current-password" value={password} onChange={(e) => setPw(e.target.value)} required /></Field>
      <button className="btn primary lg" disabled={busy}>Sign in</button>
      <button type="button" className="btn ghost" onClick={forgot}>Forgot password?</button>
    </form>
  );
}

function Signup({ wrap, finish, busy }: P) {
  const [f, setF] = useState({ school_name: "", kind: "private", full_name: "", phone: "", email: "", password: "", county: "", agent_code: new URLSearchParams(location.search).get("agent") || "" });
  const [levels, setLevels] = useState<string[]>(["pre_primary", "primary", "junior"]);
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const toggle = (l: string) => setLevels(levels.includes(l) ? levels.filter((x) => x !== l) : [...levels, l]);
  return (
    <form className="form" onSubmit={wrap(async () => finish(await api("/auth/signup", { body: { ...f, email: f.email || null, agent_code: f.agent_code || null, levels } })))}>
      <h2>Create a school account</h2>
      <p className="muted" style={{ margin: "-6px 0 0" }}>Free to start, with no setup fee. You become the school's director on ElimuBora.</p>
      <Field label="School name"><input autoComplete="organization" value={f.school_name} onChange={set("school_name")} required /></Field>
      <div className="form cols">
        <Field label="Type">
          <select value={f.kind} onChange={set("kind")}><option value="private">Private</option><option value="public">Public</option></select>
        </Field>
        <Field label="County"><input value={f.county} onChange={set("county")} /></Field>
      </div>
      <div>
        <div className="small" style={{ fontWeight: 550, color: "var(--ink-2)", marginBottom: 6 }}>Levels offered</div>
        <div className="row wrap">
          {[["pre_primary", "Pre-primary"], ["primary", "Primary"], ["junior", "Junior school"], ["senior", "Senior school"], ["legacy", "8-4-4 Forms"]].map(([k, l]) => (
            <label key={k} className="check"><input type="checkbox" checked={levels.includes(k)} onChange={() => toggle(k)} />{l}</label>
          ))}
        </div>
      </div>
      <Field label="Your name"><input autoComplete="name" value={f.full_name} onChange={set("full_name")} required /></Field>
      <div className="form cols">
        <Field label="Phone"><input inputMode="tel" autoComplete="tel" value={f.phone} onChange={set("phone")} required /></Field>
        <Field label="Email (optional)"><input type="email" autoComplete="email" value={f.email} onChange={set("email")} /></Field>
      </div>
      <Field label="Password" hint="At least 8 characters"><Secret autoComplete="new-password" value={f.password} onChange={set("password")} required minLength={8} /></Field>
      <Field label="Agent code (optional)" hint="If an ElimuBora agent helped you"><input value={f.agent_code} onChange={set("agent_code")} /></Field>
      <p className="muted small" style={{ margin: 0 }}>By creating a school you agree to the <a href="/terms" target="_blank" rel="noopener">terms of service</a> and the <a href="/privacy" target="_blank" rel="noopener">privacy policy</a>.</p>
      <button className="btn primary lg" disabled={busy}>Create school account</button>
    </form>
  );
}

function PickSchool({ res, onPicked }: { res: Json; onPicked: (r: Json) => Promise<boolean> }) {
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="stack">
      <h2>Choose a school</h2>
      {err && <Alert tone="error">{err}</Alert>}
      {res.memberships.map((m: Json) => (
        <button key={m.membership_id} className="btn lg" style={{ justifyContent: "space-between" }} onClick={async () => {
          try {
            await onPicked(await api(`/auth/use/${m.membership_id}`, { method: "POST", token: res.pick_token }));
          } catch (e) {
            setErr((e as Error).message);
          }
        }}>
          <span>{m.school}</span><span className="badge">{m.role}</span>
        </button>
      ))}
    </div>
  );
}

function MfaStep({ token, wrap, finish, busy, cancel }: Omit<P, "busy"> & { token: string; busy: boolean; cancel: () => void }) {
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  return (
    <form className="form" onSubmit={wrap(async () => finish(await api("/auth/mfa/verify", { body: { mfa_token: token, code } })))}>
      <h2>Two-step sign-in</h2>
      <p className="muted" style={{ margin: 0 }}>
        {recovery ? "Enter one of the recovery codes you saved when you turned on two-step sign-in. Each works once." : "Open your authenticator app and enter the 6-digit code for ElimuBora."}
      </p>
      <Field label={recovery ? "Recovery code" : "6-digit code"}>
        {recovery
          ? <input key="r" autoFocus autoCapitalize="none" value={code} onChange={(e) => setCode(e.target.value)} required minLength={6} />
          : <input key="c" inputMode="numeric" autoComplete="one-time-code" autoFocus maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} required style={{ fontSize: 20, letterSpacing: 6 }} />}
      </Field>
      <button className="btn primary lg" disabled={busy}>Verify</button>
      <button type="button" className="btn ghost" onClick={() => { setRecovery(!recovery); setCode(""); }}>{recovery ? "Use the authenticator app" : "Lost your phone? Use a recovery code"}</button>
      <button type="button" className="btn ghost" onClick={cancel}>Back</button>
    </form>
  );
}

function ResetPassword({ wrap, busy, done }: { wrap: P["wrap"]; busy: boolean; done: () => void }) {
  const [phone, setPhone] = useState("");
  const [sent, setSent] = useState<Json | null>(null);
  const [f, setF] = useState({ code: "", new_password: "", confirm: "", mfa_code: "" });
  const [ok, setOk] = useState(false);
  const [needMfa, setNeedMfa] = useState(false);
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  if (ok)
    return (
      <div className="stack">
        <h2>Password changed</h2>
        <Alert tone="ok">You can now sign in with your new password.</Alert>
        <button className="btn primary lg" onClick={done}>Back to sign in</button>
      </div>
    );
  if (!sent)
    return (
      <form className="form" onSubmit={wrap(async () => setSent(await api("/auth/password/reset/request", { body: { phone } })))}>
        <h2>Reset your password</h2>
        <Field label="Your phone number" hint="We send a reset code by SMS if the number has a staff account">
          <input inputMode="tel" autoComplete="tel" autoFocus placeholder="0712 345 678" value={phone} onChange={(e) => setPhone(e.target.value)} required />
        </Field>
        <button className="btn primary lg" disabled={busy}>Send reset code</button>
        <button type="button" className="btn ghost" onClick={done}>Back to sign in</button>
      </form>
    );
  return (
    <form className="form" onSubmit={wrap(async () => {
      if (f.new_password !== f.confirm) throw new Error("The two passwords do not match");
      try {
        await api("/auth/password/reset", { body: { phone, code: f.code, new_password: f.new_password, mfa_code: f.mfa_code || null } });
      } catch (e) {
        if (e instanceof ApiError && e.status === 403) setNeedMfa(true);
        throw e;
      }
      setOk(true);
    })}>
      <h2>Choose a new password</h2>
      <p className="muted" style={{ margin: 0 }}>If {phone} has an account, a code is on its way by SMS.</p>
      {sent.debug_code && <Alert tone="info">Demo mode: your code is <strong>{sent.debug_code}</strong></Alert>}
      <Field label="Code from the SMS"><input inputMode="numeric" autoComplete="one-time-code" autoFocus maxLength={6} value={f.code} onChange={set("code")} required /></Field>
      <Field label="New password" hint="At least 8 characters, not a common password"><Secret autoComplete="new-password" value={f.new_password} onChange={set("new_password")} required minLength={8} /></Field>
      <Field label="Type it again"><input type="password" autoComplete="new-password" value={f.confirm} onChange={set("confirm")} required /></Field>
      {needMfa && (
        <Field label="Code from your authenticator app" hint="Two-step sign-in is on for this account. A recovery code also works.">
          <input autoCapitalize="none" autoFocus value={f.mfa_code} onChange={set("mfa_code")} required />
        </Field>
      )}
      <button className="btn primary lg" disabled={busy}>Set new password</button>
      <button type="button" className="btn ghost" onClick={() => setSent(null)}>Use a different number / resend</button>
    </form>
  );
}
