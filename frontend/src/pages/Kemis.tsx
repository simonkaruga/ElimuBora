import { Link } from "react-router-dom";
import { download, Json } from "../api";
import { Alert, Badge, Card, Empty, Loading, Page, Stat, useAction, useApi } from "../components/ui";

export default function Kemis() {
  const { data } = useApi("/compliance/kemis/report");
  const { run } = useAction();
  if (!data) return <Loading />;
  return (
    <Page title="KEMIS register" sub="Check identifiers before every upload so no learner is missed for capitation"
      actions={<>
        <button className="btn" onClick={() => run(() => download("/compliance/kemis/export.csv?include_errors=true", "kemis-all.csv"))}>Export all</button>
        <button className="btn primary" onClick={() => run(() => download("/compliance/kemis/export.csv", "kemis-ready.csv"))}>Export ready learners</button>
      </>}>
      {!data.uic_set && <Alert tone="warn">Your school's KEMIS institution code (UIC) is not set. Add it under <Link to="/setup">School setup</Link>.</Alert>}
      <div className="grid g3">
        <Stat k="Active learners" v={data.total} />
        <Stat k="Ready to upload" v={data.ready} tone="good" s={`${Math.round((data.ready / Math.max(1, data.total)) * 100)}% of the register`} />
        <Stat k="Blocked by errors" v={data.with_errors} tone={data.with_errors ? "bad" : "good"} />
      </div>
      <Alert tone="info">KEMIS has no public API. ElimuBora checks UPIs, birth certificates, duplicates, ages and pathways, and exports a CSV in the upload column order. Confirm the column layout against the current Ministry template before uploading.</Alert>
      <Card title="Mismatch report" pad={false}>
        {data.learners.length === 0 ? <Empty>No issues. Every learner is ready.</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Adm no.</th><th>Learner</th><th>Grade</th><th>Issues</th></tr></thead>
            <tbody>{data.learners.map((r: Json) => (
              <tr key={r.learner_id}><td>{r.admission_no}</td><td><Link to={`/learners/${r.learner_id}`}>{r.name}</Link></td><td>{r.grade}</td>
                <td>{r.issues.map((i: Json, k: number) => <div key={k}><Badge tone={i.severity === "error" ? "red" : "amber"}>{i.severity}</Badge> {i.problem}</div>)}</td></tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>
    </Page>
  );
}
