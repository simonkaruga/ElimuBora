// Offline shell: the app opens with no signal, and installs as a desktop or phone app.
// The app's own files (/assets/..., named by their content) are kept for good and served from here first. Pages
// are fetched fresh when possible and fall back to the kept copy. API answers are never kept here: the app keeps
// the last good copy of each page itself, per signed-in person, and clears it on sign-out.
const CACHE = "elimubora-shell-v4";
const SHELL = ["/", "/app.html", "/brand/mark-64.png", "/manifest.webmanifest"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

const keep = (req, res) => {
  if (res.ok && res.type === "basic") { // never an error page, never another site's answer
    const copy = res.clone();
    caches.open(CACHE).then((c) => c.put(req, copy));
  }
  return res;
};

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/api") || url.pathname.startsWith("/iclock")) return;
  if (url.pathname.startsWith("/assets/")) {
    e.respondWith(caches.match(e.request).then((hit) => hit || fetch(e.request).then((res) => keep(e.request, res))));
    return;
  }
  e.respondWith(
    fetch(e.request)
      .then((res) => keep(e.request, res))
      .catch(() => caches.match(e.request).then((r) => r || (e.request.mode === "navigate" ? caches.match("/app.html") : Response.error())))
  );
});
