import { Json } from "../api";
import { Card, Loading, Page, useApi } from "../components/ui";
import { dateTime, label } from "../format";

export default function Audit() {
  const { data } = useApi("/audit?limit=300");
  if (!data) return <Loading />;
  return (
    <Page title="Audit log" sub="Who did what and when. Voids, refunds, approvals and imports are all recorded.">
      <Card pad={false}><div className="table-wrap"><table>
        <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Record</th><th>Details</th></tr></thead>
        <tbody>{data.map((a: Json) => (
          <tr key={a.id}><td>{dateTime(a.at)}</td><td>{a.user}</td><td>{label(a.action.replace(".", ": "))}</td><td className="muted">{a.entity} #{a.entity_id}</td>
            <td className="small muted" style={{ maxWidth: 420 }}>{Object.entries(a.data || {}).filter(([, v]) => v !== null && v !== "" && typeof v !== "object").map(([k, v]) => `${k}: ${v}`).join(" · ")}</td></tr>
        ))}</tbody>
      </table></div></Card>
    </Page>
  );
}
