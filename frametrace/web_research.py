"""M5.5 lightweight web research augmentation for video & digital art analysis.

Primary engine: DeepSeek official standalone Search API (`POST /v1/tools/search`, zero per-query
tool fee, domestic direct connection, returns ranked summaries & URLs).
Fallback engine: Google Gemini native `google_search` grounding when DeepSeek is not configured.
All failures degrade gracefully so web lookup never blocks report generation.
"""
from __future__ import annotations

import json
import re
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from . import __version__
from .ai_providers import (
    AIProviderStore,
    ProviderCallError,
    _KeepAliveHTTPHandler,
    _KeepAliveHTTPSHandler,
    _safe_http_url,
    gemini_native_completion,
    is_gemini_provider,
    is_loopback_base_url,
)

_WEB_CONTEXT_EN = (
    "External references\n"
    "Use these sources only for background on the work, exhibition, visual style or technique. "
    "Verify the identity of the work before attributing facts to it. Ground at least 80% of the report "
    "in the video's own visual and audio evidence."
)

_NOISE_TOKENS = re.compile(
    r"(?:\b4K\b|\b8K\b|\bHD\b|\b1080[pP]\b|\b60[fF][pP][sS]\b|官方MV|中文字幕|双语字幕|高清|完整版|纯享版)",
    flags=re.IGNORECASE,
)


def _is_deepseek_provider(provider: dict) -> bool:
    base_url = str(provider.get("base_url") or "").strip()
    if not base_url:
        return False
    host = (urlsplit(base_url).hostname or "").lower()
    if host in ("api.deepseek.com", "api.seek.com"):
        return True
    if is_loopback_base_url(base_url):
        ident = f"{provider.get('name', '')} {provider.get('model', '')}".lower()
        return "deepseek" in ident
    return False


def _deepseek_search_endpoint(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    if cleaned.endswith("/chat/completions"):
        cleaned = cleaned[:-len("/chat/completions")]
    if not cleaned.endswith("/v1"):
        parts = urlsplit(cleaned)
        return f"{parts.scheme}://{parts.netloc}/v1/tools/search"
    return f"{cleaned}/tools/search"


def build_research_queries(bookmark: dict) -> list[str]:
    """Build up to 2 complementary queries: (1) work/entity context, (2) aesthetic/technical lineage."""
    raw_title = str(bookmark.get("title") or "").strip()
    author = str(bookmark.get("author") or "").strip()
    desc = str(bookmark.get("description_snippet") or "").strip()
    notes = str(bookmark.get("notes") or "").strip()
    tags = [str(t).strip() for t in (bookmark.get("tags") or []) if str(t).strip()]

    clean_title = re.sub(r"\s+", " ", _NOISE_TOKENS.sub(" ", raw_title)).strip(" -_|·")
    queries: list[str] = []
    if clean_title:
        q1 = f"{clean_title} {author}".strip() if author and author.lower() not in clean_title.lower() else clean_title
        queries.append(q1[:110])

    # Build a second complementary query targeting style, exhibition, or digital technique keywords
    hint_parts: list[str] = []
    if tags:
        hint_parts.extend(tags[:3])
    if notes:
        hint_parts.append(notes[:50])
    elif desc:
        hint_parts.append(desc[:60])
    hint_str = re.sub(r"\s+", " ", " ".join(hint_parts)).strip()
    if hint_str and hint_str.lower() != (queries[0].lower() if queries else ""):
        anchor = clean_title[:40] if clean_title else author[:30]
        q2 = f"{anchor} {hint_str}".strip()[:110]
        if not queries or q2.lower() != queries[0].lower():
            queries.append(q2)
    return queries[:2]


def deepseek_search(provider: dict, query: str, *, count: int = 5, timeout: float = 12.0) -> list[dict]:
    """Query DeepSeek standalone `POST /v1/tools/search` endpoint and return filtered entries."""
    q = (query or "").strip()[:120]
    if not q:
        return []
    endpoint = _deepseek_search_endpoint(provider["base_url"])
    api_key = provider.get("api_key", "")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"FrameTrace/{__version__}",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = json.dumps({"query": q, "count": max(1, min(int(count), 10)), "need_content": False}, ensure_ascii=False).encode("utf-8")
    context = ssl.create_default_context() if endpoint.startswith("https://") else None
    opener = build_opener(_KeepAliveHTTPHandler(), _KeepAliveHTTPSHandler(context=context))
    req = Request(endpoint, data=payload, headers=headers, method="POST")
    with opener.open(req, timeout=timeout) as resp:
        doc = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))
    results = doc.get("results") if isinstance(doc, dict) and isinstance(doc.get("results"), list) else []
    cleaned: list[dict] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        url = _safe_http_url(item.get("url"))
        if not url:
            continue
        score = item.get("rerank_score")
        if isinstance(score, (int, float)) and not isinstance(score, bool) and float(score) < 0.8:
            continue
        title = str(item.get("title") or url).strip()[:160]
        summary = str(item.get("summary") or item.get("snippet") or "").strip()[:900]
        if not summary:
            continue
        cleaned.append({
            "title": title,
            "url": url,
            "summary": summary,
            "score": float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else 1.5,
        })
    return cleaned


def gather_web_research(
    bookmark: dict,
    provider_store: AIProviderStore,
    *,
    active_provider: dict | None = None,
    active_uses_native_gemini: bool = False,
    report_language: str = "zh",
    cancel_check=None,
) -> dict:
    """Fetch external background & technique context without blocking or failing main analysis."""
    en = report_language == "en"
    queries = build_research_queries(bookmark)
    if not queries:
        return {"used": False, "engine": "", "context_text": "", "sources": [], "delegate_to_gemini_native": False}

    all_secret_providers: list[dict] = []
    pub_list = provider_store.list().get("providers", [])
    for pub in pub_list:
        sec = provider_store.get_secret(pub["id"])
        if sec is not None:
            all_secret_providers.append(sec)

    # 1. Primary path: DeepSeek free `/v1/tools/search`
    ds_provider = next(
        (p for p in all_secret_providers if _is_deepseek_provider(p) and (p.get("api_key") or is_loopback_base_url(p["base_url"]))),
        None,
    )
    if ds_provider is not None:
        merged: list[dict] = []
        seen_urls: set[str] = set()
        had_success = False
        for q in queries:
            if cancel_check and cancel_check():
                raise ProviderCallError("深度分析任务已取消。", "cancelled")
            try:
                hits = deepseek_search(ds_provider, q, count=4, timeout=12.0)
                had_success = True
            except HTTPError as exc:
                try:
                    exc.close()
                except OSError:
                    pass
                continue
            except (URLError, TimeoutError, OSError, ValueError):
                continue
            for h in hits:
                if h["url"] not in seen_urls:
                    seen_urls.add(h["url"])
                    merged.append(h)
        if merged:
            merged.sort(key=lambda x: x["score"], reverse=True)
            top = merged[:5]
            lines = [
                _WEB_CONTEXT_EN if en else
                "【联网检索外部参考（仅作作品/展览背景核实与视觉流派/数字技法参照；报告 80% 以上篇幅必须紧扣本片自身画面与视听证据，未命中确切同名作品时切勿张冠李戴）】"
            ]
            for idx, item in enumerate(top, start=1):
                lines.append(
                    f"{idx}. {item['title']} ({item['url']}) — {item['summary']}" if en else
                    f"{idx}. 《{item['title']}》（{item['url']}）：{item['summary']}"
                )
            return {
                "used": True,
                "engine": "deepseek_search",
                "context_text": "\n".join(lines),
                "sources": [{"title": x["title"], "url": x["url"]} for x in top],
                "delegate_to_gemini_native": False,
            }
        if had_success:
            return {"used": False, "engine": "deepseek_search", "context_text": "", "sources": [], "delegate_to_gemini_native": False}

    # 2. If main call itself is running via native Gemini API, attach google_search tool in-place (zero extra RTT)
    if active_uses_native_gemini and active_provider is not None and is_gemini_provider(active_provider):
        return {"used": True, "engine": "gemini_google_search", "context_text": "", "sources": [], "delegate_to_gemini_native": True}

    # 3. Secondary fallback: lightweight Gemini grounded brief when user has a Gemini provider configured
    gem_provider = (
        active_provider
        if active_provider is not None and is_gemini_provider(active_provider)
        else next((p for p in all_secret_providers if is_gemini_provider(p) and (p.get("api_key") or is_loopback_base_url(p["base_url"]))), None)
    )
    if gem_provider is not None:
        if cancel_check and cancel_check():
            raise ProviderCallError("深度分析任务已取消。", "cancelled")
        if en:
            brief_system = (
                "Research film and digital art. Write a factual brief in English based only on verified search results. "
                "Preserve original names, titles and direct quotations. Never invent details."
            )
            brief_prompt = (
                "Research the work or subject below. In at most 200 English words, summarize the creative background, "
                "technical setup or central theme of the exact work, exhibition, music video or interview subject. "
                "If you cannot verify a match, say so and give only general context on the visual style or software technique.\n"
                f"Title: {bookmark.get('title') or ''}\n"
                f"Author: {bookmark.get('author') or ''}\n"
                f"Original description: {bookmark.get('description_snippet') or ''}\n"
                f"Notes: {bookmark.get('notes') or ''}"
            )
        else:
            brief_system = "你是严谨的影像与数字艺术资料检索员，只陈述检索到的客观事实与技术脉络，绝不编造。"
            brief_prompt = (
                f"请检索以下影像作品或相关数字艺术流派/技术背景，用不超过 600 字客观提炼："
                f"（1）若能检索到该具体作品/展览/MV/访谈对象的确切公开信息，简述其创作背景、装置/技术方案或核心议题；"
                f"（2）若无同名作品公开资料，则说明未检索到同名条目，并仅针对其涉及的视觉风格流派或软件技术提供简要行业背景。\n"
                f"标题：{bookmark.get('title') or ''}\n"
                f"作者：{bookmark.get('author') or ''}\n"
                f"原简介：{bookmark.get('description_snippet') or ''}\n"
                f"备注：{bookmark.get('notes') or ''}"
            )
        try:
            res = gemini_native_completion(
                gem_provider,
                system_prompt=brief_system,
                user_text=brief_prompt,
                json_mode=False,
                reasoning_effort="off",
                temperature=0.2,
                max_tokens=1024,
                enable_google_search=True,
                timeout=25.0,
                cancel_check=cancel_check,
            )
            brief = (res.get("content") or "").strip()[:1800]
            sources = res.get("web_sources") or []
            if brief:
                heading = (
                    _WEB_CONTEXT_EN if en else
                    "【联网检索外部参考（仅作作品/展览背景核实与视觉流派/数字技法参照；报告 80% 以上篇幅必须紧扣本片自身画面与视听证据，切勿喧宾夺主）】"
                )
                return {
                    "used": True,
                    "engine": "gemini_google_search",
                    "context_text": f"{heading}\n{brief}",
                    "sources": sources,
                    "delegate_to_gemini_native": False,
                }
        except (ProviderCallError, HTTPError, URLError, TimeoutError, OSError, ValueError):
            pass

    return {"used": False, "engine": "", "context_text": "", "sources": [], "delegate_to_gemini_native": False}
