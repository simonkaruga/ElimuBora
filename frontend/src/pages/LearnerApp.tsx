import { useCallback, useEffect, useRef, useState } from "react";
import { api, cachedGet, Json } from "../api";
import { has, useAuth } from "../auth";
import { Files, UploadButton } from "../components/Files";
import { SignOutOthers } from "../components/SignOutOthers";
import { ClassWeek } from "../components/TimetableGrid";
import { Alert, Badge, Card, Empty, Status, Tabs, toast } from "../components/ui";
import { MyChoices } from "./Senior";
import { date } from "../format";

type Tab = "homework" | "quizzes" | "notes" | "timetable" | "subjects";

export default function LearnerApp() {
  const { me, signOut } = useAuth();
  const [data, setData] = useState<Json | null>(null);
  const [offline, setOffline] = useState(false);
  const [tab, setTab] = useState<Tab>("homework");
  const [taking, setTaking] = useState<number | null>(null);
  const load = useCallback(() => cachedGet("/lms/my").then((r) => { setData(r.data); setOffline(r.offline); }).catch(() => setOffline(true)), []);
  useEffect(() => { load(); }, [load]);
  const [week, setWeek] = useState<Json | null | undefined>(undefined);
  const hasWeek = has(me, "timetable");
  const senior = /^grade 1[0-2]\b/i.test(data?.learner.grade || "");
  useEffect(() => { if (hasWeek) cachedGet("/timetable/my").then((r) => setWeek(r.data.timetable)).catch(() => undefined); }, [hasWeek]);
  const pending = data?.homework.filter((h: Json) => h.status === "pending" || h.status === "overdue").length || 0;
  const open = data?.quizzes.filter((q: Json) => q.can_start || q.in_progress_id).length || 0;
  return (
    <div className="parent">
      <div className="parent-top">
        <div className="spread">
          <div className="row"><img src="/brand/mark-64.png" width={28} alt="" /><strong>{data?.school || me!.school.name}</strong></div>
          <button className="btn sm" style={{ background: "transparent", color: "#fff", borderColor: "rgba(255,255,255,.3)" }} onClick={signOut}>Sign out</button>
        </div>
        <div style={{ marginTop: 14, opacity: 0.85 }}>Hello, {data?.learner.first_name || me!.user.full_name.split(" ")[0]}{data && ` · ${data.learner.grade} ${data.learner.stream || ""}`}</div>
      </div>
      <div className="parent-body stack">
        {offline && <Alert tone="warn">You are offline. Showing what was saved on this device.</Alert>}
        {taking ? <TakeQuiz quizId={taking} onDone={() => { setTaking(null); load(); }} /> : (
          <>
            <Card>
              <div className="grid g2">
                <div><div className="muted small">Homework to do</div><div style={{ fontSize: 24, fontWeight: 700 }}>{pending}</div></div>
                <div><div className="muted small">Quizzes open</div><div style={{ fontSize: 24, fontWeight: 700 }}>{open}</div></div>
              </div>
            </Card>
            <Tabs value={tab} onChange={setTab} tabs={([["homework", "Homework"], ["quizzes", "Quizzes"], ["notes", "Notes"]] as [Tab, string][]).concat(hasWeek ? [["timetable", "Timetable"]] : []).concat(senior ? [["subjects", "My subjects"]] : [])} />
            {tab === "subjects" ? <MyChoices /> : tab === "timetable" ? <ClassWeek t={week} /> : !data ? <Empty>Loading…</Empty> : tab === "homework" ? <HomeworkList items={data.homework} reload={load} />
              : tab === "quizzes" ? <QuizList items={data.quizzes} onTake={setTaking} /> : <NotesList items={data.resources} />}
            <div style={{ textAlign: "center", paddingTop: 8 }}><SignOutOthers className="btn sm ghost" /><div className="muted small">If you lost a phone or used someone else's</div></div>
          </>
        )}
      </div>
    </div>
  );
}

const TONE: Record<string, "green" | "amber" | "red" | "blue"> = { pending: "amber", overdue: "red", submitted: "blue", marked: "green" };

export function HomeworkList({ items, reload, readOnly }: { items: Json[]; reload?: () => void; readOnly?: boolean }) {
  const [open, setOpen] = useState<number | null>(null);
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  if (items.length === 0) return <Card><Empty>No homework.</Empty></Card>;
  const submit = async (h: Json) => {
    setBusy(true);
    try {
      const r = await api(`/lms/my/assignments/${h.id}/submit`, { body: { answer } });
      toast(r.late ? "Handed in (after the due date)" : "Handed in");
      setOpen(null);
      reload?.();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="stack tight">
      {items.map((h) => (
        <div key={h.id} className="card card-pad">
          <div className="spread" style={{ alignItems: "flex-start" }}>
            <div><strong>{h.title}</strong><div className="muted small">{h.for} · due {date(h.due_on)}</div></div>
            <span className={`badge ${TONE[h.status] || ""}`}>{h.status}</span>
          </div>
          {h.instructions && <div className="small" style={{ whiteSpace: "pre-wrap", marginTop: 8 }}>{h.instructions}</div>}
          {h.files?.length > 0 && <div style={{ marginTop: 8 }}><Files files={h.files} /></div>}
          {h.status === "marked" && <div style={{ marginTop: 8 }}><strong>{h.score} / {h.max_score}</strong>{h.feedback && <span className="muted"> · {h.feedback}</span>}</div>}
          {h.answer && open !== h.id && <div className="small muted" style={{ marginTop: 8, whiteSpace: "pre-wrap" }}>Your answer: {h.answer}</div>}
          {open !== h.id && h.my_files?.length > 0 && <div style={{ marginTop: 8 }}><div className="muted small">{readOnly ? "Work handed in" : "Your work"}{!h.submitted_at && " (not handed in yet)"}</div><Files files={h.my_files} /></div>}
          {!readOnly && h.status !== "marked" && (open === h.id ? (
            <div className="stack tight" style={{ marginTop: 10 }}>
              <textarea autoFocus value={answer} onChange={(e) => setAnswer(e.target.value)} placeholder="Type your answer, or attach a photo or file of your work" />
              <Files files={h.my_files} onDelete={(f) => api(`/lms/files/${f.id}`, { method: "DELETE" }).then(() => reload?.()).catch((e) => toast(e.message, true))} />
              <div><UploadButton path={`/lms/my/assignments/${h.id}/files`} label="Attach your work" onDone={() => reload?.()} /></div>
              <div className="row"><button className="btn primary" disabled={busy || (!answer.trim() && !h.my_files?.length)} onClick={() => submit(h)}>Hand in</button><button className="btn ghost" onClick={() => setOpen(null)}>Cancel</button></div>
            </div>
          ) : <button className="btn sm" style={{ marginTop: 10 }} onClick={() => { setOpen(h.id); setAnswer(h.answer || ""); }}>{h.submitted_at ? "Change answer" : h.my_files?.length ? "Finish and hand in" : "Answer online"}</button>)}
        </div>
      ))}
    </div>
  );
}

export function QuizList({ items, onTake }: { items: Json[]; onTake?: (id: number) => void }) {
  if (items.length === 0) return <Card><Empty>No quizzes.</Empty></Card>;
  return (
    <div className="stack tight">
      {items.map((q) => (
        <div key={q.id} className="card card-pad">
          <div className="spread" style={{ alignItems: "flex-start" }}>
            <div><strong>{q.title}</strong><div className="muted small">{q.for} · {q.question_count} questions{q.time_limit_minutes ? ` · ${q.time_limit_minutes} min` : ""}</div></div>
            {q.best_percent !== null ? <Badge tone={q.best_percent >= 50 ? "green" : "amber"}>{q.best_percent}%</Badge> : <Badge>not taken</Badge>}
          </div>
          {q.instructions && <div className="small" style={{ marginTop: 6 }}>{q.instructions}</div>}
          <div className="muted small" style={{ marginTop: 6 }}>Attempts {q.attempts_used} of {q.max_attempts}{q.closes_at && ` · closes ${new Date(q.closes_at).toLocaleString("en-KE", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}`}</div>
          {onTake && (q.in_progress_id ? <button className="btn primary" style={{ marginTop: 10 }} onClick={() => onTake(q.id)}>Continue</button>
            : q.can_start ? <button className="btn primary" style={{ marginTop: 10 }} onClick={() => onTake(q.id)}>{q.attempts_used ? "Try again" : "Start"}</button>
              : <div className="muted small" style={{ marginTop: 6 }}>{q.unavailable_reason}</div>)}
        </div>
      ))}
    </div>
  );
}

function NotesList({ items }: { items: Json[] }) {
  if (items.length === 0) return <Card><Empty>Your teachers have not shared notes yet.</Empty></Card>;
  return (
    <div className="stack tight">
      {items.map((r) => (
        <div key={r.id} className="card card-pad">
          <div><Status s={r.kind} /> <strong>{r.title}</strong></div>
          <div className="muted small">{r.for} · {date(r.created_at)}</div>
          {r.body && <div style={{ whiteSpace: "pre-wrap", marginTop: 8 }}>{r.body}</div>}
          {r.files?.length > 0 && <div style={{ marginTop: 8 }}><Files files={r.files} /></div>}
          {r.url && <a className="btn sm" style={{ marginTop: 8 }} href={r.url} target="_blank" rel="noreferrer">Open {r.kind === "video" ? "video" : "link"}</a>}
        </div>
      ))}
    </div>
  );
}

function TakeQuiz({ quizId, onDone }: { quizId: number; onDone: () => void }) {
  const [s, setS] = useState<Json | null>(null);
  const [answers, setAnswers] = useState<Record<string, Json[]>>({});
  const [left, setLeft] = useState<number | null>(null);
  const [result, setResult] = useState<Json | null>(null);
  const [busy, setBusy] = useState(false);
  const skew = useRef(0);
  const dirty = useRef(false);
  const latest = useRef(answers);
  latest.current = answers;

  useEffect(() => {
    api(`/lms/my/quizzes/${quizId}/start`, { method: "POST" }).then((r) => {
      skew.current = new Date(r.server_now).getTime() - Date.now();
      setAnswers(r.saved_answers || {});
      setS(r);
    }).catch((e) => { toast(e.message, true); onDone(); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [quizId]);

  const submit = useCallback(async (final: boolean) => {
    if (!s) return;
    if (final) setBusy(true);
    try {
      const r = await api(`/lms/my/attempts/${s.attempt_id}/submit`, { body: { answers: latest.current, final } });
      dirty.current = false;
      if (final) setResult(r);
    } catch (e) {
      if (final) toast((e as Error).message, true);
    } finally {
      if (final) setBusy(false);
    }
  }, [s]);

  useEffect(() => { // autosave every 15 seconds while answering
    const t = window.setInterval(() => { if (dirty.current && !result) submit(false); }, 15000);
    return () => window.clearInterval(t);
  }, [submit, result]);

  useEffect(() => { // countdown; submit automatically when time is up
    if (!s?.deadline || result) return;
    const end = new Date(s.deadline).getTime();
    const tick = () => {
      const ms = end - (Date.now() + skew.current);
      setLeft(Math.max(0, Math.floor(ms / 1000)));
      if (ms <= 0) { window.clearInterval(t); submit(true); }
    };
    const t = window.setInterval(tick, 1000);
    tick();
    return () => window.clearInterval(t);
  }, [s, result, submit]);

  if (!s) return <Empty>Loading…</Empty>;
  const qs: Json[] = s.quiz.questions;
  const pick = (q: Json, i: number) => {
    const cur = answers[q.id] || [];
    const next = q.kind === "multi" ? (cur.includes(i) ? cur.filter((x) => x !== i) : [...cur, i]) : [i];
    setAnswers({ ...answers, [q.id]: next });
    dirty.current = true;
  };
  if (result) {
    const review: Record<string, Json> = Object.fromEntries((result.review || []).map((r: Json) => [r.question_id, r]));
    return (
      <div className="stack">
        <Card>
          <div className="muted small">{s.quiz.title}</div>
          <div style={{ fontSize: 30, fontWeight: 700 }}>{result.score} / {result.max_score} <span className="muted" style={{ fontSize: 18 }}>({result.percent}%)</span></div>
          {result.late && <Alert tone="warn">Time ran out: only the answers saved before the end were marked.</Alert>}
        </Card>
        {result.review && qs.map((q, n) => {
          const r = review[q.id];
          return (
            <div key={q.id} className="quiz-q">
              <div className="spread"><strong>{n + 1}. {q.prompt}</strong><span className={r.earned ? "credit" : "owe"}>{r.earned}/{r.points}</span></div>
              {q.kind === "short" ? <div className="small" style={{ marginTop: 6 }}>Your answer: <strong>{(r.your_answer || [])[0] || "—"}</strong> · Accepted: {r.answer.join(", ")}</div>
                : q.options.map((o: string, i: number) => <div key={i} className={`opt ${r.answer.includes(i) ? "right" : (r.your_answer || []).includes(i) ? "wrong" : ""}`}>{r.answer.includes(i) ? "✓" : (r.your_answer || []).includes(i) ? "✕" : "·"} {o}</div>)}
              {r.explanation && <div className="muted small" style={{ marginTop: 6 }}>{r.explanation}</div>}
            </div>
          );
        })}
        <button className="btn primary lg" onClick={onDone}>Done</button>
      </div>
    );
  }
  const answered = qs.filter((q) => (answers[q.id] || []).length && String(answers[q.id][0]).trim() !== "").length;
  return (
    <div className="stack">
      <div className={`timer ${left !== null && left < 60 ? "low" : ""}`}>
        <strong>{s.quiz.title}</strong>
        <span>{left !== null ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")} left` : "No time limit"} · {answered}/{qs.length}</span>
      </div>
      {qs.map((q, n) => (
        <div key={q.id} className="quiz-q">
          <div className="spread"><strong>{n + 1}. {q.prompt}</strong><span className="muted small">{q.points} pt{q.points === 1 ? "" : "s"}</span></div>
          {q.kind === "multi" && <div className="muted small">Choose all that apply</div>}
          {q.kind === "short" ? (
            <input style={{ marginTop: 8 }} value={(answers[q.id] || [""])[0]} onChange={(e) => { setAnswers({ ...answers, [q.id]: [e.target.value] }); dirty.current = true; }} placeholder="Your answer" />
          ) : q.options.map((o: string, i: number) => (
            <label key={i} className={`opt ${(answers[q.id] || []).includes(i) ? "on" : ""}`}>
              <input type={q.kind === "multi" ? "checkbox" : "radio"} name={`q${q.id}`} checked={(answers[q.id] || []).includes(i)} onChange={() => pick(q, i)} /> {o}
            </label>
          ))}
        </div>
      ))}
      <button className="btn primary lg" disabled={busy} onClick={() => (answered < qs.length ? confirm(`${qs.length - answered} question(s) not answered. Submit anyway?`) : true) && submit(true)}>Submit</button>
      <p className="muted small" style={{ textAlign: "center" }}>Your answers are saved as you go. If the connection drops, sign in again and press Continue.</p>
    </div>
  );
}
