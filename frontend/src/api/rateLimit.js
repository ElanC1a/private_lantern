// The API's rate limits (backend/api/ratelimit.py): a request refused with 429 rate_limited was not
// handled at all, so it may be sent again as it is, once the server's Retry-After has passed.
// Nothing from config.js or i18n here, so the node tests (scripts/test-*.mjs) can load it.

// How long to wait before sending such a request again: its Retry-After (seconds; 1 when missing,
// at most 30), plus up to a quarter more, so that requests refused together do not all come back
// at the same moment. null for any other answer (429 too_many_uploads is a full server, not a rate).
export function rateLimitWait(status, code, retryAfter, random = Math.random) {
  if (status !== 429 || (code && code !== "rate_limited")) return null;
  const seconds = Math.min(30, Math.max(1, Number(retryAfter) || 1));
  return Math.round(seconds * 1000 * (1 + random() / 4));
}

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
