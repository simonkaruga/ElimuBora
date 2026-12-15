import { useState } from "react";
import { api, Json } from "../api";
import { LearnerPicker } from "../components/PaymentForms";
import { Card, Empty, Field, Loading, Page, Stat, Tabs, useAction, useApi, useForm } from "../components/ui";
import { date, kes } from "../format";

export default function Library() {
  const [tab, setTab] = useState<"loans" | "books">("loans");
  return (
    <Page title="Library" sub="Catalogue, issuing and returns, overdue reminders and fines">
      <Tabs value={tab} onChange={setTab} tabs={[["loans", "Issue & return"], ["books", "Catalogue"]]} />
      {tab === "loans" ? <Loans /> : <Books />}
    </Page>
  );
}

function Loans() {
  const [status, setStatus] = useState("out");
  const { data, reload } = useApi(`/ops/loans?status=${status}`);
  const [q, setQ] = useState("");
  const { data: books } = useApi(q.length >= 2 ? `/ops/books?q=${encodeURIComponent(q)}` : null, [q]);
  const [book, setBook] = useState<Json | null>(null);
  const [l, setL] = useState<Json | null>(null);
  const [days, setDays] = useState("14");
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const overdue = data.filter((x: Json) => x.overdue);
  return (
    <div className="stack">
      <div className="grid g3">
        <Stat k={status === "out" ? "Books out" : "Shown"} v={data.length} />
        <Stat k="Overdue" v={overdue.length} tone={overdue.length ? "warn" : undefined} s={overdue.length ? `fines so far ${kes(overdue.reduce((s: number, x: Json) => s + x.fine_cents, 0))}` : undefined} />
      </div>
      <Card title="Issue a book">
        <div className="form">
          {book ? <div className="spread card" style={{ padding: "8px 12px" }}><span><strong>{book.title}</strong> <span className="muted">{book.author} · {book.available} available</span></span><button className="btn sm ghost" onClick={() => setBook(null)}>Change</button></div> : (
            <Field label="Book (title, author or ISBN)"><input value={q} onChange={(e) => setQ(e.target.value)} />
              {books && q.length >= 2 && <div className="stack tight" style={{ marginTop: 6 }}>{books.slice(0, 6).map((b: Json) => <button key={b.id} className="btn sm" style={{ justifyContent: "flex-start" }} disabled={b.available <= 0} onClick={() => { setBook(b); setQ(""); }}>{b.title} · {b.available}/{b.copies} available</button>)}</div>}
            </Field>
          )}
          <Field label="Borrower"><LearnerPicker value={l} onChange={setL} /></Field>
          <Field label="Days"><input value={days} onChange={(e) => setDays(e.target.value)} style={{ width: 90 }} /></Field>
          <button className="btn primary" disabled={busy || !book || !l} onClick={() => run(() => api("/ops/loans", { body: { book_id: book!.id, learner_id: l!.id, days: Number(days) || 14 } }), (r) => `Due back ${date(r.due_on)}`).then((r) => { if (r) { setBook(null); setL(null); reload(); } })}>Issue</button>
        </div>
      </Card>
      <Card pad={false} title="Loans" actions={<>
        <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="out">Out now</option><option value="overdue">Overdue</option><option value="all">All</option></select>
        <button className="btn sm" disabled={busy || !overdue.length} onClick={() => run(() => api("/ops/loans/remind-overdue", { method: "POST" }), (r) => `Reminded ${r.sent} parent(s)`)}>SMS overdue reminders</button></>}>
        {data.length === 0 ? <Empty>None.</Empty> : (
          <table><thead><tr><th>Book</th><th>Borrower</th><th>Issued</th><th>Due</th><th className="num">Fine</th><th></th></tr></thead>
            <tbody>{data.map((x: Json) => (
              <tr key={x.id}><td>{x.title}</td><td>{x.borrower}</td><td>{date(x.issued_on)}</td><td className={x.overdue ? "owe" : ""}>{date(x.due_on)}{x.overdue && ` (${x.days_late} days late)`}</td>
                <td className="num">{x.fine_cents ? kes(x.fine_cents) : ""}{x.fine_invoice_id && <div className="muted small">invoiced</div>}</td>
                <td className="row">{!x.returned_on ? <>
                  <button className="btn sm primary" onClick={() => run(() => api(`/ops/loans/${x.id}/return`, { body: { bill_fine: true } }), (r) => r.fine_cents ? `Returned. Fine of ${kes(r.fine_cents)} added to fees.` : "Returned").then(reload)}>Return</button>
                  {x.fine_cents > 0 && <button className="btn sm ghost" onClick={() => run(() => api(`/ops/loans/${x.id}/return`, { body: { waive: true } }), "Returned, fine waived").then(reload)}>Return, waive fine</button>}</> : <span className="muted small">returned {date(x.returned_on)}</span>}</td></tr>
            ))}</tbody></table>
        )}
      </Card>
    </div>
  );
}

function Books() {
  const [q, setQ] = useState("");
  const { data, reload } = useApi(`/ops/books${q ? `?q=${encodeURIComponent(q)}` : ""}`, [q]);
  const { f, bind, reset } = useForm({ title: "", author: "", isbn: "", category: "", copies: "1" });
  const { busy, run } = useAction();
  return (
    <div className="stack">
      <Card title="Add books">
        <div className="form cols">
          <Field label="Title"><input {...bind("title")} /></Field><Field label="Author"><input {...bind("author")} /></Field>
          <Field label="ISBN" hint="Same ISBN adds copies"><input {...bind("isbn")} /></Field><Field label="Category"><input {...bind("category")} placeholder="Set book, textbook…" /></Field>
          <Field label="Copies"><input {...bind("copies")} /></Field>
          <div style={{ alignSelf: "end" }}><button className="btn primary" disabled={busy || !f.title} onClick={() => run(() => api("/ops/books", { body: { ...f, copies: Number(f.copies) || 1, isbn: f.isbn || null } }), (r) => `${r.copies} cop${r.copies === 1 ? "y" : "ies"} in catalogue`).then(() => { reset(); reload(); })}>Add</button></div>
        </div>
      </Card>
      <Card pad={false} title="Catalogue" actions={<input placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />}>
        {!data ? <Loading /> : data.length === 0 ? <Empty>No books.</Empty> : (
          <table><thead><tr><th>Title</th><th>Author</th><th>Category</th><th>ISBN</th><th className="num">Copies</th><th className="num">Out</th><th className="num">Available</th></tr></thead>
            <tbody>{data.map((b: Json) => <tr key={b.id}><td><strong>{b.title}</strong></td><td>{b.author}</td><td>{b.category}</td><td className="muted">{b.isbn}</td><td className="num">{b.copies}</td><td className="num">{b.on_loan}</td><td className="num">{b.available}</td></tr>)}</tbody></table>
        )}
      </Card>
    </div>
  );
}
