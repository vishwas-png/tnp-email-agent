// The built site is served by the API itself, so its calls need no address (same origin).
export const API_URL = import.meta.env.VITE_API_URL ?? (import.meta.env.DEV ? "http://localhost:8000" : "");

export class AuthError extends Error {}

// Shared promise: if several requests get a 401 at once, they all wait for one refresh.
let refreshing = null;

function refreshSession() {
  if (!refreshing) {
    refreshing = fetch(`${API_URL}/refresh-token`, { method: "POST", credentials: "include" })
      .then((response) => response.ok)
      .catch(() => false)
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

// Every API call goes through here: sends cookies, refreshes once on 401, retries once.
// A second 401 means the session is really over, so the auth context shows the login page.
async function apiRequest(path, options = {}) {
  const request = () => fetch(`${API_URL}${path}`, { ...options, credentials: "include" });

  let response = await request();
  if (response.status === 401 && (await refreshSession())) {
    response = await request();
  }
  if (response.status === 401) {
    window.dispatchEvent(new Event("auth:expired"));
    throw new AuthError("Not logged in");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    // FastAPI puts a readable message in "detail" (a list for validation errors, which we skip).
    const detail = typeof body?.detail === "string" ? body.detail : null;
    throw new Error(detail ?? `Request failed (${response.status})`);
  }
  return response;
}

export async function apiFetch(path, options) {
  return (await apiRequest(path, options)).json();
}

function parseEvent(block) {
  const event = {};
  for (const line of block.split("\n")) {
    if (line.startsWith("event: ")) event.name = line.slice(7);
    if (line.startsWith("data: ")) event.data = JSON.parse(line.slice(6));
  }
  return event;
}

// Reads the answer as it is written. EventSource cannot be used: it only sends GET requests.
// Calls onEvent({ name, data }) for sources, token, done and error.
export async function streamChat({ message, history, signal, onEvent }) {
  const response = await apiRequest("/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, history }),
    signal,
  });

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let finished = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    // A network chunk can end in the middle of an event, so keep the unfinished part.
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop();
    for (const event of blocks.map(parseEvent)) {
      if (event.name === "done" || event.name === "error") finished = true;
      onEvent(event);
    }
  }
  if (!finished) throw new Error("The connection was lost before the answer finished.");
}

export function postJson(path, body) {
  return apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
