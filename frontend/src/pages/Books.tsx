import { useState } from "react";
import { Json } from "../api";
import { Card, Loading, Page, Tabs, useApi } from "../components/ui";
import { date, kes } from "../format";

export default function Books() {
  const [tab, setTab] = useState<"tb" | "ledger" | "collections">("collections");
  return (
    <Page title="Books" sub="Double-entry: every invoice, receipt, void and refund posts automatically">
      <Tabs value={tab} onChange={setTab} tabs={[["collections", "Collections by vote head"], ["tb", "Trial balance"], ["ledger", "Cashbook & ledgers"]]} />
      {tab === "tb" && <TrialBalance />}
      {tab === "ledger" && <Ledger />}
      {tab === "collections" && <Collections />}
    </Page>
  );
}

function TrialBalance() {
  const [asOf, setAsOf] = useState("");
  const { data } = useApi(`/finance/books/trial-balance${asOf ? `?as_of=${asOf}` : ""}`);
  if (!data) return <Loading />;
  const balanced = data.total_debit_cents === data.total_credit_cents;
  return (
    <Card pad={false} title={<>Trial balance as at {date(data.as_of)} {balanced ? <span className="badge green">balanced</span> : <span className="badge red">out of balance</span>}</>}
      actions={<><input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /><button className="btn sm" onClick={() => window.print()}>Print</button></>}>
      <table>
        <thead><tr><th>Code</th><th>Account</th><th>Type</th><th className="num">Debit</th><th className="num">Credit</th></tr></thead>
        <tbody>{data.rows.map((r: Json) => (
          <tr key={r.code}><td>{r.code}</td><td>{r.name}</td><td className="muted">{r.type}</td><td className="num">{r.debit_cents ? kes(r.debit_cents) : ""}</td><td className="num">{r.credit_cents ? kes(r.credit_cents) : ""}</td></tr>
        ))}</tbody>
        <tfoot><tr><td colSpan={3}>Total</td><td className="num">{kes(data.total_debit_cents)}</td><td className="num">{kes(data.total_credit_cents)}</td></tr></tfoot>
      </table>
    </Card>
  );
}

function Ledger() {
  const { data: accounts } = useApi("/finance/books/accounts");
  const [code, setCode] = useState("1010");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const q = new URLSearchParams();
  if (from) q.set("date_from", from);
  if (to) q.set("date_to", to);
  const { data } = useApi(`/finance/books/ledger/${code}?${q}`);
  return (
    <Card pad={false} title={data ? `${data.account.code} ${data.account.name}` : "Ledger"} actions={<>
      <select value={code} onChange={(e) => setCode(e.target.value)}>{accounts?.map((a: Json) => <option key={a.code} value={a.code}>{a.code} {a.name}</option>)}</select>
      <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /><input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
    </>}>
      {!data ? <Loading /> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Date</th><th>Memo</th><th className="num">Debit</th><th className="num">Credit</th><th className="num">Balance</th></tr></thead>
          <tbody>
            <tr><td colSpan={4} className="muted">Opening balance</td><td className="num">{kes(data.opening_cents)}</td></tr>
            {data.lines.map((l: Json, i: number) => (
              <tr key={i}><td>{date(l.date)}</td><td>{l.memo}</td><td className="num">{l.debit_cents ? kes(l.debit_cents) : ""}</td><td className="num">{l.credit_cents ? kes(l.credit_cents) : ""}</td><td className="num">{kes(l.balance_cents)}</td></tr>
            ))}
          </tbody>
          <tfoot><tr><td colSpan={4}>Closing balance</td><td className="num">{kes(data.closing_cents)}</td></tr></tfoot>
        </table></div>
      )}
    </Card>
  );
}

function Collections() {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const q = new URLSearchParams();
  if (from) q.set("date_from", from);
  if (to) q.set("date_to", to);
  const { data } = useApi(`/finance/reports/collections?${q}`);
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <div className="toolbar"><input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /><span className="muted">to</span><input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></div>
      <div className="grid g3">
        <Card title={`Collected ${date(data.from)} – ${date(data.to)}`}><div style={{ fontSize: 24, fontWeight: 650 }}>{kes(data.total_cents)}</div></Card>
        <Card title="M-Pesa auto-matched"><div style={{ fontSize: 24, fontWeight: 650 }}>{data.mpesa_auto_match_rate === null ? "—" : `${data.mpesa_auto_match_rate}%`}</div><div className="muted small">Pilot target: 90%</div></Card>
        <Card title="Waiting in exceptions queue"><div style={{ fontSize: 24, fontWeight: 650 }}>{kes(data.unmatched_cents)}</div></Card>
      </div>
      <div className="grid g2">
        <Card title="By vote head" pad={false}><table><tbody>{data.by_vote_head.map((v: Json) => <tr key={v.vote_head}><td>{v.vote_head}</td><td className="num">{kes(v.amount_cents)}</td></tr>)}</tbody></table></Card>
        <Card title="By channel" pad={false}><table><tbody>{Object.entries(data.by_method).map(([k, v]) => <tr key={k}><td>{k}</td><td className="num">{kes(v as number)}</td></tr>)}</tbody></table></Card>
      </div>
    </div>
  );
}
