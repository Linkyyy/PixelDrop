import { cp, copyFile, readFile, writeFile } from "node:fs/promises";

await cp("static", "dist", { recursive: true });
for (const name of ["ffmpeg-core.js", "ffmpeg-core.wasm"]) {
  await copyFile("node_modules/@ffmpeg/core/dist/umd/" + name, "dist/" + name);
}
const home = await readFile("static/index.html", "utf8");
await writeFile("dist/index.html", home
  .replace('<script src="/app.js"', '<script src="/browser.js" defer></script>\n  <script src="/app.js"')
  .replace("文件保留 30 分钟，可在本浏览器的", "文件在本标签页最多保留 30 分钟，刷新即清空。可在")
  .replace("在线源文件和输出文件上限均为 2 GB，本地上传上限 512 MB", "在线和本地视频上限均为 128 MB，本地视频在浏览器内处理")
  .replace("仅保留本浏览器最近 30 分钟的记录", "仅保留本标签页最近 30 分钟的记录")
  .replace("</dialog>", '<p class="notice">浏览器转换使用 <a href="https://github.com/ffmpegwasm/ffmpeg.wasm" target="_blank" rel="noopener">FFmpeg.wasm 0.12.10</a> · <a href="/GPL-2.0.txt">GPL-2.0+</a></p></dialog>'));
