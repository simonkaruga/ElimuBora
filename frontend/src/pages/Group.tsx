import { useState } from "react";
import { api, Json } from "../api";
import { useAuth } from "../auth";
import { Card, Empty, Field, Loading, Page, Stat, useAction, useApi } from "../components/ui";
import { kes } from "../format";
import { useLookups } from "../lookups";

export default function Group() {
  const { me } = useAuth();
  const { data, error, reload } = useApi("/group/overview");
  const branches = useApi<Json[]>("/branches");
  const lk = useLookups();
  const [name, setName] = useState("");
  const [assign, setAssign] = useState({ branch: "", grade: "" });
  const { busy, run } = useAction();
  if (!data) return <Loading error={error} />;
  const open = async (mid: number) => {
    const r = await api(`/auth/use/${mid}`, { method: "POST" });
    localStorage.setItem("eb_token", r.token);
    location.href = "/";
  };
  const add = () => run(() => api("/branches", { body: { name } }), "Branch added").then((r) => { if (r) { setName(""); reload(); branches.reload(); } });
  const move = () => run(() => api(`/branches/${assign.branch}/assign`, { body: { grade_id: Number(assign.grade) } }), (r) => `${r.assigned} learners moved`).then((r) => { if (r) { reload(); branches.reload(); } });
  const t = data.totals;
  return (
    <Page title="Group overview" sub="All the schools you direct, and this school's branches, side by side">
      <div className="grid g4">
        <Stat k="Schools" v={data.schools.length} />
        <Stat k="Learners" v={t.learners.toLocaleString()} />
        <Stat k="Collected, last 30 days" v={kes(t.collected_30d_cents)} tone="good" />
        <Stat k="Outstanding fees" v={kes(t.outstanding_cents)} s={`${t.owing_learners} learners owe`} tone="warn" />
      </div>
      <Card pad={false} title="Schools">
        <table><thead><tr><th>School</th><th>Plan</th><th className="num">Learners</th><th className="num">Staff</th><th className="num">Collected 30d</th><th className="num">Outstanding</th><th className="num">Attendance</th><th></th></tr></thead>
          <tbody>{data.schools.map((s: Json) => (
            <tr key={s.tenant_id}>
              <td><strong>{s.name}</strong><div className="muted small">{s.county}</div></td>
              <td>{s.plan}</td><td className="num">{s.learners}</td><td className="num">{s.staff}</td>
              <td className="num">{kes(s.collected_30d_cents)}</td><td className="num owe">{kes(s.outstanding_cents)}</td>
              <td className="num">{s.attendance_30d === null ? "—" : `${s.attendance_30d}%`}</td>
              <td className="num">{s.tenant_id === me!.active.tenant_id ? <span className="muted small">this school</span> : <button className="btn sm" onClick={() => open(s.membership_id)}>Open</button>}</td>
            </tr>))}</tbody></table>
      </Card>
      <div className="grid g2">
        <Card pad={false} title={`Branches of ${me!.school.name}`}>
          {data.branches.length === 0 ? <Empty>No branches.</Empty> : (
            <table><thead><tr><th>Branch</th><th className="num">Learners</th><th className="num">Collected 30d</th><th className="num">Outstanding</th><th className="num">Attendance</th></tr></thead>
              <tbody>{data.branches.map((b: Json) => (
                <tr key={b.id ?? "none"}><td>{b.name}</td><td className="num">{b.learners}</td><td className="num">{kes(b.collected_30d_cents)}</td><td className="num owe">{kes(b.outstanding_cents)}</td><td className="num">{b.attendance_30d === null ? "—" : `${b.attendance_30d}%`}</td></tr>
              ))}</tbody></table>
          )}
        </Card>
        <Card title="Manage branches">
          <div className="form">
            <div className="row"><input placeholder="New branch name, e.g. Gilgil campus" value={name} onChange={(e) => setName(e.target.value)} /><button className="btn" disabled={busy || name.trim().length < 2} onClick={add}>Add</button></div>
            <div className="form cols">
              <Field label="Move a whole grade"><select value={assign.grade} onChange={(e) => setAssign({ ...assign, grade: e.target.value })}><option value="">Grade…</option>{lk?.grades.map((g) => <option key={g.id} value={g.id}>{g.name} ({g.learners})</option>)}</select></Field>
              <Field label="To branch"><select value={assign.branch} onChange={(e) => setAssign({ ...assign, branch: e.target.value })}><option value="">Branch…</option>{branches.data?.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></Field>
            </div>
            <button className="btn primary" disabled={busy || !assign.grade || !assign.branch} onClick={move}>Move learners</button>
            <p className="muted small">To add another school to this group, sign up the new school with the same phone number: it appears here automatically.</p>
          </div>
        </Card>
      </div>
    </Page>
  );
}
