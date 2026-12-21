import { useEffect } from "react";
import { Link, Navigate, useParams } from "react-router-dom";
import { AUTHOR, guide, GUIDES, Section } from "../content/guides";

/** Public guides for school owners and bursars. The same pages are written into plain HTML at build time
 * (src/entry-server.tsx), so search engines and AI assistants can read them without running the app. */

const day = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString("en-KE", { day: "numeric", month: "long", year: "numeric" });

export function useTitle(title: string, description?: string) {
  useEffect(() => {
    document.title = title;
    if (description) document.querySelector('meta[name="description"]')?.setAttribute("content", description);
  }, [title, description]);
}

function Top() {
  return (
    <header className="gd-top">
      <div className="gd-wrap gd-top-in">
        <Link to="/" className="lp-logo"><img src="/brand/mark-64.png" alt="" width={28} height={28} /> ElimuBora</Link>
        <nav className="gd-links"><Link to="/guides">Guides</Link><a href="/#pricing">Pricing</a><a href="/#demo">Book a demo</a></nav>
        <Link to="/login?mode=signup" className="btn primary">Start free</Link>
      </div>
    </header>
  );
}

function Foot() {
  return (
    <footer className="gd-foot">
      <div className="gd-wrap">
        <p><strong>ElimuBora</strong> is school management for Kenya: M-Pesa fees matched to learners, CBE report cards, payroll, KEMIS records and a parent app. Built and run by {AUTHOR}.</p>
        <p><a href="/#demo">Book a demo</a> · <Link to="/login?mode=signup">Start a free 30 days</Link> · <a href="tel:+254797033513">0797 033 513</a> · <Link to="/privacy">Privacy</Link></p>
      </div>
    </footer>
  );
}

function Block({ s }: { s: Section }) {
  return (
    <section>
      <h2>{s.h}</h2>
      {!s.table && s.p?.map((t) => <p key={t}>{t}</p>)}
      {s.list && <ul>{s.list.map((t) => <li key={t}>{t}</li>)}</ul>}
      {s.steps && <ol>{s.steps.map((t) => <li key={t}>{t}</li>)}</ol>}
      {s.table && (
        <div className="table-wrap"><table>
          <thead><tr>{s.table.head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>{s.table.rows.map((r) => <tr key={r.join("|")}>{r.map((c, i) => <td key={i}>{c}</td>)}</tr>)}</tbody>
        </table></div>
      )}
      {s.table && s.p?.map((t) => <p key={t}>{t}</p>)}
      {s.note && <p className="gd-note">{s.note}</p>}
    </section>
  );
}

export function GuideList() {
  useTitle("Guides for Kenyan schools: fees, CBE, KEMIS and payroll | ElimuBora",
    "Plain guides for school owners, heads and bursars in Kenya: M-Pesa fee matching, CBE report cards, KEMIS records, staff payroll and moving from Excel.");
  return (
    <div className="gd">
      <Top />
      <main className="gd-wrap gd-main">
        <h1>Guides for Kenyan schools</h1>
        <p className="gd-lead">Plain answers for school owners, heads and bursars: fees and M-Pesa, CBE report cards, KEMIS records, staff payroll and moving off Excel.</p>
        <ul className="gd-list">
          {GUIDES.map((g) => (
            <li key={g.slug}>
              <Link to={`/guides/${g.slug}`}><h2>{g.title}</h2></Link>
              <p>{g.description}</p>
            </li>
          ))}
        </ul>
      </main>
      <Foot />
    </div>
  );
}

export function GuidePage() {
  const { slug = "" } = useParams();
  const g = guide(slug);
  useTitle(g ? `${g.title} | ElimuBora` : "Guides | ElimuBora", g?.description);
  if (!g) return <Navigate to="/guides" replace />;
  const others = GUIDES.filter((x) => x.slug !== g.slug).slice(0, 3);
  return (
    <div className="gd">
      <Top />
      <main className="gd-wrap gd-main">
        <article className="gd-article">
          <p className="gd-crumb"><Link to="/guides">Guides</Link></p>
          <h1>{g.title}</h1>
          <p className="gd-meta">By {AUTHOR} · Updated <time dateTime={g.updated}>{day(g.updated)}</time></p>
          <div className="gd-answer"><h2>The short answer</h2><p>{g.answer}</p></div>
          {g.sections.map((s) => <Block key={s.h} s={s} />)}
          <section className="gd-faq">
            <h2>Questions schools ask</h2>
            {g.faq.map(([q, a]) => <div key={q}><h3>{q}</h3><p>{a}</p></div>)}
          </section>
          <aside className="gd-cta">
            <h2>See it with your own school's numbers</h2>
            <p>Start a free 30 days on your own, or ask for a demo and someone from Avinaya calls you back.</p>
            <div className="gd-cta-btns"><Link className="btn primary lg" to="/login?mode=signup">Start a free 30 days</Link><a className="btn lg" href="/#demo">Book a demo</a></div>
          </aside>
        </article>
        <nav className="gd-more" aria-label="More guides">
          <h2>More guides</h2>
          <ul>{others.map((x) => <li key={x.slug}><Link to={`/guides/${x.slug}`}>{x.title}</Link></li>)}</ul>
        </nav>
      </main>
      <Foot />
    </div>
  );
}
