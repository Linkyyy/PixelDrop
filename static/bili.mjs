import { mediaURL, readMedia } from "./bili-media.mjs";

const MAX = 128 * 1024 ** 2;
const API = "https://api.bilibili.com/x/";

function validate(data) {
  if (!data || typeof data !== "object") throw Error("B 站未返回有效的播放信息。");
  if (data.is_preview || data.is_drm || data.is_upower_exclusive || data.rights?.pay ||
      data.rights?.ugc_pay || data.need_login || data.is_pay || data.drm || data.has_drm || data.drm_type) {
    throw Error("仅支持无需登录的免费公开视频。");
  }
  if (data.timelength > 7200000) throw Error("视频时长超过 2 小时，请选择较短的视频。");
}

export function publicData(result) {
  if (result?.code === -404) throw Error("B 站未找到这个视频。");
  if (result?.code !== 0) throw Error("B 站未允许公开读取，请稍后再试。");
  validate(result.data);
  return result.data;
}

async function requestInfo(url, label, signal, ui) {
  signal.throwIfAborted();
  const controller = new AbortController();
  const cancel = () => controller.abort();
  signal.addEventListener("abort", cancel, { once: true });
  const timer = setTimeout(cancel, 9000);
  let response;
  try {
    response = await fetch(url, {
      mode: "cors", credentials: "omit", referrerPolicy: "no-referrer",
      redirect: "error", signal: controller.signal,
    });
    if (!response.ok) throw Error("B 站未允许读取" + label + "，请稍后重试。");
    return publicData(await response.json());
  } catch (err) {
    signal.throwIfAborted();
    if (response) throw err.name === "SyntaxError" ? Error("B 站未返回公开数据。") : err;
    // A cross-origin response may be visible in its own tab but unreadable
    // by fetch. Only accept the public JSON locally, never forward it.
    return ui.manual(url, label, signal);
  } finally {
    clearTimeout(timer);
    signal.removeEventListener("abort", cancel);
  }
}

function track(item) {
  validate(item);
  const backups = item.backupUrl || item.backup_url || [];
  const urls = [item.baseUrl || item.base_url || item.url, ...(Array.isArray(backups) ? backups : [])]
    .map(value => mediaURL(typeof value === "string" ? value.replace(/^http:/i, "https:") : null)).filter(Boolean);
  if (!urls.length) return null;
  return { urls, size: Number(item.size || 0), height: Number(item.height || 0),
    bandwidth: Number(item.bandwidth || 0), codec: String(item.codecs || "") };
}

export function chooseTracks(play, { kind, height }) {
  validate(play);
  if (Array.isArray(play.durl) && play.durl.length === 1) {
    const file = track(play.durl[0]);
    if (file) return [file];
  }
  const streams = items => Array.isArray(items) ? items.map(track).filter(Boolean) : [];
  const audio = streams(play.dash?.audio)
    .sort((a, b) => kind === "speech" ? a.bandwidth - b.bandwidth : b.bandwidth - a.bandwidth)[0];
  if (kind !== "video" && audio) return [audio];
  const video = streams(play.dash?.video);
  if (!video.length || (play.dash.audio?.length && !audio) || kind !== "video") {
    throw Error("没有可读取的完整音视频流。");
  }
  const candidates = video.filter(v => !height || v.height <= height);
  const compatible = v => Number(/^avc/i.test(v.codec));
  const byHeight = candidates.length ? (a, b) => b.height - a.height : (a, b) => a.height - b.height;
  const best = (candidates.length ? candidates : video).sort((a, b) =>
    byHeight(a, b) || compatible(b) - compatible(a) || b.bandwidth - a.bandwidth)
    .find(v => v.size + (audio?.size || 0) <= MAX);
  if (!best) throw Error("音视频超过 128 MB，请降低画质。");
  return audio ? [best, audio] : [best];
}

export async function directTracks(source, options, signal, ui) {
  const { id, part } = source;
  if (!/^(BV[\da-zA-Z]{10}|av\d+)$/.test(id) || !Number.isSafeInteger(part) || part < 1) {
    throw Error("无效的 B 站视频标识。");
  }
  signal.throwIfAborted();
  let { cid, title, duration, play } = source;
  let bvid = id;
  const speech = options.kind === "speech";
  ui.title(id + (part > 1 ? " · P" + part : ""));
  ui.progress("正在用本机连接 B 站", 3);
  if (!play && !cid) {
    const query = id.startsWith("BV") ? { bvid: id } : { aid: id.slice(2) };
    const view = await requestInfo(API + "web-interface/view?" + new URLSearchParams(query), "视频信息", signal, ui);
    if (!/^BV[\da-zA-Z]{10}$/.test(view.bvid) || (query.bvid ? view.bvid !== id : String(view.aid) !== query.aid)) {
      throw Error("视频信息与链接不匹配，请检查 BV 号。");
    }
    const page = (view.pages?.length ? view.pages : [view])[part - 1];
    if (!page || view.redirect_url || view.rights?.is_stein_gate) throw Error("当前视频或分 P 不可用。");
    bvid = view.bvid;
    cid = page.cid;
    duration = page.duration ?? view.duration;
    title = (view.title || id) + (view.pages?.length > 1 ? " P" + part : "");
  }
  if (duration > 7200) throw Error("视频时长超过 2 小时，请选择较短的视频。");
  title = String(title || id).replace(/[\\/:*?"<>|\x00-\x1f]/g, "_").slice(0, 80);
  ui.title(title);
  const player = async combined => {
    if (!/^BV[\da-zA-Z]{10}$/.test(bvid) || !/^[1-9]\d{0,17}$/.test(cid)) throw Error("B 站未提供分 P 信息。");
    const qn = !options.height || options.height >= 720 ? 64 : options.height >= 480 ? 32 : 16;
    const params = new URLSearchParams({ bvid, cid, qn, fnver: 0, fnval: combined ? 1 : 16 });
    if (combined) params.set("platform", "html5");
    return requestInfo(API + "player/playurl?" + params, "播放信息", signal, ui);
  };
  // Prefer a single browser-playable MP4 for phones. Audio-only operations
  // request DASH to avoid downloading the video track.
  const combined = !play && options.kind === "video";
  play ||= await player(combined);
  const tracks = chooseTracks(play, options);
  const results = [];
  let remaining = MAX;
  try {
    for (const [i, item] of tracks.entries()) {
      const label = i || options.kind !== "video" ? "音频" : "视频";
      const report = (bytes, total) => {
        const fraction = total ? bytes / total : 0;
        ui.progress("本机正在接收" + label + " · " + (bytes / 1048576).toFixed(1) + " MB",
          5 + (speech ? 7 : 40) * (i + fraction) / tracks.length);
      };
      report(0, item.size);
      const buffer = await readMedia(item, remaining, signal, report);
      remaining -= buffer.byteLength;
      results.push(buffer);
    }
  } catch (err) {
    signal.throwIfAborted();
    if (err.code !== "NETWORK" || options.kind !== "video") throw err;
    // A normal navigation can play a complete public MP4 even when its CDN
    // doesn't grant this site cross-origin read access. Never open bare DASH.
    if (!play.durl?.length && !combined && cid) {
      play = await player(true);
      validate(play);
    }
    const original = play.durl?.length === 1 && track(play.durl[0]);
    if (!original || !(/^mp4/i.test(play.format) || /\.mp4$/i.test(new URL(original.urls[0]).pathname))) throw err;
    throw Object.assign(Error("浏览器无法在网页内读取视频。可打开原始 MP4，在播放器菜单中选择下载。"),
      { mp4: original.urls[0] });
  }
  return { title, video: results[0], audio: results[1] };
}
