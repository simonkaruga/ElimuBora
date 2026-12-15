import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, Json } from "../api";
import { Alert, Card, Empty, Loading, Page, Status, Tabs, useAction, useApi } from "../components/ui";
import { date, kes, toCents } from "../format";
import { useLookups } from "../lookups";

export default function Fees() {
  const lk = useLookups();
  const [termId, setTermId] = useState<number | null>(null);
  const [tab, setTab] = useState<"structures" | "invoices">("structures");
  useEffect(() => {
    if (lk && !termId && lk.currentTerm) setTermId(lk.currentTerm.id);
  }, [lk, termId]);
  if (!lk) return <Loading />;
  return (
    <Page title="Fees & invoices" sub="Fee structures per grade and term, split by vote head"
      actions={<select value={termId || ""} onChange={(e) => setTermId(Number(e.target.value))}>{lk.terms.map((t) => <option key={t.id} value={t.id}>{t.label}{t.is_current ? " (current)" : ""}</option>)}</select>}>
      <Tabs value={tab} onChange={setTab} tabs={[["structures", "Fee structures"], ["invoices", "Invoices"]]} />
      {termId && tab === "structures" && <Structures termId={termId} />}
      {termId && tab === "invoices" && <Invoices termId={termId} />}
    </Page>
  );
}

function Structures({ termId }: { termId: number }) {
  const lk = useLookups()!;
  const { data, reload } = useApi(`/setup/fee-structures?term_id=${termId}`);
  const [edit, setEdit] = useState<Record<string, Record<number, string>>>({});
  const { busy, run } = useAction();
  const [genResult, setGenResult] = useState<Json | null>(null);
  if (!data) return <Loading />;
  const byGrade: Record<number, Json> = Object.fromEntries(data.map((s: Json) => [s.grade_id, s]));
  const value = (gid: number, vh: number): string => {
    if (edit[gid]?.[vh] !== undefined) return edit[gid][vh];
    const cents = byGrade[gid]?.items.find((i: Json) => i.vote_head_id === vh)?.amount_cents ?? 0;
    return cents ? String(cents / 100) : "";
  };
  const dirty = Object.keys(edit).length > 0;
  const saveAll = () => run(async () => {
    for (const gid of Object.keys(edit)) {
      const items = lk.voteHeads.map((v) => ({ vote_head_id: v.id, amount_cents: toCents(value(Number(gid), v.id) || 0) })).filter((i) => i.amount_cents > 0);
      await api("/setup/fee-structures", { method: "PUT", body: { term_id: termId, grade_id: Number(gid), items } });
    }
    setEdit({});
    reload();
  }, "Fee structures saved");
  const other = lk.terms.filter((t) => t.id !== termId);
  return (
    <div className="stack">
      <Card title="Amounts per learner (KES)" pad={false} actions={<>
        {other.length > 0 && data.length === 0 && (
          <select defaultValue="" onChange={(e) => e.target.value && run(() => api("/setup/fee-structures/copy", { body: { from_term_id: Number(e.target.value), to_term_id: termId } }), (r: Json) => `Copied ${r.copied} structures`).then(reload)}>
            <option value="">Copy from term…</option>{other.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
          </select>
        )}
        <button className="btn primary sm" disabled={!dirty || busy} onClick={saveAll}>Save changes</button>
      </>}>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Vote head</th>{lk.grades.map((g) => <th key={g.id} className="num">{g.name}</th>)}</tr></thead>
            <tbody>
              {lk.voteHeads.map((v) => (
                <tr key={v.id}>
                  <td>{v.name}{v.is_optional && <span className="muted small"> (optional)</span>}</td>
                  {lk.grades.map((g) => (
                    <td key={g.id} className="num">
                      <input className="score-input" style={{ width: 90 }} inputMode="decimal" value={value(g.id, v.id)}
                        onChange={(e) => setEdit({ ...edit, [g.id]: { ...(edit[g.id] || {}), [v.id]: e.target.value } })} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
            <tfoot><tr><td>Total (compulsory)</td>{lk.grades.map((g) => (
              <td key={g.id} className="num">{kes(lk.voteHeads.filter((v) => !v.is_optional).reduce((s, v) => s + toCents(value(g.id, v.id) || 0), 0))}</td>
            ))}</tr></tfoot>
          </table>
        </div>
      </Card>
      <Card title="Bill the term">
        <div className="stack">
          <p className="muted" style={{ margin: 0 }}>Creates one invoice per active learner from the structures above, including their optional services and discounts. Safe to run again: learners already billed this term are skipped, so run it after admitting late joiners.</p>
          <button className="btn primary" style={{ alignSelf: "flex-start" }} disabled={busy || dirty} onClick={() => run(async () => setGenResult(await api("/finance/invoices/generate", { body: { term_id: termId } })))}>Generate invoices</button>
          {dirty && <span className="muted small">Save your changes first.</span>}
          {genResult && <Alert tone="ok">{genResult.created} invoices created. {genResult.skipped_already_billed} already billed. {genResult.skipped_no_fee_structure > 0 && `${genResult.skipped_no_fee_structure} learners are in grades with no fee structure.`}</Alert>}
        </div>
      </Card>
    </div>
  );
}

function Invoices({ termId }: { termId: number }) {
  const { data, error } = useApi(`/finance/invoices?term_id=${termId}&limit=300`);
  if (!data) return <Loading error={error} />;
  return (
    <Card pad={false} title={`${data.total} invoices`}>
      {data.items.length === 0 ? <Empty>No invoices for this term yet.</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Number</th><th>Learner</th><th>Issued</th><th>Due</th><th>Status</th><th className="num">Total</th></tr></thead>
          <tbody>{data.items.map((i: Json) => (
            <tr key={i.id}><td>{i.number}</td><td><Link to={`/learners/${i.learner_id}`}>{i.learner}</Link> <span className="muted small">{i.admission_no}</span></td>
              <td>{date(i.issued_on)}</td><td>{date(i.due_on)}</td><td><Status s={i.status} /></td><td className="num">{kes(i.total_cents)}</td></tr>
          ))}</tbody>
        </table></div>
      )}
    </Card>
  );
}
