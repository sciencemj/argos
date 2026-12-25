import { basePath } from "./api";
import { t } from "./i18n";

/** Web Push needs a service worker, PushManager and a secure page (https or localhost).
 * The desktop app's WKWebView has none of these; it uses macOS notifications instead. */
export const pushSupported = () =>
  typeof window !== "undefined" &&
  window.isSecureContext &&
  "serviceWorker" in navigator &&
  "PushManager" in window &&
  "Notification" in window;

/** Registered once at start, scoped to the app's path (/argos/ in dev, / when built). */
export function registerServiceWorker() {
  if (!pushSupported()) return;
  navigator.serviceWorker
    .register(`${basePath}/sw.js`, { scope: `${basePath}/` })
    .catch(() => {
      // No worker: push stays off and Settings says so.
    });
}

const toBytes = (b64url: string) => {
  const raw = atob(
    b64url.replace(/-/g, "+").replace(/_/g, "/") +
      "=".repeat((4 - (b64url.length % 4)) % 4),
  );
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
};

export async function currentSubscription(): Promise<PushSubscription | null> {
  if (!pushSupported()) return null;
  const registration = await navigator.serviceWorker.getRegistration(
    `${basePath}/`,
  );
  return (await registration?.pushManager.getSubscription()) ?? null;
}

/** Asks for permission and subscribes this browser with the server's VAPID key. */
export async function subscribe(vapidKey: string) {
  if ((await Notification.requestPermission()) !== "granted")
    throw new Error(
      t(
        "알림 권한을 허용해 주세요.",
        "Allow notifications in your browser first.",
      ),
    );
  const registration = await navigator.serviceWorker.ready;
  const subscription = await registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: toBytes(vapidKey),
  });
  const json = subscription.toJSON();
  return {
    endpoint: subscription.endpoint,
    keys: { p256dh: json.keys?.p256dh ?? "", auth: json.keys?.auth ?? "" },
  };
}
