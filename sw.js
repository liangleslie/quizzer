/* Service Worker for AIGP Governance Quizzer (Offline-First iPad PWA) */

const CACHE_NAME = "aigp-quizzer-v1";

const PRECACHE_ASSETS = [
  "./",
  "./index.html",
  "./styles.css",
  "./app.js",
  "./manifest.webmanifest",
  "./icon-192.png",
  "./icon-512.png",
  "./question_bank_2026_mock_1.json",
  "./question_bank_2026_mock_2.json",
  "./question_bank_2026_mock_3.json",
  "./question_bank_2024.json",
  "./question_bank_straits_interactive.json",
  "./question_bank_online_sourced.json"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  event.respondWith(
    caches.open(CACHE_NAME).then(async (cache) => {
      const cached = await cache.match(req, { ignoreSearch: true });
      if (cached) {
        // Stale-while-revalidate when online
        fetch(req).then((fresh) => {
          if (fresh && fresh.ok) cache.put(req, fresh.clone());
        }).catch(() => {});
        return cached;
      }
      try {
        const net = await fetch(req);
        if (net && net.ok) {
          cache.put(req, net.clone());
        }
        return net;
      } catch (err) {
        if (req.mode === "navigate") {
          const fallback = await cache.match("./index.html");
          if (fallback) return fallback;
        }
        throw err;
      }
    })
  );
});

self.addEventListener("message", (event) => {
  if (!event.data || event.data.type !== "PRELOAD_ALL") return;

  const replyPort = event.ports && event.ports[0];
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    let cachedCount = 0;
    const errors = [];

    for (const asset of PRECACHE_ASSETS) {
      try {
        const res = await fetch(asset, { cache: "reload" });
        if (res && res.ok) {
          await cache.put(asset, res.clone());
          cachedCount += 1;
        } else {
          errors.push(`${asset}: HTTP ${res ? res.status : "error"}`);
        }
      } catch (err) {
        const existing = await cache.match(asset, { ignoreSearch: true });
        if (existing) {
          cachedCount += 1;
        } else {
          errors.push(`${asset}: ${err.message}`);
        }
      }
    }

    const payload = {
      type: "PRELOAD_RESULT",
      ok: cachedCount === PRECACHE_ASSETS.length,
      cachedCount,
      totalCount: PRECACHE_ASSETS.length,
      errors
    };

    if (replyPort) {
      replyPort.postMessage(payload);
    } else if (event.source) {
      event.source.postMessage(payload);
    }
  })());
});
