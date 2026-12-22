import { FormEvent, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api";
import { savedAgent, savedSource } from "../attribution";
import { Columns, Point } from "../components/Charts";
import { PayLogos } from "../components/PaymentForms";
import { Field } from "../components/ui";
import { kes, kesShort } from "../format";

/** The public page. The hero photos are Unsplash-licensed and served from /landing; swap them for the school's own (with consent) any time. */

const SLIDES = [
  { src: "class-writing", alt: "A girl in a school sweater writes in her exercise book, classmates at their desks behind her", where: "A Kenyan classroom", by: "Storyzangu Hub" },
  { src: "desk-boys", alt: "Three boys at a shared desk with their drawings, a chalkboard behind them", where: "Pupils at their desks", by: "Oscar Omondi" },
  { src: "teacher", alt: "A teacher bends over a pupil's work in a classroom", where: "A teacher checking work", by: "Oscar Omondi" },
];

function useStill() {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function HeroPhotos() {
  const still = useStill();
  const [i, setI] = useState(0);
  const [paused, setPaused] = useState(still);
  useEffect(() => {
    if (paused) return;
    const t = window.setTimeout(() => setI((n) => (n + 1) % SLIDES.length), 6500);
    return () => window.clearTimeout(t);
  }, [i, paused]);
  return (
    <>
      <div className="lp-photos" aria-hidden="true">
        {SLIDES.map((s, n) => (
          <img key={s.src} className={n === i ? "on" : ""} src={`/landing/${s.src}-1920.jpg`}
            srcSet={`/landing/${s.src}-960.jpg 960w, /landing/${s.src}-1920.jpg 1920w`} sizes="100vw"
            alt="" loading={n ? "lazy" : "eager"} decoding="async" />
        ))}
      </div>
      <div className="lp-photo-bar">
        <span className="lp-credit">{SLIDES[i].where}. Photo: {SLIDES[i].by}, Unsplash</span>
        <div className="lp-dots" role="group" aria-label="Photos">
          {SLIDES.map((s, n) => (
            <button key={s.src} type="button" aria-label={`Show photo ${n + 1}: ${s.alt}`} aria-pressed={n === i}
              className={n === i ? "on" : ""} onClick={() => { setI(n); setPaused(true); }} />
          ))}
          <button type="button" className="lp-pause" onClick={() => setPaused((p) => !p)}>{paused ? "Play" : "Pause"}</button>
        </div>
      </div>
    </>
  );
}

/** How a parent pays: the M-Pesa menu on the phone, step by step, then the two SMS that follow. */
const STEPS: { title: string; body: JSX.Element; caption: string }[] = [
  { title: "M-PESA", caption: "Open M-PESA and choose Lipa na M-PESA",
    body: <ol className="lp-menu"><li>Send Money</li><li>Withdraw Cash</li><li>Buy Airtime</li><li className="pick">Lipa na M-PESA</li><li>Loans and Savings</li></ol> },
  { title: "Lipa na M-PESA", caption: "Choose Pay Bill",
    body: <ol className="lp-menu"><li className="pick">Pay Bill</li><li>Buy Goods and Services</li></ol> },
  { title: "Pay Bill", caption: "Business number: the school's paybill",
    body: <><label>Enter business no.</label><div className="lp-input">600999</div></> },
  { title: "Pay Bill", caption: "Account number: the learner's admission number",
    body: <><label>Enter account no.</label><div className="lp-input">1102</div></> },
  { title: "Pay Bill", caption: "Amount, then the M-PESA PIN",
    body: <><label>Enter amount</label><div className="lp-input">20000</div><label>Enter M-PESA PIN</label><div className="lp-input">••••</div></> },
  { title: "Messages", caption: "Two texts: M-Pesa's, then the school's receipt",
    body: <div className="lp-sms">
      <div className="lp-bubble"><b>MPESA</b>SKL4H4D2WE Confirmed. Ksh20,000.00 sent to EXAMPLE ACADEMY for account 1102 on 21/12/26 at 7:42 AM.</div>
      <div className="lp-bubble school"><b>EXAMPLE ACADEMY</b>Received KES 20,000 for Baraka Mutua, PP2 Blue. Receipt R-04182. Balance for Term 1: KES 4,500. Thank you.</div>
    </div> },
];

function PayPhone() {
  const still = useStill();
  const [i, setI] = useState(still ? STEPS.length - 1 : 0);
  useEffect(() => {
    if (still) return;
    const t = window.setTimeout(() => setI((n) => (n + 1) % STEPS.length), i === STEPS.length - 1 ? 6000 : 2200);
    return () => window.clearTimeout(t);
  }, [i, still]);
  const s = STEPS[i];
  return (
    <figure className="lp-phone-wrap">
      <div className="lp-phone" role="img" aria-label="Example: a parent pays school fees through M-Pesa Pay Bill, business number 600999, account 1102, KES 20,000, and gets the school's receipt by SMS">
        <div className="lp-phone-top"><span>7:42</span><span className="lp-notch" /><span>Safaricom</span></div>
        <div className="lp-screen-in" key={i}>
          <div className="lp-screen-title">{s.title}</div>
          {s.body}
          {i > 1 && i < 5 && <div className="lp-keys"><span>Cancel</span><span className="ok">OK</span></div>}
        </div>
      </div>
      <figcaption>
        <ol className="lp-steps">
          {STEPS.map((x, n) => <li key={n} className={n === i ? "on" : n < i ? "done" : ""}>{x.caption}</li>)}
        </ol>
      </figcaption>
    </figure>
  );
}

const FEED = [
  { code: "SKL4H2M9QX", from: "0722 *** 418", acc: "1043", amount: 1250000, who: "Amani Otieno", cls: "Grade 6 East" },
  { code: "SKL4H3B1TZ", from: "0711 *** 902", acc: "adm 877", amount: 500000, who: "Wanjiru Kamau", cls: "Grade 9 West" },
  { code: "SKL4H3K7PD", from: "0733 *** 015", acc: "fees", amount: 300000, who: null, cls: null },
  { code: "SKL4H4D2WE", from: "0790 *** 664", acc: "1102", amount: 2000000, who: "Baraka Mutua", cls: "PP2 Blue" },
];

function PaybillFeed() {
  const still = useStill();
  const [shown, setShown] = useState(still ? FEED.length : 0);
  useEffect(() => {
    if (shown >= FEED.length) return;
    const t = window.setTimeout(() => setShown((n) => n + 1), shown ? 1100 : 500);
    return () => window.clearTimeout(t);
  }, [shown]);
  return (
    <div className="lp-feed" aria-label="Example: paybill payments being matched to learners">
      <div className="lp-feed-head"><strong>Paybill 600999</strong><span>Example school, this morning</span></div>
      <ul>
        {FEED.slice(0, shown).reverse().map((p) => (
          <li key={p.code} className="lp-pay">
            <div className="lp-pay-top"><span className="lp-code">{p.code}</span><strong>{kes(p.amount)}</strong></div>
            <div className="lp-pay-from">From {p.from}, account “{p.acc}”</div>
            {p.who ? <div className="lp-match ok">On {p.who}'s statement, {p.cls}. Receipt sent by SMS.</div>
              : <div className="lp-match wait">Account “fees” fits nobody: waiting in the bursar's exceptions queue with three likely learners.</div>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Avinaya builds and runs ElimuBora. One number for sales, demos and support. */
const COMPANY = "Avinaya";
const LEGAL_NAME = "Avinaya Solutions Ltd";
const PHONE = "+254797033513";
const PHONE_SHOWN = "0797 033 513";
const WA = (msg: string) => `https://wa.me/${PHONE.replace("+", "")}?text=${encodeURIComponent(msg)}`;
const DEMO_MSG = "Hello Avinaya, I would like a demo of ElimuBora for our school.\nSchool name: \nNumber of learners: \nCounty: ";
const AGENT_MSG = "Hello Avinaya, I would like to become an ElimuBora agent.\nMy name: \nCounty: ";

export const FAQ: [string, string][] = [
  ["Who owns the school's data?", "The school does. Each school's records are kept apart inside the database itself, not only by the app, and a school administrator can download everything as one file at any time, whether or not the school stays with us."],
  ["How is the data protected?", "Staff sign in with their own accounts and see only what their role allows. Two-step sign-in is available for every account, every change to money and marks is written to an activity log, the database is backed up every night, and all traffic is encrypted. We handle personal data under Kenya's Data Protection Act, 2019."],
  ["Does it work when the internet goes down?", "Teachers can take the register and enter marks on their phone without a signal; the work is saved on the phone and sent when the connection comes back."],
  ["How long does it take to start?", "Most schools are running the same day. Import learners from Excel, add the fee structure, and give parents the paybill number. We help you move opening balances and learner lists from your old system."],
  ["Do parents need to download an app?", "No. Parents open the parent page in any phone browser and sign in with their phone number and a code sent by SMS. A balance check by USSD works on any phone."],
  ["Can we keep our own paybill?", "Yes. Payments to the school's own paybill or till are matched to learners using the admission number, and the money goes straight to the school's account, never through us."],
];

const ROLES: [string, string, string[]][] = [
  ["The bursar", "Starts the day with the books already up to date.", [
    "M-Pesa, card, Airtel Money, bank and eCitizen payments matched to learners", "Arrears reminders by SMS and WhatsApp", "Payroll with PAYE, NSSF, SHIF and housing levy, paid to phones", "Vote heads, capitation and bank reconciliation"]],
  ["The head teacher", "Sees the whole school on one screen.", [
    "Collections, arrears and attendance as they happen", "Early warnings when a learner starts slipping", "Timetables, cover for absent teachers", "Admissions from an online form"]],
  ["The teacher", "Marks the register in a minute, even offline.", [
    "Attendance and marks saved on the phone without a signal", "CBE rubrics and 8-4-4 exams, report cards drafted", "Homework and quizzes with files", "The class timetable in their pocket"]],
  ["The parent", "Knows, without calling the office.", [
    "Balance, statement and STK push to pay", "Report cards and attendance", "A text when the child gets on the bus", "A balance check by USSD on any phone"]],
];

const KENYA: [string, string][] = [
  ["CBE and 8-4-4 side by side", "Rubrics for junior and senior school, mean grades for the old system"],
  ["KEMIS-ready records", "UPI, assessment numbers and the register the ministry asks for"],
  ["Capitation tracked", "What the government owes the school, term by term"],
  ["KRA eTIMS", "Fee invoices signed by KRA, supplier invoices checked"],
  ["Statutory payroll", "2026 PAYE bands, NSSF tiers, SHIF and the housing levy"],
  ["M-Pesa end to end", "Paybill matching, STK push, salaries and pocket money"],
  ["Senior school pathways", "Electives, option blocks and the timetable that fits them"],
  ["Boarding and the gate", "Exeat passes, visitors, the sick bay and discipline"],
];

const PLANS = [
  { code: "free", name: "Free", rate: 0, has: "Learner records, attendance, CBE and 8-4-4 report cards, the parent app to view" },
  { code: "core", name: "Core", rate: 10000, has: "Everything in Free, plus fees and M-Pesa matching, arrears, exams and analysis, SMS and WhatsApp, timetables, homework" },
  { code: "complete", name: "Complete", rate: 18000, has: "Everything in Core, plus accounting, payroll, capitation and vote heads, KEMIS, transport, boarding, stores, branches" },
];

function Pricing() {
  const [n, setN] = useState(400);
  return (
    <section className="lp-section" id="pricing">
      <div className="lp-wrap">
        <h2>Pay per learner, per term</h2>
        <p className="lp-lead">No set-up fee. Every school starts with 30 days of everything, and can take all its data out at any time. Pay a whole year (three terms) at once and get 10% off.</p>
        <label className="lp-slider">
          <span>Learners at your school: <strong>{n.toLocaleString()}</strong></span>
          <input type="range" min={50} max={2000} step={10} value={n} onChange={(e) => setN(+e.target.value)} />
        </label>
        <div className="lp-plans">
          {PLANS.map((p) => (
            <div key={p.code} className={`lp-plan ${p.code === "core" ? "pick" : ""}`}>
              <h3>{p.name}</h3>
              <div className="lp-rate">{p.rate ? `KES ${p.rate / 100}` : "KES 0"} <span>a learner a term</span></div>
              <div className="lp-total">{p.rate ? <>{kes(p.rate * n)} <span>a term for {n.toLocaleString()} learners</span></> : <>Free <span>for any number of learners</span></>}</div>
              {p.rate > 0 && <div className="lp-year">or {kes(Math.round(p.rate * 0.9) * 3 * n)} for a whole year paid at once</div>}
              <p>{p.has}</p>
              <Link className={`btn ${p.code === "core" ? "primary" : ""}`} to="/login?mode=signup">Start with {p.name}</Link>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

type Mode = "school" | "agent";

/** The demo form: it lands in Avinaya's leads inbox (or the agent's, when the visitor came by an agent's link),
 * and someone calls back. WhatsApp and the phone stay right beside it for those who would rather talk now. */
function Demo({ mode, setMode }: { mode: Mode; setMode: (m: Mode) => void }) {
  const blank = { school_name: "", contact_name: "", phone: "", county: "", learners_estimate: "", message: "", website: "" };
  const [f, setF] = useState(blank);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [sent, setSent] = useState<{ name: string; phone: string } | null>(null);
  const set = (k: keyof typeof blank) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const send = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      await api("/public/demo-requests", { body: { ...f, kind: mode, county: f.county || null, message: f.message || null,
        learners_estimate: f.learners_estimate ? Number(f.learners_estimate) : null, agent_code: savedAgent() || null, source: savedSource() } });
      setSent({ name: f.contact_name.trim().split(/\s+/)[0], phone: f.phone });
      setF(blank);
    } catch (x) {
      setErr(x instanceof ApiError ? x.message : "That did not go through. Check your connection and send it again.");
    } finally {
      setBusy(false);
    }
  };
  const school = mode === "school";
  return (
    <section className="lp-section lp-demo" id="demo">
      <div className="lp-wrap lp-demo-in">
        <div>
          <h2>{school ? "See it with your own school's numbers" : "Sell ElimuBora in your county"}</h2>
          {school ? <>
            <p className="lp-lead">Tell us where to reach you. A person from {COMPANY} calls you back, usually the same working day.</p>
            <ol className="lp-next">
              <li><p><strong>We call you</strong> We ask how the school collects fees and keeps records today.</p></li>
              <li><p><strong>A 30-minute demo</strong> On your phone or at the school, set up with your own grades and fee structure.</p></li>
              <li><p><strong>We move your data</strong> Learner lists and opening balances, from Excel or your old system.</p></li>
            </ol>
          </> : <>
            <p className="lp-lead">Teachers, bursars and education suppliers already know the schools near them. Bring a school to ElimuBora and earn a share of what it pays in its first year, paid to your M-Pesa.</p>
            <ol className="lp-next">
              <li><p><strong>We call you</strong> We explain how it works and what you earn.</p></li>
              <li><p><strong>Your own link and code</strong> Every school that asks for a demo or signs up through it is yours.</p></li>
              <li><p><strong>Follow your schools and earnings</strong> In the partner portal, with commission paid to your M-Pesa.</p></li>
            </ol>
          </>}
          <p className="lp-fine">Would rather talk now? <a href={WA(school ? DEMO_MSG : AGENT_MSG)} target="_blank" rel="noopener noreferrer">WhatsApp us</a> or call <a href={`tel:${PHONE}`}>{PHONE_SHOWN}</a>.</p>
        </div>
        <div className="lp-form">
          <div className="seg lp-form-mode" role="group" aria-label="I am asking for">
            <button type="button" className={school ? "on" : ""} aria-pressed={school} onClick={() => { setMode("school"); setSent(null); }}>Demo for my school</button>
            <button type="button" className={!school ? "on" : ""} aria-pressed={!school} onClick={() => { setMode("agent"); setSent(null); }}>Become an agent</button>
          </div>
          {sent ? (
            <div className="lp-sent" role="status">
              <h3>Thank you{sent.name ? `, ${sent.name}` : ""}.</h3>
              <p>We will call you on <strong>{sent.phone}</strong>{school ? " to set up your demo" : ""}. Keep your phone near you; the call comes from {PHONE_SHOWN}.</p>
              <button type="button" className="btn ghost" onClick={() => setSent(null)}>Send another</button>
            </div>
          ) : (
            <form className="form" onSubmit={send}>
              {school && <Field label="School name"><input required minLength={3} value={f.school_name} onChange={set("school_name")} autoComplete="organization" /></Field>}
              <div className="form cols">
                <Field label="Your name"><input required minLength={2} value={f.contact_name} onChange={set("contact_name")} autoComplete="name" /></Field>
                <Field label="Phone"><input required inputMode="tel" placeholder="07…" value={f.phone} onChange={set("phone")} autoComplete="tel" /></Field>
                <Field label="County"><input value={f.county} onChange={set("county")} /></Field>
                {school && <Field label="Learners (about)"><input inputMode="numeric" pattern="[0-9]*" value={f.learners_estimate} onChange={set("learners_estimate")} /></Field>}
              </div>
              <Field label={school ? "Anything we should know (optional)" : "Which schools do you know? (optional)"}>
                <textarea rows={3} maxLength={1000} value={f.message} onChange={set("message")} placeholder={school ? "For example: we use Excel and a paybill" : "For example: I am a teacher in Nakuru and know six private schools"} />
              </Field>
              <label className="lp-trap" aria-hidden="true">Leave this empty<input tabIndex={-1} autoComplete="off" value={f.website} onChange={set("website")} /></label>
              {err && <p className="lp-err" role="alert">{err}</p>}
              <button className="btn primary lg" disabled={busy}>{busy ? "Sending…" : school ? "Ask for a demo" : "Ask to become an agent"}</button>
              <p className="lp-fine">We use these details only to call you back. <Link to="/privacy">Privacy</Link></p>
            </form>
          )}
        </div>
      </div>
    </section>
  );
}

export default function Landing() {
  const [mode, setMode] = useState<Mode>("school");
  useEffect(() => { // arriving from another page at /#demo or /#pricing: the section exists only now
    const id = location.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView();
  }, []);
  const toDemo = (m: Mode) => (e: { preventDefault: () => void }) => {
    e.preventDefault();
    setMode(m);
    document.getElementById("demo")?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  };
  const days: Point[] = [42, 50, 76, 53, 53, 28, 55, 25, 20, 43, 95, 75, 48, 65, 50, 48, 38, 83, 73, 30].map((v, i) => {
    const d = new Date(2027, 0, 6 + i);
    return { key: String(i), label: d.toLocaleDateString("en-KE", { day: "numeric", month: "short" }), value: v * 100000, tip: d.toLocaleDateString("en-KE", { weekday: "long", day: "numeric", month: "long" }) };
  });
  return (
    <div className="lp">
      <header className="lp-nav">
        <div className="lp-wrap lp-nav-in">
          <Link to="/" className="lp-logo"><img src="/brand/mark-64.png" alt="" width={30} height={30} /> ElimuBora</Link>
          <nav className="lp-links"><a href="#who">What it does</a><a href="#kenya">For Kenyan schools</a><a href="#pricing">Pricing</a><Link to="/guides">Guides</Link><a href="#questions">Questions</a></nav>
          <div className="lp-nav-cta"><Link to="/login" className="btn ghost">Sign in</Link><a href="#demo" onClick={toDemo("school")} className="btn ghost lp-nav-demo">Book a demo</a><Link to="/login?mode=signup" className="btn primary">Start free</Link></div>
        </div>
      </header>

      <section className="lp-hero">
        <HeroPhotos />
        <div className="lp-wrap lp-hero-in">
          <div className="lp-hero-text">
            <h1>Every M-Pesa payment on the right learner's statement.</h1>
            <p>ElimuBora runs a Kenyan school: fees, the books, payroll, CBE assessment, report cards, the bus and the gate. Parents pay on their phone; the bursar stops typing receipts.</p>
            <div className="lp-cta"><Link to="/login?mode=signup" className="btn primary lg">Start a free 30 days</Link><a href="#demo" onClick={toDemo("school")} className="btn lg lp-ghost">Book a demo</a></div>
            <p className="lp-fine">Parents sign in with their phone number. No passwords, no app store.</p>
            <div className="lp-paywith"><span>Parents pay with</span><PayLogos size={22} mpesa /></div>
          </div>
          <PayPhone />
        </div>
      </section>

      <section className="lp-section lp-after">
        <div className="lp-wrap lp-screen">
          <div>
            <h2>A second later, the school already knows</h2>
            <p className="lp-lead">Each payment lands on the right learner's statement and the receipt goes out by SMS. A payment with a wrong account number waits for the bursar with the likely learners next to it, instead of sitting in a bank statement.</p>
          </div>
          <PaybillFeed />
        </div>
      </section>

      <section className="lp-section" id="who">
        <div className="lp-wrap">
          <h2>One system, four people who stop chasing each other</h2>
          <div className="lp-roles">
            {ROLES.map(([who, line, items]) => (
              <div key={who} className="lp-role">
                <h3>{who}</h3>
                <p className="lp-role-line">{line}</p>
                <ul>{items.map((i) => <li key={i}>{i}</li>)}</ul>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="lp-section lp-grey">
        <div className="lp-wrap lp-screen">
          <div>
            <h2>The bursar's morning, on one screen</h2>
            <p className="lp-lead">Money in each day, what each grade owes, how parents pay and who is in class. Tap any day to see the figure; every chart opens as a table.</p>
          </div>
          <div className="lp-mock" aria-label="Example dashboard with sample figures">
            <div className="lp-mock-figs">
              <div><span>Collected this term</span><strong>{kesShort(128650000)}</strong></div>
              <div><span>Still owed</span><strong>{kesShort(240500000)}</strong></div>
              <div><span>Present today</span><strong>92%</strong></div>
            </div>
            <Columns data={days} fmt={kes} axisFmt={kesShort} height={200} />
            <div className="lp-mock-note">Sample figures</div>
          </div>
        </div>
      </section>

      <section className="lp-section" id="kenya">
        <div className="lp-wrap">
          <h2>Built for how Kenyan schools work</h2>
          <dl className="lp-kenya">
            {KENYA.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
          </dl>
        </div>
      </section>

      <Pricing />

      <Demo mode={mode} setMode={setMode} />

      <section className="lp-section" id="questions">
        <div className="lp-wrap lp-faq-in">
          <div>
            <h2>What schools ask first</h2>
            <p className="lp-lead">Something else? Ask us on WhatsApp or call {PHONE_SHOWN}. A person at {COMPANY} answers.</p>
          </div>
          <div className="lp-faq">
            {FAQ.map(([q, a]) => <details key={q}><summary>{q}</summary><p>{a}</p></details>)}
          </div>
        </div>
      </section>

      <section className="lp-close">
        <div className="lp-wrap lp-close-in">
          <h2>Bring this term's fees into one place.</h2>
          <p>Start on your own today, or let us show you around with your own school's numbers first.</p>
          <div className="lp-cta">
            <Link to="/login?mode=signup" className="btn lg lp-light">Start a free 30 days</Link>
            <a href={WA(DEMO_MSG)} target="_blank" rel="noopener noreferrer" className="btn lg lp-ghost">Book a demo on WhatsApp</a>
            <a href={`tel:${PHONE}`} className="lp-call">or call {PHONE_SHOWN}</a>
          </div>
        </div>
      </section>

      <footer className="lp-foot">
        <div className="lp-wrap lp-foot-in">
          <div>
            <strong>ElimuBora</strong> is built and run by {LEGAL_NAME}, Kenya.
            <div className="lp-foot-contact"><a href={`tel:${PHONE}`}>{PHONE_SHOWN}</a><a href={WA("Hello Avinaya, I have a question about ElimuBora.")} target="_blank" rel="noopener noreferrer">WhatsApp</a></div>
          </div>
          <span><Link to="/guides">Guides</Link><a href="#demo" onClick={toDemo("agent")}>Become an agent</a><Link to="/login">Sign in</Link><Link to="/privacy">Privacy</Link><Link to="/terms">Terms</Link><a href="/platform">Partner portal</a></span>
        </div>
      </footer>
    </div>
  );
}
