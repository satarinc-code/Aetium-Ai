// Aetium PWA: เก็บเฉพาะไฟล์หน้าตา (ไม่เก็บข้อมูลแชต/API) ให้เปิดแอปจากหน้าจอหลักได้เร็ว
const CACHE = "aetium-shell-v2610";
const SHELL = ["/static/style.css", "/static/tech.css", "/static/common.js", "/static/aetium.ico", "/static/icon-192.png", "/static/logo.svg"];
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())); });
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || !u.pathname.startsWith("/static/")) return;
  // ไฟล์หน้าตา: ใช้ของใหม่จากเซิร์ฟเวอร์ก่อน ถ้าออฟไลน์ใช้ที่เก็บไว้
  e.respondWith(fetch(e.request).then(r => { const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); return r; })
    .catch(() => caches.match(e.request)));
});
