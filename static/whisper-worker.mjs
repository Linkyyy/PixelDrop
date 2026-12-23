import { RATE, languages, speechWindows, detectLanguage, appendCues, serialize } from "./transcript.mjs";

function report(stage, percent) {
  self.postMessage({ stage, percent });
}

async function identify(asr, Tensor, samples) {
  const { decoder_start_token_id, lang_to_id } = asr.model.generation_config;
  const { input_features } = await asr.processor(samples);
  const decoder_input_ids = new Tensor("int64", [BigInt(decoder_start_token_id)], [1, 1]);
  const outputs = await asr.model({ input_features, decoder_input_ids });
  try {
    return detectLanguage(outputs.logits.data, lang_to_id);
  } finally {
    for (const value of Object.values(outputs)) value?.dispose?.();
  }
}

async function transcribe(asr, Tensor, samples, windows, language, device) {
  const slice = ([a, b]) => samples.subarray(a, b);
  if (language === "auto") {
    report("正在判断语音语言", 32);
    language = await identify(asr, Tensor, slice(windows[0]));
  }
  const cues = [];
  const label = `${languages[language]} · ${device === "webgpu" ? "WebGPU" : "WASM"}`;
  const started = performance.now();
  for (const [i, range] of windows.entries()) {
    const seconds = i ? (performance.now() - started) / 1000 * (windows.length - i) / i : 0;
    const eta = seconds > 60 ? Math.ceil(seconds / 60) + " 分钟" : Math.ceil(seconds) + " 秒";
    report(`${label} · 第 ${i + 1}/${windows.length} 段` + (i ? " · 约剩 " + eta : ""), 35 + i / windows.length * 64);
    const audio = slice(range);
    // Noisy audio can otherwise cause the decoder to repeat a phrase until
    // Whisper's full token limit, especially on short recordings.
    const output = await asr(audio, {
      task: "transcribe", language, return_timestamps: true,
      no_repeat_ngram_size: 6,
      max_new_tokens: Math.max(48, Math.ceil(audio.length / RATE * 13)),
    });
    appendCues(cues, output, range[0] / RATE, range[1] / RATE);
  }
  return { language, label, cues };
}

self.onmessage = async ({ data: { pcm, model, language } }) => {
  let error = "无法加载识别组件，请检查是否能访问 jsDelivr。";
  try {
    const samples = new Float32Array(pcm);
    const windows = speechWindows(samples);
    if (!windows.length) return self.postMessage({ error: "未检测到语音，请检查音轨是否静音。" });
    report("正在加载 Whisper", 20);
    const { env, pipeline, Tensor } = await import(
      "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1/dist/transformers.min.js"
    );
    env.allowLocalModels = false;
    env.useBrowserCache = typeof caches !== "undefined";
    env.backends.onnx.wasm.numThreads = 1;
    error = "模型加载失败，请检查能否访问 Hugging Face 和 jsDelivr，或尝试 Tiny 模型。";
    const useGPU = await navigator.gpu?.requestAdapter().catch(() => null);
    const downloads = new Map();
    let lastReport = 0;
    for (const device of useGPU ? ["webgpu", "wasm"] : ["wasm"]) {
      let asr;
      try {
        report(device === "wasm" && useGPU ? "显卡不可用，正在切换到 WASM" : "正在准备识别模型", 21);
        asr = await pipeline("automatic-speech-recognition", "Xenova/whisper-" + model, {
          device, dtype: "q8",
          progress_callback: ({ status, file, loaded }) => {
            if (status !== "progress" || !file.endsWith(".onnx")) return;
            downloads.set(file, loaded);
            const mb = Math.floor([...downloads.values()].reduce((a, b) => a + b, 0) / 1048576);
            if (mb > lastReport) {
              lastReport = mb;
              report(`正在加载模型 · 已读取 ${mb} MB`, 21 + Math.min(10, 10 * mb / { tiny: 41, base: 74, small: 238 }[model]));
            }
          },
        });
        error = "识别失败，请尝试更短的音频或 Tiny 模型。";
        const result = await transcribe(asr, Tensor, samples, windows, language, device);
        if (!result.cues.length) return self.postMessage({ error: "没有识别出语音，请检查音轨或手动选择语言。" });
        const { cues, label } = result;
        self.postMessage({ language: result.language, summary: `${label} · ${cues.length} 条字幕`,
          srt: serialize(cues, "srt"), txt: serialize(cues, "txt") });
        return;
      } catch (err) {
        if (device === "wasm") throw err;
        await asr?.dispose().catch(() => {});
      }
    }
  } catch (err) {
    console.error("Whisper", err);
    self.postMessage({ error });
  }
};
