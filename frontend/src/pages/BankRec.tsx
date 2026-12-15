import { useState } from "react";
import { api, Json } from "../api";
import { Alert, Card, Empty, Loading, Page, Stat, useAction, useApi } from "../components/ui";
import { date, kes } from "../format";

export default function BankRec() {
  const [code, setCode] = useState("1020");
  const [asOf, setAsOf] = useState("");
  const { data, reload } = useApi(`/accounting/bank/reconciliation?account_code=${code}${asOf ? `&as_of=${asOf}` : ""}`);
  const { data: accounts } = useApi("/accounting/accounts");
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<Json | null>(null);
  const [post, setPost] = useState<Record<number, string>>({});
  const [match, setMatch] = useState<Record<number, string>>({});
  const { busy, run } = useAction();
  const upload = () => {
    const form = new FormData();
    form.append("file", file!);
    form.append("account_code", code);
    run(() => api("/accounting/bank/import", { form }), (r) => `${r.added} line(s) added, ${r.auto_matched} matched automatically`).then((r) => { if (r) { setResult(r); setFile(null); reload(); } });
  };
  const others = (accounts || []).filter((a: Json) => !["1020", "1010"].includes(a.code));
  return (
    <Page title="Bank reconciliation" sub="Import the bank or M-Pesa statement; matching entries pair up automatically"
      actions={<><select value={code} onChange={(e) => setCode(e.target.value)}><option value="1020">Bank account</option><option value="1010">M-Pesa paybill</option></select><input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></>}>
      <Card title="Import a statement">
        <div className="row wrap">
          <input type="file" accept=".csv,.xlsx" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          <button className="btn primary" disabled={busy || !file} onClick={upload}>Import</button>
        </div>
        <div className="muted small" style={{ marginTop: 6 }}>CSV or Excel with a date, a description and either an amount column or money in / money out columns. Letterhead rows at the top are skipped. Importing the same statement twice does not duplicate lines.</div>
        {result?.errors?.length > 0 && <Alert tone="warn">{result.errors.map((e: Json) => `Row ${e.row}: ${e.error}`).join(" · ")}</Alert>}
      </Card>
      {!data ? <Loading /> : (
        <>
          <div className="grid g4">
            <Stat k="Balance per statement" v={kes(data.statement_balance_cents)} s={`${data.statement_lines} lines to ${date(data.as_of)}`} />
            <Stat k="Balance per books" v={kes(data.book_balance_cents)} />
            <Stat k="Not yet on the statement" v={kes(data.uncleared_total_cents)} s={`${data.uncleared_book_items.length} book entries`} />
            <Stat k="Difference" v={kes(data.difference_cents)} tone={data.reconciled ? "good" : "warn"} s={data.reconciled ? "reconciled" : `${data.unmatched_statement_lines.length} statement lines to sort out`} />
          </div>
          <Card pad={false} title="On the statement but not matched to the books">
            {data.unmatched_statement_lines.length === 0 ? <Empty>Nothing to sort out.</Empty> : (
              <div className="table-wrap"><table>
                <thead><tr><th>Date</th><th>Description</th><th className="num">Amount</th><th>Match to a book entry</th><th>…or post it as</th><th></th></tr></thead>
                <tbody>{data.unmatched_statement_lines.map((s: Json) => {
                  const cands = data.uncleared_book_items.filter((u: Json) => u.amount_cents === s.amount_cents);
                  return (
                    <tr key={s.id}><td>{date(s.txn_date)}</td><td>{s.description}<div className="muted small">{s.reference}</div></td><td className={`num ${s.amount_cents < 0 ? "owe" : ""}`}>{kes(s.amount_cents)}</td>
                      <td>{cands.length === 0 ? <span className="muted small">no entry with this amount</span> : (
                        <div className="row"><select value={match[s.id] || ""} onChange={(e) => setMatch({ ...match, [s.id]: e.target.value })}><option value="">Choose…</option>{cands.map((c: Json) => <option key={c.journal_line_id} value={c.journal_line_id}>{date(c.date)} {c.memo}</option>)}</select>
                          <button className="btn sm" disabled={!match[s.id]} onClick={() => run(() => api(`/accounting/bank/lines/${s.id}/match`, { body: { journal_line_id: Number(match[s.id]) } }), "Matched").then(reload)}>Match</button></div>)}</td>
                      <td><div className="row"><select value={post[s.id] || ""} onChange={(e) => setPost({ ...post, [s.id]: e.target.value })}><option value="">Account…</option>{others.map((a: Json) => <option key={a.code} value={a.code}>{a.code} {a.name}</option>)}</select>
                        <button className="btn sm" disabled={!post[s.id]} onClick={() => run(() => api(`/accounting/bank/lines/${s.id}/post`, { body: { account_code: post[s.id] } }), "Posted and matched").then(reload)}>Post</button></div></td>
                      <td><button className="btn sm ghost" onClick={() => run(() => api(`/accounting/bank/lines/${s.id}/ignore`, { method: "POST" })).then(reload)}>Ignore</button></td></tr>
                  );
                })}</tbody>
              </table></div>
            )}
          </Card>
          <Card pad={false} title="In the books but not yet on the statement (uncleared)">
            {data.uncleared_book_items.length === 0 ? <Empty>None.</Empty> : (
              <div className="table-wrap"><table><thead><tr><th>Date</th><th>Entry</th><th className="num">Amount</th></tr></thead>
                <tbody>{data.uncleared_book_items.map((u: Json) => <tr key={u.journal_line_id}><td>{date(u.date)}</td><td>{u.memo}</td><td className="num">{kes(u.amount_cents)}</td></tr>)}</tbody></table></div>
            )}
          </Card>
          <Alert tone="info">Statement balance = book balance + items only on the statement − items not yet on the statement. When nothing is left in the first table and the difference is zero, the account is reconciled.</Alert>
        </>
      )}
    </Page>
  );
}
