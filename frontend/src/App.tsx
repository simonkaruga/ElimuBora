import { useEffect, useRef, useState } from "react";
import { Link, Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api, outbox } from "./api";
import { applyBrand } from "./brand";
import { useInstall } from "./install";
import { ACADEMIC, can, duty, FINANCE, has, useAuth } from "./auth";
import { Loading } from "./components/ui";
import { Upgrade } from "./components/Upgrade";
import Account from "./pages/Account";
import Admissions from "./pages/Admissions";
import Apply from "./pages/Apply";
import SchoolSite from "./pages/SchoolSite";
import Arrears from "./pages/Arrears";
import Assets from "./pages/Assets";
import Senior from "./pages/Senior";
import Welfare from "./pages/Welfare";
import Assessment from "./pages/Assessment";
import Attendance from "./pages/Attendance";
import Audit from "./pages/Audit";
import BankRec from "./pages/BankRec";
import Boarding from "./pages/Boarding";
import Books from "./pages/Books";
import Capitation from "./pages/Capitation";
import Dashboard from "./pages/Dashboard";
import Exams from "./pages/Exams";
import Expenses from "./pages/Expenses";
import Fees from "./pages/Fees";
import Gate from "./pages/Gate";
import Group from "./pages/Group";
import Insights from "./pages/Insights";
import LearnerApp from "./pages/LearnerApp";
import Lms from "./pages/Lms";
import Platform from "./pages/Platform";
import { Privacy, Terms } from "./pages/Legal";
import Kemis from "./pages/Kemis";
import LearnerDetail from "./pages/LearnerDetail";
import Learners from "./pages/Learners";
import Library from "./pages/Library";
import { GuideList, GuidePage } from "./pages/Guides";
import Landing from "./pages/Landing";
import Login from "./pages/Login";
import Messages from "./pages/Messages";
import MyHR from "./pages/MyHR";
import ParentApp from "./pages/Parent";
import Payments from "./pages/Payments";
import Payroll from "./pages/Payroll";
import PocketMoney from "./pages/PocketMoney";
import Receipt from "./pages/Receipt";
import ReportCards from "./pages/ReportCards";
import Reports from "./pages/Reports";
import Setup from "./pages/Setup";
import Staff from "./pages/Staff";
import Stores from "./pages/Stores";
import Timetable from "./pages/Timetable";
import Transport from "./pages/Transport";

const OPS = ["director", "principal", "deputy", "bursar", "staff"];

type NavItem = { to: string; label: string; feature?: string; roles?: string[]; duty?: string; badge?: number };

function useOnline() {
  const [online, setOnline] = useState(navigator.onLine);
  const [queued, setQueued] = useState(outbox.list().length - outbox.refused().length);
  const [refused, setRefused] = useState(outbox.refused());
  useEffect(() => {
    const up = () => {
      setOnline(true);
      outbox.flush();
    };
    const down = () => setOnline(false);
    const q = () => { const no = outbox.refused(); setRefused(no); setQueued(outbox.list().length - no.length); };
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    window.addEventListener("eb-outbox", q);
    if (navigator.onLine) outbox.flush();
    return () => {
      window.removeEventListener("online", up);
      window.removeEventListener("offline", down);
      window.removeEventListener("eb-outbox", q);
    };
  }, []);
  return { online, queued, refused };
}

function Shell() {
  const { me, signOut } = useAuth();
  const [open, setOpen] = useState(false);
  const [jump, setJump] = useState("");
  const jumpRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) && !t.isContentEditable) { e.preventDefault(); jumpRef.current?.focus(); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  const [unmatched, setUnmatched] = useState(0);
  const loc = useLocation();
  const { online, queued, refused } = useOnline();
  const install = useInstall();
  useEffect(() => setOpen(false), [loc.pathname]);
  useEffect(() => {
    const locked = !!me?.security?.mfa_required && me.security.signed_in_with !== "mfa";
    if (can(me, ...FINANCE) && has(me, "fees") && !locked) api("/finance/unmatched").then((r) => setUnmatched(r.length)).catch(() => undefined);
  }, [me, loc.pathname]);
  // "remind me next week" for the two-step sign-in note below (kept per person, on this device)
  const [mfaLater, setMfaLater] = useState(() => Number(localStorage.getItem(`eb_mfa_later_${me?.user.id}`) || 0) > Date.now());
  if (!me) return null;
  const groups: [string, NavItem[]][] = [
    ["", [{ to: "/", label: "Dashboard" }]],
    ["People", [
      { to: "/learners", label: "Learners" },
      { to: "/admissions", label: "Admissions", roles: [...FINANCE, "deputy", "staff"] },
      { to: "/welfare", label: "Welfare & gate" },
      { to: "/staff", feature: "hr", label: "Staff & leave", roles: [...FINANCE, "deputy"] },
      { to: "/me", feature: "hr", label: "My HR" },
      { to: "/account", label: "My account & security" },
    ]],
    ["Money in", [
      { to: "/payments", feature: "fees", label: "Payments", roles: FINANCE, badge: unmatched },
      { to: "/fees", feature: "fees", label: "Fees & invoices", roles: FINANCE },
      { to: "/arrears", feature: "fees", label: "Arrears", roles: FINANCE },
      { to: "/capitation", feature: "compliance", label: "Capitation & cash flow", roles: [...FINANCE, "deputy"] },
    ]],
    ["Money out & books", [
      { to: "/expenses", feature: "accounting", label: "Expenses & vouchers", roles: FINANCE },
      { to: "/payroll", feature: "hr", label: "Payroll", roles: FINANCE },
      { to: "/bank", feature: "accounting", label: "Bank reconciliation", roles: FINANCE },
      { to: "/assets", feature: "accounting", label: "Fixed assets", roles: [...FINANCE, "deputy"] },
      { to: "/books", feature: "fees", label: "Ledgers", roles: FINANCE },
      { to: "/reports", feature: "accounting", label: "Reports & term close", roles: FINANCE },
    ]],
    ["Academics", [
      { to: "/attendance", label: "Attendance" },
      { to: "/assessment", label: "CBE assessment", roles: ACADEMIC },
      { to: "/exams", label: "Exams & analysis", roles: ACADEMIC },
      { to: "/senior", label: "Pathways & subjects", roles: ACADEMIC },
      { to: "/report-cards", label: "Report cards", roles: ACADEMIC, duty: "office" },
      { to: "/learning", feature: "learning", label: "Homework & quizzes", roles: ACADEMIC },
      { to: "/timetable", feature: "timetable", label: "Timetable" },
    ]],
    ["Insights", [
      { to: "/insights", feature: "insights", label: "Ask, warnings & trends", roles: [...ACADEMIC, "bursar"] },
      { to: "/group", feature: "branches", label: "Group & branches", roles: ["director"] },
    ]],
    ["Operations", [
      { to: "/gate", feature: "operations", label: "Gate & scanners" },
      { to: "/transport", feature: "operations", label: "Transport" },
      { to: "/boarding", feature: "operations", label: "Boarding" },
      { to: "/library", feature: "operations", label: "Library" },
      { to: "/stores", feature: "operations", label: "Stores", roles: OPS },
      { to: "/pocket-money", feature: "operations", label: "Pocket money", roles: OPS },
    ]],
    ["School", [
      { to: "/messages", label: "Messages" },
      { to: "/kemis", feature: "compliance", label: "KEMIS register", roles: ["director", "principal", "deputy"], duty: "office" },
      { to: "/setup", label: "School setup" },
      { to: "/audit", label: "Audit log", roles: FINANCE },
    ]],
  ];
  // the school requires two-step sign-in for this role and this session did not use it: only the account page works
  const locked = !!me.security?.mfa_required && me.security.signed_in_with !== "mfa";
  const billing = me.billing;
  const money = can(me, ...FINANCE);
  // trial and overdue notes are for the people who pay; read-only concerns every staff member
  const notice = billing?.message && (billing.read_only || (money && (billing.status === "past_due" || (billing.trial_days_left ?? 99) <= 10))) ? billing.message : null;
  const under = (to: string) => loc.pathname === to || loc.pathname.startsWith(`${to}/`);
  const here = loc.pathname.startsWith("/receipts/") ? "fees" : groups.flatMap(([, items]) => items).find((i) => i.to !== "/" && under(i.to))?.feature;
  const others = me.memberships.filter((m) => m.membership_id !== me.active.membership_id);
  // the people who move money: a stolen password alone should not be enough. A reminder until they turn it on
  // (or put it off for a week); a school can also make it compulsory under My account.
  const laterKey = `eb_mfa_later_${me.user.id}`;
  const askMfa = can(me, ...FINANCE) && !me.support && !locked && !me.security?.mfa_enabled && !mfaLater && !under("/account");

  // long unpaid: staff other than the director are shut out until the school pays (the director can still pay)
  if (billing?.staff_blocked && me.active.role !== "director" && !me.support) {
    return (
      <main className="paused" role="alert">
        <img src="/brand/mark-128.png" alt="" width={64} height={64} />
        <h1>{me.school.name} is paused</h1>
        <p>{billing.message}</p>
        <p className="muted">Ask your director to pay ElimuBora. Your account works again as soon as it is paid; nothing in the school's records is lost.</p>
        <div className="row" style={{ justifyContent: "center" }}>
          {others.length > 0 && others.map((m) => (
            <button key={m.membership_id} className="btn" onClick={async () => {
              const r = await api(`/auth/use/${m.membership_id}`, { method: "POST" });
              localStorage.setItem("eb_token", r.token);
              location.href = "/";
            }}>Open {m.school}</button>))}
          <button className="btn primary" onClick={signOut}>Sign out</button>
        </div>
      </main>
    );
  }

  return (
    <div className="shell">
      <aside className={`side ${open ? "open" : ""}`}>
        <div className="brand"><img src="/brand/mark-64.png" alt="" /> ElimuBora</div>
        <input ref={jumpRef} className="nav-jump" placeholder="Jump to…  ( / )" aria-label="Find a page" value={jump} onChange={(e) => setJump(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Escape") setJump(""); if (e.key === "Enter") { const a = document.querySelector<HTMLAnchorElement>(".nav a"); if (a) { a.click(); setJump(""); a.blur(); } } }} />
        <nav className="nav">
          {groups.map(([g, items]) => {
            const visible = items.filter((i) => (!i.roles || i.roles.includes(me.active.role) || (!!i.duty && duty(me, i.duty))) && (!locked || i.to === "/account") && (has(me, i.feature) || money)
              && (!jump.trim() || `${g} ${i.label}`.toLowerCase().includes(jump.trim().toLowerCase())));
            if (!visible.length) return null;
            return (
              <div key={g}>
                {g && <div className="nav-group">{g}</div>}
                {visible.map((i) => (
                  <NavLink key={i.to} to={i.to} end={i.to === "/"}>
                    {i.label}
                    {!has(me, i.feature) && <span className="tag">upgrade</span>}
                    {!!i.badge && <span className="count">{i.badge}</span>}
                  </NavLink>
                ))}
              </div>
            );
          })}
        </nav>
      </aside>
      <div className="main">
        <header className="topbar">
          <div className="row">
            <button className="btn sm menu-btn" onClick={() => setOpen(!open)} aria-label="Menu">☰</button>
            <div className="who">
              {me.school.logo && <img className="school-logo" src={me.school.logo} alt="" />}
              <span className="avatar" aria-hidden="true">{me.user.full_name.split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase()}</span>
              <div>
                <strong>{me.school.name}</strong>
                <div className="muted small">{me.user.full_name}, <span className="role">{me.active.role}</span></div>
              </div>
            </div>
          </div>
          <div className="row">
            {others.length > 0 && (
              <select style={{ width: "auto" }} value="" onChange={async (e) => {
                const r = await api(`/auth/use/${e.target.value}`, { method: "POST" });
                localStorage.setItem("eb_token", r.token);
                location.href = "/";
              }}>
                <option value="">Switch school…</option>
                {others.map((m) => <option key={m.membership_id} value={m.membership_id}>{m.school} ({m.role})</option>)}
              </select>
            )}
            {install && <button className="btn sm" onClick={install} title="Opens in its own window and starts without internet">Install app</button>}
            <button className="btn sm" onClick={signOut}>Sign out</button>
          </div>
        </header>
        {(!online || queued > 0) && (
          <div className="offline-bar">
            {!online ? "You are offline. Pages show what was last loaded on this device. Attendance, marks, bus check-ins and gate scans are saved here and sync when you reconnect." : ""}
            {queued > 0 && ` ${queued} item(s) waiting to sync.`}
            {online && queued > 0 && <button className="btn sm" style={{ marginLeft: 8 }} onClick={() => outbox.flush()}>Sync now</button>}
          </div>
        )}
        {refused.length > 0 && (
          <div className="offline-bar" role="alert">
            <strong>Not saved:</strong> the school's records did not accept {refused.length === 1 ? "something" : `${refused.length} things`} you saved offline.
            {refused.map((x) => (
              <div key={x.id}>{x.label}: {x.refused}
                <button className="btn sm" style={{ marginLeft: 8 }} onClick={() => outbox.retry(x.id)}>Try again</button>
                <button className="btn sm ghost" onClick={() => confirm(`Delete “${x.label}” from this device? What was entered is lost.`) && outbox.drop(x.id)}>Delete</button>
              </div>))}
          </div>
        )}
        {notice && !loc.search.includes("tab=subscription") && (
          <div className={`billing-bar ${billing?.read_only ? "stop" : billing?.status === "past_due" ? "warn" : ""}`}>
            <span>{notice}</span>
            {money && <Link className={billing?.read_only || billing?.status === "past_due" ? "btn sm primary" : undefined} to="/setup?tab=subscription">
              {billing?.read_only || billing?.status === "past_due" ? "Pay now" : "Plan & billing"}</Link>}
          </div>
        )}
        {askMfa && (
          <div className="billing-bar warn">
            <span>Protect the school's money: turn on two-step sign-in, so a stolen or guessed password is not enough to get into your account.</span>
            <Link className="btn sm primary" to="/account">Turn it on</Link>
            <button className="btn sm ghost" onClick={() => { localStorage.setItem(laterKey, String(Date.now() + 7 * 86400000)); setMfaLater(true); }}>Remind me next week</button>
          </div>
        )}
        {me.support && <SupportBanner until={me.support.ends_at} reason={me.support.reason} />}
        <main className="content">
          {locked ? (
            <Routes>
              <Route path="/account" element={<Account />} />
              <Route path="*" element={<Navigate to="/account" />} />
            </Routes>
          ) : here && !has(me, here) ? <Upgrade feature={here} /> : (
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/account" element={<Account />} />
            <Route path="/learners" element={<Learners />} />
            <Route path="/learners/:id" element={<LearnerDetail />} />
            <Route path="/admissions" element={<Admissions />} />
            <Route path="/senior" element={<Senior />} />
            <Route path="/welfare" element={<Welfare />} />
            <Route path="/payments" element={<Payments />} />
            <Route path="/receipts/:id" element={<Receipt />} />
            <Route path="/fees" element={<Fees />} />
            <Route path="/arrears" element={<Arrears />} />
            <Route path="/books" element={<Books />} />
            <Route path="/capitation" element={<Capitation />} />
            <Route path="/attendance" element={<Attendance />} />
            <Route path="/assessment" element={<Assessment />} />
            <Route path="/exams" element={<Exams />} />
            <Route path="/report-cards" element={<ReportCards />} />
            <Route path="/messages" element={<Messages />} />
            <Route path="/kemis" element={<Kemis />} />
            <Route path="/setup" element={<Setup />} />
            <Route path="/audit" element={<Audit />} />
            <Route path="/staff" element={<Staff />} />
            <Route path="/me" element={<MyHR />} />
            <Route path="/payroll" element={<Payroll />} />
            <Route path="/expenses" element={<Expenses />} />
            <Route path="/bank" element={<BankRec />} />
            <Route path="/assets" element={<Assets />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/gate" element={<Gate />} />
            <Route path="/transport" element={<Transport />} />
            <Route path="/boarding" element={<Boarding />} />
            <Route path="/library" element={<Library />} />
            <Route path="/stores" element={<Stores />} />
            <Route path="/pocket-money" element={<PocketMoney />} />
            <Route path="/learning" element={<Lms />} />
            <Route path="/timetable" element={<Timetable />} />
            <Route path="/insights" element={<Insights />} />
            <Route path="/group" element={<Group />} />
            <Route path="*" element={<Navigate to="/" />} />
          </Routes>
          )}
        </main>
      </div>
    </div>
  );
}

/** Shown on every page of an Avinaya support view, so nobody mistakes it for the school's own session. */
function SupportBanner({ until, reason }: { until: string; reason: string }) {
  const { signOut } = useAuth();
  const t = new Date(until).toLocaleTimeString("en-KE", { hour: "2-digit", minute: "2-digit" });
  return (
    <div className="support-banner" role="status">
      <span><strong>Avinaya support view</strong>: read-only until {t}. {reason}</span>
      <button className="btn sm" onClick={signOut}>End support view</button>
    </div>
  );
}

export default function App() {
  const { me, loading } = useAuth();
  const colour = me?.school?.brand_colour;
  useEffect(() => applyBrand(colour), [colour]);
  if (loading) return <Loading />;
  return (
    <Routes>
      <Route path="/platform/*" element={<Platform />} />
      <Route path="/apply/:slug" element={<Apply />} />
      <Route path="/s/:slug" element={<SchoolSite />} />
      <Route path="/guides" element={<GuideList />} />
      <Route path="/guides/:slug" element={<GuidePage />} />
      <Route path="/privacy" element={<Privacy />} />
      <Route path="/terms" element={<Terms />} />
      <Route path="/login" element={me ? <Navigate to="/" /> : <Login />} />
      <Route path="/" element={!me ? <Landing /> : me.active.role === "learner" ? <LearnerApp /> : me.active.role === "parent" ? <ParentApp /> : <Shell />} />
      <Route path="/*" element={!me ? <Navigate to="/login" /> : me.active.role === "learner" ? <LearnerApp /> : me.active.role === "parent" ? <ParentApp /> : <Shell />} />
    </Routes>
  );
}


