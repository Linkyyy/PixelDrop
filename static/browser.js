"use strict";

// Both builds use this endpoint for speech. Only the URL and request kind leave the browser for recognition.
async function fetchTracks(url, options, signal) {
  const res = await fetch("/api/convert", {
    method: "POST",
    headers: { ...actionHeaders, "Content-Type": "application/json" },
    body: JSON.stringify({ url, ...options }),
    signal,
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    if (res.status === 422 && data.code === "bili_direct" && data.source && options.kind !== "subtitle") {
      const { directTracks, publicData } = await import("./bili.mjs");
      return directTracks(data.source, options, signal, {
        progress: updateProgress,
        title: text => { $("title").textContent = text; },
        manual: (link, label, signal) => readBiliInfo(link, label, signal, publicData),
      });
    }
    throw new Error(typeof data.detail === "string" ? data.detail : "服务器无法获取视频，请尝试较短的视频。");
  }
  const title = decodeURIComponent(res.headers.get("X-Title") || "视频");
  if (options.kind === "subtitle") {
    return {
      title, blob: await res.blob(),
      extension: res.headers.get("X-Extension"),
      summary: decodeURIComponent(res.headers.get("X-Summary") || ""),
    };
  }
  const total = Number(res.headers.get("X-Total-Bytes"));
  const videoSize = Number(res.headers.get("X-Video-Bytes"));
  if (!videoSize || videoSize > total || total > 128 * 1024 ** 2) throw new Error("服务器返回的视频大小异常");
  $("title").textContent = title;
  const reader = res.body.getReader();
  const bytes = new Uint8Array(total);
  let offset = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    bytes.set(value, offset);
    offset += value.length;
    const fraction = offset / total;
    if (options.kind === "speech") updateProgress("正在接收音轨", 2 + fraction * 10);
    else updateProgress(options.kind === "audio" ? "正在接收音频" : "正在接收视频", 10 + fraction * 35);
  }
  if (offset !== total) throw new Error("视频传输中断，请重试");
  if (total === videoSize) return { title, video: bytes.buffer };
  return { title, video: bytes.buffer.slice(0, videoSize), audio: bytes.buffer.slice(videoSize) };
}

function readyFile({ title, blob, extension, summary }) {
  const id = URL.createObjectURL(blob);
  setTimeout(() => URL.revokeObjectURL(id), 30 * 60 * 1000);
  return { id, title, extension, summary, browser: true, size: blob.size, expires: Date.now() / 1000 + 1800 };
}

async function runWorker(path, data, transfer, signal, onProgress) {
  signal.throwIfAborted();
  const worker = new Worker(path, path.endsWith(".mjs") ? { type: "module" } : {});
  let abort;
  try {
    return await new Promise((resolve, reject) => {
      abort = () => reject(signal.reason);
      signal.addEventListener("abort", abort, { once: true });
      worker.onerror = () => reject(new Error("浏览器无法运行处理组件，请使用新版浏览器或尝试更短的文件。"));
      worker.onmessage = ({ data }) => {
        if (data.error) reject(new Error(data.error));
        else if (data.result || data.srt) resolve(data);
        else onProgress(data);
      };
      worker.postMessage(data, transfer);
    });
  } finally {
    signal.removeEventListener("abort", abort);
    worker.terminate();
  }
}

// Keep at most one source in this tab. Retrying with a different language or
// model reuses the compressed audio. Switching SRT/TXT reuses the transcript.
let recentSpeech;
let expireSpeech;
function clearSpeechCache() {
  clearTimeout(expireSpeech);
  recentSpeech = null;
}

async function recognize(source, { model, language, format }, signal) {
  if (recentSpeech?.source !== source) {
    clearSpeechCache();
    let title, file;
    if (source instanceof File) {
      title = source.name.replace(/\.[^.]+$/, "");
      file = source;
    } else {
      updateProgress("正在获取音轨", 2);
      const track = await fetchTracks(source, { kind: "speech" }, signal);
      signal.throwIfAborted();
      title = track.title;
      file = new Blob([track.video]);
    }
    recentSpeech = { source, title, file };
  }
  const cached = recentSpeech;
  // Start the expiry countdown after recognition, even on slow devices.
  clearTimeout(expireSpeech);
  try {
    $("title").textContent = cached.title;
    if (cached.language !== language || cached.model !== model) {
      updateProgress("正在读取音频", 12);
      const video = await cached.file.arrayBuffer();
      const { result: pcm } = await runWorker("/convert-worker.js", { video, kind: "speech" },
        [video], signal, ({ progress }) => updateProgress(progress ? "正在提取语音" : "正在加载音频组件", 12 + progress * .07));
      const result = await runWorker("/whisper-worker.mjs", { pcm, model, language },
        [pcm], signal, ({ stage, percent }) => updateProgress(stage, percent));
      Object.assign(cached, { result, model, language });
    }
    const { result, title } = cached;
    const blob = new Blob([result[format]], { type: "text/plain;charset=utf-8" });
    return readyFile({ title: title + "." + result.language, blob, extension: format, summary: result.summary });
  } finally {
    if (recentSpeech === cached) expireSpeech = setTimeout(clearSpeechCache, 30 * 60 * 1000);
  }
}

async function browserConvert(source, options, signal) {
  if (options.kind === "speech") return recognize(source, options, signal);
  const isFile = source instanceof File;
  const extension = options.kind === "audio" ? "mp3" : "mp4";
  updateProgress(isFile ? "正在读取视频" : "正在获取" + {video:"视频", audio:"音频", subtitle:"字幕"}[options.kind], 2);
  const tracks = isFile
    ? { title: source.name.replace(/\.[^.]+$/, ""), video: await source.arrayBuffer() }
    : await fetchTracks(source, options, signal);
  signal.throwIfAborted();
  if (options.kind === "subtitle") return readyFile(tracks);
  const { video, audio, title } = tracks;
  const start = isFile ? 5 : 45;
  const { result } = await runWorker("/convert-worker.js", { video, audio, ...options },
    audio ? [video, audio] : [video], signal, ({ progress }) => {
      updateProgress(progress ? "正在转换 " + extension.toUpperCase() : "正在加载转换组件",
        start + progress * (100 - start) / 100);
    });
  const blob = new Blob([result], { type: extension === "mp3" ? "audio/mpeg" : "video/mp4" });
  return readyFile({ title, blob, extension });
}
