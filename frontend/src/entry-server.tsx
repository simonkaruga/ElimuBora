/** Build-time only: renders the public pages to HTML (scripts/prerender.mjs writes them into dist), so search
 * engines and AI assistants that do not run JavaScript still read the words. The app itself replaces this HTML
 * when it starts in the browser. */
import { ReactElement } from "react";
import { renderToString } from "react-dom/server";
import { Route, Routes, StaticRouter } from "react-router-dom";
import { AUTHOR, GUIDES } from "./content/guides";
import { GuideList, GuidePage } from "./pages/Guides";
import Landing, { FAQ } from "./pages/Landing";
import { Privacy, Terms } from "./pages/Legal";

export type Page = { path: string; title: string; description: string; jsonld: object[]; html: string };

const faqLd = (items: [string, string][]) => ({
  "@type": "FAQPage",
  mainEntity: items.map(([q, a]) => ({ "@type": "Question", name: q, acceptedAnswer: { "@type": "Answer", text: a } })),
});

function render(path: string, el: ReactElement, pattern = path) {
  return renderToString(<StaticRouter location={path}><Routes><Route path={pattern} element={el} /></Routes></StaticRouter>);
}

export function pages(site: string): Page[] {
  const out: Page[] = [
    {
      path: "/", title: "ElimuBora: school management for Kenya, with M-Pesa fees",
      description: "ElimuBora runs a Kenyan school: M-Pesa fees matched to learners, CBE and 8-4-4 report cards, payroll, KRA eTIMS, the bus and the gate. Built and run by Avinaya Solutions Ltd. Start free for 30 days.",
      jsonld: [faqLd(FAQ)], html: render("/", <Landing />),
    },
    {
      path: "/guides", title: "Guides for Kenyan schools: fees, CBE, KEMIS and payroll | ElimuBora",
      description: "Plain guides for school owners, heads and bursars in Kenya: M-Pesa fee matching, CBE report cards, KEMIS records, staff payroll and moving from Excel.",
      jsonld: [], html: render("/guides", <GuideList />),
    },
    { path: "/privacy", title: "Privacy policy | ElimuBora", description: "How Avinaya Solutions Ltd handles personal data in ElimuBora, under Kenya's Data Protection Act, 2019.", jsonld: [], html: render("/privacy", <Privacy />) },
    { path: "/terms", title: "Terms of service | ElimuBora", description: "The terms on which schools use ElimuBora, from Avinaya Solutions Ltd.", jsonld: [], html: render("/terms", <Terms />) },
  ];
  for (const g of GUIDES) {
    const path = `/guides/${g.slug}`;
    out.push({
      path, title: `${g.title} | ElimuBora`, description: g.description,
      jsonld: [
        { "@type": "Article", headline: g.title, description: g.description, datePublished: g.updated, dateModified: g.updated,
          author: { "@type": "Organization", name: AUTHOR }, publisher: { "@type": "Organization", name: AUTHOR },
          mainEntityOfPage: site ? `${site}${path}` : path, inLanguage: "en-KE" },
        faqLd(g.faq),
      ],
      html: render(path, <GuidePage />, "/guides/:slug"),
    });
  }
  return out;
}
