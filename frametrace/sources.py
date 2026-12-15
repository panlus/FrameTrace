"""Source adapters: validation and conservative, deterministic URL normalization."""
from __future__ import annotations

import math
import re
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

SOURCES = ("youtube", "bilibili", "vimeo", "douyin", "xiaohongshu", "mana")
SOURCE_NAMES = {"youtube": "YouTube", "bilibili": "Bilibili", "vimeo": "Vimeo", "douyin": "抖音", "xiaohongshu": "小红书", "mana": "MANA"}
HOSTS = {
    "youtube": ("youtube.com", "youtu.be"),
    "bilibili": ("bilibili.com", "b23.tv"),
    "vimeo": ("vimeo.com",),
    "douyin": ("douyin.com",),
    "xiaohongshu": ("xiaohongshu.com", "xhslink.com"),
    "mana": ("manamana.net",),
}


# Only single-post routes are sent to the local resolver.
POST_ROUTES = {
    "instagram": ("www.instagram.com", r"/(?:p|reel|tv)/[A-Za-z0-9_-]+"),
    "tiktok": ("www.tiktok.com", r"/@[A-Za-z0-9._-]+/video/[0-9]+"),
    "x": ("x.com", r"/(?:[A-Za-z0-9_]+|i/web)/status/[0-9]+"),
    "pinterest": ("www.pinterest.com", r"/pin/[0-9]+"),
    "reddit": ("www.reddit.com", r"/(?:comments/[a-z0-9]+|(?:r|user)/[A-Za-z0-9_-]+/comments/[a-z0-9]+(?:/[A-Za-z0-9_-]+)?)"),
}
HOSTS.update(instagram=("instagram.com",), tiktok=("tiktok.com",), x=("x.com", "twitter.com"),
             pinterest=("pinterest.com",), reddit=("reddit.com", "v.redd.it"))
SOURCE_NAMES.update(instagram="Instagram", tiktok="TikTok", x="X / Twitter", pinterest="Pinterest", reddit="Reddit")
SOURCES += tuple(POST_ROUTES)


class SourceError(ValueError):
    """An input cannot be used as a supported public video URL."""


def _source_for_host(host: str) -> str:
    for source, domains in HOSTS.items():
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return source
    raise SourceError("暂不支持此网站。请使用 受支持平台的公开视频链接。")


def _public_vimeo_route(parts) -> bool:
    """Only numeric public routes and identity-independent presentation fields."""
    if not re.fullmatch(r"/[1-9][0-9]{0,14}/?", parts.path) or parts.fragment:
        return False
    if not parts.query:
        return True
    try:
        fields = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return False
    if len({key for key, _ in fields}) != len(fields):
        return False
    return all((key in ("autoplay", "muted") and value in ("0", "1"))
               or (key in ("fl", "fe") and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", value)))
               or (key == "stream_id" and bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,256}={0,2}", value)))
               for key, value in fields)


def parse_video_url(value: str) -> dict:
    if not isinstance(value, str):
        raise SourceError("视频链接必须是文本。")
    value = value.strip()
    if not value or len(value) > 4096 or re.search(r"[\x00-\x20\x7f\\]", value):
        raise SourceError("视频链接为空、过长或包含不安全字符。")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise SourceError("视频链接格式不正确。") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise SourceError("仅接受 http:// 或 https:// 视频链接。")
    if parts.username is not None or parts.password is not None:
        raise SourceError("链接中不能包含账号或密码。")
    host = (parts.hostname or "").lower()
    if not host or not host.isascii() or host.endswith(".") or port not in (None, 80, 443):
        raise SourceError("链接域名或端口不受支持。")
    source = _source_for_host(host)
    # Preserve uncertain links, especially short links and signed share URLs.
    normalized = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, parts.fragment))
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    segments = [x for x in parts.path.split("/") if x]
    video_id = None
    if source == "youtube":
        if host == "youtu.be" and re.fullmatch(r"/[A-Za-z0-9_-]{11}/?", parts.path):
            video_id = segments[0]
        elif host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
            if parts.path in ("/watch", "/watch/") and len([k for k, _ in parse_qsl(parts.query, keep_blank_values=True) if k == "v"]) == 1:
                video_id = query.get("v")
            elif re.fullmatch(r"/(?:shorts|embed|live)/[A-Za-z0-9_-]{11}/?", parts.path):
                video_id = segments[1]
        if video_id and re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            normalized = "https://www.youtube.com/watch?v=" + video_id
    elif source == "bilibili" and host in ("bilibili.com", "www.bilibili.com", "m.bilibili.com"):
        pages = [v for k, v in parse_qsl(parts.query, keep_blank_values=True) if k == "p"]
        valid_pages = not pages or (len(pages) == 1 and re.fullmatch(r"[1-9][0-9]{0,5}", pages[0]))
        if valid_pages and re.fullmatch(r"/video/(?:BV[A-Za-z0-9]{10}|av[1-9][0-9]{0,18})/?", parts.path):
            normalized = "https://www.bilibili.com/video/" + segments[1] + "/"
            # Bilibili multi-part videos are distinct research references.
            if query.get("p", "1").isdigit() and int(query.get("p", "1")) > 1:
                normalized += "?p=" + str(int(query["p"]))
    elif source == "vimeo" and host in ("vimeo.com", "www.vimeo.com") and _public_vimeo_route(parts):
        normalized = "https://vimeo.com/" + segments[0]
    elif source == "douyin" and host in ("douyin.com", "www.douyin.com"):
        if re.fullmatch(r"/video/[1-9][0-9]{14,21}/?", parts.path):
            normalized = "https://www.douyin.com/video/" + segments[1]
        else:
            modal_ids = [v for k, v in parse_qsl(parts.query, keep_blank_values=True) if k == "modal_id"]
            if len(modal_ids) == 1 and re.fullmatch(r"[1-9][0-9]{14,21}", modal_ids[0]):
                normalized = "https://www.douyin.com/video/" + modal_ids[0]
    elif source == "xiaohongshu" and host in ("xiaohongshu.com", "www.xiaohongshu.com") and not parts.fragment:
        if re.fullmatch(r"/discovery/item/[0-9a-f]{24}/?", parts.path):
            raw_pairs = [part for part in parts.query.split("&") if part]
            kept = [part for part in raw_pairs if part.split("=", 1)[0] in ("xsec_token", "xsec_source")]
            qs = "&".join(kept) if kept else parts.query
            normalized = "https://www.xiaohongshu.com/explore/" + segments[2] + (f"?{qs}" if qs else "")
    elif source == "mana" and host in ("manamana.net", "www.manamana.net", "m.manamana.net"):
        path = parts.path.rstrip("/")
        if path == "/article/detail":
            raise SourceError("此链接是 MANA 图文文章页，请使用 MANA 视频作品页链接（/video/detail?id=...）。")
        ids = [v for k, v in parse_qsl(parts.query, keep_blank_values=True) if k == "id"]
        if path == "/video/detail" and len(ids) == 1 and re.fullmatch(r"[1-9][0-9]{0,14}", ids[0]):
            normalized = "https://www.manamana.net/video/detail?id=" + ids[0]
    elif source in POST_ROUTES:
        canonical, pattern = POST_ROUTES[source]
        allowed = {item for domain in HOSTS[source] for item in (domain, "www." + domain)}
        path = parts.path.rstrip("/")
        if source == "reddit" and re.fullmatch(r"/gallery/[a-z0-9]+", path):
            raise SourceError("此链接是 Reddit 多项媒体相册，请使用单个视频帖子。")
        if source == "reddit" and re.fullmatch(r"/video/[a-z0-9]+", path):
            pattern = r"/video/[a-z0-9]+"
        if host == "v.redd.it":
            canonical, pattern = host, r"/[a-z0-9]+"
        if host not in allowed or not re.fullmatch(pattern, path):
            raise SourceError("请使用完整的公开帖子或原生视频链接。")
        normalized = "https://" + canonical + path
    return {
        "url": normalized, "source": source,
        "title": "待核实的 " + SOURCE_NAMES[source] + " 链接",
        "author": "", "thumbnail_url": None, "duration": None, "verified": False,
    }


def external_search_url(source: str, query: str) -> str:
    if source not in SOURCES:
        raise SourceError("未知视频平台。")
    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        raise SourceError("请输入 1–500 字符的搜索词。")
    query = query.strip()
    if any(ord(ch) < 32 for ch in query):
        raise SourceError("搜索词包含无效字符。")
    templates = {
        "youtube": "https://www.youtube.com/results?" + urlencode({"search_query": query}),
        "bilibili": "https://search.bilibili.com/all?" + urlencode({"keyword": query}),
        "vimeo": "https://vimeo.com/search?" + urlencode({"q": query}),
        "douyin": "https://www.douyin.com/search/" + quote(query, safe=""),
        "xiaohongshu": "https://www.xiaohongshu.com/search_result?" + urlencode({"keyword": query, "source": "web_explore_feed"}),
        "mana": "https://www.manamana.net/video?" + urlencode({"keyword": query}),
    }
    templates.update(instagram="https://www.instagram.com/explore/search/keyword/?" + urlencode({"q": query}),
                     tiktok="https://www.tiktok.com/search?" + urlencode({"q": query}),
                     x="https://x.com/search?" + urlencode({"q": query}),
                     pinterest="https://www.pinterest.com/search/pins/?" + urlencode({"q": query}),
                     reddit="https://www.reddit.com/search/?" + urlencode({"q": query}))
    return templates[source]


def parse_metadata_url(value: str) -> dict:
    """Only canonical public video routes may be passed to an extractor.

    Link-only bookmarks deliberately accept more routes than metadata lookup.
    Validate the original host/path before normalization can discard them.
    """
    video = parse_video_url(value)
    parts = urlsplit(value.strip())
    host = (parts.hostname or "").lower()
    query = parse_qsl(parts.query, keep_blank_values=True)
    supported = False
    if video["source"] == "youtube":
        if host == "youtu.be":
            supported = bool(re.fullmatch(r"/[A-Za-z0-9_-]{11}/?", parts.path))
        elif host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
            ids = [v for k, v in query if k == "v"]
            supported = (parts.path in ("/watch", "/watch/") and len(ids) == 1
                         and bool(re.fullmatch(r"[A-Za-z0-9_-]{11}", ids[0]))) or bool(
                             re.fullmatch(r"/(?:shorts|embed|live)/[A-Za-z0-9_-]{11}/?", parts.path))
    elif video["source"] == "bilibili" and host in ("bilibili.com", "www.bilibili.com", "m.bilibili.com"):
        pages = [v for k, v in query if k == "p"]
        supported = bool(re.fullmatch(r"/video/(?:BV[A-Za-z0-9]{10}|av[1-9][0-9]{0,18})/?", parts.path))
        supported = supported and (not pages or (len(pages) == 1 and bool(re.fullmatch(r"[1-9][0-9]{0,5}", pages[0]))))
    elif video["source"] == "vimeo" and host in ("vimeo.com", "www.vimeo.com"):
        supported = _public_vimeo_route(parts)
    elif video["source"] == "tiktok" and host in ("tiktok.com", "www.tiktok.com"):
        supported = bool(re.fullmatch(POST_ROUTES["tiktok"][1], parts.path.rstrip("/")))
    elif video["source"] == "xiaohongshu" and host in ("xiaohongshu.com", "www.xiaohongshu.com"):
        supported = bool(re.fullmatch(r"/(?:explore|discovery/item)/[0-9a-f]{24}/?", parts.path)) and not parts.fragment
    elif video["source"] == "douyin":
        if host in ("douyin.com", "www.douyin.com"):
            supported = bool(re.fullmatch(r"https://www\.douyin\.com/video/[1-9][0-9]{14,21}", video["url"]))
        elif host == "v.douyin.com":
            supported = bool(re.fullmatch(r"/[A-Za-z0-9_-]{4,32}/?", parts.path)) and not parts.query and not parts.fragment
    elif video["source"] == "mana" and host in ("manamana.net", "www.manamana.net", "m.manamana.net"):
        ids = [v for k, v in query if k == "id"]
        supported = parts.path.rstrip("/") == "/video/detail" and len(ids) == 1 and bool(re.fullmatch(r"[1-9][0-9]{0,14}", ids[0]))
    elif video["source"] in ("instagram", "x", "pinterest", "reddit"):
        supported = True
    if not supported:
        raise SourceError("此链接暂不支持信息补全；请使用完整公开视频链接（或受支持的抖音作品/短链）。仍可仅收藏链接。")
    return video


def extract_share_url(value: str) -> str | None:
    """Extract a single supported video URL embedded in pasted platform share text."""
    if not isinstance(value, str) or not value or len(value) > 4096:
        return None
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\\]", value):
        return None
    lowered = value.lstrip().lower()
    if lowered.startswith(("http:", "https:", "file:", "javascript:", "data:", "ftp:")):
        return None
    candidates = re.findall(r"https?://[^\s<>\"'\u3000-\u303f\uff00-\uffef]+", value)
    if not candidates:
        return None
    matched = {}
    for raw in candidates:
        cleaned = raw.rstrip(".,!?;:)]}>")
        try:
            parsed = parse_video_url(cleaned)
        except SourceError:
            continue
        matched[parsed["url"]] = cleaned
    if len(matched) == 1:
        return next(iter(matched.values()))
    return None


THUMBNAIL_CDNS = (
    "ytimg.com", "ggpht.com", "hdslb.com", "biliimg.com", "vimeocdn.com",
    "xhscdn.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "muscdn.com",
    "douyinpic.com", "byteimg.com", "ibyteimg.com",
    "twimg.com", "pinimg.com", "redd.it", "redditmedia.com", "cdninstagram.com", "fbcdn.net",
    "manamana.net",
)
HTTP_THUMBNAIL_CDNS = ("ytimg.com", "hdslb.com", "biliimg.com", "vimeocdn.com", "xhscdn.com")


def safe_thumbnail(value: object) -> str | None:
    """HTTPS on known image CDNs, upgrading HTTP only for approved CDN hosts."""
    if not isinstance(value, str) or len(value) > 4096 or re.search(r"[\x00-\x20\x7f\\]", value):
        return None
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if parsed.username is not None or parsed.password is not None:
            return None
        if (not host.isascii() or len(host) > 253 or not re.fullmatch(
                r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*", host)):
            return None
        allowed = HTTP_THUMBNAIL_CDNS if parsed.scheme == "http" else THUMBNAIL_CDNS
        if not any(host == domain or host.endswith("." + domain) for domain in allowed):
            return None
        if parsed.scheme == "http" and parsed.port in (None, 80):
            return urlunsplit(("https", host, parsed.path, parsed.query, parsed.fragment))
        if parsed.scheme == "https" and parsed.port in (None, 443):
            return value
        return None
    except ValueError:
        return None


def _xhs_thumb_tier(url: str) -> int:
    """Rank Xiaohongshu CDN variants so full-resolution covers beat tiny previews."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host != "xhscdn.com" and not host.endswith(".xhscdn.com"):
        return 1
    path = parts.path.lower()
    if "!h5_1080" in path or "!nd_orig_" in path:
        return 3
    if "!nd_dft_" in path:
        return 2
    if "!nd_prv_" in path or "!style_" in path:
        return 0
    return 1


def select_thumbnail(info: object) -> str | None:
    """Prefer the main image, then safe alternatives by preference and dimensions."""
    if not isinstance(info, dict):
        return None
    primary = safe_thumbnail(info.get("thumbnail"))
    if primary and _xhs_thumb_tier(primary) >= 1:
        return primary
    thumbnails = info.get("thumbnails")
    candidates = [item for item in thumbnails if isinstance(item, dict)] if isinstance(thumbnails, list) else []
    if primary:
        candidates.append({"url": primary})
    if not candidates:
        return None

    def rank(candidate: dict) -> tuple:
        url = safe_thumbnail(candidate.get("url"))
        tier = _xhs_thumb_tier(url) if url else -1
        def number(key: str) -> float:
            value = candidate.get(key)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return 0
            try:
                value = float(value)
                return value if math.isfinite(value) else 0
            except (OverflowError, ValueError):
                return 0
        return (tier, number("preference"), number("width"), number("height"))

    for candidate in sorted(candidates, key=rank, reverse=True):
        result = safe_thumbnail(candidate.get("url"))
        if result:
            return result
    return None
