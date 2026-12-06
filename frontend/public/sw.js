// Argos service worker: Web Push only (no offline cache). Payloads are
// {title, body, url}; url is an app path such as "/approvals", opened under this
// worker's scope so the PWA works at /argos/ behind tailscale serve too.
self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { body: event.data ? event.data.text() : "" };
  }
  event.waitUntil(
    self.registration.showNotification(data.title || "Argos", {
      body: data.body || "",
      icon: "favicon.svg",
      data: { url: data.url || "/" },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const path = String(event.notification.data?.url || "/").replace(/^\/+/, "");
  const target = new URL(path, self.registration.scope);
  if (target.origin !== self.location.origin) return;
  event.waitUntil(
    self.clients
      .matchAll({ type: "window", includeUncontrolled: true })
      .then((windows) => {
        const open = windows.find((w) =>
          w.url.startsWith(self.registration.scope),
        );
        if (open)
          return open
            .focus()
            .then((w) => w.navigate(target.href))
            .catch(() => self.clients.openWindow(target.href));
        return self.clients.openWindow(target.href);
      }),
  );
});
