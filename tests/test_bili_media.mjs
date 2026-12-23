import assert from "node:assert/strict";
import test from "node:test";
import { mediaURL, readMedia } from "../static/bili-media.mjs";

const primary = "https://cdn.bilivideo.com/stream.m4s?token=test";
const backup = "https://other.bilivideo.cn/stream.m4s";
const track = { urls: [primary] };
const data = (text, status = 206, headers = {}) =>
  new Response(new TextEncoder().encode(text), { status, headers });
const decode = result => new TextDecoder().decode(result);

test("accepts only HTTPS Bili media hosts and protocol-relative CDN paths", () => {
  assert.equal(mediaURL(primary), primary);
  assert.equal(mediaURL("//other.bilivideo.cn/stream.m4s"), backup);
  for (const host of ["a.b.hdslb.com", "upos-hz-mirrorakam.akamaized.net"])
    assert.equal(mediaURL("https://" + host + "/file"), "https://" + host + "/file");
  for (const value of [undefined, {}, "http://cdn.bilivideo.com/a", "data:video/mp4,abc",
    "//bilivideo.com:8080/a", "//user@bilivideo.com/a", "//bilivideo.com@other.com/a",
    "//bilivideo.com.example.org/a", "//badbilivideo.com/a", "//other.akamaized.net/a",
    "//abc..bilivideo.com/a", "//foo\\.bilivideo.com/a", "//bilivideo.com%00/a"])
    assert.equal(mediaURL(value), null);
});

test("reads consecutive ranges with progress, omits cookies and rejects redirects", async t => {
  const progress = [];
  const calls = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, primary);
    assert.equal(options.mode, "cors");
    assert.equal(options.credentials, "omit");
    assert.equal(options.redirect, "error");
    assert.equal(options.referrerPolicy, "no-referrer");
    return options.headers.Range.startsWith("bytes=0-")
      ? data("abc", 206, { "Content-Range": "bytes 0-2/5" })
      : data("de", 206, { "Content-Range": "bytes 3-4/5" });
  });
  const result = await readMedia(track, 128 * 1024 ** 2, undefined, (...p) => progress.push(p));
  assert.equal(decode(result), "abcde");
  assert.deepEqual(calls.mock.calls.map(c => c.arguments[1].headers.Range), ["bytes=0-8388607", "bytes=3-4"]);
  assert.deepEqual(progress, [[3, 5], [5, 5]]);
});

test("hidden Content-Range needs an exact size or verified EOF, never an assumed short read", async t => {
  const calls = t.mock.method(globalThis, "fetch", async (_url, { headers }) => {
    if (headers.Range.startsWith("bytes=0-")) return data("abc");
    assert.equal(headers.Range, "bytes=3-7");
    return new Response(null, { status: 416 });
  });
  assert.equal(decode(await readMedia({ ...track, size: 3 }, 8)), "abc");
  assert.equal(calls.mock.callCount(), 1);
  assert.equal(decode(await readMedia(track, 8)), "abc");
  assert.equal(calls.mock.callCount(), 3);
  await assert.rejects(readMedia({ ...track, size: 4 }, 8), { code: "INVALID" });
});

test("refuses gaps, repeated 200 responses, truncated bodies, empty or disguised HTML files", async t => {
  const calls = t.mock.method(globalThis, "fetch");
  for (const responses of [
    [data("abc", 206, { "Content-Range": "bytes 2-4/5" })],
    [data("abc"), data("abcdef", 200)],
    [data("abc"), data("abc")],
    [data("a", 206, { "Content-Range": "bytes 0-2/3" })],
    [data("ab", 200, { "Content-Length": "5" })],
    [data("", 200)], [data("  <!doctype html>", 200)], [data("Error", 200, { "Content-Type": "text/html" })],
  ]) {
    calls.mock.mockImplementation(async () => responses.shift());
    await assert.rejects(readMedia(track, 100), { code: "INVALID" });
  }
});

test("bounds metadata, response totals and unbounded bodies using remaining budget", async t => {
  const calls = t.mock.method(globalThis, "fetch", async () => data("abcde", 200));
  await assert.rejects(readMedia({ ...track, size: 6 }, 5), { code: "SIZE" });
  assert.equal(calls.mock.callCount(), 0);
  await assert.rejects(readMedia(track, 4), { code: "SIZE" });
  calls.mock.mockImplementation(async () => data("a", 206, { "Content-Range": "bytes 0-0/9" }));
  await assert.rejects(readMedia(track, 4), { code: "SIZE" });
});

test("tries one approved backup on a network failure, never on explicit denial or DRM", async t => {
  const sources = { urls: [primary, primary, "//other.example/unsafe", backup, "https://c.bilivideo.com/a"] };
  const calls = t.mock.method(globalThis, "fetch", async url => {
    if (url === primary) throw new TypeError("CORS");
    assert.equal(url, backup);
    return data("whole", 200);
  });
  assert.equal(decode(await readMedia(sources, 5)), "whole");
  assert.equal(calls.mock.callCount(), 2);
  calls.mock.mockImplementation(async () => { throw new TypeError("network"); });
  await assert.rejects(readMedia(sources, 10), { code: "NETWORK" });
  assert.equal(calls.mock.callCount(), 4);
  for (const status of [401, 403, 412, 429]) {
    calls.mock.mockImplementation(async () => new Response(null, { status }));
    await assert.rejects(readMedia(sources, 10), { code: "ACCESS" });
  }
  await assert.rejects(readMedia({ ...sources, is_drm: true }, 10), { code: "ACCESS" });
  assert.equal(calls.mock.callCount(), 8);
});

test("aborting a pending request also stops backup attempts", async t => {
  const controller = new AbortController();
  const calls = t.mock.method(globalThis, "fetch", async (_url, { signal }) =>
    new Promise((_resolve, reject) => signal.addEventListener("abort", () => reject(signal.reason))));
  const job = readMedia({ urls: [primary, backup] }, 8, controller.signal);
  controller.abort();
  await assert.rejects(job, { name: "AbortError" });
  assert.equal(calls.mock.callCount(), 1);
});

test("a stalled request times out and terminates its connection", async t => {
  let onTimeout;
  t.mock.method(globalThis, "setTimeout", callback => { onTimeout = callback; });
  t.mock.method(globalThis, "fetch", async (_url, { signal }) =>
    new Promise((_resolve, reject) => signal.addEventListener("abort", () => reject(signal.reason))));
  const job = readMedia(track, 8);
  onTimeout();
  await assert.rejects(job, { code: "NETWORK" });
});
