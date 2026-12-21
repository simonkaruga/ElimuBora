import { useEffect, useState } from "react";
import { api, Json } from "../api";
import { useAuth } from "../auth";
import { Alert, Card, Loading, Meter, Page, Stat, Tabs, useAction, useApi } from "../components/ui";
import { date, kes } from "../format";
import { useLookups } from "../lookups";

type Tab = "close" | "income" | "balance" | "votes";

export default function Reports() {
  const [tab, setTab] = useState<Tab>("close");
  const lk = useLookups();
  const [termId, setTermId] = useState<number | null>(null);
  useEffect(() => { if (lk?.currentTerm && !termId) setTermId(lk.currentTerm.id); }, [lk, termId]);
  return (
    <Page title="Financial reports" sub="Income statement, balance sheet, vote heads against budget, and closing the term"
      actions={<select value={termId ?? ""} onChange={(e) => setTermId(Number(e.target.value))}>{lk?.terms.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}</select>}>
      <Tabs value={tab} onChange={setTab} tabs={[["close", "Term close"], ["income", "Income statement"], ["balance", "Balance sheet"], ["votes", "Vote heads & budget"]]} />
      {termId && tab === "close" && <TermClose termId={termId} />}
      {termId && tab === "income" && <IncomeStatement termId={termId} />}
      {tab === "balance" && <BalanceSheet />}
      {termId && tab === "votes" && <VoteHeads termId={termId} />}
    </Page>
  );
}

function Statement({ title, rows, totalLabel, totalCents }: { title: string; rows: Json[]; totalLabel: string; totalCents: number }) {
  return (
    <>
      <tr><th colSpan={2} style={{ paddingTop: 14 }}>{title}</th></tr>
      {rows.map((r) => <tr key={r.code + r.name}><td style={{ paddingLeft: 18 }}><span className="muted">{r.code}</span> {r.name}</td><td className="num">{kes(r.amount_cents)}</td></tr>)}
      <tr style={{ fontWeight: 650 }}><td>{totalLabel}</td><td className="num">{kes(totalCents)}</td></tr>
    </>
  );
}

export function IncomeStatementTable({ d }: { d: Json }) {
  return (
    <table>
      <tbody>
        <Statement title="Income" rows={d.income} totalLabel="Total income" totalCents={d.total_income_cents} />
        <Statement title="Expenditure" rows={d.expenses} totalLabel="Total expenditure" totalCents={d.total_expenses_cents} />
      </tbody>
      <tfoot><tr><td>{d.surplus_cents >= 0 ? "Surplus" : "Deficit"} for the period</td><td className="num">{kes(Math.abs(d.surplus_cents))}</td></tr></tfoot>
    </table>
  );
}

export function BalanceSheetTable({ d }: { d: Json }) {
  return (
    <table>
      <tbody>
        <Statement title="Assets" rows={d.assets} totalLabel="Total assets" totalCents={d.total_assets_cents} />
        <Statement title="Liabilities" rows={d.liabilities} totalLabel="Total liabilities" totalCents={d.total_liabilities_cents} />
        <Statement title="Fund" rows={d.equity} totalLabel="Total fund" totalCents={d.total_equity_cents} />
      </tbody>
      <tfoot><tr><td>Liabilities + fund</td><td className="num">{kes(d.total_liabilities_cents + d.total_equity_cents)}</td></tr></tfoot>
    </table>
  );
}

function IncomeStatement({ termId }: { termId: number }) {
  const { data } = useApi(`/accounting/reports/income-statement?term_id=${termId}`);
  if (!data) return <Loading />;
  return <Card title={`Income and expenditure · ${date(data.from)} – ${date(data.to)}`} actions={<button className="btn sm" onClick={() => window.print()}>Print</button>}><IncomeStatementTable d={data} /></Card>;
}

function BalanceSheet() {
  const [asOf, setAsOf] = useState("");
  const { data } = useApi(`/accounting/reports/balance-sheet${asOf ? `?as_of=${asOf}` : ""}`);
  if (!data) return <Loading />;
  return (
    <Card title={<>Balance sheet as at {date(data.as_of)} {data.balanced ? <span className="badge green">balances</span> : <span className="badge red">does not balance</span>}</>}
      actions={<><input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /><button className="btn sm" onClick={() => window.print()}>Print</button></>}>
      <BalanceSheetTable d={data} />
    </Card>
  );
}

function VoteHeads({ termId }: { termId: number }) {
  const { data, setData } = useApi(`/accounting/reports/vote-heads?term_id=${termId}`);
  const [edit, setEdit] = useState<Record<number, string> | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const save = () => run(() => api("/accounting/budgets", { method: "PUT", body: { term_id: termId, lines: Object.entries(edit!).map(([k, v]) => ({ vote_head_id: Number(k), amount_cents: Math.round(parseFloat(v || "0") * 100) })) } }), "Budget saved").then((r) => { if (r) { setData(r); setEdit(null); } });
  return (
    <Card pad={false} title={`${data.term.name} · ${date(data.term.start)} – ${date(data.term.end)}`}
      actions={edit ? <><button className="btn sm" onClick={() => setEdit(null)}>Cancel</button><button className="btn sm primary" disabled={busy} onClick={save}>Save budget</button></>
        : <><button className="btn sm" onClick={() => setEdit(Object.fromEntries(data.rows.filter((r: Json) => r.vote_head_id).map((r: Json) => [r.vote_head_id, r.budget_cents ? String(r.budget_cents / 100) : ""])))}>Set budget</button><button className="btn sm" onClick={() => window.print()}>Print</button></>}>
      <div className="table-wrap"><table>
        <thead><tr><th>Vote head</th><th className="num">Billed</th><th className="num">Collected</th><th className="num">Budget</th><th className="num">Spent</th><th className="num">Left</th><th style={{ width: 140 }}>Used</th></tr></thead>
        <tbody>{data.rows.map((r: Json) => (
          <tr key={r.code + r.name}><td>{r.name}</td><td className="num">{kes(r.billed_cents)}</td><td className="num">{kes(r.collected_cents)}</td>
            <td className="num">{edit && r.vote_head_id ? <input style={{ width: 110, textAlign: "right" }} value={edit[r.vote_head_id] ?? ""} onChange={(e) => setEdit({ ...edit, [r.vote_head_id]: e.target.value })} /> : r.budget_cents ? kes(r.budget_cents) : <span className="muted">—</span>}</td>
            <td className="num">{kes(r.spent_cents)}</td><td className={`num ${r.over_budget ? "owe" : ""}`}>{r.budget_cents ? kes(r.remaining_cents) : ""}</td>
            <td>{r.used_pct !== null && <><Meter pct={r.used_pct} tone={r.used_pct > 90 ? "amber" : undefined} /><span className={`small ${r.over_budget ? "owe" : "muted"}`}>{r.used_pct}%</span></>}</td></tr>
        ))}</tbody>
        <tfoot><tr><td>Total</td><td className="num">{kes(data.totals.billed_cents)}</td><td className="num">{kes(data.totals.collected_cents)}</td><td className="num">{kes(data.totals.budget_cents)}</td><td className="num">{kes(data.totals.spent_cents)}</td><td></td><td></td></tr></tfoot>
      </table></div>
    </Card>
  );
}

function TermClose({ termId }: { termId: number }) {
  const { me } = useAuth();
  const { data, reload } = useApi(`/accounting/term-close/${termId}`);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const isAdmin = ["director", "principal"].includes(me!.active.role);
  const close = (force: boolean) => run(() => api(`/accounting/term-close/${termId}`, { body: { force } }), "Books closed for the term").then(reload);
  return (
    <div className="stack">
      {data.closed ? <Alert tone="ok">The books are closed up to {date(data.books_closed_through)}. Nothing can be posted on or before that date. Corrections go into the next term.</Alert>
        : data.ready ? <Alert tone="ok">Everything checks out. Review the statements below, then close the term.</Alert>
          : <Alert tone="warn">Some items still need attention before the books can be closed.</Alert>}
      <div className="grid g4">
        <Stat k="Surplus / (deficit)" v={kes(data.income_statement.surplus_cents)} tone={data.income_statement.surplus_cents < 0 ? "bad" : "good"} />
        <Stat k="Fee arrears" v={kes(data.fee_arrears_cents)} tone="warn" />
        <Stat k="Owed to suppliers" v={kes(data.creditors.total_cents)} s={`${data.creditors.count} bills`} />
        <Stat k="Bank (books)" v={kes(data.reconciliations["1020"].book_balance_cents)} s={data.reconciliations["1020"].has_statement ? `statement ${kes(data.reconciliations["1020"].statement_balance_cents)}` : "no statement imported"} />
      </div>
      <Card title={`Closing checklist · ${data.term.name} (${date(data.term.start)} – ${date(data.term.end)})`}>
        <div className="stack tight">
          {data.checklist.map((c: Json) => (
            <div key={c.key} className="row"><span className={`badge ${c.ok ? "green" : "amber"}`}>{c.ok ? "✓" : "!"}</span> {c.label}{c.detail && <span className="muted small">· {c.detail}</span>}</div>
          ))}
        </div>
        {isAdmin && !data.closed && (
          <div className="row" style={{ marginTop: 14 }}>
            <button className="btn primary" disabled={busy || !data.ready} onClick={() => close(false)}>Close the term's books</button>
            {!data.ready && <button className="btn" disabled={busy} onClick={() => confirm("Close anyway? The open items will be noted in the audit log.") && close(true)}>Close anyway</button>}
          </div>
        )}
        {me!.active.role === "director" && data.closed && <button className="btn" style={{ marginTop: 14 }} disabled={busy} onClick={() => confirm("Reopen the books for this term?") && run(() => api(`/accounting/term-close/${termId}/reopen`, { method: "POST" }), "Reopened").then(reload)}>Reopen</button>}
      </Card>
      <div className="grid g2">
        <Card title="Income and expenditure"><IncomeStatementTable d={data.income_statement} /></Card>
        <Card title={`Balance sheet at ${date(data.term.end)}`}><BalanceSheetTable d={data.balance_sheet} /></Card>
      </div>
      <Card pad={false} title="Trial balance at term end" actions={<button className="btn sm" onClick={() => window.print()}>Print the pack</button>}>
        <table><thead><tr><th>Code</th><th>Account</th><th className="num">Debit</th><th className="num">Credit</th></tr></thead>
          <tbody>{data.trial_balance.map((r: Json) => <tr key={r.code}><td>{r.code}</td><td>{r.name}</td><td className="num">{r.debit_cents ? kes(r.debit_cents) : ""}</td><td className="num">{r.credit_cents ? kes(r.credit_cents) : ""}</td></tr>)}</tbody></table>
      </Card>
    </div>
  );
}
