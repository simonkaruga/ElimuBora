import { useState } from "react";
import { api, Json } from "../api";
import { useLookups } from "../lookups";
import { Field, Modal, useAction } from "./ui";

export default function LearnerForm({ learner, onClose, onSaved }: { learner?: Json; onClose: () => void; onSaved: (l: Json) => void }) {
  const lk = useLookups();
  const { busy, run } = useAction();
  const [f, setF] = useState<Json>(learner ? { ...learner, guardians: [] } : {
    admission_no: "", first_name: "", middle_name: "", last_name: "", gender: "", dob: "", grade_id: "", stream_id: "",
    pathway: "", upi: "", birth_cert_no: "", assessment_no: "", nationality: "Kenyan", is_boarder: false,
    is_capitation_eligible: true, medical_notes: "", guardians: [{ full_name: "", phone: "", relationship: "Mother", is_primary: true }],
  });
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const grade = lk?.grades.find((g) => g.id === Number(f.grade_id));
  const setG = (i: number, k: string, v: string) => setF({ ...f, guardians: f.guardians.map((g: Json, j: number) => (j === i ? { ...g, [k]: v } : g)) });
  const save = () => run(async () => {
    const body = {
      ...f, grade_id: f.grade_id ? Number(f.grade_id) : null, stream_id: f.stream_id ? Number(f.stream_id) : null,
      gender: f.gender || null, dob: f.dob || null, guardians: f.guardians.filter((g: Json) => g.phone),
    };
    for (const k of ["middle_name", "pathway", "upi", "birth_cert_no", "assessment_no", "medical_notes"]) body[k] = body[k] || null;
    const r = learner ? await api(`/learners/${learner.id}`, { method: "PATCH", body }) : await api("/learners", { body });
    onSaved(r);
  }, learner ? "Learner updated" : "Learner admitted");
  return (
    <Modal title={learner ? "Edit learner" : "Admit a learner"} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !f.admission_no || !f.first_name || !f.last_name} onClick={save}>Save</button>
    </>}>
      <div className="form cols">
        <Field label="Admission number"><input value={f.admission_no} onChange={set("admission_no")} autoFocus /></Field>
        <Field label="Gender">
          <select value={f.gender || ""} onChange={set("gender")}><option value="">—</option><option value="F">Female</option><option value="M">Male</option></select>
        </Field>
        <Field label="First name"><input value={f.first_name} onChange={set("first_name")} /></Field>
        <Field label="Middle name"><input value={f.middle_name || ""} onChange={set("middle_name")} /></Field>
        <Field label="Last name"><input value={f.last_name} onChange={set("last_name")} /></Field>
        <Field label="Date of birth"><input type="date" value={f.dob || ""} onChange={set("dob")} /></Field>
        <Field label="Grade">
          <select value={f.grade_id || ""} onChange={(e) => setF({ ...f, grade_id: e.target.value, stream_id: "" })}>
            <option value="">—</option>
            {lk?.grades.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
          </select>
        </Field>
        <Field label="Stream">
          <select value={f.stream_id || ""} onChange={set("stream_id")} disabled={!grade}>
            <option value="">—</option>
            {grade?.streams.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </Field>
        {grade?.level === "senior" && (
          <Field label="Pathway">
            <select value={f.pathway || ""} onChange={set("pathway")}>
              <option value="">—</option><option>STEM</option><option>Social Sciences</option><option>Arts and Sports Science</option>
            </select>
          </Field>
        )}
        <Field label="UPI (KEMIS)"><input value={f.upi || ""} onChange={set("upi")} style={{ textTransform: "uppercase" }} /></Field>
        <Field label="Birth certificate no."><input value={f.birth_cert_no || ""} onChange={set("birth_cert_no")} inputMode="numeric" /></Field>
        <Field label="KNEC assessment no."><input value={f.assessment_no || ""} onChange={set("assessment_no")} /></Field>
        {learner?.medical_hidden
          ? <Field label="Medical / emergency notes" full hint="Kept private: leaders, teachers and the nurse see and change these"><input value="" disabled placeholder="Private" /></Field>
          : <Field label="Medical / emergency notes" full><input value={f.medical_notes || ""} onChange={set("medical_notes")} /></Field>}
        <label className="check"><input type="checkbox" checked={f.is_boarder} onChange={(e) => setF({ ...f, is_boarder: e.target.checked })} /> Boarder</label>
        <label className="check"><input type="checkbox" checked={f.is_capitation_eligible} onChange={(e) => setF({ ...f, is_capitation_eligible: e.target.checked })} /> Counts for capitation</label>
      </div>
      {!learner && (
        <div className="stack tight" style={{ marginTop: 18 }}>
          <h3>Parent / guardian</h3>
          {f.guardians.map((g: Json, i: number) => (
            <div className="form cols" key={i}>
              <Field label="Full name"><input value={g.full_name} onChange={(e) => setG(i, "full_name", e.target.value)} /></Field>
              <Field label="Phone (used for app login and SMS)"><input inputMode="tel" value={g.phone} onChange={(e) => setG(i, "phone", e.target.value)} /></Field>
            </div>
          ))}
          <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setF({ ...f, guardians: [...f.guardians, { full_name: "", phone: "", is_primary: false }] })}>+ Another guardian</button>
        </div>
      )}
    </Modal>
  );
}
