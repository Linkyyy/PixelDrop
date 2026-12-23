export const RATE = 16000;
export const languages = { zh: "中文", ja: "日语", en: "英语" };

// Scan 50 ms frames. Skip leading/trailing silence and split near quiet pauses,
// staying under Whisper's 30 s input limit. Keep original offsets for SRT.
export function speechWindows(samples) {
  const frame = RATE / 20;
  const energy = new Float32Array(Math.ceil(samples.length / frame));
  for (let i = 0; i < samples.length; i++) energy[Math.floor(i / frame)] += samples[i] ** 2;
  const quiet = i => energy[i] < frame * .000001;
  const windows = [];
  let start = 0;
  while (start < energy.length) {
    while (start < energy.length && quiet(start)) start++;
    if (start === energy.length) break;
    const from = Math.max(windows.at(-1)?.[1] ?? 0, (start - 4) * frame);
    let end = Math.min(energy.length, Math.floor(from / frame) + 580);
    if (end < energy.length) {
      let min = Infinity;
      let cut = end;
      for (let i = end; i > end - 100; --i) {
        const value = energy[i - 1] + energy[i];
        if (value < min) {
          min = value;
          cut = i;
        }
      }
      end = cut;
    }
    let last = end;
    while (last > start && quiet(last - 1)) last--;
    windows.push([from, Math.min(samples.length, Math.min(last + 4, end) * frame)]);
    start = end;
  }
  return windows;
}

// Transformers.js 3 defaults to English if no language is specified. Score only
// the requested language tokens after <|startoftranscript|>, as in Whisper.
export function detectLanguage(logits, ids) {
  const score = code => logits[ids[`<|${code}|>`]];
  const codes = Object.keys(languages);
  if (codes.some(code => !Number.isFinite(score(code)))) throw Error("缺少语言识别数据");
  return codes.reduce((best, code) => score(code) > score(best) ? code : best);
}

export function appendCues(cues, output, start, end) {
  const chunks = output.chunks?.length ? output.chunks : [{ text: output.text }];
  for (const chunk of chunks) {
    const text = chunk.text?.trim();
    if (!text) continue;
    const [a, b] = chunk.timestamp || [];
    const from = Math.max(cues.at(-1)?.end ?? 0, start + Math.max(0, a ?? 0));
    const to = Math.min(end, b == null ? end : start + b);
    if (Math.round(to * 1000) > Math.round(from * 1000)) cues.push({ start: from, end: to, text });
  }
}

function timecode(seconds) {
  const ms = Math.round(seconds * 1000);
  const part = divisor => String(Math.floor(ms / divisor) % 60).padStart(2, "0");
  return `${part(3600000)}:${part(60000)}:${part(1000)},${String(ms % 1000).padStart(3, "0")}`;
}

export function serialize(cues, format) {
  if (format === "txt") return cues.map(cue => cue.text).join("\n") + "\n";
  return cues.map(({start, end, text}, i) =>
    `${i + 1}\n${timecode(start)} --> ${timecode(end)}\n${text}\n\n`).join("");
}
