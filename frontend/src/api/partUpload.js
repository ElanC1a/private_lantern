import { SERVER_LANGUAGE, translate } from "../i18n/index.js";
import { rateLimitWait, sleep } from "./rateLimit.js";
// A big file up to the API in parts, one request each: the deployed ingress refuses any request
// body over 8 MiB (it answered 413 above 8 388 608 bytes on 8 Dec 2026, whatever helm/values.yaml
// asks for), and a scan's zip is 20–400 MB. Sent in one request, such a zip never reached the API:
// the proxy's 413 carries no CORS header, so the browser only saw a failed request.
//
// The API side (backend/api/scans.py, the scan zip's /api/scans/bundle/uploads):
//   POST   {base}?size=…             → { id }: a new upload of that many bytes
//   PUT    {base}/{id}?offset=…      raw bytes of one part → { received }; sent again, it overwrites itself
//   POST   {base}/{id}/finish        finishes it; its answer is what `done` resolves to
//   DELETE {base}/{id}               drops an upload that will not be finished
// No fetch() here (XMLHttpRequest, for the progress of each part), and nothing from config.js, so
// scripts/test-part-upload.mjs runs it in node.

export const PART_BYTES = 8 * 1024 * 1024;
const TRIES = 3; // a part that fails (connection, 5xx) is sent again, not the whole file
const RATE_LIMIT_TRIES = 6; // a request refused for its rate (429) is sent again after its Retry-After

// Returns { done, cancel }. onProgress(sent, total) while the parts go up, onSent() once all are
// there (the server then finishes it: for a scan's zip, checks and unpacks it). `done` rejects with
// an Error carrying .code, .message, .hint and .status (the server's, when it answered with one;
// code "cancelled" after cancel(), "network" when the server could not be reached).
export function uploadInParts(file, base, { partBytes = PART_BYTES, onProgress, onSent, describe = serverError } = {}) {
  let current = null;
  let cancelled = false;
  let id = null;

  const request = (method, url, body, onUpload) =>
    new Promise((resolve, reject) => {
      if (cancelled) return reject(failure("The upload was cancelled.", { code: "cancelled" }));
      const xhr = new XMLHttpRequest();
      current = xhr;
      xhr.open(method, url);
      xhr.responseType = "json";
      if (body) xhr.setRequestHeader("Content-Type", "application/octet-stream");
      if (onUpload) xhr.upload.onprogress = (event) => event.lengthComputable && onUpload(event.loaded);
      xhr.onload = () => {
        current = null;
        if (xhr.status >= 200 && xhr.status < 300) return resolve(xhr.response);
        const error = describe(xhr.status, xhr.response);
        error.retryAfterMs = rateLimitWait(xhr.status, xhr.response?.detail?.code, xhr.getResponseHeader?.("Retry-After"));
        reject(error);
      };
      xhr.onerror = () => {
        current = null;
        reject(failure(translate("recording.part.unreachable"), { code: "network", hint: translate("recording.checkConnection") }));
      };
      xhr.onabort = () => {
        current = null;
        reject(failure("The upload was cancelled.", { code: "cancelled" }));
      };
      xhr.send(body ?? null);
    });

  // Sent again only when the server refused it for its rate (429 rate_limited): it was not handled.
  const rateLimited = async (send) => {
    for (let refused = 1; ; refused++) {
      try {
        return await send();
      } catch (error) {
        if (error.retryAfterMs == null || refused >= RATE_LIMIT_TRIES) throw error;
        await sleep(error.retryAfterMs);
      }
    }
  };

  // A part: also sent again after a lost connection or a 5xx (sent again, it overwrites itself).
  const retried = async (send) => {
    for (let attempt = 1; ; attempt++) {
      try {
        return await rateLimited(send);
      } catch (error) {
        const final = error.code === "cancelled" || (error.status && error.status < 500);
        if (final || attempt >= TRIES) throw error;
      }
    }
  };

  const drop = () => {
    const xhr = new XMLHttpRequest();
    xhr.open("DELETE", `${base}/${encodeURIComponent(id)}`);
    xhr.send(null); // whatever comes back: the server also drops it after a day
  };

  const done = (async () => {
    try {
      ({ id } = await rateLimited(() => request("POST", `${base}?size=${file.size}`)));
      const at = `${base}/${encodeURIComponent(id)}`;
      for (let offset = 0; offset < file.size; ) {
        const part = file.slice(offset, Math.min(offset + partBytes, file.size));
        const { received } = await retried(() => request("PUT", `${at}?offset=${offset}`, part, (loaded) => onProgress?.(offset + loaded, file.size))).catch((error) => {
          // A proxy that refuses a part answers without CORS headers: the browser shows that as a
          // failed request, like a lost connection. Say both, and how far it got.
          if (error.code === "network") error.message = translate("recording.part.stoppedAfter", { done: Math.floor(offset / 1e6), total: Math.ceil(file.size / 1e6) });
          throw error;
        });
        if (received !== offset + part.size) throw failure(translate("recording.part.lostPart"), { code: "server_error", hint: translate("recording.tryLater") });
        offset = received;
        onProgress?.(offset, file.size);
      }
      onSent?.();
      const finishing = id;
      id = null; // finished or refused, the server drops it either way
      return await rateLimited(() => request("POST", `${base}/${encodeURIComponent(finishing)}/finish`));
    } catch (error) {
      if (id) drop();
      throw error;
    }
  })();

  return {
    done,
    cancel: () => {
      cancelled = true;
      current?.abort();
    },
  };
}

const failure = (message, fields) => Object.assign(new Error(message), fields);

// An error answer: the API's { detail: { code, message, hint } }, or a proxy's own page.
function serverError(status, response) {
  const detail = response?.detail;
  if (detail?.message) return failure(detail.message, { code: detail.code, hint: detail.hint, status, lang: SERVER_LANGUAGE });
  return failure(translate("recording.part.refused", { status }), { code: "server_error", hint: translate("recording.tryLater"), status });
}
