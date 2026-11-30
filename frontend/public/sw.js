// Only navigations use the offline notice. Catalogs, media and credentials stay out of Cache Storage.
self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url)
  if (event.request.mode === 'navigate' && url.origin === self.location.origin && url.pathname === '/') {
    event.respondWith(fetch(event.request).catch(() => new Response(
      '<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Photocull</title><h1>Photocull</h1><p>サーバーに接続できません。接続を確認して再読み込みしてください。</p><a href="/?view=browser">再読み込み / Retry</a></html>',
      { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' } },
    )))
  }
})
