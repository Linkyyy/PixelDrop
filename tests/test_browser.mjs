import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const browser = readFileSync(new URL("../static/browser.js", import.meta.url), "utf8");
const options = { kind: "speech", language: "auto", model: "base", format: "srt" };

// Mock only network and worker boundaries. Run the same browser orchestration as the UI.
function fixture() {
  const calls = [], workers = [], blobs = [];
  const context = vm.createContext({
    File, Blob, clearTimeout, setTimeout: () => 0,
    URL: { createObjectURL: blob => blobs.push(blob) },
    $: () => ({}), updateProgress() {}, actionHeaders: {},
    fetch(path, request) {
      calls.push({ path, data: JSON.parse(request.body) });
      return new Response("test", { headers: { "X-Title": "clip", "X-Total-Bytes": "4", "X-Video-Bytes": "4" } });
    },
    Worker: class {
      constructor(path) { this.path = path; workers.push(this); }
      postMessage(data) {
        this.data = data;
        const response = data.video ? { result: new ArrayBuffer(16) }
          : { language: "ja", srt: "1\n00:00:00,000 --> 00:00:01,000\nこんにちは", txt: "こんにちは" };
        queueMicrotask(() => this.onmessage({ data: response }));
      }
      terminate() { this.stopped = true; }
    },
  });
  vm.runInContext(browser, context);
  return { context, calls, workers, blobs };
}

test("local media stays on device and switching output doesn't repeat inference", async () => {
  const { context, calls, workers, blobs } = fixture();
  const file = new File(["sample"], "lecture.mp4");
  const { signal } = new AbortController();
  const srt = await context.browserConvert(file, options, signal);
  const txt = await context.browserConvert(file, { ...options, format: "txt" }, signal);
  assert.equal(srt.title, "lecture.ja");
  assert.equal(txt.extension, "txt");
  assert.equal(await blobs[1].text(), "こんにちは");
  assert.equal(calls.length, 0);
  assert.deepEqual(workers.map(w => w.path), ["/convert-worker.js", "/whisper-worker.mjs"]);
  assert.ok(workers.every(w => w.stopped));
});

test("changing model or language reuses the one compressed track for this link", async () => {
  const { context, calls, workers } = fixture();
  const url = "https://youtu.be/abcdefghijk";
  const { signal } = new AbortController();
  await context.browserConvert(url, options, signal);
  await context.browserConvert(url, { ...options, model: "small", language: "ja" }, signal);
  assert.deepEqual(calls, [{ path: "/api/convert", data: { url, kind: "speech" } }]);
  assert.equal(workers.at(-1).data.model, "small");
  assert.equal(workers.at(-1).data.language, "ja");
  context.clearSpeechCache();
  await context.browserConvert(url, options, signal);
  assert.equal(calls.length, 2);
});

test("cancelling stops an active worker and does not start the next one", async () => {
  const { context, workers } = fixture();
  const controller = new AbortController();
  const task = context.runWorker("/convert-worker.js", {}, [], controller.signal, () => {});
  controller.abort();
  await assert.rejects(task, { name: "AbortError" });
  assert.equal(workers.length, 1);
  assert.equal(workers[0].stopped, true);
});
