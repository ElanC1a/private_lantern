// node --test scripts/test-part-upload.mjs: a scan's zip goes up in parts below the deployed
// ingress's body limit (api/partUpload.js). In one request, every zip over 8 MiB failed there.
import assert from "node:assert/strict";
import { test } from "node:test";
import { PART_BYTES, uploadInParts } from "../src/api/partUpload.js";

const INGRESS_BODY_LIMIT = 8 * 1024 * 1024; // measured on the deployed backend, 8 Dec 2026
const BASE = "https://be.example/api/scans/bundle/uploads";

// A stand-in for XMLHttpRequest that hands each request to `answer` and logs it.
function fakeServer(answer) {
  const log = [];
  globalThis.XMLHttpRequest = class {
    upload = {};
    open(method, url) {
      Object.assign(this, { method, url });
    }
    setRequestHeader() {}
    getResponseHeader(name) {
      return this.headers?.[name] ?? null;
    }
    abort() {
      this.aborted = true;
      queueMicrotask(() => this.onabort?.());
    }
    send(body) {
      const size = body?.size ?? 0;
      log.push({ method: this.method, url: this.url, size });
      if (this.method === "PUT" && size > INGRESS_BODY_LIMIT) return setTimeout(() => this.onerror?.()); // the proxy's 413 without CORS: a failed request
      setTimeout(() => {
        if (this.aborted) return;
        const reply = answer(this, body, log);
        if (reply === "network") return this.onerror?.();
        if (reply === "hang") return;
        this.upload.onprogress?.({ lengthComputable: true, loaded: size });
        Object.assign(this, { status: reply.status ?? 200, response: reply.body ?? null, headers: reply.headers });
        this.onload?.();
      });
    }
  };
  return log;
}

// The API's side: start, parts at the right offset, finish.
function api({ failPart = () => false } = {}) {
  let have = 0;
  return (xhr, body) => {
    const url = new URL(xhr.url);
    if (xhr.method === "POST" && url.pathname.endsWith("/uploads")) return { status: 201, body: { id: "u1" } };
    if (xhr.method === "PUT") {
      const offset = Number(url.searchParams.get("offset"));
      if (failPart(offset)) return "network";
      if (offset > have) return { status: 409, body: { detail: { code: "bundle_part_missing", message: "gap", hint: "h" } } };
      have = offset + body.size;
      return { body: { received: have } };
    }
    if (xhr.method === "POST" && url.pathname.endsWith("/u1/finish")) return { status: 201, body: { id: "scan1", mode: "AR" } };
    if (xhr.method === "DELETE") return { status: 204 };
    return { status: 404 };
  };
}

const zip = (bytes) => new Blob([new Uint8Array(bytes)]);

test("the parts are below the ingress's body limit", () => {
  assert.ok(PART_BYTES <= INGRESS_BODY_LIMIT);
});

test("a 20 MB zip goes up in parts, then is finished", async () => {
  const log = fakeServer(api());
  const file = zip(20 * 1024 * 1024 + 5);
  const progress = [];
  let sent = false;
  const scan = await uploadInParts(file, BASE, { onProgress: (s, t) => progress.push([s, t]), onSent: () => (sent = true) }).done;
  assert.deepEqual(scan, { id: "scan1", mode: "AR" });
  assert.equal(log[0].url, `${BASE}?size=${file.size}`);
  const parts = log.filter((r) => r.method === "PUT");
  assert.deepEqual(parts.map((r) => new URL(r.url).searchParams.get("offset")), ["0", String(PART_BYTES), String(2 * PART_BYTES)]);
  assert.ok(parts.every((r) => r.size <= INGRESS_BODY_LIMIT));
  assert.equal(parts.reduce((sum, r) => sum + r.size, 0), file.size);
  assert.deepEqual(log.at(-1), { method: "POST", url: `${BASE}/u1/finish`, size: 0 });
  assert.ok(sent);
  assert.deepEqual(progress.at(-1), [file.size, file.size]);
  assert.ok(progress.every(([s], i) => i === 0 || s >= progress[i - 1][0]));
});

test("a part that fails is sent again, up to 3 times", async () => {
  let failures = 2;
  const log = fakeServer(api({ failPart: (offset) => offset === PART_BYTES && failures-- > 0 }));
  await uploadInParts(zip(2 * PART_BYTES), BASE).done;
  assert.equal(log.filter((r) => r.method === "PUT").length, 4);

  const log2 = fakeServer(api({ failPart: (offset) => offset === PART_BYTES }));
  const error = await uploadInParts(zip(2 * PART_BYTES), BASE).done.catch((e) => e);
  assert.equal(error.code, "network");
  assert.match(error.message, /stopped after 8 of 17 MB.*proxy/);
  assert.equal(log2.filter((r) => r.method === "PUT").length, 4); // the first part, then 3 tries of the second
  assert.deepEqual(log2.at(-1), { method: "DELETE", url: `${BASE}/u1`, size: 0 }); // dropped on the server
});

test("the server's refusal is passed on, not retried", async () => {
  fakeServer((xhr) => (xhr.method === "POST" ? { status: 413, body: { detail: { code: "bundle_too_large", message: "The file is 600 MB.", hint: "h" } } } : { status: 500 }));
  const error = await uploadInParts(zip(10), BASE).done.catch((e) => e);
  assert.deepEqual([error.code, error.message, error.status], ["bundle_too_large", "The file is 600 MB.", 413]);

  let finishing = 0;
  const log = fakeServer((xhr, body) => {
    if (xhr.url.endsWith("/finish")) return finishing++, { status: 422, body: { detail: { code: "not_a_scan", message: "Not a scan.", hint: "h" } } };
    return api()(xhr, body);
  });
  const refused = await uploadInParts(zip(10), BASE).done.catch((e) => e);
  assert.equal(refused.code, "not_a_scan");
  assert.equal(finishing, 1);
  assert.ok(!log.some((r) => r.method === "DELETE")); // the server dropped it already
});

test("cancel stops the upload and drops it on the server", async () => {
  const log = fakeServer((xhr, body) => (xhr.method === "PUT" && xhr.url.includes(`offset=${PART_BYTES}`) ? "hang" : api()(xhr, body)));
  const upload = uploadInParts(zip(3 * PART_BYTES), BASE);
  while (!log.some((r) => r.url.includes(`offset=${PART_BYTES}`))) await new Promise((r) => setTimeout(r));
  upload.cancel();
  const error = await upload.done.catch((e) => e);
  assert.equal(error.code, "cancelled");
  assert.deepEqual(log.at(-1), { method: "DELETE", url: `${BASE}/u1`, size: 0 });
  assert.ok(!log.some((r) => r.url.includes(`offset=${2 * PART_BYTES}`)));
});

test("a part refused for its rate waits for Retry-After and goes again, without using up a try", async () => {
  const limited = { status: 429, headers: { "Retry-After": "1" }, body: { detail: { code: "rate_limited", message: "Too many requests.", hint: "h" } } };
  const server = api();
  let sent = 0; // the second part: refused for its rate, then lost, then through
  const log = fakeServer((xhr, body) => {
    if (xhr.method === "PUT" && xhr.url.endsWith(`offset=${PART_BYTES}`)) {
      sent++;
      if (sent === 1) return limited;
      if (sent === 2) return "network";
    }
    return server(xhr, body);
  });
  const started = Date.now();
  const scan = await uploadInParts(zip(2 * PART_BYTES + 10), BASE).done;
  assert.equal(scan.id, "scan1");
  assert.ok(Date.now() - started >= 1000); // waited for Retry-After
  assert.equal(log.filter((r) => r.url.endsWith(`offset=${PART_BYTES}`)).length, 3); // 429, a failed try, then through
});

test("429 too_many_uploads is not a rate: passed on at once", async () => {
  fakeServer(() => ({ status: 429, body: { detail: { code: "too_many_uploads", message: "Too many uploads.", hint: "h" } } }));
  const error = await uploadInParts(zip(10), BASE).done.catch((e) => e);
  assert.deepEqual([error.code, error.status], ["too_many_uploads", 429]);
});
