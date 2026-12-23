import test from "node:test";
import assert from "node:assert/strict";
import { appendCues, detectLanguage, RATE, serialize, speechWindows } from "../static/transcript.mjs";

test("explicitly compare the three Whisper language tokens, not arbitrary vocabulary", () => {
  const ids = { "<|zh|>": 1, "<|ja|>": 2, "<|en|>": 3 };
  assert.equal(detectLanguage([99, 8, 2, 4], ids), "zh");
  assert.equal(detectLanguage([99, 0, 5, 1], ids), "ja");
  assert.equal(detectLanguage([99, -2, -4, -1], ids), "en");
  assert.throws(() => detectLanguage([], ids));
});

test("skip silence and keep the original timeline, including short final windows", () => {
  const pcm = new Float32Array(RATE * 70);
  assert.deepEqual(speechWindows(pcm), []);
  pcm.fill(.25, RATE * 4, RATE * 10);
  pcm.fill(.1, RATE * 67);
  const windows = speechWindows(pcm);
  assert.equal(windows.length, 2);
  assert.deepEqual(windows[0], [RATE * 3.8, RATE * 10.2]);
  assert.deepEqual(windows[1], [RATE * 66.8, RATE * 70]);
});

test("continuous speech is covered once by bounded windows", () => {
  const pcm = new Float32Array(RATE * 92 + 37).fill(.1);
  let previous = 0;
  for (const [start, end] of speechWindows(pcm)) {
    assert.equal(start, previous);
    assert.ok(end - start <= RATE * 30);
    previous = end;
  }
  assert.equal(previous, pcm.length);
});

test("timecodes use absolute offsets, omit empty cues and never overlap", () => {
  const cues = [];
  appendCues(cues, { chunks: [
    { timestamp: [0, 1.234], text: " 你好 " },
    { timestamp: [1, null], text: "こんにちは" },
    { timestamp: [9, 10], text: "out of range" },
  ] }, 59, 62);
  appendCues(cues, { text: "Hello" }, 3601, 3602);
  assert.equal(serialize(cues, "srt"),
    "1\n00:00:59,000 --> 00:01:00,234\n你好\n\n2\n00:01:00,234 --> 00:01:02,000\nこんにちは\n\n3\n01:00:01,000 --> 01:00:02,000\nHello\n\n");
  assert.equal(serialize(cues, "txt"), "你好\nこんにちは\nHello\n");
});
