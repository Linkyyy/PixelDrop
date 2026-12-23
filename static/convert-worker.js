// One dedicated worker per conversion. All media stays in the in-memory filesystem.
const inputOptions = [
  "-protocol_whitelist", "file",
  "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,flv,ogg,asf,aac,mp3,flac,wav",
];

function inspect(core, name, data) {
  core.FS.writeFile(name, new Uint8Array(data), { canOwn: true });
  const metadata = name + ".json";
  // This core can return -1 on a successful probe. Read the generated stream list.
  core.ffprobe(
    "-v", "error", ...inputOptions, "-i", name, "-show_entries",
    "stream=codec_name,codec_type,width,height,pix_fmt:stream_disposition=attached_pic:stream_side_data=rotation",
    "-of", "json", "-o", metadata,
  );
  core.reset();
  return JSON.parse(core.FS.readFile(metadata, { encoding: "utf8" })).streams;
}

function convertAudio(core, bitrate) {
  const status = core.exec(
    "-v", "error", ...inputOptions, "-i", "video", "-map", "0:a:0", "-vn",
    "-map_metadata", "-1", "-map_chapters", "-1", "-c:a", "libmp3lame",
    "-b:a", bitrate + "k", "-ar", "44100", "converted.mp3",
  );
  if (status !== 0) throw new Error("MP3 encoding failed");
  return core.FS.readFile("converted.mp3").buffer;
}

function convertVideo(core, video, audio, height, separate) {
  const rotation = video.side_data_list?.find(item => item.rotation)?.rotation || 0;
  const original = rotation % 180 ? video.width : video.height;
  const target = Math.floor(Math.min(original, height || original) / 2) * 2;
  const copyVideo = video.codec_name === "h264" && video.pix_fmt === "yuv420p"
    && original === target && video.width % 2 === 0;
  const copyAudio = audio?.codec_name === "aac";

  function run(copyV, copyA) {
    const args = ["-v", "error", ...inputOptions, "-i", "video"];
    if (separate) args.push(...inputOptions, "-i", "audio");
    args.push("-map", "0:V:0", "-map", separate ? "1:a:0" : "0:a:0?", "-map_metadata", "-1");
    if (copyV) args.push("-c:v", "copy");
    else args.push("-vf", "scale=-2:" + target, "-c:v", "libx264", "-threads", "1",
      "-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p");
    if (audio) {
      if (copyA) args.push("-c:a", "copy");
      else args.push("-c:a", "aac", "-b:a", "128k");
    }
    core.reset();
    return core.exec(...args, "-movflags", "+faststart", "converted.mp4") === 0;
  }

  let success = run(copyVideo, copyAudio);
  if (!success && (copyVideo || copyAudio)) success = run(false, false);
  if (!success) throw new Error("conversion failed");
  return core.FS.readFile("converted.mp4").buffer;
}

self.onmessage = async ({ data: { video, audio, height = 0, kind, bitrate = 192 } }) => {
  let error = "无法加载转换组件，请刷新页面后重试。";
  try {
    const audioOnly = kind === "audio";
    if (audioOnly && ![128, 192, 320].includes(bitrate)) {
      self.postMessage({ error: "请选择 128、192 或 320 kbps 的音频码率。" });
      return;
    }
    self.postMessage({ progress: 0 });
    importScripts("/ffmpeg-core.js");
    const assets = btoa(JSON.stringify({ wasmURL: "/ffmpeg-core.wasm" }));
    const core = await self.createFFmpegCore({ mainScriptUrlOrBlob: "/ffmpeg-core.js#" + assets });
    error = "无法读取视频，请检查文件是否完整或尝试其他画质。";
    const streams = inspect(core, "video", audioOnly && audio ? audio : video);
    const v = streams.find(s => s.codec_type === "video" && !s.disposition?.attached_pic);
    const a = (!audioOnly && audio ? inspect(core, "audio", audio) : streams)
      .find(s => s.codec_type === "audio");
    if (audioOnly && !a) {
      self.postMessage({ error: "视频中没有可提取的音轨。" });
      return;
    }
    if (!audioOnly && (!v?.width || !v.height || (audio && !a))) throw new Error("missing stream");

    error = audioOnly ? "MP3 转换失败，请尝试更短的视频。" : "转换失败，请尝试更短的视频或降低画质。";
    let last = 1;
    self.postMessage({ progress: last });
    core.setProgress(({ progress }) => {
      const percent = Math.floor(progress * 99);
      if (percent > last && percent <= 99) {
        last = percent;
        self.postMessage({ progress: percent });
      }
    });
    const result = audioOnly ? convertAudio(core, bitrate) : convertVideo(core, v, a, height, Boolean(audio));
    if (!result.byteLength) throw new Error("empty output");
    self.postMessage({ progress: 100 });
    self.postMessage({ result }, [result]);
  } catch {
    self.postMessage({ error });
  } finally {
    self.close();
  }
};
