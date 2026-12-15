import { Json } from "../api";
import { kes } from "../format";

const month = (d: string) => new Date(d).toLocaleDateString("en-KE", { month: "long", year: "numeric" });

export function PayslipView({ p }: { p: Json }) {
  const d = p.data;
  const Row = ({ k, v, b }: { k: string; v: number; b?: boolean }) => (
    <tr style={b ? { fontWeight: 650 } : undefined}><td>{k}</td><td className="num">{kes(v)}</td></tr>
  );
  return (
    <div className="receipt" style={{ maxWidth: 520 }}>
      <div style={{ textAlign: "center", marginBottom: 12 }}>
        <strong style={{ fontSize: 16 }}>{p.school?.name}</strong>
        {p.school?.address && <div className="muted small">{p.school.address}</div>}
        <div style={{ marginTop: 6, fontWeight: 600 }}>Payslip · {month(p.period)}</div>
        {p.status === "draft" && <div className="badge amber" style={{ marginTop: 4 }}>DRAFT, not approved</div>}
      </div>
      <table className="small">
        <tbody>
          <tr><td className="muted">Name</td><td>{p.staff}</td></tr>
          <tr><td className="muted">Staff no / title</td><td>{p.staff_no || "—"} · {p.job_title || "—"}</td></tr>
          <tr><td className="muted">KRA PIN</td><td>{p.kra_pin || "—"}</td></tr>
          {p.staff_detail && <tr><td className="muted">NSSF / SHIF</td><td>{p.staff_detail.nssf_no || "—"} / {p.staff_detail.shif_no || "—"}</td></tr>}
          {p.staff_detail && <tr><td className="muted">Paid to</td><td>{p.staff_detail.bank || p.staff_detail.mpesa || "Cash"}</td></tr>}
        </tbody>
      </table>
      <table style={{ marginTop: 10 }}>
        <thead><tr><th>Earnings</th><th className="num">KES</th></tr></thead>
        <tbody>
          <Row k="Basic salary" v={d.basic_cents} />
          {d.earnings.map((e: Json) => <Row key={e.name} k={`${e.name}${e.taxable ? "" : " (non-taxable)"}`} v={e.amount_cents} />)}
          <Row k="Gross pay" v={d.gross_cents} b />
        </tbody>
        <thead><tr><th>Deductions</th><th className="num"></th></tr></thead>
        <tbody>
          <Row k={`NSSF (Tier I ${kes(d.nssf_tier1_cents)}, Tier II ${kes(d.nssf_tier2_cents)})`} v={d.nssf_cents} />
          <Row k="SHIF" v={d.shif_cents} />
          <Row k="Housing levy" v={d.ahl_cents} />
          <tr className="muted small"><td>Taxable pay {kes(d.taxable_cents)} · tax {kes(d.tax_before_relief_cents)} less relief {kes(d.personal_relief_cents)}</td><td></td></tr>
          <Row k="PAYE" v={d.paye_cents} />
          {d.deductions.map((e: Json) => <Row key={e.name} k={e.name} v={e.amount_cents} />)}
          <Row k="Total deductions" v={d.gross_cents - d.net_cents} b />
        </tbody>
        <tfoot><tr><td>Net pay</td><td className="num">{kes(d.net_cents)}</td></tr></tfoot>
      </table>
      <div className="muted small" style={{ marginTop: 8 }}>Employer also paid NSSF {kes(d.employer_nssf_cents)} and housing levy {kes(d.employer_ahl_cents)} on your behalf.</div>
    </div>
  );
}

export { month };
