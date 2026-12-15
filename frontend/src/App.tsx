import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api, outbox } from "./api";
import { ACADEMIC, can, FINANCE, useAuth } from "./auth";
import { Loading } from "./components/ui";
import Account from "./pages/Account";
import Arrears from "./pages/Arrears";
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
import Group from "./pages/Group";
import Insights from "./pages/Insights";
import LearnerApp from "./pages/LearnerApp";
import Lms from "./pages/Lms";
import Platform from "./pages/Platform";
import Kemis from "./pages/Kemis";
import LearnerDetail from "./pages/LearnerDetail";
import Learners from "./pages/Learners";
import Library from "./pages/Library";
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
import Transport from "./pages/Transport";

const OPS = ["director", "principal", "deputy", "bursar", "staff"];

type NavItem = { to: string; label: string; roles?: string[]; badge?: number };

function useOnline() {
  const [online, setOnline] = useState(navigator.onLine);
  const [queued, setQueued] = useState(outbox.list().length);
  useEffect(() => {
    const up = () => {
      setOnline(true);
      outbox.flush();
    };
    const down = () => setOnline(false);
    const q = () => setQueued(outbox.list().length);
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
  return { online, queued };
}

function Shell() {
  const { me, signOut } = useAuth();
  const [open, setOpen] = useState(false);
  const [unmatched, setUnmatched] = useState(0);
  const loc = useLocation();
  const { online, queued } = useOnline();
  useEffect(() => setOpen(false), [loc.pathname]);
  useEffect(() => {
    const locked = !!me?.security?.mfa_required && me.security.signed_in_with !== "mfa";
    if (can(me, ...FINANCE) && !locked) api("/finance/unmatched").then((r) => setUnmatched(r.length)).catch(() => undefined);
  }, [me, loc.pathname]);
  if (!me) return null;
  const groups: [string, NavItem[]][] = [
    ["", [{ to: "/", label: "Dashboard" }]],
    ["People", [
      { to: "/learners", label: "Learners" },
      { to: "/staff", label: "Staff & leave", roles: [...FINANCE, "deputy"] },
      { to: "/me", label: "My HR" },
      { to: "/account", label: "My account & security" },
    ]],
    ["Money in", [
      { to: "/payments", label: "Payments", roles: FINANCE, badge: unmatched },
      { to: "/fees", label: "Fees & invoices", roles: FINANCE },
      { to: "/arrears", label: "Arrears", roles: FINANCE },
      { to: "/capitation", label: "Capitation & cash flow", roles: [...FINANCE, "deputy"] },
    ]],
    ["Money out & books", [
      { to: "/expenses", label: "Expenses & vouchers", roles: FINANCE },
      { to: "/payroll", label: "Payroll", roles: FINANCE },
      { to: "/bank", label: "Bank reconciliation", roles: FINANCE },
      { to: "/books", label: "Ledgers", roles: FINANCE },
      { to: "/reports", label: "Reports & term close", roles: FINANCE },
    ]],
    ["Academics", [
      { to: "/attendance", label: "Attendance" },
      { to: "/assessment", label: "CBE assessment" },
      { to: "/exams", label: "Exams & analysis" },
      { to: "/report-cards", label: "Report cards", roles: [...ACADEMIC, "deputy"] },
      { to: "/learning", label: "Homework & quizzes" },
    ]],
    ["Insights", [
      { to: "/insights", label: "Ask, warnings & trends" },
      { to: "/group", label: "Group & branches", roles: ["director"] },
    ]],
    ["Operations", [
      { to: "/transport", label: "Transport" },
      { to: "/boarding", label: "Boarding" },
      { to: "/library", label: "Library" },
      { to: "/stores", label: "Stores", roles: OPS },
      { to: "/pocket-money", label: "Pocket money", roles: OPS },
    ]],
    ["School", [
      { to: "/messages", label: "Messages" },
      { to: "/kemis", label: "KEMIS register" },
      { to: "/setup", label: "School setup" },
      { to: "/audit", label: "Audit log", roles: FINANCE },
    ]],
  ];
  // the school requires two-step sign-in for this role and this session did not use it: only the account page works
  const locked = !!me.security?.mfa_required && me.security.signed_in_with !== "mfa";
  const others = me.memberships.filter((m) => m.membership_id !== me.active.membership_id);
  return (
    <div className="shell">
      <aside className={`side ${open ? "open" : ""}`}>
        <div className="brand"><img src="/icon.svg" alt="" /> ElimuBora</div>
        <nav className="nav">
          {groups.map(([g, items]) => {
            const visible = items.filter((i) => (!i.roles || i.roles.includes(me.active.role)) && (!locked || i.to === "/account"));
            if (!visible.length) return null;
            return (
              <div key={g}>
                {g && <div className="nav-group">{g}</div>}
                {visible.map((i) => (
                  <NavLink key={i.to} to={i.to} end={i.to === "/"}>
                    {i.label}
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
            <div>
              <strong>{me.school.name}</strong>
              <div className="muted small">{me.user.full_name} · {me.active.role}</div>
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
            <button className="btn sm" onClick={signOut}>Sign out</button>
          </div>
        </header>
        {(!online || queued > 0) && (
          <div className="offline-bar">
            {!online ? "You are offline. Attendance and marks are saved on this device and will sync when you reconnect." : ""}
            {queued > 0 && ` ${queued} item(s) waiting to sync.`}
            {online && queued > 0 && <button className="btn sm" style={{ marginLeft: 8 }} onClick={() => outbox.flush()}>Sync now</button>}
          </div>
        )}
        <main className="content">
          {locked ? (
            <Routes>
              <Route path="/account" element={<Account />} />
              <Route path="*" element={<Navigate to="/account" />} />
            </Routes>
          ) : (
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/account" element={<Account />} />
            <Route path="/learners" element={<Learners />} />
            <Route path="/learners/:id" element={<LearnerDetail />} />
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
            <Route path="/reports" element={<Reports />} />
            <Route path="/transport" element={<Transport />} />
            <Route path="/boarding" element={<Boarding />} />
            <Route path="/library" element={<Library />} />
            <Route path="/stores" element={<Stores />} />
            <Route path="/pocket-money" element={<PocketMoney />} />
            <Route path="/learning" element={<Lms />} />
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

export default function App() {
  const { me, loading } = useAuth();
  if (loading) return <Loading />;
  return (
    <Routes>
      <Route path="/platform/*" element={<Platform />} />
      <Route path="/login" element={me ? <Navigate to="/" /> : <Login />} />
      <Route path="/*" element={!me ? <Navigate to="/login" /> : me.active.role === "learner" ? <LearnerApp /> : me.active.role === "parent" ? <ParentApp /> : <Shell />} />
    </Routes>
  );
}


