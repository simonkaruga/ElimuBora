export type Json = any; // eslint-disable-line @typescript-eslint/no-explicit-any

const TOKEN_KEY = "eb_token";
export const PLATFORM_KEY = "eb_platform_token";

/** Calls for ElimuBora's partner portal (admins and agents), with its own token. */
export const papi = <T = Json>(path: string, opts: { method?: string; body?: Json } = {}) =>
  api<T>(`/platform${path}`, { ...opts, token: localStorage.getItem(PLATFORM_KEY) || "" });

const SUPPORT_KEY = "eb_support_token"; // an Avinaya support view: this tab only, never saved for later

export const session = {
  get token() {
    return sessionStorage.getItem(SUPPORT_KEY) || localStorage.getItem(TOKEN_KEY);
  },
  get support() {
    return !!sessionStorage.getItem(SUPPORT_KEY);
  },
  startSupport(token: string) {
    sessionStorage.setItem(SUPPORT_KEY, token);
  },
  set(token: string) {
    localStorage.setItem(TOKEN_KEY, token);
  },
  clear() {
    if (sessionStorage.getItem(SUPPORT_KEY)) {
      sessionStorage.removeItem(SUPPORT_KEY); // leave the person's own school session alone
      return;
    }
    localStorage.removeItem(TOKEN_KEY);
    Object.keys(localStorage).filter((k) => k.startsWith("eb_cache:")).forEach((k) => localStorage.removeItem(k));
  },
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function detail(body: Json): string {
  if (!body) return "Something went wrong";
  if (typeof body.detail === "string") return body.detail;
  if (Array.isArray(body.detail)) return body.detail.map((d: Json) => `${(d.loc || []).slice(-1)[0]}: ${d.msg}`).join("; ");
  return "Something went wrong";
}

export async function api<T = Json>(path: string, opts: { method?: string; body?: Json; form?: FormData; token?: string } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  const token = opts.token ?? session.token;
  if (token) headers.Authorization = `Bearer ${token}`;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const res = await fetch(`/api${path}`, { method: opts.method || (body ? "POST" : "GET"), headers, body });
  if (res.status === 401 && path.startsWith("/platform/") && path !== "/platform/login") {
    localStorage.removeItem(PLATFORM_KEY); // the partner portal has its own session
    if (location.pathname !== "/platform") location.href = "/platform";
  } else if (res.status === 401 && !["/auth/login", "/auth/learner-login", "/platform/login"].includes(path)) {
    // an answer to an older request: this device has a newer session since (password changed, others signed out)
    if (opts.token === undefined && token !== session.token) throw new ApiError(401, "Please try again");
    if (session.support) { // the support view ended (time, the school, or Avinaya): close it down
      session.clear();
      location.href = "/platform";
      throw new ApiError(401, "The support view has ended");
    }
    if (token) sessionStorage.setItem("eb_bye", "1"); // the sign-in page says why they are back there
    session.clear();
    if (!location.pathname.startsWith("/login")) location.href = "/login";
  }
  const isJson = res.headers.get("content-type")?.includes("application/json");
  const data = isJson ? await res.json() : await res.text();
  if (!res.ok) throw new ApiError(res.status, isJson ? detail(data) : String(data));
  return data as T;
}

/** GET with a localStorage fallback, so the last good data shows when offline. */
export async function cachedGet<T = Json>(path: string): Promise<{ data: T; offline: boolean }> {
  const key = `eb_cache:${path}`;
  try {
    const data = await api<T>(path);
    localStorage.setItem(key, JSON.stringify({ at: Date.now(), data }));
    return { data, offline: false };
  } catch (e) {
    const hit = localStorage.getItem(key);
    if (hit && (!(e instanceof ApiError) || e.status >= 500)) return { data: JSON.parse(hit).data, offline: true };
    throw e;
  }
}

// ----- the last good copy of each page, for when the connection drops -----
const PAGE_CACHE = "eb_cache:"; // cleared on sign-out (session.clear), so a shared computer keeps nothing
const PAGE_MAX = 200_000; // characters: bigger answers (long lists, exports) are not kept

const pageKey = (path: string) => `${PAGE_CACHE}${who() ?? "-"}:${path}`;

function keep(path: string, data: unknown) {
  if (session.support) return; // an Avinaya support view leaves nothing behind
  const text = JSON.stringify({ at: Date.now(), data });
  if (text.length > PAGE_MAX) return;
  try {
    localStorage.setItem(pageKey(path), text);
  } catch { // full: drop the oldest half of the saved pages and try once more
    const saved = Object.keys(localStorage).filter((k) => k.startsWith(PAGE_CACHE))
      .map((k) => { try { return [k, JSON.parse(localStorage.getItem(k) || "{}").at || 0] as const; } catch { return [k, 0] as const; } })
      .sort((a, b) => a[1] - b[1]);
    saved.slice(0, Math.ceil(saved.length / 2)).forEach(([k]) => localStorage.removeItem(k));
    try { localStorage.setItem(pageKey(path), text); } catch { /* still too full: skip */ }
  }
}

/** GET for a page: the answer is kept, and when the network is down the kept copy is given with when it was saved. */
export async function pageGet<T = Json>(path: string): Promise<{ data: T; savedAt: number | null }> {
  try {
    const data = await api<T>(path);
    keep(path, data);
    return { data, savedAt: null };
  } catch (e) {
    if (e instanceof ApiError && e.status < 500) throw e;
    const hit = localStorage.getItem(pageKey(path));
    if (!hit) throw e instanceof ApiError ? e : new Error("You are offline and this page has not been opened on this device before.");
    const saved = JSON.parse(hit);
    return { data: saved.data as T, savedAt: saved.at };
  }
}

/** An image the API only gives to signed-in users, as a URL an <img> can show. Free it with URL.revokeObjectURL. */
export async function imageUrl(path: string): Promise<string | null> {
  const res = await fetch(`/api${path}`, { headers: { Authorization: `Bearer ${session.token}` } });
  if (!res.ok) return null;
  return URL.createObjectURL(await res.blob());
}

export async function download(path: string, filename: string) {
  const res = await fetch(`/api${path}`, { headers: { Authorization: `Bearer ${session.token}` } });
  if (!res.ok) throw new ApiError(res.status, "Download failed");
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

// ----- offline write queue (attendance, marks) -----
const QUEUE_KEY = "eb_queue";
type Queued = { id: string; path: string; method: string; body: Json; label: string; who?: number; refused?: string };

/** Which membership is signed in on this device. Work saved offline is only ever sent by whoever did it. */
const who = (): number | undefined => {
  try {
    return JSON.parse(localStorage.getItem("eb_me") || "null")?.active.membership_id;
  } catch {
    return undefined;
  }
};

/** The same class list saved twice (a register, a mark sheet) has the same key; null for anything else. */
const listKey = (x: Pick<Queued, "path" | "body">): string | null => {
  if (!Array.isArray(x.body?.marks)) return null;
  const ids = x.body.marks.map((m: Json) => m.learner_id).sort((a: number, b: number) => a - b);
  return JSON.stringify([x.path, x.body.stream_id, x.body.day, x.body.subject_id, ids]);
};

export const outbox = {
  all(): Queued[] {
    return JSON.parse(localStorage.getItem(QUEUE_KEY) || "[]");
  },
  /** What the person signed in now has waiting. */
  list(): Queued[] {
    const me = who();
    return outbox.all().filter((x) => x.who === undefined || x.who === me);
  },
  /** Saved offline but turned down by the server: kept, with the reason, until the person deals with it. */
  refused(): Queued[] {
    return outbox.list().filter((x) => x.refused);
  },
  drop(id: string) {
    localStorage.setItem(QUEUE_KEY, JSON.stringify(outbox.all().filter((x) => x.id !== id)));
    window.dispatchEvent(new Event("eb-outbox"));
  },
  retry(id: string) {
    localStorage.setItem(QUEUE_KEY, JSON.stringify(outbox.all().map((x) => (x.id === id ? { ...x, refused: undefined } : x))));
    return outbox.flush();
  },
  /** Forget older copies of the same register or mark sheet: the one being saved now replaces them. */
  supersede(item: Pick<Queued, "path" | "method" | "body">) {
    const me = who(), key = listKey(item), all = outbox.all();
    const keep = all.filter((x) => !key || x.who !== me || listKey(x) !== key);
    if (keep.length === all.length) return;
    localStorage.setItem(QUEUE_KEY, JSON.stringify(keep));
    window.dispatchEvent(new Event("eb-outbox"));
  },
  add(item: Omit<Queued, "id" | "who" | "refused">) {
    outbox.supersede(item);
    const q = outbox.all();
    q.push({ ...item, who: who(), id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}` });
    localStorage.setItem(QUEUE_KEY, JSON.stringify(q));
    window.dispatchEvent(new Event("eb-outbox"));
  },
  async flush(): Promise<number> {
    let sent = 0;
    for (const item of outbox.list().filter((x) => !x.refused)) {
      try {
        await api(item.path, { method: item.method, body: item.body });
        outbox.drop(item.id);
        sent++;
      } catch (e) {
        if (!(e instanceof ApiError) || e.status >= 500 || e.status === 401 || e.status === 429) break; // try later
        if (e.status === 402 || e.status === 403) continue; // not now (plan, unpaid, two-step sign-in): keep it, do the rest
        const why = e.message;
        localStorage.setItem(QUEUE_KEY, JSON.stringify(outbox.all().map((x) => (x.id === item.id ? { ...x, refused: why } : x))));
      }
    }
    window.dispatchEvent(new Event("eb-outbox"));
    return sent;
  },
};

/** Save now if online, otherwise queue it for when the connection returns. */
export async function saveOrQueue(path: string, method: string, body: Json, label: string): Promise<"saved" | "queued"> {
  if (!navigator.onLine) {
    outbox.add({ path, method, body, label });
    return "queued";
  }
  try {
    await api(path, { method, body });
    outbox.supersede({ path, method, body }); // an older copy still waiting must not overwrite this one later
    return "saved";
  } catch (e) {
    if (e instanceof ApiError) throw e;
    outbox.add({ path, method, body, label });
    return "queued";
  }
}

// ----- errors in this browser -----
let reported = 0;

/** Tell ElimuBora about a fault in the app itself: where it happened, never what was on the screen. */
export function reportError(err: unknown) {
  const e = err instanceof Error ? err : new Error(String(err));
  if (e instanceof ApiError || !navigator.onLine || reported >= 5) return; // the server knows about its own
  reported++;
  const token = session.token || localStorage.getItem(PLATFORM_KEY);
  if (!token) return;
  fetch("/api/errors/browser", {
    method: "POST", keepalive: true,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ kind: e.name.slice(0, 200), message: e.message.slice(0, 1000), page: location.pathname.slice(0, 500), stack: (e.stack || "").slice(0, 8000) }),
  }).catch(() => undefined);
}
