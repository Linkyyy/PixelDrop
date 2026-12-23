"use strict";

// Loaded only by the Vercel build. The function streams video then optional audio.
async function fetchTracks(url, options, signal) {
  const res = await fetch("/api/convert", {
    method: "POST",
    headers: { ...actionHeaders, "Content-Type": "application/json" },
    body: JSON.stringify({ url, ...options }),
    signal,
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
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
  if (!videoSize || videoSize > total || total > uploadLimit) throw new Error("服务器返回的视频大小异常");
  $("title").textContent = title;
  const reader = res.body.getReader();
  const bytes = new Uint8Array(total);
  let offset = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    bytes.set(value, offset);
    offset += value.length;
    updateProgress(options.kind === "audio" ? "正在接收音频" : "正在接收视频", 10 + offset / total * 35);
  }
  if (offset !== total) throw new Error("视频传输中断，请重试");
  if (total === videoSize) return { title, video: bytes.buffer };
  return { title, video: bytes.buffer.slice(0, videoSize), audio: bytes.buffer.slice(videoSize) };
}

function readyFile({ title, blob, extension, summary }) {
  const id = URL.createObjectURL(blob);
  setTimeout(() => URL.revokeObjectURL(id), 30 * 60 * 1000);
  return { id, title, extension, summary, size: blob.size, expires: Date.now() / 1000 + 1800 };
}

async function browserConvert(source, options, signal) {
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
  const worker = new Worker("/convert-worker.js");
  try {
    const blob = await new Promise((resolve, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
      worker.onerror = () => reject(new Error("浏览器无法启动转换，请尝试较短的视频。"));
      worker.onmessage = ({ data }) => {
        if (data.error) reject(new Error(data.error));
        else if (data.result) resolve(new Blob([data.result], { type: extension === "mp3" ? "audio/mpeg" : "video/mp4" }));
        else updateProgress(data.progress ? "正在转换 " + extension.toUpperCase() : "正在加载转换组件",
          start + data.progress * (100 - start) / 100);
      };
      worker.postMessage({ video, audio, ...options }, audio ? [video, audio] : [video]);
    });
    return readyFile({ title, blob, extension });
  } finally {
    worker.terminate();
  }
}
