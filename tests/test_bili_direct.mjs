import test from "node:test";
import assert from "node:assert/strict";
import { chooseTracks, directTracks, publicData } from "../static/bili.mjs";

const id = "BV13x41117TL";
const src = { id, part: 2, stage: "view" };
const view = { bvid: id, title: "示例", pages: [{ cid: 11 }, { cid: 22, duration: 14 }] };
const host = "https://cdn.bilivideo.com/";
const play = { durl: [{ url: host + "full.mp4", size: 4 }], timelength: 14000 };
const tracks = { dash: {
  video: [
    { baseUrl: host + "1080.m4s", height: 1080 },
    { baseUrl: host + "720.m4s", height: 720, codecs: "avc1" },
    { baseUrl: host + "hevc.m4s", height: 720, codecs: "hev1" },
  ],
  audio: [
    { baseUrl: host + "small.m4s", bandwidth: 64000 },
    { baseUrl: host + "large.m4s", bandwidth: 128000 },
  ],
} };
const video = { kind: "video", height: 720 };
const ui = { title() {}, progress() {}, manual() { assert.fail("manual input not expected"); } };
const signal = new AbortController().signal;
const json = data => Response.json({ code: 0, data });
const bytes = () => new Response(new Uint8Array([1, 2, 3, 4]));

test("a resolved short link uses the public metadata and selected part on this device", async t => {
  const mock = t.mock.method(globalThis, "fetch", async (href, options) => {
    const url = new URL(href);
    assert.equal(options.credentials, "omit");
    assert.equal(options.redirect, "error");
    if (url.pathname.endsWith("/view")) {
      assert.equal(url.searchParams.get("bvid"), id);
      return json(view);
    }
    if (url.pathname.endsWith("/playurl")) {
      assert.equal(url.searchParams.get("cid"), "22");
      assert.equal(url.searchParams.get("fnval"), "1");
      return json(play);
    }
    assert.equal(href, host + "full.mp4");
    return bytes();
  });
  const result = await directTracks(src, video, signal, ui);
  assert.equal(result.title, "示例 P2");
  assert.equal(result.video.byteLength, 4);
  assert.equal(mock.mock.callCount(), 3);
});

test("partial metadata avoids a second view request, speech reads only a small audio track", async t => {
  const mock = t.mock.method(globalThis, "fetch", async href =>
    href.startsWith(host) ? bytes() : json(tracks));
  const result = await directTracks({ ...src, stage: "play", cid: 22 }, { kind: "speech" }, signal, ui);
  assert.equal(mock.mock.callCount(), 2);
  assert.match(mock.mock.calls[0].arguments[0], /playurl.*fnval=16/);
  assert.equal(mock.mock.calls[1].arguments[0], host + "small.m4s");
  assert.equal(result.video.byteLength, 4);
  assert.equal(result.audio, undefined);
});

test("server CDN failure reuses existing track URLs with height, codec and audio selection", async t => {
  const mock = t.mock.method(globalThis, "fetch", async () => bytes());
  const result = await directTracks({ ...src, stage: "media", play: tracks }, video, signal, ui);
  assert.deepEqual(mock.mock.calls.map(c => c.arguments[0]), [host + "720.m4s", host + "large.m4s"]);
  assert.equal(result.audio.byteLength, 4);
  assert.equal(result.video.byteLength, 4);
});

test("CORS failures permit local public metadata input and opening only a complete MP4", async t => {
  t.mock.method(globalThis, "fetch", async () => { throw new TypeError("CORS"); });
  const calls = [];
  const manual = async url => {
    calls.push(new URL(url).hostname);
    return publicData({ code: 0, data: calls.length === 1 ? view : play });
  };
  await assert.rejects(directTracks(src, video, signal, { ...ui, manual }), { mp4: host + "full.mp4" });
  assert.deepEqual(calls, ["api.bilibili.com", "api.bilibili.com"]);
  await assert.rejects(directTracks({ ...src, play: tracks }, video, signal, ui), { code: "NETWORK" });
});

test("rejects restrictions, wrong videos, non-CDN hosts and incomplete tracks", async t => {
  for (const data of [{ is_preview: true }, { rights: { pay: 1 } }, { timelength: 7200001 }, { drm_type: 1 }]) {
    assert.throws(() => publicData({ code: 0, data }));
  }
  assert.throws(() => publicData({ code: -352, data: view }));
  assert.throws(() => chooseTracks({ durl: [{ url: "https://other.example/f.mp4" }] }, video));
  assert.throws(() => chooseTracks({ durl: [play.durl[0], play.durl[0]] }, video));
  const mock = t.mock.method(globalThis, "fetch", async () => json({ ...view, bvid: "BV13x41117TX" }));
  await assert.rejects(directTracks(src, video, signal, ui), /不匹配/);
  mock.mock.mockImplementation(async () => new Response(null, { status: 429 }));
  await assert.rejects(directTracks(src, video, signal, ui), /未允许/);
  assert.equal(mock.mock.callCount(), 2);
});
