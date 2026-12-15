// Calls to the backend's HTTP API. Errors look like { detail: { code, message, hint } } there;
// they come back as an Error with .message, .hint and .code, so pages can show both texts.
import { API_URL } from "./config";
import { SERVER_LANGUAGE, translate } from "../i18n";
import { rateLimitWait, sleep } from "./rateLimit";

// A request the server refused for its rate (429 rate_limited, backend/api/ratelimit.py) was not
// handled at all, so it is sent again as it is, after the server's Retry-After (rateLimit.js), up
// to RATE_LIMIT_TRIES times; only then does it fail, with the server's message and hint.
const RATE_LIMIT_TRIES = 4;

async function send(method, path, body) {
  for (let attempt = 1; ; attempt++) {
    const res = await fetch(`${API_URL}${path}`, {
      method,
      body,
      headers: body && !(body instanceof FormData) ? { "Content-Type": "application/json" } : undefined,
    });
    const json = await res.json().catch(() => null);
    if (res.ok) return json;
    const detail = json?.detail;
    const wait = rateLimitWait(res.status, detail?.code, res.headers.get("Retry-After"));
    if (wait !== null && attempt < RATE_LIMIT_TRIES) {
      await sleep(wait);
      continue;
    }
    const error = new Error(detail?.message ?? `HTTP ${res.status}`);
    error.hint = detail?.hint;
    error.code = detail?.code;
    error.status = res.status;
    if (detail?.message) error.lang = SERVER_LANGUAGE; // the server's words (its message and hint)
    if (wait !== null) error.retryAfterMs = wait;
    throw error;
  }
}

export const get = (path) => send("GET", path);
export const del = (path) => send("DELETE", path); // 204: resolves to null
export const post = (path, data) => send("POST", path, data === undefined ? undefined : data instanceof FormData ? data : JSON.stringify(data));

// An error for the page. fetch() itself fails (a TypeError, worded by each browser: "Failed to
// fetch", "Load failed", "NetworkError when…") when the server cannot be reached at all: offline,
// a dead connection, the server down. Say that, not the browser's words.
export function errorText(err) {
  if (err instanceof TypeError && /fetch|load failed|network/i.test(err.message)) {
    return translate(navigator.onLine === false ? "scans.http.offline" : "scans.http.unreachable");
  }
  return err?.message ?? String(err);
}
