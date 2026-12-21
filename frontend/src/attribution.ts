/** Where a visitor first came from, so Avinaya can see which posts, agents and school websites bring schools in.
 * Only the link's campaign words are kept, on this device, for 90 days: never who the visitor is. */
const KEY = "eb_source";
const DAYS = 90;
const CLEAN = /[^a-z0-9_.-]/g;

type Saved = { source: string; agent?: string; at: number };

const word = (v: string | null) => (v || "").toLowerCase().replace(CLEAN, "").slice(0, 24);

function read(): Saved | null {
  try {
    const s = JSON.parse(localStorage.getItem(KEY) || "null") as Saved | null;
    return s && Date.now() - s.at < DAYS * 864e5 ? s : null;
  } catch {
    return null;
  }
}

/** Called once when the app opens. The first link that brought the visitor wins; an agent's link always counts. */
export function captureSource(): void {
  const q = new URLSearchParams(location.search);
  const agent = word(q.get("agent")).toUpperCase();
  const utm = [q.get("utm_source"), q.get("utm_medium"), q.get("utm_campaign")].map(word);
  let source = "";
  if (agent) source = `agent:${agent.toLowerCase()}`;
  else if (utm[0]) source = `utm:${utm.filter(Boolean).join("/")}`;
  const had = read();
  if (!source) {
    if (had) return;
    const from = document.referrer ? new URL(document.referrer).hostname.replace(/^www\./, "") : "";
    if (!from || from === location.hostname) return;
    source = `ref:${word(from)}`;
  }
  if (had && !agent) return;
  try {
    localStorage.setItem(KEY, JSON.stringify({ source, agent: agent || had?.agent, at: Date.now() }));
  } catch {
    /* private browsing: nothing kept */
  }
}

export const savedSource = (): string | null => read()?.source || null;
export const savedAgent = (): string => read()?.agent || "";
