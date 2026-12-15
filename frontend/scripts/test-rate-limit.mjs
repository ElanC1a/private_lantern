// node --test scripts/test-rate-limit.mjs: when the page sends a request again that the API refused
// for its rate (src/api/rateLimit.js, backend/api/ratelimit.py).
import assert from "node:assert/strict";
import { test } from "node:test";
import { rateLimitWait } from "../src/api/rateLimit.js";

const none = () => 0;
const most = () => 0.999;

test("a 429 rate_limited waits for Retry-After, plus up to a quarter", () => {
  assert.equal(rateLimitWait(429, "rate_limited", "3", none), 3000);
  assert.ok(rateLimitWait(429, "rate_limited", "3", most) <= 3750);
  assert.equal(rateLimitWait(429, undefined, "2", none), 2000); // a proxy's own 429, without the API's body
});

test("Retry-After missing or odd: 1 s; never more than 30 s", () => {
  assert.equal(rateLimitWait(429, "rate_limited", null, none), 1000);
  assert.equal(rateLimitWait(429, "rate_limited", "soon", none), 1000);
  assert.equal(rateLimitWait(429, "rate_limited", "0", none), 1000);
  assert.equal(rateLimitWait(429, "rate_limited", "3600", none), 30000);
});

test("other answers are not sent again", () => {
  assert.equal(rateLimitWait(429, "too_many_uploads", "1", none), null); // a full server, not a rate
  assert.equal(rateLimitWait(503, "busy", "120", none), null);
  assert.equal(rateLimitWait(200, undefined, null, none), null);
});
