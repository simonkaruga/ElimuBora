import { Link, useParams } from "react-router-dom";
import { Alert, Loading, Status, useApi } from "../components/ui";
import { dateTime, kes, label } from "../format";
import { Json } from "../api";
import { useAuth } from "../auth";

export default function Receipt() {
  const { id } = useParams();
  const { me } = useAuth();
  const { data: p, error } = useApi(`/finance/payments/${id}`);
  if (!p) return <Loading error={error} />;
  return (
    <div className="stack">
      <div className="toolbar no-print">
        <button className="btn primary" onClick={() => window.print()}>Print receipt</button>
        {p.learner_id && <Link className="btn" to={`/learners/${p.learner_id}`}>Open learner</Link>}
        <Link className="btn" to="/payments">All payments</Link>
      </div>
      {p.status === "voided" && <Alert tone="error">This receipt was voided: {p.void_reason}</Alert>}
      {p.status === "unmatched" && <Alert tone="warn">Not yet matched to a learner. <Link to="/payments?tab=unmatched">Match it</Link></Alert>}
      <div className="card card-pad receipt">
        <div style={{ textAlign: "center" }}>
          {me?.school.logo && <img className="doc-logo" src={me.school.logo} alt="" />}
          <strong style={{ fontSize: 15 }}>{p.school.name}</strong>
          {p.school.address && <div>{p.school.address}</div>}
          {p.school.phone && <div>Tel {p.school.phone}</div>}
          <hr />
          <strong>{p.kind === "refund" ? "REFUND VOUCHER" : "OFFICIAL RECEIPT"}</strong>
          <div>{p.receipt_no}</div>
        </div>
        <hr />
        <div>Date: {dateTime(p.received_at)}</div>
        {p.learner && <div>Learner: {p.learner}</div>}
        {p.admission_no && <div>Adm No: {p.admission_no} {p.grade && `· ${p.grade}`}</div>}
        <div>Paid by: {p.payer_name || "—"}</div>
        <div>Mode: {label(p.method)} {p.reference && `(${p.reference})`}</div>
        {p.in_kind_description && <div>Items: {p.in_kind_description}</div>}
        <hr />
        {p.allocations.map((a: Json) => <div key={a.vote_head} className="spread"><span>{a.vote_head}</span><span>{kes(a.amount_cents)}</span></div>)}
        {p.allocations.length === 0 && p.learner && <div className="muted">Held as credit</div>}
        <hr />
        <div className="spread"><strong>AMOUNT</strong><strong>{kes(Math.abs(p.amount_cents))}</strong></div>
        {p.balance_after_cents !== undefined && <div className="spread"><span>Balance now</span><span>{p.balance_after_cents < 0 ? `${kes(-p.balance_after_cents)} CR` : kes(p.balance_after_cents)}</span></div>}
        <hr />
        <div style={{ textAlign: "center" }} className="no-print"><Status s={p.status} /></div>
        <div style={{ textAlign: "center" }}>Thank you{p.school.paybill && <> · Paybill {p.school.paybill}</>}</div>
      </div>
    </div>
  );
}
