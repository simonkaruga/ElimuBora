import { AuthImg, IdCards } from "../components/Documents";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, download, Json } from "../api";
import { can, useAuth } from "../auth";
import LearnerForm from "../components/LearnerForm";
import { Alert, Card, Empty, Field, Loading, Modal, Money, Page, Status, useAction, useApi } from "../components/ui";
import { useLookups } from "../lookups";

export default function Learners() {
  const { me } = useAuth();
  const nav = useNavigate();
  const lk = useLookups();
  const [q, setQ] = useState("");
  const [grade, setGrade] = useState("");
  const [status, setStatus] = useState("active");
  const [page, setPage] = useState(0);
  const [adding, setAdding] = useState(false);
  const [importing, setImporting] = useState(false);
  const [cards, setCards] = useState(false);
  const params = new URLSearchParams({ q, status, limit: "50", offset: String(page * 50) });
  if (grade) params.set("grade_id", grade);
  const { data, error, reload } = useApi(`/learners?${params}`);
  const canEdit = can(me, "director", "principal", "bursar", "deputy", "staff");
  if (cards) return <IdCards gradeId={grade} onClose={() => setCards(false)} />;
  return (
    <Page title="Learners" sub="Search by name, admission number, UPI or a parent's phone"
      actions={canEdit && <>
        <button className="btn" onClick={() => setCards(true)}>Print ID cards{grade ? "" : " (all)"}</button>
        <button className="btn" onClick={() => setImporting(true)}>Import from Excel</button>
        <button className="btn primary" onClick={() => setAdding(true)}>Admit learner</button>
      </>}>
      <div className="toolbar">
        <input placeholder="Search…" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} style={{ minWidth: 260 }} />
        <select value={grade} onChange={(e) => { setGrade(e.target.value); setPage(0); }}>
          <option value="">All grades</option>
          {lk?.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select>
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="active">Active</option><option value="transferred">Transferred</option><option value="left">Left</option><option value="alumni">Alumni</option><option value="all">All</option>
        </select>
      </div>
      <Card pad={false}>
        {!data ? <Loading error={error} /> : data.items.length === 0 ? <Empty>No learners found.</Empty> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Adm no.</th><th>Name</th><th>Grade</th><th>UPI</th><th>Status</th><th className="num">Balance</th></tr></thead>
              <tbody>
                {data.items.map((l: Json) => (
                  <tr key={l.id} className="click" onClick={() => nav(`/learners/${l.id}`)}>
                    <td>{l.admission_no}</td>
                    <td><span className="who-cell">{l.has_photo
                      ? <AuthImg className="avatar" path={`/learners/${l.id}/photo`} alt="" />
                      : <span className="avatar none" aria-hidden="true">{l.full_name.split(/\s+/).slice(0, 2).map((w: string) => w[0]).join("").toUpperCase()}</span>}
                      <strong>{l.full_name}</strong></span></td>
                    <td>{l.grade} {l.stream}</td>
                    <td>{l.upi || <span className="muted">—</span>}</td>
                    <td><Status s={l.status} /></td>
                    <td className="num"><Money cents={l.balance_cents} owe /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {data && data.total > 50 && (
        <div className="spread">
          <span className="muted">{page * 50 + 1}–{Math.min(data.total, (page + 1) * 50)} of {data.total}</span>
          <div className="toolbar">
            <button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
            <button className="btn sm" disabled={(page + 1) * 50 >= data.total} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        </div>
      )}
      {adding && <LearnerForm onClose={() => setAdding(false)} onSaved={(l) => nav(`/learners/${l.id}`)} />}
      {importing && <ImportModal onClose={() => { setImporting(false); reload(); }} />}
    </Page>
  );
}

function ImportModal({ onClose }: { onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<Json | null>(null);
  const { busy, run } = useAction();
  const go = (dry: boolean) => run(async () => {
    const form = new FormData();
    form.append("file", file!);
    form.append("dry_run", String(dry));
    setResult(await api("/learners/import", { form, method: "POST" }));
  }, dry ? undefined : "Import complete");
  return (
    <Modal title="Import learners" onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose}>Close</button>
      <button className="btn" disabled={!file || busy} onClick={() => go(true)}>Check file</button>
      <button className="btn primary" disabled={!file || busy || !result || !result.dry_run} onClick={() => go(false)}>Import {result?.dry_run ? `${result.created + result.updated} rows` : ""}</button>
    </>}>
      <div className="stack">
        <p className="muted" style={{ margin: 0 }}>
          Upload an Excel (.xlsx) or CSV file. Column names are matched loosely, so exports from Zeraki, Mzizi, Jibu, EduPoa or your own sheet usually work as they are.
          Recognised columns: admission no, name (or first/middle/last), gender, date of birth, grade/class, stream, UPI, birth certificate, assessment no, parent name, parent phone, fee balance.
          {" "}Starting from scratch? <button className="btn sm ghost" onClick={() => download("/learners/import-template.xlsx", "elimubora-learners.xlsx")}>Download the template</button>
        </p>
        <Field label="File"><input type="file" accept=".xlsx,.csv" onChange={(e) => { setFile(e.target.files?.[0] || null); setResult(null); }} /></Field>
        {result && (
          <>
            <Alert tone={result.errors.length ? "warn" : "ok"}>
              {result.dry_run ? "Check only — nothing saved yet. " : "Saved. "}
              {result.rows} rows: {result.created} new, {result.updated} updated, {result.errors.length} with errors.
              {result.dry_run && " Existing learners with the same admission number are updated."}
            </Alert>
            {result.errors.length > 0 && (
              <div className="table-wrap" style={{ maxHeight: 260, overflowY: "auto" }}>
                <table><thead><tr><th>Row</th><th>Adm no.</th><th>Problem</th></tr></thead>
                  <tbody>{result.errors.map((e: Json) => <tr key={e.row}><td>{e.row}</td><td>{e.admission_no}</td><td>{e.error}</td></tr>)}</tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>
    </Modal>
  );
}
