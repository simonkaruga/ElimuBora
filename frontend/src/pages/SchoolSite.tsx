import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, Json } from "../api";
import { applyBrand } from "../brand";
import { date, phone } from "../format";

/** A school's free public website: who they are, news, contacts and the online application. No sign-in. */
export default function SchoolSite() {
  const { slug = "" } = useParams();
  const [s, setS] = useState<Json | null>(null);
  const [missing, setMissing] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => { api(`/public/schools/${encodeURIComponent(slug)}`).then(setS).catch(() => setMissing(true)); }, [slug]);
  useEffect(() => {
    if (!s) return;
    if (root.current) applyBrand(s.brand_colour, root.current);
    const was = document.title;
    document.title = s.county ? `${s.name} in ${s.county} County` : s.name;
    return () => { document.title = was; };
  }, [s]);
  if (missing) return (
    <div className="site-missing">
      <h1>This school website is not available</h1>
      <p>The school may not have published it yet. Check the address, or contact the school directly.</p>
      <Link to="/">ElimuBora home</Link>
    </div>
  );
  if (!s) return <div className="site-missing muted">Loading…</div>;
  const apply = s.admissions_open ? `/apply/${encodeURIComponent(s.slug)}` : null;
  return (
    <div className="site" ref={root}>
      <header className="site-bar">
        <a className="site-id" href="#top">
          {s.logo && <img src={s.logo} alt="" />}
          <span>{s.name}</span>
        </a>
        <nav>
          <a href="#about">About</a>
          {s.posts.length > 0 && <a href="#news">News</a>}
          <a href="#contact">Contact</a>
          {apply && <Link className="btn primary sm" to={apply}>Apply online</Link>}
        </nav>
      </header>

      <section className={`site-hero ${s.cover ? "with-photo" : ""}`} id="top">
        {s.cover && <img className="site-hero-photo" src={s.cover} alt="" />}
        <div className="site-wrap">
          {s.logo && <img className="site-crest" src={s.logo} alt={`${s.name} logo`} />}
          <h1>{s.name}</h1>
          {s.motto && <p className="site-motto">{s.motto}</p>}
          <p className="site-where">{[s.kind === "public" ? "Public school" : "Private school", s.county && `${s.county} County`].filter(Boolean).join(", ")}</p>
          {apply && <Link className="btn lg site-cta" to={apply}>Apply for a place</Link>}
        </div>
      </section>

      <section className="site-wrap site-about" id="about">
        <div>
          <h2>About the school</h2>
          {String(s.about).split(/\n{2,}/).map((para: string, i: number) => <p key={i}>{para}</p>)}
        </div>
        {s.highlights.length > 0 && (
          <aside>
            <h3>At a glance</h3>
            <ul>{s.highlights.map((h: string) => <li key={h}>{h}</li>)}</ul>
          </aside>
        )}
      </section>

      {s.posts.length > 0 && (
        <section className="site-wrap site-news" id="news">
          <h2>News</h2>
          {s.posts.map((p: Json) => <Post key={p.id} p={p} />)}
        </section>
      )}

      <section className="site-contact" id="contact">
        <div className="site-wrap">
          <h2>Contact us</h2>
          <dl>
            {s.phone && <><dt>Phone</dt><dd><a href={`tel:${s.phone}`}>{phone(s.phone)}</a></dd></>}
            {s.email && <><dt>Email</dt><dd><a href={`mailto:${s.email}`}>{s.email}</a></dd></>}
            {s.address && <><dt>Address</dt><dd>{s.address}</dd></>}
            {s.county && <><dt>County</dt><dd>{s.county}</dd></>}
          </dl>
          {apply && <p>Looking for a place for your child? <Link to={apply}>Apply online</Link> and the school will contact you.</p>}
        </div>
      </section>

      <footer className="site-foot site-wrap">
        <span>© {new Date().getFullYear()} {s.name}</span>
        <span>Free school website by <a href={`/?utm_source=school_site&utm_campaign=${encodeURIComponent(s.slug)}`}>ElimuBora</a></span>
      </footer>
    </div>
  );
}

function Post({ p }: { p: Json }) {
  const long = p.body.length > 420;
  const [open, setOpen] = useState(!long);
  return (
    <article>
      <time dateTime={p.created_at}>{date(p.created_at)}</time>
      <h3>{p.title}</h3>
      <p>{open ? p.body : `${p.body.slice(0, 400).trimEnd()}…`}</p>
      {long && <button className="btn sm ghost" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Show less" : "Read more"}</button>}
    </article>
  );
}
