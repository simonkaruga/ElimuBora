// After `vite build` and the server build of src/entry-server.tsx: write each public page into dist as real HTML,
// with its own title, description, link previews and structured data. dist/app.html keeps the empty shell, which
// nginx serves for every other address (the signed-in app), so nobody sees a public page flash first.
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

process.env.NODE_ENV = "production"; // React's server renderer, without its development warnings
const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(root, "dist");
const ssr = join(root, "dist-ssr");
const site = (process.env.VITE_SITE_URL || "").replace(/\/+$/, "");

const attr = (s) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const text = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const json = (o) => JSON.stringify({ "@context": "https://schema.org", ...o }).replace(/</g, "\\u003c");

function swap(html, re, to, what) {
  if (!re.test(html)) throw new Error(`prerender: could not find ${what} in index.html`);
  return html.replace(re, to);
}

const shell = readFileSync(join(dist, "index.html"), "utf8");
writeFileSync(join(dist, "app.html"), shell);
const { pages } = await import(pathToFileURL(join(ssr, "entry-server.js")).href);

for (const p of pages(site)) {
  const url = `${site}${p.path === "/" ? "/" : p.path}`;
  let html = shell;
  html = swap(html, /<title>[^<]*<\/title>/, `<title>${text(p.title)}</title>`, "the title");
  html = swap(html, /(<meta name="description" content=")[^"]*(")/, `$1${attr(p.description)}$2`, "the description");
  html = swap(html, /(<meta property="og:title" content=")[^"]*(")/, `$1${attr(p.title)}$2`, "og:title");
  html = swap(html, /(<meta property="og:description" content=")[^"]*(")/, `$1${attr(p.description)}$2`, "og:description");
  html = swap(html, /(<meta property="og:url" content=")[^"]*(")/, `$1${attr(url)}$2`, "og:url");
  html = swap(html, /(<link rel="canonical" href=")[^"]*(")/, `$1${attr(url)}$2`, "the canonical link");
  if (p.jsonld.length) {
    const ld = p.jsonld.map((o) => `<script type="application/ld+json">${json(o)}</script>`).join("\n    ");
    html = swap(html, /<\/head>/, `    ${ld}\n  </head>`, "</head>");
  }
  html = swap(html, /<div id="root"><\/div>/, `<div id="root">${p.html}</div>`, "the root element");
  const file = p.path === "/" ? join(dist, "index.html") : join(dist, p.path.slice(1), "index.html");
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, html);
  console.log(`prerendered ${p.path}`);
}
rmSync(ssr, { recursive: true, force: true });
