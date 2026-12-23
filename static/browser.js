"use strict";

// Loaded only by the Vercel build. The function streams video then optional audio.
async function fetchTracks(url, height, signal) {
  const res = await fetch("/api/convert", {
    method: "POST",
    headers: { ...actionHeaders, "Content-Type": "application/json" },
    body: JSON.stringify({ url, height }),
    signal,
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : "服务器无法获取视频，请尝试较短的视频。");
  }
  const total = Number(res.headers.get("X-Total-Bytes"));
  const videoSize = Number(res.headers.get("X-Video-Bytes"));
  if (!videoSize || videoSize > total || total > uploadLimit) throw new Error("服务器返回的视频大小异常");
  const title = decodeURIComponent(res.headers.get("X-Title") || "视频");
  $("title").textContent = title;
  const reader = res.body.getReader();
  const bytes = new Uint8Array(total);
  let offset = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    bytes.set(value, offset);
    offset += value.length;
    updateProgress("正在接收视频", 10 + offset / total * 35);
  }
  if (offset !== total) throw new Error("视频传输中断，请重试");
  if (total === videoSize) return { title, video: bytes.buffer };
  return { title, video: bytes.buffer.slice(0, videoSize), audio: bytes.buffer.slice(videoSize) };
}

async function browserConvert(source, height, signal) {
  const isFile = source instanceof File;
  updateProgress(isFile ? "正在读取视频" : "正在获取视频", 2);
  const tracks = isFile
    ? { title: source.name.replace(/\.[^.]+$/, ""), video: await source.arrayBuffer() }
    : await fetchTracks(source, height, signal);
  signal.throwIfAborted();
  const { video, audio, title } = tracks;
  const start = isFile ? 5 : 45;
  const worker = new Worker("/convert-worker.js");
  try {
    const blob = await new Promise((resolve, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
      worker.onerror = () => reject(new Error("浏览器无法启动转换，请尝试较短的视频。"));
      worker.onmessage = ({ data }) => {
        if (data.error) reject(new Error(data.error));
        else if (data.result) resolve(new Blob([data.result], { type: "video/mp4" }));
        else updateProgress(data.progress ? "正在转换 MP4" : "正在加载转换组件",
          start + data.progress * (100 - start) / 100);
      };
      worker.postMessage({ video, audio, height }, audio ? [video, audio] : [video]);
    });
    const id = URL.createObjectURL(blob);
    setTimeout(() => URL.revokeObjectURL(id), 30 * 60 * 1000);
    return { id, title, size: blob.size, expires: Date.now() / 1000 + 1800 };
  } finally {
    worker.terminate();
  }
}
