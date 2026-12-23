# PixelDrop · 视频、音频与字幕下载

中文视频转换网站。使用 yt-dlp 解析公开视频，用 FFmpeg 合并音视频或提取 MP3。浏览器可以用 Whisper 识别中文、日语和英语语音，生成原文字幕。也可以直接下载平台已有的字幕。

## 在浏览器里用 Whisper 生成字幕

1. 点击「字幕」并保留「Whisper 识别」。粘贴分享链接，或点击「本地转换」选择音频或视频文件。
2. 默认使用 Base。自动识别会根据开头第一个非静音片段，在中文、日语、英语中选出一种语言用于整段转写。若片头有音乐、多人混说或多种语言，建议手动指定主要语言。
3. 选择带时间轴的 SRT 或纯文本 TXT，点击「识别并下载」。请保持标签页打开。完成后可点「调整设置」切换格式。字幕按原语言输出，可能有同音字及断句错误，中文可能输出繁体。

| 模型 | 首次下载约 | 适用场景 |
| --- | ---: | --- |
| Tiny | 45 MB | 快速试用、内存较小的设备 |
| Base | 80 MB | 日常使用，默认选项 |
| Small | 250 MB | 更注重准确率，耗时和内存占用较多 |

识别输入最大 128 MiB，最长 2 小时，实际限制取决于设备内存。浏览器通过 FFmpeg.wasm 提取 16 kHz 单声道音频，按停顿分段，在 Web Worker 内运行 Transformers.js 和量化版 Whisper。优先尝试 WebGPU，无法使用时自动切换至 WebAssembly。长音频从第二段开始显示预计剩余时间。无需 OpenAI API 密钥。

### Vercel 用量与隐私

- **本地文件最省流量。** 使用 Whisper 时，本地音视频和识别结果留在浏览器里，识别过程不会调用 Vercel 函数。打开网站仍会加载页面资源。
- **链接识别会使用函数和流量。** 浏览器只提交链接与任务类型。服务器优先获取一条适合语音识别的低码率音轨，平台没有独立音轨时会尝试较小的含音频视频。最近一次的输入和识别结果在当前标签页中暂存 30 分钟。切换 SRT / TXT 复用结果，切换模型或语言复用输入。刷新页面可清除这份缓存。
- **模型和识别组件按需加载。** 首次识别时，浏览器直接从 Hugging Face 获取模型，从 jsDelivr 获取 Transformers.js、ONNX Runtime 和 FFmpeg.wasm。表中大小未计入这些公共组件。浏览器会尽量缓存模型，清除网站数据或缓存被回收后需重新下载。使用 HTTPS 或本机 localhost 可获得较好的缓存和 WebGPU 支持。

## 部署到 Vercel

[使用 Vercel 导入 Linkyyy/PixelDrop](https://vercel.com/new/import?s=https%3A%2F%2Fgithub.com%2FLinkyyy%2FPixelDrop)

在 Vercel 选择此 GitHub 仓库，根目录保留为仓库根目录，框架预设选 Other，使用仓库内的 vercel.json。点击 Deploy。无需配置网站运行密钥，请勿将用于管理部署的 Vercel Token 放入网站配置。授权 Git 集成后，main 的新提交可触发重新部署。

- Vercel 通过 npm run build 生成 dist，使用 api/convert.py 处理单个链接请求。vercel.json 将函数部署在香港区域（hkg1），适合主要位于东亚的用户。函数临时获取视频和可选音轨，流式传给浏览器并清理临时文件。浏览器用 FFmpeg.wasm 合并和转码，本地文件不会上传。首次使用需加载约 31 MB 的转换组件。
- 在线版每次输入上限 128 MiB，记录只在当前标签页保留，刷新即清空。实际可处理大小受函数超时、临时空间、流式响应、浏览器内存和平台访问限制影响。部分 YouTube 视频需要运行时支持 JavaScript 或登录，可能无法获取。大文件建议使用下面的本机版。
- 公开部署会消耗流量和函数配额，建议在 Vercel 开启访问保护和请求限流。部署后用有权下载的公开视频验证外站访问。
- 本地检查在线版构建可运行 `npm ci` 和 `npm run build`。浏览器组件使用 [@ffmpeg/core 0.12.10](https://www.npmjs.com/package/@ffmpeg/core/v/0.12.10)，见 [上游源码及构建说明](https://github.com/ffmpegwasm/ffmpeg.wasm) 和 [GPL-2.0](static/GPL-2.0.txt)。

### B 站限制服务器访问时

当 B 站拒绝服务器请求时，在线版会尝试让当前浏览器直接读取公开视频、音频或 Whisper 所需的音轨。浏览器会沿用已解析的 BV 号和分 P，只向 B 站和媒体 CDN 请求缺少的数据。自动请求不携带登录凭据。平台字幕仍由服务器获取。

如果浏览器无法跨站读取公开信息，按页面提示点击「打开视频信息」或「打开播放信息」，复制新页面的全部文字，再回到 PixelDrop 点「粘贴并继续」。仅粘贴对应页面的公开数据，不要提供 Cookie 或账号信息。粘贴内容只在本机解析。如果只能在独立页面访问完整的 MP4，可点「打开原始 MP4」，在播放器菜单中下载。打开的 B 站页面按浏览器自身的登录状态访问。

若 B 站要求登录、限制请求频率或没有可公开访问的音视频，下载仍可能失败。请勿分享包含临时媒体地址的播放信息。

## 在自己的电脑上启动

准备 Python 3.11 或更高版本、带 libx264 的 FFmpeg（包括 ffprobe），以及 Node.js 22 或 24。请确保这些命令在终端中可用。YouTube 的部分视频需要 JavaScript 运行时。预留至少 4 GB 临时磁盘空间。

在项目目录打开终端。macOS 或 Linux 运行

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 3000 --no-access-log
```

Windows PowerShell 运行

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 3000 --no-access-log
```

用浏览器访问 `http://127.0.0.1:3000`。下次启动只需执行最后一行。按 Ctrl+C 停止。请使用单个进程，任务队列和文件索引都在进程内存中。

## 使用方式

1. 粘贴单个视频的分享链接。支持 YouTube（含 Shorts、youtu.be）、哔哩哔哩（含 BV、av、分 P、b23.tv）、X / Twitter、TikTok 和 Vimeo 的常见链接。B 站也可直接输入 BV 号。下载指定分 P 时请保留完整网址中的 `?p=序号`。也可点击「本地转换」或拖入本地视频。
2. 选择「视频」「音频」或「字幕」，调整选项后点击下载。切换类型时会保留链接。
3. 保持页面打开。可中途取消。完成后浏览器会自动下载，也可在「下载记录」中重新下载。

| 下载类型 | 文件 | 选项 |
| --- | --- | --- |
| 视频 | MP4 | 最佳画质或 360p 至 2160p 上限，保留 H.264 和 AAC 兼容轨道，不放大画面 |
| 音频 | MP3 | 从链接或本地视频提取，可选 128、192（默认）、320 kbps，优先获取独立音轨 |
| Whisper 识别 | SRT / TXT | 在线链接或本地音视频，自动判断或手动指定中文、日语、英语 |
| 平台字幕 | SRT / ZIP | 仅支持在线视频，日语、中文和英语可单独下载，也可选择「三语打包」 |

「平台字幕」优先使用平台提供的人工字幕，其次使用可用的自动字幕或平台翻译。自动字幕标记为 `.auto.srt`。三语打包会将可用的 UTF-8 字幕分别写入 ZIP，并在页面提示缺失的语言。部分平台需要登录才能获取字幕。两种字幕方式均不识别画面中的文字。

仅用于你拥有或获准下载的视频，请遵守平台条款。项目不提供登录、付费内容、直播或 DRM 视频下载。

## 本机版网络、存储和部署

- **联网的是运行 Python 的电脑或服务器。** 它需要访问对应站点、API 和媒体 CDN。遇到代理返回 403 时请检查部署环境的出站访问权限。即使普通网页可打开，平台仍可能要求登录、限制地区或拒绝数据中心 IP。遇到站点接口变化时，可以在虚拟环境里运行 `python -m pip install -U "yt-dlp[default]"` 并重启服务。
- 本机版的 MP4 和 MP3 转换会上传文件到运行服务的机器。如希望视频留在自己的电脑上，请在本机运行。最长 2 小时，本地上传最大 512 MiB，在线源和最终文件各限 2 GiB。生成的文件保留 30 分钟，正常停服即清理。下载地址带随机访问凭证，请勿分享。Whisper 识别仍在浏览器内完成，适用上文的 128 MiB 限制。
- 此配置适合个人使用。服务无用户登录，默认最多同时处理两个任务。对外提供服务前应配置 HTTPS、身份验证、限流、出站网络限制、隔离运行的媒体处理进程和磁盘配额。反向代理需允许上传并保留 Content-Length。剪贴板读取需浏览器授权，可手动粘贴。

## 测试

在项目目录运行

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
node --test tests/*.mjs
```

Python 测试使用 FFmpeg 生成样片，以本地 HTTP 服务提供分离的音视频流，替换平台元数据响应，执行真实的下载、合并和转码。还覆盖音轨选择、MP3 编码、字幕下载、链接处理、任务取消、上传和过期处理。Node.js 测试覆盖音频分段、语言选择、时间轴输出、缓存复用和取消。自动化测试不需要下载模型或访问公开视频平台。

Outfit 字体按 SIL Open Font License 授权，见 static/Outfit-LICENSE.txt。
