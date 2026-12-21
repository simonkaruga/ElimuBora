import { useCallback, useEffect, useState } from "react";
import { api, cachedGet, Json, outbox, saveOrQueue } from "../api";
import { can, useAuth } from "../auth";
import { LearnerPicker } from "../components/PaymentForms";
import { Alert, Badge, Card, Empty, Loading, Modal, toast, useAction, useApi } from "../components/ui";
import { today } from "../format";

type Way = "morning" | "evening";
const WAY: Record<Way, string> = { morning: "To school", evening: "Home" };
const CHECK = "/ops/bus/check";
const clock = (s: string | null) => (s ? new Date(s).toLocaleTimeString("en-KE", { hour: "2-digit", minute: "2-digit" }) : "");

export function BusCheckIn() {
  const { me } = useAuth();
  const [day, setDay] = useState(today());
  const [trip, setTrip] = useState<{ id: number; way: Way } | null>(null);
  const [settings, setSettings] = useState(false);
  const [data, setData] = useState<Json | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => { cachedGet(`/ops/bus?day=${day}`).then((r) => { setData(r.data); setError(null); }).catch((e) => setError(e.message)); }, [day]);
  useEffect(() => { if (!trip) load(); }, [load, trip]);
  if (trip) return <Trip key={`${trip.id}${trip.way}${day}`} id={trip.id} way={trip.way} day={day} onBack={() => setTrip(null)} />;
  const cell = (r: Json, way: Way) => {
    const t = r[way];
    if (!t.expected && !t.boarded && !t.dropped) return <span className="muted">No riders</span>;
    return (
      <button className={`btn ${t.finished_at ? "" : "primary"}`} onClick={() => setTrip({ id: r.route_id, way })}>
        {t.finished_at ? `Done: ${t.dropped} rode${t.missed ? `, ${t.missed} did not` : ""}` : t.boarded || t.dropped || t.missed ? `Continue (${t.waiting} to mark)` : `Start (${t.expected})`}
      </button>
    );
  };
  return (
    <>
      <div className="toolbar">
        <input aria-label="Day" type="date" style={{ width: "auto" }} max={today()} value={day} onChange={(e) => e.target.value && setDay(e.target.value)} />
        {can(me, "director", "principal", "deputy", "bursar") && <button className="btn" onClick={() => setSettings(true)}>Messages to parents</button>}
      </div>
      <Card pad={false} title="Trips">
        {!data || data.day !== day ? <Loading error={error} /> : data.routes.length === 0 ? <Empty>No routes yet. Add one under Routes.</Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Route</th><th>To school</th><th>Home</th></tr></thead>
            <tbody>{data.routes.map((r: Json) => <tr key={r.route_id}><td><strong>{r.route}</strong><div className="muted small">{r.vehicle || "No vehicle"}</div></td><td>{cell(r, "morning")}</td><td>{cell(r, "evening")}</td></tr>)}</tbody></table></div>
        )}
      </Card>
      {settings && <Settings onClose={() => setSettings(false)} />}
    </>
  );
}

/** What each learner's state will be once the checks still waiting on this phone are sent. */
function withQueue(learners: Json[], id: number, way: Way, day: string): Json[] {
  const mine = outbox.list().filter((q) => q.path === CHECK && q.body.route_id === id && q.body.direction === way && q.body.day === day);
  return learners.map((l) => mine.filter((q) => q.body.learner_id === l.id).reduce((x, q) => apply(x, q.body.event, q.body.at), l));
}

const apply = (l: Json, event: string, at: string): Json => ({
  ...l, state: event === "undo" ? "waiting" : event,
  boarded_at: event === "boarded" ? at : event === "dropped" ? l.boarded_at : null,
  dropped_at: event === "dropped" ? at : null,
});

function Trip({ id, way, day, onBack }: { id: number; way: Way; day: string; onBack: () => void }) {
  const [t, setT] = useState<Json | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [extra, setExtra] = useState<Json | null>(null);
  const [offline, setOffline] = useState(false);
  const { busy, run } = useAction();
  const path = `/ops/bus/${id}/${way}?day=${day}`;
  const load = useCallback(() => cachedGet(path).then((r) => { 
    setOffline(r.offline);
    const fresh = { ...r.data, learners: withQueue(r.data.learners, id, way, day) };
    setT((x: Json | null) => (r.offline && x ? x : fresh)); // what is on the screen is newer than the saved copy
  }).catch((e) => setError(e.message)), [path, id, way, day]);
  useEffect(() => {
    load();
    window.addEventListener("eb-outbox", load); // checks made offline have been sent
    return () => window.removeEventListener("eb-outbox", load);
  }, [load]);
  // keep the saved copy up to date, so reopening the trip without a signal shows every check made so far
  useEffect(() => { if (t) localStorage.setItem(`eb_cache:${path}`, JSON.stringify({ at: Date.now(), data: t })); }, [t, path]);
  if (!t) return <><button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={onBack}>← All trips</button><Loading error={error} /></>;

  const mark = async (l: Json, event: string) => {
    const at = new Date().toISOString();
    setT((x: Json | null) => x && { ...x, learners: x.learners.some((y: Json) => y.id === l.id) ? x.learners.map((y: Json) => (y.id === l.id ? apply(y, event, at) : y)) : [...x.learners, apply({ ...l, expected: false, stop: null }, event, at)] });
    try {
      await saveOrQueue(CHECK, "POST", { route_id: id, direction: way, day, learner_id: l.id, event, at }, `Bus ${t.route}: ${l.name}`);
    } catch (e) {
      toast((e as Error).message, true);
      load();
    }
  };
  const left = t.learners.filter((l: Json) => l.state === "waiting");
  const count = (s: string) => t.learners.filter((l: Json) => l.state === s).length;
  const finish = () => {
    if (left.length && !confirm(`${left.length} not marked: ${left.slice(0, 5).map((l: Json) => l.name).join(", ")}${left.length > 5 ? "…" : ""}.\nRecord them as not on the bus? Their parents are told if that message is on.`)) return;
    run(() => api("/ops/bus/finish", { body: { route_id: id, direction: way, day, mark_missed: left.length > 0 } }), way === "morning" ? "Arrived at school" : "Trip finished").then((r) => r && onBack());
  };
  const groups: [string, Json[]][] = [];
  t.learners.forEach((l: Json) => {
    const name = l.expected ? (l.stop ? `${l.stop}${way === "morning" && l.pickup_time ? `, ${l.pickup_time}` : ""}` : "No stop set") : "Also on the bus";
    const g = groups.find(([n]) => n === name);
    if (g) g[1].push(l); else groups.push([name, [l]]);
  });
  const waiting = outbox.list().some((q) => q.path === CHECK);
  return (
    <>
      <div className="spread">
        <button className="btn sm" onClick={onBack}>← All trips</button>
        <div className="row wrap"><Badge tone="green">{count("boarded")} on board</Badge>{way === "evening" && <Badge>{count("dropped")} dropped</Badge>}{count("missed") > 0 && <Badge tone="red">{count("missed")} not here</Badge>}{left.length > 0 && <Badge tone="amber">{left.length} to mark</Badge>}</div>
      </div>
      <Card title={`${t.route} · ${WAY[way]}`} actions={t.finished_at ? <Badge tone="green">finished {clock(t.finished_at)}</Badge> : undefined}>
        <div className="stack">
          <div className="muted small">{t.vehicle || "No vehicle"}{t.driver ? ` · ${t.driver}` : ""}{t.capacity ? ` · ${t.capacity} seats` : ""}</div>
          {!t.finished_at && day === today() && <ShareLocation route={id} way={way} />}
          {!t.finished_at && day === today() && <StopPlaces route={id} />}
          {(offline || waiting) && <Alert tone="warn">No connection. Checks are kept on this phone and sent when it returns. Messages to parents go out then, if it is within the hour.</Alert>}
          {t.learners.length === 0 && <Empty>No one rides this trip.</Empty>}
          {groups.map(([name, ls]) => (
            <div key={name} className="stack tight"><strong className="small">{name}</strong>
              {ls.map((l) => (
                <div key={l.id} className={`bus-row ${l.state}`}>
                  <div><strong>{l.name}</strong><div className="muted small">{l.grade} {l.stream} {l.state === "dropped" ? `· off ${clock(l.dropped_at)}` : l.state === "boarded" ? `· on ${clock(l.boarded_at)}` : l.state === "missed" ? "· not on the bus" : ""}</div></div>
                  <div className="row" style={{ gap: 8 }}>
                    {l.state === "waiting" && <><button className="btn" onClick={() => mark(l, "missed")}>Not here</button><button className="btn primary" onClick={() => mark(l, "boarded")}>On</button></>}
                    {l.state === "missed" && <button className="btn" onClick={() => mark(l, "boarded")}>Got on</button>}
                    {l.state === "boarded" && way === "evening" && <button className="btn primary" onClick={() => mark(l, "dropped")}>Off</button>}
                    {l.state !== "waiting" && <button className="btn ghost sm" onClick={() => mark(l, "undo")}>Undo</button>}
                  </div>
                </div>
              ))}
            </div>
          ))}
          <div className="row wrap">
            {!t.finished_at && <button className="btn primary" disabled={busy || waiting || !navigator.onLine || !t.learners.length} onClick={finish}>{way === "morning" ? "Arrived at school" : "Trip finished"}</button>}
            <button className="btn" onClick={() => setAdding(true)}>Someone else got on</button>
          </div>
        </div>
      </Card>
      {adding && <Modal title="Someone else got on" onClose={() => { setAdding(false); setExtra(null); }} footer={<button className="btn primary" disabled={!extra} onClick={() => { mark({ ...extra!, name: extra!.full_name }, "boarded"); setAdding(false); setExtra(null); }}>On the bus</button>}>
        <div className="stack tight"><p className="muted" style={{ margin: 0 }}>A learner who is not on this route but is riding today.</p><LearnerPicker value={extra} onChange={setExtra} autoFocus /></div>
      </Modal>}
    </>
  );
}

const SHARE_KEY = "eb_bus_share";
const EVERY_MS = 45_000;

/** While this trip screen is open, send where the phone is so parents can see the bus. Off until turned on. */
function ShareLocation({ route, way }: { route: number; way: Way }) {
  const [on, setOn] = useState(() => localStorage.getItem(SHARE_KEY) === "1");
  const [state, setState] = useState<string>("");
  useEffect(() => {
    localStorage.setItem(SHARE_KEY, on ? "1" : "0");
    if (!on) { setState(""); return; }
    if (!("geolocation" in navigator)) { setState("This phone cannot share its location."); return; }
    let last = 0, sending = false;
    const id = navigator.geolocation.watchPosition((p) => {
      if (sending || Date.now() - last < EVERY_MS) return;
      sending = true;
      api("/ops/bus/location", { body: { route_id: route, direction: way, lat: p.coords.latitude, lng: p.coords.longitude, accuracy_m: Math.round(p.coords.accuracy) } })
        .then(() => { last = Date.now(); setState(`Parents can see the bus · sent ${clock(new Date().toISOString())}`); })
        .catch((e) => setState(e.message))
        .finally(() => { sending = false; });
    }, (e) => setState(e.code === e.PERMISSION_DENIED ? "Location is blocked for this site in the phone's settings." : "Waiting for the phone's location…"),
    { enableHighAccuracy: true, maximumAge: 30_000, timeout: 60_000 });
    return () => navigator.geolocation.clearWatch(id);
  }, [on, route, way]);
  return (
    <div className="row wrap" style={{ gap: 8 }}>
      <label className="check"><input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} /> Share the bus's location with parents while this screen is open</label>
      {state && <span className="muted small">{state}</span>}
    </div>
  );
}

/** Standing at a stop: save where it is, once, so parents can see how near the bus is to their stop. */
function StopPlaces({ route }: { route: number }) {
  const { data, reload } = useApi<Json[]>("/ops/routes");
  const [stop, setStop] = useState("");
  const { busy, run } = useAction();
  const r = data?.find((x) => x.id === route);
  if (!r || r.stops.length === 0) return null;
  const missing = r.stops.filter((s: Json) => s.lat == null).length;
  const here = () => run(() => new Promise<void>((ok, fail) => navigator.geolocation.getCurrentPosition(
    (p) => api(`/ops/routes/${route}/stops/${stop}/location`, { method: "PUT", body: { lat: p.coords.latitude, lng: p.coords.longitude } }).then(() => { reload(); ok(); }, fail),
    () => fail(new Error("The phone did not give its location. Allow location for this site and try again.")),
    { enableHighAccuracy: true, timeout: 30_000 })), "Stop saved");
  return (
    <div className="row wrap" style={{ gap: 8 }}>
      <span className="muted small">{missing ? `${missing} of ${r.stops.length} stops have no place yet. At a stop:` : "Every stop has its place. To correct one, at the stop:"}</span>
      <select value={stop} onChange={(e) => setStop(e.target.value)} style={{ width: "auto" }} aria-label="Stop">
        <option value="">Choose the stop…</option>
        {r.stops.map((s: Json) => <option key={s.id} value={s.id}>{s.name}{s.lat == null ? "" : " ✓"}</option>)}
      </select>
      <button className="btn sm" disabled={busy || !stop || !("geolocation" in navigator)} onClick={here}>We are at this stop now</button>
    </div>
  );
}

function Settings({ onClose }: { onClose: () => void }) {
  const { data, error } = useApi<Json[]>("/ops/bus/settings");
  const [on, setOn] = useState<string[] | null>(null);
  const { busy, run } = useAction();
  const now = on || data?.filter((x) => x.on).map((x) => x.key) || [];
  return (
    <Modal title="Messages to parents" onClose={onClose} footer={<button className="btn primary" disabled={busy || !on} onClick={() => run(() => api("/ops/bus/settings", { method: "PUT", body: { texts: now } }), "Saved").then((r) => r && onClose())}>Save</button>}>
      {!data ? <Loading error={error} /> : <div className="stack tight">
        <p className="muted" style={{ margin: 0 }}>Text the main parent when their child:</p>
        {data.map((x) => <label key={x.key} className="check"><input type="checkbox" checked={now.includes(x.key)} onChange={(e) => setOn(e.target.checked ? [...now, x.key] : now.filter((k) => k !== x.key))} /> {x.label}</label>)}
        <p className="muted small" style={{ margin: 0 }}>Each one is an SMS per child per trip, at the school's usual SMS cost.</p>
      </div>}
    </Modal>
  );
}
