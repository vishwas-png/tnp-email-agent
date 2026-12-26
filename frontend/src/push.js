import { postJson } from "./api";

const ASKED_KEY = "notificationsAsked";

function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const rawData = atob(base64);
  return Uint8Array.from([...rawData].map((char) => char.charCodeAt(0)));
}

export function notificationsSupported() {
  return "Notification" in window && "serviceWorker" in navigator && "PushManager" in window;
}

// "default" (not asked yet), "granted", "denied", or "unsupported"
export function getPermission() {
  return notificationsSupported() ? Notification.permission : "unsupported";
}

// Shared promise: two calls at once (React StrictMode runs effects twice in development)
// would both try to insert the same device, and the second would fail.
let saving = null;

export function subscribeAndSave() {
  saving ??= subscribeThisDevice().finally(() => {
    saving = null;
  });
  return saving;
}

// The browser's own messages are vague, so name the step that failed.
export function pushErrorText(error) {
  console.error("Push setup failed:", error);
  if (error.name === "AbortError") return "Your browser could not reach its push service. Check browser settings, VPN or firewall.";
  if (error.name === "NotAllowedError") return "Notifications are blocked for this site or browser.";
  return `Could not register this device: ${error.message}`;
}

// Reuses this browser's existing subscription if there is one. The backend
// upserts by endpoint, so calling this on every visit is safe.
async function subscribeThisDevice() {
  const registration = await navigator.serviceWorker.ready;
  const subscription =
    (await registration.pushManager.getSubscription()) ||
    (await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(import.meta.env.VITE_VAPID_PUBLIC_KEY),
    }));

  const { endpoint, keys } = subscription.toJSON();
  await postJson("/save-subscription", { endpoint, p256dh: keys.p256dh, auth: keys.auth });
}

export async function enableNotifications() {
  const permission = await Notification.requestPermission();
  if (permission === "granted") {
    await subscribeAndSave();
  }
  return permission;
}

// Auto-prompt only once per browser, so we do not nag on every visit.
// localStorage can throw (private mode, blocked storage), so guard it.
export function alreadyAsked() {
  try {
    return localStorage.getItem(ASKED_KEY) === "1";
  } catch {
    return true;
  }
}

export function markAsked() {
  try {
    localStorage.setItem(ASKED_KEY, "1");
  } catch {
    // ignore: worst case we ask again next visit
  }
}
