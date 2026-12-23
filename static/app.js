"use strict";

const $ = (id) => document.getElementById(id);
const form = $("converter");
const url = $("url");
const file = $("file");
const local = $("local");
const progress = form.querySelector("progress");
const actionHeaders = { "X-PixelDrop": "1" };
const inBrowser = typeof window.browserConvert === "function";
const maxMB = inBrowser ? 128 : 512;
const uploadLimit = maxMB * 1024 ** 2;
let localMode = false;
let selectedFile = null;
let active = null;
let kind = "video";
const modes = document.querySelectorAll(".modes button");
const modeLabels = {
  video: { title: "视频转", format: "MP4", icon: "movie", action: "转换并下载",
    intro: "粘贴视频链接，一键转换并下载高清视频" },
  audio: { title: "视频转", format: "MP3", icon: "music", action: "下载音频",
    intro: "粘贴视频链接，提取并下载 MP3 音频" },
  subtitle: { title: "下载", format: "字幕", icon: "captions", action: "下载字幕",
    intro: "下载日语、中文或英语字幕，也可打包下载" },
};

function selectKind(next) {
  if (active) return;
  kind = next;
  const labels = modeLabels[kind];
  for (const button of modes) {
    button.hidden = localMode && button.dataset.kind === "subtitle";
    button.setAttribute("aria-pressed", button.dataset.kind === kind);
  }
  $("headline").textContent = labels.title;
  $("format").textContent = labels.format;
  $("tagline").textContent = localMode
    ? (inBrowser ? "视频在浏览器内转换，无需上传（最大 128 MB）" : `上传本地视频，转换为 ${labels.format}（最大 512 MB）`)
    : labels.intro;
  $("convert").querySelector("span").textContent = labels.action;
  $("task-icon").firstElementChild.setAttribute("href", "#" + labels.icon);
  $("resolution").parentElement.hidden = kind !== "video";
  $("bitrate").parentElement.hidden = kind !== "audio";
  $("language").parentElement.hidden = kind !== "subtitle";
  showForm();
}

for (const button of modes) button.onclick = () => selectKind(button.dataset.kind);

function setBusy(busy) {
  local.disabled = busy;
  for (const button of modes) button.disabled = busy;
}

function showError(message = "") {
  $("error").textContent = message;
  $("error").hidden = !message;
}

function showFile(video) {
  selectedFile = video;
  $("choose").textContent = video ? video.name : "点击选择或拖入本地视频";
  $("choose").classList.toggle("selected", !!video);
  $("clear").hidden = !video;
  file.value = "";
  if (video && (!video.size || video.size > uploadLimit)) {
    showError(video.size ? `本地视频不能超过 ${maxMB} MB` : "文件为空，请重新选择视频");
  } else {
    showError();
  }
}

function setMode(isLocal) {
  localMode = isLocal;
  selectKind(isLocal && kind === "subtitle" ? "video" : kind);
  $("source-icon").firstElementChild.setAttribute("href", isLocal ? "#movie" : "#link");
  local.querySelector("use").setAttribute("href", isLocal ? "#link" : "#upload");
  local.querySelector("span").textContent = isLocal ? "链接转换" : "本地转换";
  $("paste").hidden = url.hidden = isLocal;
  $("choose").hidden = !isLocal;
  showFile(null);
  if (!isLocal) $("clear").hidden = !url.value;
}

local.onclick = () => {
  if (active) return;
  setMode(!localMode);
  if (localMode) file.click();
  else url.focus();
};
$("choose").onclick = () => file.click();
file.onchange = () => {
  if (file.files[0]) showFile(file.files[0]);
};

function hasFile(event) {
  return event.dataTransfer.types.includes("Files");
}
window.addEventListener("dragover", (event) => {
  if (!hasFile(event)) return;
  event.preventDefault();
  if (!active) form.classList.add("dragging");
});
window.addEventListener("dragleave", (event) => {
  if (!event.relatedTarget) form.classList.remove("dragging");
});
window.addEventListener("drop", (event) => {
  if (!hasFile(event)) return;
  event.preventDefault();
  form.classList.remove("dragging");
  if (active || !event.dataTransfer.files[0]) return;
  setMode(true);
  showFile(event.dataTransfer.files[0]);
});

url.oninput = () => {
  $("clear").hidden = !url.value;
  showError();
};
$("clear").onclick = () => {
  if (localMode) return showFile(null);
  url.value = "";
  url.oninput();
  url.focus();
};
$("paste").onclick = async () => {
  try {
    const text = await navigator.clipboard.readText();
    if (!text.trim()) throw new Error();
    url.value = text.trim();
    url.oninput();
  } catch {
    showError("无法读取剪贴板，请在输入框中手动粘贴链接");
  }
  url.focus();
};

async function request(path, options) {
  const res = await fetch(path, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const message = typeof data.detail === "string" ? data.detail : "服务器暂时无法处理请求";
    throw new Error(message);
  }
  return data;
}

function updateProgress(stage, percent) {
  $("stage").textContent = stage;
  $("percent").textContent = Math.floor(percent) + "%";
  progress.value = percent;
}

function upload(video, options, signal) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/uploads?" + new URLSearchParams(options));
    xhr.setRequestHeader("X-PixelDrop", "1");
    xhr.setRequestHeader("X-File-Name", encodeURIComponent(video.name));
    xhr.responseType = "json";
    signal.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) updateProgress("正在上传视频", 20 * event.loaded / event.total);
    };
    xhr.onload = () => {
      if (xhr.status === 202 && xhr.response?.id) resolve(xhr.response);
      else reject(new Error(xhr.response?.detail || "视频上传失败，请检查文件大小"));
    };
    xhr.onerror = () => reject(new Error("上传失败，请检查网络后重试"));
    xhr.onabort = () => reject(new Error("已取消"));
    xhr.send(video);
  });
}

function describe(size) {
  if (size < 1024 ** 2) return (size / 1024).toFixed(1) + " KB";
  return (size / 1024 ** 2).toFixed(1) + " MB";
}

function showForm() {
  active = null;
  setBusy(false);
  $("task").hidden = true;
  $("source").hidden = false;
  showError();
}

function jobPath(id) {
  return "/api/jobs/" + encodeURIComponent(id);
}

function filename(item) {
  return item.title + "." + (item.extension || "mp4");
}

function completed(job) {
  active = null;
  setBusy(false);
  $("title").textContent = filename(job);
  $("stage").textContent = "已生成 · " + describe(job.size);
  $("summary").hidden = !job.summary;
  $("summary").textContent = job.summary || "";
  $("percent").textContent = "保留 30 分钟";
  progress.hidden = $("cancel").hidden = true;
  $("finished").hidden = false;
  const link = $("download-again");
  link.href = inBrowser ? job.id : jobPath(job.id) + "/file";
  link.download = filename(job);
  link.querySelector("span").textContent = "下载 " + job.extension.toUpperCase();
  saveRecords([job, ...readRecords()].slice(0, 32));
  link.click();
}

async function follow(task) {
  let retries = 0;
  while (!task.signal.aborted) {
    let job;
    try {
      job = await request(jobPath(task.id), { signal: task.signal });
      retries = 0;
    } catch (err) {
      if (!(err instanceof TypeError) || ++retries >= 4) throw err;
      await new Promise(resolve => setTimeout(resolve, 1500));
      continue;
    }
    if (task.signal.aborted) return;
    if (job.state === "ready") return completed(job);
    if (job.state !== "working") throw new Error(job.stage);
    if (!localMode && job.title !== "视频") $("title").textContent = job.title;
    updateProgress(job.stage, localMode ? 20 + job.progress * .8 : job.progress);
    await new Promise(resolve => setTimeout(resolve, 700));
  }
}

form.onsubmit = async (event) => {
  event.preventDefault();
  if (active) return;
  if (localMode && !selectedFile) return file.click();
  if (localMode && (!selectedFile.size || selectedFile.size > uploadLimit)) return showFile(selectedFile);
  if (!localMode && !url.value.trim()) {
    url.focus();
    return showError("请先粘贴视频链接");
  }
  showError();
  const task = new AbortController();
  active = task;
  setBusy(true);
  $("source").hidden = $("finished").hidden = true;
  $("task").hidden = $("cancel").hidden = progress.hidden = false;
  $("summary").hidden = true;
  $("title").textContent = localMode ? selectedFile.name : "正在解析视频链接";
  updateProgress(localMode ? "正在上传视频" : "正在提交任务", 0);
  const options = { kind };
  if (kind === "video") options.height = Number($("resolution").value);
  if (kind === "audio") options.bitrate = Number($("bitrate").value);
  if (kind === "subtitle") options.language = $("language").value;
  try {
    if (inBrowser) {
      const job = await browserConvert(localMode ? selectedFile : url.value.trim(), options, task.signal);
      if (!task.signal.aborted) completed(job);
      return;
    }
    const result = localMode
      ? await upload(selectedFile, options, task.signal)
      : await request("/api/jobs", {
          method: "POST",
          headers: { ...actionHeaders, "Content-Type": "application/json" },
          body: JSON.stringify({ url: url.value.trim(), ...options }),
        });
    task.id = result.id;
    if (task.signal.aborted) return stopJob(task.id);
    await follow(task);
  } catch (err) {
    if (task.signal.aborted) return;
    showForm();
    showError(err instanceof TypeError ? "无法连接服务器，请检查网络后重试" : err.message);
  }
};

function stopJob(id) {
  return request(jobPath(id), { method: "DELETE", headers: actionHeaders }).catch(() => {});
}
$("cancel").onclick = () => {
  active.abort();
  if (active.id) stopJob(active.id);
  showForm();
};
$("reset").onclick = () => {
  showForm();
  $("clear").click();
};

const historyKey = "pixelDrop.recent";
let memory = [];
function saveRecords(items) {
  memory = items;
  if (inBrowser) return;
  try { localStorage.setItem(historyKey, JSON.stringify(items)); } catch {}
}
function readRecords() {
  let items = memory;
  if (!inBrowser) {
    try { items = JSON.parse(localStorage.getItem(historyKey)) || memory; } catch {}
  }
  return Array.isArray(items) ? items.filter(item => item?.expires * 1000 > Date.now()) : [];
}

function renderHistory() {
  const items = readRecords();
  saveRecords(items);
  $("forget").hidden = !items.length;
  $("list").replaceChildren();
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "history-item";
    const info = document.createElement("div");
    info.className = "ellipsis";
    info.textContent = filename(item);
    const detail = document.createElement("small");
    const expires = new Date(item.expires * 1000).toLocaleTimeString("zh-CN", {
      hour: "2-digit", minute: "2-digit",
    });
    detail.textContent = describe(item.size) + " · " + expires + " 到期";
    const again = document.createElement("button");
    again.textContent = "下载";
    again.onclick = async () => {
      try {
        if (item.expires * 1000 <= Date.now()) throw new Error();
        if (!inBrowser) {
          const data = await request(jobPath(item.id));
          if (data.state !== "ready") throw new Error();
        }
        const link = document.createElement("a");
        link.href = inBrowser ? item.id : jobPath(item.id) + "/file";
        link.download = filename(item);
        link.click();
      } catch {
        detail.textContent = "文件已失效或网络不可用";
      }
    };
    info.append(detail);
    row.append(info, again);
    $("list").append(row);
  }
}
$("forget").onclick = () => {
  saveRecords([]);
  renderHistory();
};
$("records").onclick = () => {
  renderHistory();
  $("history-dialog").showModal();
};
$("guide").onclick = () => $("help-dialog").showModal();
document.querySelectorAll("dialog").forEach(dialog => {
  dialog.querySelector(".dialog-title button").onclick = () => dialog.close();
  dialog.onclick = event => {
    if (event.target === dialog && !dialog.matches(":hover")) dialog.close();
  };
});
saveRecords(readRecords());
