export type Json = any; // eslint-disable-line @typescript-eslint/no-explicit-any

const TOKEN_KEY = "eb_token";
export const PLATFORM_KEY = "eb_platform_token";

/** Calls for ElimuBora's partner portal (admins and agents), with its own token. */
export const papi = <T = Json>(path: string, opts: { method?: string; body?: Json } = {}) =>
  api<T>(`/platform${path}`, { ...opts, token: localStorage.getItem(PLATFORM_KEY) || "" });

export const session = {
  get token() {
    return localStorage.getItem(TOKEN_KEY);
  },
  set(token: string) {
    localStorage.setItem(TOKEN_KEY, token);
  },
  clear() {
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
type Queued = { id: string; path: string; method: string; body: Json; label: string };

export const outbox = {
  list(): Queued[] {
    return JSON.parse(localStorage.getItem(QUEUE_KEY) || "[]");
  },
  add(item: Omit<Queued, "id">) {
    const q = outbox.list();
    q.push({ ...item, id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}` });
    localStorage.setItem(QUEUE_KEY, JSON.stringify(q));
    window.dispatchEvent(new Event("eb-outbox"));
  },
  async flush(): Promise<number> {
    let sent = 0;
    for (const item of outbox.list()) {
      try {
        await api(item.path, { method: item.method, body: item.body });
        localStorage.setItem(QUEUE_KEY, JSON.stringify(outbox.list().filter((x) => x.id !== item.id)));
        sent++;
      } catch (e) {
        if (e instanceof ApiError && e.status < 500 && e.status !== 402) { // 402: read-only until ElimuBora is paid; keep it
          // the server rejected it; drop so it doesn't block the queue forever
          localStorage.setItem(QUEUE_KEY, JSON.stringify(outbox.list().filter((x) => x.id !== item.id)));
        } else break;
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
    return "saved";
  } catch (e) {
    if (e instanceof ApiError) throw e;
    outbox.add({ path, method, body, label });
    return "queued";
  }
}
