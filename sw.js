/* Service Worker — Modo Bagunça v20.4-nuvem-b62baac326
   HTML sempre da rede (cai no cache só offline). O sw.js antigo (mbg-cache-v15, da v15)
   guardava o HTML para sempre e travava o site numa versão velha. */
const CACHE = "mbg-nuvem-v20.4-nuvem-b62baac326";
const ESSENCIAIS = ["/", "/index.html"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ESSENCIAIS).catch(() => {})).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET") return;
  const u = new URL(e.request.url);
  if (u.origin !== location.origin) return;
  if (u.pathname === "/sw.js" || u.pathname.startsWith("/ws") ||
      u.pathname.indexOf("/feedback") === 0 || u.pathname === "/evento" ||
      u.pathname.indexOf("/api/") === 0) return;
  if (e.request.mode === "navigate" || u.pathname === "/" || u.pathname.endsWith(".html")) {
    e.respondWith(
      fetch(e.request, { cache: "no-store" })
        .then((r) => {
          if (r && r.ok) { const cp = r.clone(); caches.open(CACHE).then((c) => c.put("/index.html", cp)); }
          return r;
        })
        .catch(() => caches.match("/index.html").then((r) => r || caches.match("/")))
    );
    return;
  }
  e.respondWith(
    caches.match(e.request).then((r) => r || fetch(e.request).then((res) => {
      if (res && res.ok) { const cp = res.clone(); caches.open(CACHE).then((c) => c.put(e.request, cp)); }
      return res;
    }))
  );
});
