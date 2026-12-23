const RANGE = 8 * 1024 ** 2;
const MAX_INPUT = 128 * 1024 ** 2;

export function mediaURL(value) {
  if (typeof value !== "string" || /[\\\s\x00-\x1f]/.test(value)) return null;
  const host = /^(?:https:)?\/\/([a-z0-9.-]+)\//i.exec(value)?.[1].toLowerCase();
  if (!host || host.length > 253) return null;
  if (host !== "upos-hz-mirrorakam.akamaized.net" &&
      !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*(?:bilivideo\.com|bilivideo\.cn|hdslb\.com)$/.test(host)) return null;
  return new URL(value, "https://www.bilibili.com").href;
}

function fail(code) {
  const messages = {
    SIZE: "音视频总大小超过 128 MB，请降低画质。",
    ACCESS: "B 站未允许直接读取此音视频。",
    INVALID: "音视频内容不完整，请重新获取。",
    NETWORK: "浏览器未能连接 B 站媒体服务器。",
  };
  throw Object.assign(new Error(messages[code]), { code });
}

async function download(url, total, limit, signal, onProgress) {
  const controller = new AbortController();
  const cancel = () => controller.abort();
  signal?.addEventListener("abort", cancel, { once: true });
  let timer;
  function resetTimeout() {
    clearTimeout(timer);
    timer = setTimeout(cancel, 30000);
  }

  let offset = 0, storage, checkingEnd = false;
  try {
    // Content-Range is not always exposed to CORS. If neither the API nor the
    // headers tell us the size, a short 206 alone cannot prove end of file.
    for (let count = 0; ; count++) {
      if (count > 32 + Math.ceil(limit / RANGE)) fail("INVALID");
      resetTimeout();
      const end = Math.max(offset, Math.min(offset + RANGE, total || limit) - 1);
      const response = await fetch(url, {
        mode: "cors", credentials: "omit", referrerPolicy: "no-referrer", redirect: "error",
        headers: { Range: `bytes=${offset}-${end}` }, signal: controller.signal,
      });
      const { status, headers, body } = response;
      const range = headers.get("Content-Range");
      if (status === 416 && offset && !total && (!range || range === "bytes */" + offset)) break;
      if (status === 416) fail("INVALID");
      if (status >= 400 && status < 500 && status !== 404) fail("ACCESS");
      if (status !== 200 && status !== 206) fail("NETWORK");
      if (offset === limit) fail("SIZE");
      if (checkingEnd && !range) fail("INVALID");
      if (!body || /^(text\/|application\/(json|xml|xhtml))/i.test(headers.get("Content-Type"))) fail("INVALID");
      const length = Number(headers.get("Content-Length"));
      if (!Number.isSafeInteger(length) || length < 0) fail("INVALID");
      if (length > limit - offset) fail("SIZE");
      let last = status === 200 ? limit : end + 1;
      if (status === 200) {
        if (offset || range) fail("INVALID");
        total ||= length;
      } else if (range) {
        const match = /^bytes (\d+)-(\d+)\/(\d+)$/i.exec(range);
        if (!match || Number(match[1]) !== offset || Number(match[2]) > end) fail("INVALID");
        last = Number(match[2]) + 1;
        if (total && total !== Number(match[3])) fail("INVALID");
        total = Number(match[3]);
        if (last <= offset || last > total) fail("INVALID");
      }
      if (total > limit) fail("SIZE");
      if (total) last = Math.min(last, total);
      if (length && (length + offset > last || (total && length + offset !== last))) fail("INVALID");

      // Allocate exactly once when possible. Without a length grow in-place
      // on modern phones, so we never need to keep all the chunks as well.
      if (!storage) {
        storage = total ? new ArrayBuffer(total) : new ArrayBuffer(0, { maxByteLength: limit });
        if (!total && !storage.resizable) storage = new ArrayBuffer(limit);
      }
      const bytes = new Uint8Array(storage);
      const start = offset;
      const reader = body.getReader();
      while (true) {
        const { value, done } = await reader.read();
        signal?.throwIfAborted();
        if (done) break;
        resetTimeout();
        const next = offset + value.byteLength;
        if (next > limit) fail("SIZE");
        if (next > last) fail("INVALID");
        if (next > bytes.length) storage.resize(Math.min(limit, next + 1024 ** 2));
        bytes.set(value, offset);
        offset = next;
        onProgress(offset, total);
      }
      if (offset === start || (length && offset - start !== length) || (total && offset !== last)) fail("INVALID");
      if (!start && /^\s*</.test(new TextDecoder().decode(bytes.subarray(0, 64)))) fail("INVALID");
      if (status === 200 || offset === total) break;
      checkingEnd = !total && offset < last;
    }
    if (storage.resizable) storage.resize(offset);
    return storage.byteLength === offset ? storage : storage.slice(0, offset);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", cancel);
    controller.abort();
  }
}

export async function readMedia(track, limit, signal, onProgress = () => {}) {
  signal?.throwIfAborted();
  if (track.drm || track.has_drm || track.is_drm) fail("ACCESS");
  const size = track.size ?? 0;
  if (!Number.isSafeInteger(size) || size < 0 || !Array.isArray(track.urls)) fail("INVALID");
  if (!Number.isSafeInteger(limit) || limit <= 0 || size > Math.min(limit, MAX_INPUT)) fail("SIZE");
  const urls = [...new Set(track.urls.map(mediaURL).filter(Boolean))].slice(0, 2);
  if (!urls.length) fail("INVALID");
  for (const url of urls) {
    try {
      return await download(url, size, Math.min(limit, MAX_INPUT), signal, onProgress);
    } catch (err) {
      signal?.throwIfAborted();
      if (["SIZE", "ACCESS", "INVALID"].includes(err.code)) throw err;
    }
  }
  fail("NETWORK");
}
