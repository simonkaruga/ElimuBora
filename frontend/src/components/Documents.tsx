import { useEffect, useState } from "react";
import { api, imageUrl, Json } from "../api";
import { Field, Modal, useAction } from "./ui";
import { date } from "../format";

/** Ask for the details, issue a numbered leaving certificate, and show it ready to print. */
export function LeavingCertificate({ learnerId, onClose }: { learnerId: number; onClose: () => void }) {
  const [f, setF] = useState({ reason: "Completed", conduct: "Good", remarks: "" });
  const [cert, setCert] = useState<Json | null>(null);
  const { busy, run } = useAction();
  if (cert) {
    const l = cert.learner;
    return (
      <div className="print-overlay">
        <div className="toolbar no-print" style={{ marginBottom: 16 }}><button className="btn primary" onClick={() => window.print()}>Print</button><button className="btn" onClick={onClose}>Close</button></div>
        <div className="certificate">
          <div style={{ textAlign: "center" }}>
            <h2 style={{ margin: 0 }}>{cert.school.name}</h2>
            <div className="small">{[cert.school.address, cert.school.phone, cert.school.county && `${cert.school.county} County`].filter(Boolean).join(" · ")}{cert.school.uic && ` · UIC ${cert.school.uic}`}</div>
            <h3 style={{ letterSpacing: 2, marginTop: 24 }}>SCHOOL LEAVING CERTIFICATE</h3>
            <div className="small">No. {cert.serial}</div>
          </div>
          <p style={{ marginTop: 24, lineHeight: 2 }}>
            This is to certify that <strong>{l.name}</strong>, admission number <strong>{l.admission_no}</strong>{l.upi && <>, UPI <strong>{l.upi}</strong></>}{l.assessment_no && <>, assessment number <strong>{l.assessment_no}</strong></>}{l.dob && <>, born on <strong>{date(l.dob)}</strong></>}, was a learner at this school from <strong>{date(l.admitted_on)}</strong> to <strong>{date(l.left_on)}</strong>{l.grade && <>, last in <strong>{l.grade}</strong></>}.
          </p>
          <p style={{ lineHeight: 2 }}>Reason for leaving: <strong>{cert.reason}</strong>. Conduct: <strong>{cert.conduct}</strong>.</p>
          {cert.remarks && <p style={{ lineHeight: 2 }}>Remarks: {cert.remarks}</p>}
          <div className="spread" style={{ marginTop: 64 }}>
            <div>______________________<div className="small">{cert.signed_by}, for the Principal</div></div>
            <div>Date: {date(cert.issued_on)}<div className="small" style={{ marginTop: 24 }}>School stamp</div></div>
          </div>
        </div>
      </div>
    );
  }
  return (
    <Modal title="Leaving certificate" onClose={onClose} footer={<button className="btn primary" disabled={busy} onClick={() => run(() => api(`/learners/${learnerId}/leaving-certificate`, { body: { ...f, remarks: f.remarks || null } })).then((r) => r && setCert(r))}>Issue certificate</button>}>
      <div className="form">
        <Field label="Reason for leaving"><select value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })}>{["Completed", "Transfer", "Relocation", "Personal reasons", "Other"].map((x) => <option key={x}>{x}</option>)}</select></Field>
        <Field label="Conduct"><select value={f.conduct} onChange={(e) => setF({ ...f, conduct: e.target.value })}>{["Excellent", "Very good", "Good", "Fair"].map((x) => <option key={x}>{x}</option>)}</select></Field>
        <Field label="Remarks (optional)"><textarea value={f.remarks} maxLength={1000} onChange={(e) => setF({ ...f, remarks: e.target.value })} /></Field>
        <p className="muted small" style={{ margin: 0 }}>Each certificate gets the next serial number and is recorded in the audit log. Fee balances are not shown: a certificate may not be held back over fees.</p>
      </div>
    </Modal>
  );
}

/** A photo the API serves only to signed-in staff. */
export function AuthImg({ path, alt, className, version }: { path: string; alt: string; className?: string; version?: number }) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let url: string | null = null, gone = false;
    imageUrl(path).then((u) => { if (gone) { if (u) URL.revokeObjectURL(u); } else { url = u; setSrc(u); } });
    return () => { gone = true; if (url) URL.revokeObjectURL(url); };
  }, [path, version]);
  return src ? <img src={src} alt={alt} className={className} /> : null;
}

/** Shrink a phone photo to a passport-sized JPEG before it is sent: a few dozen KB instead of a few MB. */
async function passport(file: File): Promise<Blob> {
  const img = await createImageBitmap(file);
  const scale = Math.min(1, 480 / Math.max(img.width, img.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(img.width * scale);
  canvas.height = Math.round(img.height * scale);
  canvas.getContext("2d")!.drawImage(img, 0, 0, canvas.width, canvas.height);
  return new Promise((ok, fail) => canvas.toBlob((b) => (b ? ok(b) : fail(new Error("Could not read that photo"))), "image/jpeg", 0.85));
}

/** The learner's photo with add, change and remove. */
export function LearnerPhoto({ learnerId, has, canEdit, onChange }: { learnerId: number; has: boolean; canEdit: boolean; onChange: () => void }) {
  const [version, setVersion] = useState(0);
  const { busy, run } = useAction();
  const pick = (file?: File) => file && run(async () => {
    const form = new FormData();
    form.append("file", await passport(file), "photo.jpg");
    await api(`/learners/${learnerId}/photo`, { method: "PUT", form });
    setVersion((v) => v + 1);
    onChange();
  }, "Photo saved");
  const remove = () => run(async () => { await api(`/learners/${learnerId}/photo`, { method: "DELETE" }); onChange(); }, "Photo removed");
  return (
    <div className="learner-photo">
      {has ? <AuthImg path={`/learners/${learnerId}/photo`} alt="Learner photo" version={version} /> : <div className="id-photo">No photo</div>}
      {canEdit && (
        <div className="row" style={{ gap: 6, marginTop: 6 }}>
          <label className={`btn small ${busy ? "disabled" : ""}`}>
            {has ? "Change photo" : "Add photo"}
            <input type="file" accept="image/*" capture="user" hidden disabled={busy} onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ""; }} />
          </label>
          {has && <button className="btn small ghost" disabled={busy} onClick={remove}>Remove</button>}
        </div>
      )}
    </div>
  );
}

/** A sheet of ID cards for a grade, eight to an A4 page. */
export function IdCards({ gradeId, onClose }: { gradeId: string; onClose: () => void }) {
  const [data, setData] = useState<Json | null>(null);
  const { run } = useAction();
  useEffect(() => { run(() => api(`/learners/id-cards${gradeId ? `?grade_id=${gradeId}` : ""}`)).then((r) => (r ? setData(r) : onClose())); }, [gradeId]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!data) return null;
  return (
    <div className="print-overlay">
      <div className="toolbar no-print" style={{ marginBottom: 16 }}><button className="btn primary" onClick={() => window.print()}>Print {data.cards.length} cards</button><button className="btn" onClick={onClose}>Close</button></div>
      <div className="id-cards">
        {data.cards.map((c: Json) => (
          <div key={c.id} className="id-card">
            <div className="id-card-top"><img src="/brand/mark-64.png" width={18} alt="" /> {data.school}</div>
            <div className="id-card-body">
              {c.photo ? <AuthImg path={`/learners/${c.id}/photo`} alt="" className="id-photo" /> : <div className="id-photo">Photo</div>}
              <div>
                <div style={{ fontWeight: 700, fontSize: 14 }}>{c.name}</div>
                <div>Adm. <strong>{c.admission_no}</strong></div>
                <div>{c.class}{c.boarder ? " · Boarder" : ""}</div>
                {c.upi && <div className="small">UPI {c.upi}</div>}
                {c.emergency && <div className="small">Emergency: {c.emergency}</div>}
              </div>
            </div>
            <div className="id-card-foot">Valid {data.year}{data.phone && ` · If found, call ${data.phone}`}</div>
          </div>
        ))}
      </div>
    </div>
  );
}
