import { useEffect, useState } from "react";
import { api, Json } from "../api";
import { can, useAuth } from "../auth";
import { Alert, Badge, Card, Empty, Field, Loading, Page, Tabs, useAction, useApi } from "../components/ui";
import { useLookups } from "../lookups";

type Tab = "choices" | "offers";

/** Senior school: the subjects each grade offers, and each learner's pathway and electives. */
export default function Senior() {
  const lk = useLookups();
  const seniors = lk?.grades.filter((g) => g.level === "senior") || [];
  const [gradeId, setGradeId] = useState<number | null>(null);
  const [tab, setTab] = useState<Tab>("choices");
  useEffect(() => { if (!gradeId && seniors.length) setGradeId(seniors[0].id); }, [seniors, gradeId]);
  if (!lk) return <Loading />;
  return (
    <Page title="Pathways & subject choices" sub="Senior school: compulsory subjects, electives by pathway, group limits and who takes what"
      actions={seniors.length > 0 && <select value={gradeId || ""} onChange={(e) => setGradeId(Number(e.target.value))}>{seniors.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>}>
      {seniors.length === 0 ? <Card><Empty>Your school has no senior school grades (Grade 10 to 12). Add the senior level under Setup.</Empty></Card> : gradeId && (
        <>
          <Tabs value={tab} onChange={setTab} tabs={[["choices", "Learners' choices"], ["offers", "Subjects offered & rules"]]} />
          {tab === "choices" ? <Choices gradeId={gradeId} /> : <Offers gradeId={gradeId} />}
        </>
      )}
    </Page>
  );
}

function Choices({ gradeId }: { gradeId: number }) {
  const { me } = useAuth();
  const { data, error, reload } = useApi(`/senior/choices?grade_id=${gradeId}`);
  const [edit, setEdit] = useState<Json | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading error={error} />;
  const electives = data.offers.filter((o: Json) => !o.compulsory);
  const name = (id: number) => data.offers.find((o: Json) => o.subject_id === id)?.subject;
  const missing = data.learners.filter((l: Json) => !l.complete).length;
  const editable = can(me, "director", "principal", "deputy", "teacher");
  if (!data.offers.length) return <Card><Empty>Set the subjects this grade offers first (Subjects offered & rules).</Empty></Card>;
  const save = () => run(() => api(`/senior/choices/${edit!.learner_id}`, { method: "PUT", body: { pathway: edit!.pathway || null, subject_ids: edit!.subject_ids } }), "Saved").then((r) => { if (r) { setEdit(null); reload(); } });
  return (
    <div className="stack">
      <div className="grid g4">
        {electives.map((o: Json) => (
          <Card key={o.id}><div className="small muted">{o.pathway || "Any pathway"}</div><strong>{o.subject}</strong>
            <div className={o.capacity && o.taken >= o.capacity ? "owe" : "muted"}>{o.taken}{o.capacity ? ` of ${o.capacity}` : ""} learners</div></Card>
        ))}
      </div>
      {missing > 0 && <Alert tone="warn">{missing} learner(s) have not chosen {data.rules.electives} electives yet.{data.rules.choices_open ? " Choices are open in the learner app." : " Open choices in the learner app under Subjects offered & rules, or enter them here."}</Alert>}
      <Card pad={false} title={`${data.learners.length} learners`}>
        <div className="table-wrap"><table>
          <thead><tr><th>Learner</th><th>Stream</th><th>Pathway</th><th>Electives</th><th></th></tr></thead>
          <tbody>{data.learners.map((l: Json) => edit?.learner_id === l.learner_id ? (
            <tr key={l.learner_id}><td colSpan={5}>
              <div className="stack tight">
                <strong>{l.name}</strong>
                <div className="row wrap">
                  <select value={edit.pathway || ""} onChange={(e) => setEdit({ ...edit, pathway: e.target.value })}><option value="">No pathway</option>{data.rules.pathways.map((p: string) => <option key={p}>{p}</option>)}</select>
                  {electives.map((o: Json) => {
                    const on = edit.subject_ids.includes(o.subject_id);
                    const full = !on && o.capacity && o.taken >= o.capacity && !l.subject_ids.includes(o.subject_id);
                    return <label key={o.id} className="row small"><input type="checkbox" checked={on} disabled={!!full} onChange={() => setEdit({ ...edit, subject_ids: on ? edit.subject_ids.filter((x: number) => x !== o.subject_id) : [...edit.subject_ids, o.subject_id] })} />{o.subject}{full ? " (full)" : ""}</label>;
                  })}
                </div>
                <div className="row"><button className="btn primary sm" disabled={busy || edit.subject_ids.length !== data.rules.electives} onClick={save}>Save ({edit.subject_ids.length} of {data.rules.electives})</button><button className="btn sm" onClick={() => setEdit(null)}>Cancel</button></div>
              </div>
            </td></tr>
          ) : (
            <tr key={l.learner_id}>
              <td>{l.name} <span className="muted small">{l.admission_no}</span></td><td>{l.stream || "—"}</td><td>{l.pathway || "—"}</td>
              <td>{l.subject_ids.length ? l.subject_ids.map((id: number) => <Badge key={id}>{name(id)}</Badge>) : <span className="muted">none yet</span>}</td>
              <td className="num">{editable && <button className="btn sm" onClick={() => setEdit({ learner_id: l.learner_id, pathway: l.pathway || "", subject_ids: l.subject_ids })}>Change</button>}</td>
            </tr>
          ))}</tbody>
        </table></div>
      </Card>
    </div>
  );
}

function Offers({ gradeId }: { gradeId: number }) {
  const lk = useLookups()!;
  const { me } = useAuth();
  const { data, reload } = useApi(`/senior/offers?grade_id=${gradeId}`);
  const { data: rules, reload: reloadRules } = useApi("/senior/rules");
  const [rows, setRows] = useState<Json[] | null>(null);
  const [r, setR] = useState<Json | null>(null);
  const { busy, run } = useAction();
  useEffect(() => { setRows(null); }, [gradeId]);
  if (!data || !rules) return <Loading />;
  const admin = can(me, "director", "principal", "deputy");
  const list = rows || data;
  const subjects = lk.subjects.filter((s) => !s.levels.length || s.levels.includes("senior"));
  const by = (id: number) => list.find((o: Json) => o.subject_id === id);
  const set = (id: number, patch: Json | null) => {
    const have = by(id);
    setRows(patch === null ? list.filter((o: Json) => o.subject_id !== id) : have ? list.map((o: Json) => (o.subject_id === id ? { ...o, ...patch } : o)) : [...list, { subject_id: id, compulsory: false, pathway: "", capacity: "", ...patch }]);
  };
  const rv = r || rules;
  return (
    <div className="grid g2">
      <Card pad={false} title="Subjects offered" actions={admin && <button className="btn primary sm" disabled={busy || !rows} onClick={() => run(() => api(`/senior/offers?grade_id=${gradeId}`, { method: "PUT", body: { offers: list.map((o: Json) => ({ subject_id: o.subject_id, compulsory: !!o.compulsory, pathway: o.pathway || null, capacity: o.capacity ? Number(o.capacity) : null })) } }), "Saved").then((x) => { if (x) { setRows(null); reload(); } })}>Save</button>}>
        <div className="table-wrap"><table>
          <thead><tr><th>Subject</th><th>Offered as</th><th>Pathway</th><th className="num">Limit</th></tr></thead>
          <tbody>{subjects.map((s) => {
            const o = by(s.id);
            return (
              <tr key={s.id}>
                <td>{s.name}{o?.taken ? <div className="muted small">{o.taken} taking it</div> : null}</td>
                <td><select disabled={!admin} value={!o ? "" : o.compulsory ? "c" : "e"} onChange={(e) => set(s.id, e.target.value === "" ? null : { compulsory: e.target.value === "c" })}><option value="">Not offered</option><option value="c">Compulsory</option><option value="e">Elective</option></select></td>
                <td>{o && !o.compulsory && <select disabled={!admin} value={o.pathway || ""} onChange={(e) => set(s.id, { pathway: e.target.value })}><option value="">Any</option>{rules.pathways.map((p: string) => <option key={p}>{p}</option>)}</select>}</td>
                <td className="num">{o && !o.compulsory && <input disabled={!admin} type="number" min={1} style={{ width: 80 }} placeholder="none" value={o.capacity || ""} onChange={(e) => set(s.id, { capacity: e.target.value })} />}</td>
              </tr>
            );
          })}</tbody>
        </table></div>
      </Card>
      <Card title="Choosing rules" actions={admin && <button className="btn primary sm" disabled={busy || !r} onClick={() => run(() => api("/senior/rules", { method: "PUT", body: { electives: Number(rv.electives), min_in_pathway: Number(rv.min_in_pathway), choices_open: !!rv.choices_open } }), "Saved").then((x) => { if (x) { setR(null); reloadRules(); } })}>Save</button>}>
        <div className="form">
          <Field label="Electives each learner takes" hint="Three under the CBE senior school design, besides the compulsory subjects"><input type="number" min={1} max={8} disabled={!admin} value={rv.electives} onChange={(e) => setR({ ...rv, electives: e.target.value })} /></Field>
          <Field label="At least this many from the learner's own pathway" hint="0: not checked"><input type="number" min={0} max={8} disabled={!admin} value={rv.min_in_pathway} onChange={(e) => setR({ ...rv, min_in_pathway: e.target.value })} /></Field>
          <label className="row"><input type="checkbox" disabled={!admin} checked={!!rv.choices_open} onChange={(e) => setR({ ...rv, choices_open: e.target.checked })} /> Learners can choose in the learner app</label>
          <p className="muted small" style={{ margin: 0 }}>Mark sheets for an elective list only the learners who take it. A limit stops choices once a subject is full; two learners can never both take its last place.</p>
        </div>
      </Card>
    </div>
  );
}

/** For the learner app: choose a pathway and electives while the school has choices open. */
export function MyChoices() {
  const { data, reload } = useApi("/senior/mine");
  const [pick, setPick] = useState<Json | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Empty>Loading…</Empty>;
  const electives = data.offers.filter((o: Json) => !o.compulsory);
  if (!electives.length) return <Empty>Your school has not set up subject choices for your grade.</Empty>;
  const v = pick || { pathway: data.pathway || "", subject_ids: data.subject_ids };
  const open = data.rules.choices_open;
  const n = data.rules.electives;
  return (
    <Card title="My pathway & subjects">
      <div className="stack">
        <div className="small">Everyone takes: {data.offers.filter((o: Json) => o.compulsory).map((o: Json) => o.subject).join(", ") || "—"}</div>
        {!open && <Alert tone="info">Choices are closed. Ask your class teacher to change them.</Alert>}
        <Field label="Pathway"><select disabled={!open} value={v.pathway} onChange={(e) => setPick({ ...v, pathway: e.target.value })}><option value="">Choose…</option>{data.rules.pathways.map((p: string) => <option key={p}>{p}</option>)}</select></Field>
        <div className="stack tight">
          <div className="muted small">Choose {n} subjects{data.rules.min_in_pathway ? `, at least ${data.rules.min_in_pathway} from your pathway` : ""}</div>
          {electives.map((o: Json) => {
            const on = v.subject_ids.includes(o.subject_id);
            const full = !on && o.capacity && o.taken >= o.capacity && !data.subject_ids.includes(o.subject_id);
            return <label key={o.id} className="row"><input type="checkbox" disabled={!open || !!full} checked={on} onChange={() => setPick({ ...v, subject_ids: on ? v.subject_ids.filter((x: number) => x !== o.subject_id) : [...v.subject_ids, o.subject_id] })} />{o.subject} <span className="muted small">{o.pathway || ""}{full ? " · full" : ""}</span></label>;
          })}
        </div>
        {open && <button className="btn primary" disabled={busy || v.subject_ids.length !== n || !pick} onClick={() => run(() => api("/senior/mine", { method: "PUT", body: { pathway: v.pathway || null, subject_ids: v.subject_ids } }), "Your choices are saved").then((r) => { if (r) { setPick(null); reload(); } })}>Save my choices ({v.subject_ids.length} of {n})</button>}
      </div>
    </Card>
  );
}
