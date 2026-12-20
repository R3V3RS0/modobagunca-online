/* Service Worker — Modo Bagunça v25 Lite — assets versionados e cache offline por arquivo
   HTML sempre da rede (cai no cache só offline). O sw.js antigo (mbg-cache-v15, da v15)
   guardava o HTML para sempre e travava o site numa versão velha. */
const CACHE = "mbg-v25-lite";
const ESSENCIAIS = ["/", "/index.html",
  "/assets/css/site.v25-6c81a7c45fc0.css",
  "/assets/js/01-core-engine.v25-5872e7e999.js",
  "/assets/js/02-layout.v25-d61fcda124.js",
  "/assets/js/03-board-ui.v25-76af1bf0a9.js",
  "/assets/js/04-online-accessibility-sync.v25-6bdf3215a8.js",
  "/assets/js/05-confirm-actions.v25-9d95a7f27d.js",
  "/assets/js/06-mobile-ui-v4.v25-8b37686f7d.js",
  "/assets/js/07-mobile-ui-v7.v25-4b0209c213.js",
  "/assets/js/08-online-room.v25-835681a90a.js",
  "/assets/js/09-game-presets.v25-8dc23037d7.js",
  "/assets/js/10-pwa-update.v25-3231cbb9cc.js",
  "/assets/js/11-board-art.v25-f1cba6f876.js",
  "/assets/js/12-round-fixes.v25-8ce93dbef4.js",
  "/assets/js/13-herd-game.v25-fdd5fa0401.js",
  "/assets/js/14-pato-online-ui.v25-a2c82393e7.js"
];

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
