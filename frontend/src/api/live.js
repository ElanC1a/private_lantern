// Live scanning: the first page that talks to the real backend (no mocks).
//
//   1. createScan()                  POST /api/scans                  → { id, status: "collecting" }
//   2. openLiveSession(id, handlers) POST /live/http/scans/{id}/...    — send frames, get feedback
//   3. session.finish()              the server answers "finished" and closes the session
//   4. processScan(id)               POST /api/scans/{id}/process     → status "processing"
//   5. getScan(id) every few seconds GET  /api/scans/{id}             → ok / incomplete / failed
//      meanwhile: scan.progress (current step) and scan.preview.version; on a new version,
//   6. getPreview(id)                GET  /api/scans/{id}/preview     → the model so far (binary)
//
// Messages (backend/live/protocol.py):
//   client → server  a frame: [4-byte big-endian header length][UTF-8 JSON header][JPEG]
//   server → client  JSON   ready | frame | progress | structure | pose | finished | error
import { API_URL } from "./config";
import { get, post } from "./http";
import { rateLimitWait, sleep } from "./rateLimit";

export const createScan = () => post("/api/scans");
export const processScan = (id) => post(`/api/scans/${id}/process`);
export const getScan = (id) => get(`/api/scans/${id}`);

// One frame as the live service expects it.
async function encodeFrame(jpeg, header) {
  const json = new TextEncoder().encode(JSON.stringify(header));
  const image = new Uint8Array(await jpeg.arrayBuffer());
  const message = new Uint8Array(4 + json.length + image.length);
  new DataView(message.buffer).setUint32(0, json.length, false); // big-endian
  message.set(json, 4);
  message.set(image, 4 + json.length);
  return message.buffer;
}

// The live session over HTTP (backend/live/app.py): POST .../start, POST .../frames (the binary
// frame message) and POST .../finish answer with { messages: [...] }, everything that came up
// since the last request; GET .../messages every second fetches messages between frames.
// handlers: { onMessage(message), onClose(event) }. Returns { isOpen, sendFrame, finish, close }.
// A request the server refuses for its rate (429, backend/api/ratelimit.py) does not end the
// session: frames and message polls are skipped until its Retry-After has passed (a frame less,
// the scan goes on), start and finish are sent again then.
const POLL_MS = 1000;
const RATE_LIMIT_TRIES = 4;

export function openLiveSession(scanId, { onMessage, onClose }) {
  const base = `${API_URL}/live/http/scans/${scanId}`;
  let open = false;
  let closed = false;
  let poll = null;
  let quietUntil = 0; // rate-limited: no frames or polls before then

  async function call(method, path, body, attempt = 1) {
    let res;
    try {
      res = await fetch(`${base}${path}`, { method, body, headers: body ? { "Content-Type": "application/octet-stream" } : undefined });
    } catch {
      return fail({ code: "network" });
    }
    const json = await res.json().catch(() => null);
    const wait = rateLimitWait(res.status, json?.detail?.code, res.headers.get("Retry-After"));
    if (wait !== null) {
      quietUntil = Date.now() + wait;
      if (path === "/frames" || path === "/messages") return false;
      if (attempt < RATE_LIMIT_TRIES) return sleep(wait).then(() => call(method, path, body, attempt + 1));
    }
    for (const message of json?.messages ?? []) onMessage(message);
    if (!res.ok) fail({ code: `HTTP ${res.status}` });
    return true;
  }
  const quiet = () => Date.now() < quietUntil;

  function fail(event) {
    if (closed) return;
    closed = true;
    open = false;
    clearInterval(poll);
    onClose(event);
  }

  call("POST", "/start").then(() => {
    if (closed) return;
    open = true;
    poll = setInterval(() => open && !quiet() && call("GET", "/messages"), POLL_MS);
  });

  return {
    isOpen: () => open,
    // Resolves to false when the frame was not taken (the session closed, or rate-limited): no
    // "frame" message will answer it.
    async sendFrame(jpeg, header) {
      if (!open || quiet()) return false;
      return (await call("POST", "/frames", await encodeFrame(jpeg, header))) !== false;
    },
    finish() {
      if (!open) return;
      open = false;
      clearInterval(poll);
      call("POST", "/finish").then(() => (closed = true)); // the answer ends with "finished"
    },
    close() {
      closed = true;
      clearInterval(poll);
      if (open) fetch(base, { method: "DELETE" }).catch(() => {});
      open = false;
    },
  };
}

// The newest preview of the model while it is built (backend/reconstruction/preview.py):
// little-endian header "LPV1", version, N points, M cameras; float32 N×3 positions,
// float32 M×3 camera centres, uint8 N×3 colours. Fetch it when scan.preview.version changes.
export async function getPreview(id) {
  const res = await fetch(`${API_URL}/api/scans/${id}/preview`, { cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return decodePreview(await res.arrayBuffer());
}

// The same, from the bytes of a preview (also used for the built-in demo's static copy).
export function decodePreview(buffer) {
  const header = new DataView(buffer, 0, 16);
  const magic = new TextDecoder().decode(new Uint8Array(buffer, 0, 4));
  if (magic !== "LPV1") throw new Error("Not a preview");
  const version = header.getUint32(4, true);
  const n = header.getUint32(8, true);
  const m = header.getUint32(12, true);
  // slice() copies into fresh, aligned buffers (the colours start at an odd offset)
  const positions = new Float32Array(buffer.slice(16, 16 + 12 * n));
  const cameras = new Float32Array(buffer.slice(16 + 12 * n, 16 + 12 * (n + m)));
  const colorsEnd = 16 + 12 * (n + m) + 3 * n;
  const colors = new Uint8Array(buffer.slice(colorsEnd - 3 * n, colorsEnd));
  // Only the final preview has normals (int8 x 127 after the colours); the others end here.
  let normals = null;
  if (n && buffer.byteLength >= colorsEnd + 3 * n) normals = Float32Array.from(new Int8Array(buffer, colorsEnd, 3 * n), (v) => v / 127);
  return { version, positions, cameras, colors, normals };
}
