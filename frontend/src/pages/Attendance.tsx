import { useEffect, useState } from "react";
import { cachedGet, Json, saveOrQueue } from "../api";
import { Alert, Card, Loading, Page, useApi } from "../components/ui";
import { toast } from "../components/ui";
import { today } from "../format";
import { allStreams, useLookups } from "../lookups";

const STATUSES = ["present", "absent", "late", "excused"] as const;

export default function Attendance() {
  const lk = useLookups();
  const [day, setDay] = useState(today());
  const [streamId, setStreamId] = useState<number | null>(null);
  const { data: summary, reload } = useApi(`/attendance/summary?day=${day}`);
  if (!lk) return <Loading />;
  const streams = allStreams(lk.grades);
  return (
    <Page title="Attendance" sub="Mark a class in under a minute — works without internet"
      actions={<input type="date" value={day} max={today()} onChange={(e) => setDay(e.target.value)} />}>
      {streamId ? (
        <Register streamId={streamId} day={day} onDone={() => { setStreamId(null); reload(); }} />
      ) : (
        <>
          {summary && <Alert tone="info">{summary.streams_done} of {summary.streams_total} registers marked · {summary.rate === null ? "no attendance yet" : `${summary.rate}% present`}</Alert>}
          <Card pad={false}>
            <table className="stack-on-phone">
              <thead><tr><th>Class</th><th className="num hide-phone">Learners</th><th className="num hide-phone">Present</th><th className="num hide-phone">Absent</th><th></th></tr></thead>
              <tbody>
                {(summary?.streams || streams.map((s) => ({ stream_id: s.id, name: s.label, learners: s.learners }))).map((s: Json) => (
                  <tr key={s.stream_id} className="click" onClick={() => setStreamId(s.stream_id)}>
                    <td><strong>{s.name}</strong><span className="phone-only muted small">{s.learners} learners{s.done ? ` · ${s.present} present, ${s.absent} absent` : ""}</span></td><td className="num hide-phone">{s.learners}</td>
                    <td className="num hide-phone">{s.done ? s.present : ""}</td><td className="num hide-phone">{s.done ? <span className={s.absent ? "owe" : ""}>{s.absent}</span> : ""}</td>
                    <td className="num">{s.done ? <span className="badge green">marked</span> : <button className="btn sm primary">Mark register</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </>
      )}
    </Page>
  );
}

function Register({ streamId, day, onDone }: { streamId: number; day: string; onDone: () => void }) {
  const [data, setData] = useState<Json | null>(null);
  const [offline, setOffline] = useState(false);
  const [marks, setMarks] = useState<Record<number, string>>({});
  const [notify, setNotify] = useState(true);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let current = true; // an answer for the class or day chosen before must not fill this one
    setData(null);
    cachedGet(`/attendance/stream/${streamId}?day=${day}`).then(({ data, offline }) => {
      if (!current) return;
      setData(data);
      setOffline(offline);
      setMarks(Object.fromEntries(data.learners.map((l: Json) => [l.learner_id, l.status || "present"])));
    }).catch((e) => current && toast(e.message, true));
    return () => { current = false; };
  }, [streamId, day]);
  if (!data) return <Loading />;
  const counts = STATUSES.map((s) => [s, Object.values(marks).filter((m) => m === s).length] as const);
  const save = async () => {
    setSaving(true);
    try {
      const r = await saveOrQueue("/attendance", "POST", {
        stream_id: streamId, day, notify_absent: notify, client_id: `${streamId}-${day}`,
        marks: Object.entries(marks).map(([learner_id, status]) => ({ learner_id: Number(learner_id), status })),
      }, `Attendance ${data.stream.name} ${day}`);
      toast(r === "saved" ? "Register saved" : "Saved on this phone — will sync when online");
      onDone();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Card title={`${data.stream.name} · ${day}`} actions={<button className="btn sm" onClick={onDone}>Back</button>}>
      <div className="stack">
        {offline && <Alert tone="warn">Offline: showing the class list saved on this device.</Alert>}
        <div className="spread">
          <div className="row small">{counts.map(([s, n]) => <span key={s} className={`badge ${s === "absent" ? "red" : s === "present" ? "green" : s === "late" ? "amber" : "blue"}`}>{n} {s}</span>)}</div>
          <button className="btn sm" onClick={() => setMarks(Object.fromEntries(Object.keys(marks).map((k) => [k, "present"])))}>All present</button>
        </div>
        <div className="att-grid">
          {data.learners.map((l: Json) => (
            <div key={l.learner_id} className={`att-item ${marks[l.learner_id]}`}>
              <div><strong>{l.name}</strong><div className="muted small">{l.admission_no}</div></div>
              <div className="pill-group">
                {STATUSES.map((s) => (
                  <button key={s} className={`${s} ${marks[l.learner_id] === s ? "on" : ""}`} title={s} onClick={() => setMarks({ ...marks, [l.learner_id]: s })}>{s[0].toUpperCase()}</button>
                ))}
              </div>
            </div>
          ))}
        </div>
        <label className="check"><input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} /> SMS parents of absent learners (today only)</label>
        <button className="btn primary lg" disabled={saving} onClick={save}>Save register</button>
      </div>
    </Card>
  );
}
