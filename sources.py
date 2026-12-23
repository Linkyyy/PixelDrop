"""Turn public share links into single-video URLs for supported extractors."""
import re
from urllib.parse import parse_qs, urlsplit


def video_url(value: str) -> str:
    if len(value) > 4096:
        raise ValueError("链接过长，请重新复制视频链接")
    if re.fullmatch(r"(?i:bv)[a-zA-Z0-9]{10}", value.strip()):
        return f"https://www.bilibili.com/video/BV{value.strip()[2:]}/"
    # Mobile share actions often put descriptive text around the URL.
    match = re.search(r"""https?://[^\s<>"'，。！？、；【】（）]+""", value, re.I)
    if not match:
        raise ValueError("请输入完整的视频链接，以 http:// 或 https:// 开头")
    try:
        parts = urlsplit(match.group().rstrip(".,;!?)】]"))
    except ValueError:
        raise ValueError("视频链接格式有误") from None

    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    query = parse_qs(parts.query)
    if host in {"youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}:
        if host == "youtu.be":
            key = path[1:]
        elif path == "/watch":
            key = query.get("v", [""])[0]
        elif m := re.fullmatch(r"/(?:embed|shorts|live)/([\w-]+)", path):
            key = m[1]
        else:
            key = ""
        if re.fullmatch(r"[a-zA-Z0-9_-]{11}", key):
            return f"https://www.youtube.com/watch?v={key}"
    elif host in {"bilibili.com", "m.bilibili.com"}:
        if m := re.fullmatch(r"/(?:s/)?video/(BV[a-zA-Z0-9]{10}|av[0-9]+)", path):
            page = query.get("p", [""])[0]
            suffix = f"?p={page}" if re.fullmatch("[1-9][0-9]{0,4}", page) else ""
            return f"https://www.bilibili.com/video/{m[1]}/{suffix}"
    elif host == "b23.tv" and re.fullmatch("/[a-zA-Z0-9_-]{3,32}", path):
        return f"https://b23.tv{path}"
    elif host in {"x.com", "twitter.com", "mobile.twitter.com"}:
        if re.fullmatch(r"/(?:[a-zA-Z0-9_]+|i/web)/status/[0-9]+(?:/video/[0-9]+)?", path):
            return f"https://x.com{path}"
    elif host in {"vimeo.com", "player.vimeo.com"}:
        if m := re.fullmatch("/(?:video/)?([0-9]+)", path):
            return f"https://vimeo.com/{m[1]}"
    elif host == "tiktok.com" and re.fullmatch(r"/@[a-zA-Z0-9._-]+/video/[0-9]+", path):
        return f"https://www.tiktok.com{path}"
    elif host in {"vm.tiktok.com", "vt.tiktok.com"} and re.fullmatch("/[a-zA-Z0-9_-]+", path):
        return f"https://{host}{path}/"

    raise ValueError("暂不支持此链接，请使用下方平台的单个公开视频链接")
