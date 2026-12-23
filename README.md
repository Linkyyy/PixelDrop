# PixelDrop · 视频、音频与字幕下载

中文视频转换网站。页面使用原生 HTML、CSS 和 JavaScript，FastAPI 接收任务，yt-dlp 解析公开视频，FFmpeg 合并音视频或提取 MP3，字幕可单独下载。前端字体、图标和背景均随项目提供。

## 部署到 Vercel

[使用 Vercel 导入 Linkyyy/PixelDrop](https://vercel.com/new/import?s=https%3A%2F%2Fgithub.com%2FLinkyyy%2FPixelDrop)

在 Vercel 选择此 GitHub 仓库，根目录保留为仓库根目录，框架预设选 Other，使用仓库内的 vercel.json。点击 Deploy。无需配置网站运行密钥，请勿将用于管理部署的 Vercel Token 放入网站配置。授权 Git 集成后，main 的新提交可触发重新部署。

- Vercel 通过 npm run build 生成 dist，使用 api/convert.py 处理单个链接请求。函数临时获取视频和可选音轨，流式传给浏览器并清理临时文件。浏览器用 FFmpeg.wasm 合并和转码，本地文件不会上传。首次使用需加载约 31 MB 的转换组件。
- 在线版每次输入上限 128 MiB，记录只在当前标签页保留，刷新即清空。实际可处理大小受函数超时、临时空间、流式响应、浏览器内存和平台访问限制影响。部分 YouTube 视频需要运行时支持 JavaScript 或登录，可能无法获取。大文件建议使用下面的本机版。
- 公开部署会消耗流量和函数配额，建议在 Vercel 开启访问保护和请求限流。部署后用有权下载的公开视频验证外站访问。
- 本地检查在线版构建可运行 `npm ci` 和 `npm run build`。浏览器组件使用 [@ffmpeg/core 0.12.10](https://www.npmjs.com/package/@ffmpeg/core/v/0.12.10)，见 [上游源码及构建说明](https://github.com/ffmpegwasm/ffmpeg.wasm) 和 [GPL-2.0](static/GPL-2.0.txt)。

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

1. 粘贴单个视频的分享链接。支持 YouTube（含 Shorts、youtu.be）、哔哩哔哩（含 BV、av、分 P、b23.tv）、X / Twitter、TikTok 和 Vimeo 的常见链接。也可点击「本地转换」或拖入本地视频。
2. 选择「视频」「音频」或「字幕」，调整选项后点击下载。切换类型时会保留链接。
3. 保持页面打开。可中途取消。完成后浏览器会自动下载，也可在「下载记录」中重新下载。

| 下载类型 | 文件 | 选项 |
| --- | --- | --- |
| 视频 | MP4 | 最佳画质或 360p 至 2160p 上限，保留 H.264 和 AAC 兼容轨道，不放大画面 |
| 音频 | MP3 | 从链接或本地视频提取，可选 128、192（默认）、320 kbps，优先获取独立音轨 |
| 字幕 | SRT / ZIP | 仅支持在线视频，日语、中文和英语可单独下载，也可选择「三语打包」 |

字幕优先使用平台提供的人工字幕，其次使用可用的自动字幕或平台翻译。自动字幕标记为 `.auto.srt`。三语打包会将可用的 UTF-8 字幕分别写入 ZIP，并在页面提示缺失的语言。网站不自行转写、翻译，也不识别视频画面中的文字。部分平台需要登录才能获取字幕。

仅用于你拥有或获准下载的视频，请遵守平台条款。项目不提供登录、付费内容、直播或 DRM 视频下载。

## 本机版网络、存储和部署

- **联网的是运行 Python 的电脑或服务器。** 它需要访问对应站点、API 和媒体 CDN。遇到代理返回 403 时请检查部署环境的出站访问权限。即使普通网页可打开，平台仍可能要求登录、限制地区或拒绝数据中心 IP。遇到站点接口变化时，可以在虚拟环境里运行 `python -m pip install -U "yt-dlp[default]"` 并重启服务。
- 本地转换会上传文件到运行服务的机器。如希望视频留在自己的电脑上，请在本机运行。最长 2 小时，本地上传最大 512 MiB，在线源和最终文件各限 2 GiB。生成的文件保留 30 分钟，正常停服即清理。清空记录只移除本浏览器的记录。下载地址带随机访问凭证，请勿分享。
- 此配置适合个人使用。服务无用户登录，默认最多同时处理两个任务。对外提供服务前应配置 HTTPS、身份验证、限流、出站网络限制、隔离运行的媒体处理进程和磁盘配额。反向代理需允许上传并保留 Content-Length。剪贴板读取需浏览器授权，可手动粘贴。

## 测试

在项目目录运行

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```

测试使用 FFmpeg 生成样片，以本地 HTTP 服务提供分离的音视频流，替换平台元数据响应，执行真实的下载、合并和转码。还覆盖 MP3 编码、字幕格式转换、三语打包、分享链接处理、任务取消、上传、分段下载和过期处理。测试无需公开视频平台账号，不能证明外部平台当前可访问。

Outfit 字体按 SIL Open Font License 授权，见 static/Outfit-LICENSE.txt。
