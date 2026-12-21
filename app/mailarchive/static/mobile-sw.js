// Navigation only. Never persist messages, attachments or session responses.
self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.mode !== "navigate" || new URL(request.url).pathname !== new URL(self.registration.scope).pathname) return;
  event.respondWith(fetch(request).catch(() => new Response(
    self.navigator.language.startsWith("it") ? "Connessione assente. Riconnettiti e ricarica la pagina." :
      "Offline. Reconnect and reload the page.",
    {status:503,headers:{"Content-Type":"text/plain; charset=utf-8","Cache-Control":"no-store"}}
  )));
});
