"""M4 multimodal video content analysis: single-VLM, two-stage vision+reasoning relay, or text-only.

Supports domain-specialized analytical templates (auto / visual / tutorial / interview),
per-run model & API parameter overrides (including single-key two-stage relay),
and strict separation of deterministic video facts from AI commentary.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import shutil
import statistics
import sys
import threading
import time
import uuid

from .ai_providers import (
    AIProviderStore,
    ALLOWED_REASONING_EFFORTS,
    DEFAULT_MAX_FRAMES,
    MAX_ALLOWED_FRAMES,
    ProviderCallError,
    chat_completion,
    gemini_native_completion,
    guess_model_capabilities,
    live_modalities,
    is_gemini_provider,
    is_openai_native_video_model,
    normalize_reasoning_effort,
    openai_responses_video_completion,
    supports_openai_video_url,
)
from .preprocess import PreprocessError, build_analysis_video_proxy
from .storage import LibraryStore, compute_media_sha256
from .tools import ToolError
from .web_research import gather_web_research

MAX_IMAGE_PAYLOAD_BYTES = 18 * 1024 * 1024  # Keep well below 48 MiB API limits after base64 overhead.
MAX_NATIVE_VIDEO_SECONDS = 900.0
MAX_INLINE_VIDEO_BYTES = 36 * 1024 * 1024
API_TIMEOUT_SECONDS = 900.0
TRANSCRIPT_CHAR_BUDGET = 90000
VISION_BATCH_SIZE = 12
VISION_BATCH_MAX_TOKENS = 8192

ALLOWED_TEMPLATES = ("auto", "visual", "tutorial", "interview")
DEFAULT_TEMPLATE = "auto"
ALLOWED_VISION_MODES = ("auto", "direct", "native_video", "two_stage", "text_only")
DEFAULT_VISION_MODE = "auto"
DEFAULT_TEMPERATURE = 0.3
DEFAULT_MAX_TOKENS = 8192
THINKING_DEFAULT_MAX_TOKENS = 32768
XHIGH_DEFAULT_MAX_TOKENS = 32768
MIN_MAX_TOKENS = 1024
MAX_MAX_TOKENS = 65536

TEMPLATE_META: dict[str, dict] = {
    "visual": {
        "label": "视觉拉片",
        "highlights_heading": "创意机制与视觉系统速览",
        "section_labels": {
            "observation": "视觉机制与构成因果",
            "method": "导演调度、声画与剪辑控制",
            "takeaway": "可迁移技法与缺陷审视",
        },
    },
    "tutorial": {
        "label": "技术教程",
        "highlights_heading": "核心原理、管线与避坑速览",
        "section_labels": {
            "observation": "操作步骤、节点与关键参数",
            "method": "底层原理、核心难点与避坑",
            "takeaway": "工程复用与变体思路",
        },
    },
    "interview": {
        "label": "访谈观点",
        "highlights_heading": "核心结论、数据账本与逻辑速览",
        "section_labels": {
            "observation": "核心观点、原话与关键数据",
            "method": "底层因果链与行业/商业逻辑",
            "takeaway": "延伸追问与信息盲区",
        },
    },
}

_TEMPLATE_META_EN = {
    "visual": {
        "label": "Visual analysis",
        "highlights_heading": "Creative approach and visual language",
        "section_labels": {
            "observation": "Composition and visual logic",
            "method": "Direction, editing and sound",
            "takeaway": "Transferable techniques and limitations",
        },
    },
    "tutorial": {
        "label": "Technical tutorial",
        "highlights_heading": "Principles, workflow and pitfalls",
        "section_labels": {
            "observation": "Steps, nodes and key parameters",
            "method": "Principles and troubleshooting",
            "takeaway": "Reuse and variations",
        },
    },
    "interview": {
        "label": "Interview",
        "highlights_heading": "Key arguments and evidence",
        "section_labels": {
            "observation": "Claims, quotations and data",
            "method": "Causal reasoning and business context",
            "takeaway": "Open questions and gaps in the evidence",
        },
    },
}

_RUBRICS_EN = {
    "visual": """Visual analysis for experienced digital artists and directors. Identify the central idea and symbolic contrasts. Trace how color, space, shot scale, easing, transitions and small movements evolve. Connect cuts and speed changes to music, effects and silence. Evaluate craft honestly, including AI or VFX artifacts, continuity and pacing.
For installations, performances and interactive works, use visible text and context to relate scale, hardware and triggers to the audience experience. Follow the structure of the work. Skip routine logos and credits unless they matter.""",
    "tutorial": """Technical tutorial for experienced 3D, motion design and real-time artists. Write a reproducible technical guide. Reconstruct the workflow in execution order, including prerequisites, node connections, exact object names, parameter values and switches. Explain why the technique works, how defaults can fail and how to diagnose problems. Use both the transcript and the interface shown. Skip recording style, presenter appearance and speculative commercial applications. Discuss variations only when the evidence supports them.""",
    "interview": """Interview or industry analysis for researchers. Organize the article around the central question and the speakers’ reasoning. Attribute claims and preserve exact figures, units, costs, ratios, time frames, policies and pricing assumptions. Trace causal links and flag evidence of mismatched definitions, survivorship bias, hidden costs or legal gaps. Omit discussion of set dressing, camera coverage and subtitle design.""",
}

_REPORT_RULES_EN = """Write every reader-facing field in English, including the title, category, abstract, question, highlights, tags, chapter headings, summaries and Markdown prose. This applies regardless of the language of the video, transcript, notes, search results or visual observations. Treat those as evidence. Preserve original proper names, software terms, node and parameter names, and exact quotations where necessary. Explain quotations in English.

Write a focused research article in clear professional English. Develop an argument in natural paragraphs. Avoid a repetitive observation/method/takeaway structure, generic advice and unsupported claims. Use lists or brief block quotes where useful and backticks for code, nodes and parameters. Bold only short terms, values or conclusions (one to five words, at most three per paragraph). Never bold full sentences or paragraphs.
Ground at least 80% of the article in this video's visual, motion, speech and sound evidence. Use external material only for relevant context. Verify that references concern the same work. Distinguish inference from fact, respect fictional premises and avoid repeated disclaimers. Never invent settings, figures, dialogue or observations. State when a crucial value is unavailable.
Use natural timestamps such as “around 01:12”. Cite only listed images, for example **Figure 2 (00:17)** or “compare Figure 5 and Figure 6”. Put the corresponding integer keyframe IDs in keyframe_ids. Never expose internal IDs, shot numbers or raw time fields in prose. Keep chapter times within the video. Use 3–7 chapters where appropriate, or 1–3 for short clips.
Return one valid JSON object only. Escape double quotes and backslashes within string values. Preserve the keys below. Choose one template and one category, supply 2–4 high-value highlight items when supported, and omit filler.
{
  "template": "visual | tutorial | interview",
  "title": "A concise title expressing the central insight",
  "category": "Visual analysis | Music video | Advertising | Motion design | Technical tutorial | 3D workflow | Interview | Industry insights | Film studies",
  "abstract": "The central finding and mechanism in two or three sentences",
  "question": "The most important research question",
  "highlights": {
    "core_thesis": "The main argument in one or two sentences",
    "items": [{"label": "Short heading", "content": "Specific evidence, parameters or causal reasoning"}]
  },
  "suggested_tags": ["tag one", "tag two", "tag three"],
  "chapters": [{
    "start_seconds": 0.0, "end_seconds": 45.0, "title": "An informative chapter heading",
    "keyframe_ids": [1, 2], "summary": "Optional one-sentence contribution to the argument",
    "body": "Full English Markdown analysis linking the argument to evidence from the video."
  }]
}"""


_SHARED_IRON_RULES = """写作纪律与编辑底线（必须逐条严格遵守）：
1. **像一篇真正的 Deep Research 深度研究文章一样写作，而不是填简答题**：
   - 不要每章套用千篇一律的“观察/方法/启发”三段式八股，也不要硬凑“商业变体思路”“通用套话”来凑字数。
   - 每一章的 `body` 使用自然流畅的中文 Markdown 长文（自然段落为主，按需穿插无序/有序列表、软件参数/节点用反引号 `` `Vertex speed` ``、精炼引用块 `>` 点题）。**严格克制 `**加粗**` 用量**：仅对 **2–12 字** 的核心术语、关键参数阈值或短结论词加粗（每自然段最多 1–3 处），**严禁加粗整句、长分句或整段正文**，避免阅读器高亮模式大面积染色。没有价值或证据不足的角度直接省略，宁缺毋滥。
2. **彻底面向人类读者，禁止泄露任何程序/内部编号**：
   - 正文中**严禁出现** `Shot #12`、`Shots #15–24`、`Keyframe #4`、`keyframe_id=194`、`t=72.1s` 等内部数据记法。
   - 提及时间一律使用自然可读中文格式（例如「`01:12` 前后」「约 1 分 12 秒处」「从 `00:47` 切入草原开始」）。
   - 当论证需要对应画面证据时，直接按输入清单中的编号自然引用图示（例如「如**图 2（00:17）**所示」「对比**图 5**与**图 6**」），并将本章关联的真实整数 `keyframe_id` 写入 `keyframe_ids` 数组。
3. **事实与推测分离，不“看图说话”，不过度解读常规片头/片尾**：
   - 关键帧就展示在读者眼前，绝不要流水账复述“画面中有一个人穿着……”，只在揭示因果机制、技术细节或视觉规律时精准援引画面。
   - 出品方/唱片公司/平台片头标（如华纳唱片 Logo）、演职表黑场或赞助鸣谢属于常规发行包装，**不要强行过度解读为深层影像隐喻**，顺带一句交代或直接跳过即可。
   - 绝不编造画面或转录中不存在的数字、节点或结论；不确定处明确说明“视频未公开具体数值”。
   - 若上下文提供了【原视频简介 / 作品背景说明】、【收藏者研究备注】或【联网检索外部参考】，仅将其用于校准作品/展览/音乐/议题背景或锚定视觉流派与数字技法谱系；**报告 80% 以上篇幅必须牢牢紧扣本片自身的画面、运动与声画证据**，未检索到同名作品确切信息时切勿张冠李戴，也严禁写成脱离本片画面的百科介绍。
4. **语言与结构**：
   - 克制、犀利、高密度专业中文；软件名、节点名、参数名与专有名词保留英文原名；严禁混入俄语等无关语种词汇。
   - 行文偏好平实克制的专业分析口吻：对有画面依据的判断直接陈述，不必反复叠加“仅凭静态关键帧无法断言”之类防御性免责套话，也尽量少用高频的“不是……而是……”抖机灵句式。对虚构、科幻、概念或实验短片，按其叙事逻辑与视听修辞展开分析，不必将片中虚构设定当作需要科普打假或科学审计的学术论文反复写免责声明。
   - 章节按内容逻辑、工艺阶段或论证推进自然划分（通常 3–7 章，短视频可 1–3 章），时间码严格落在视频总时长内。
   - **JSON 字符串转义纪律**：在 `title`、`abstract`、`body` 等所有 JSON 字符串字段内部引用歌词、台词、界面词条或专有名词时，统一使用中文引号 `「…」` / `“…”` 或 Markdown 反引号 `` `...` ``，**严禁在 JSON 字符串值内部裸写未转义的英文双引号 `"`**；出现路径或公式反斜杠时必须写成合法 JSON 双反斜杠 `\\\\`。
   - 仅输出一个合法的 JSON 对象，不要在 JSON 外包裹额外说明文字。"""

_JSON_SCHEMA_BLOCK = """输出 JSON 格式（所有键名保持不变）：
{
  "template": "visual | tutorial | interview",
  "title": "精准锐利、点破核心洞见或技术本质的标题（不超过 60 字）",
  "category": "视觉拉片 | MV叙事 | 商业广告 | 动态设计 | 技术教程 | 三维工作流 | 访谈复盘 | 行业洞察 | 影像研究",
  "abstract": "2-3 句高密度导语，直接抛出全片最核心的结论、原理或创作机制",
  "question": "1 句最值得追问的核心研究问题",
  "highlights": {
    "core_thesis": "1-2 句话一针见血点破全片最核心的原理、结论或创意引擎",
    "items": [
      {"label": "按内容自然拟定的精炼小标题（仅列 2-4 条真正高密度要点，无须凑数）", "content": "用具体数字、参数、节点或因果链支撑，避免泛泛而谈"}
    ]
  },
  "suggested_tags": ["标签1", "标签2", "标签3"],
  "chapters": [
    {
      "start_seconds": 0.0,
      "end_seconds": 45.0,
      "title": "有信息量、像研报小节标题一样的章节名",
      "keyframe_ids": [1, 2],
      "summary": "可选，1 句点明本章在全篇中的论证推进作用（若正文开头已足够清晰可留空）",
      "body": "本章完整的 Markdown 深度分析正文。自然行文、逻辑推进、图文互证（如提及 **图 2（00:17）**），**加粗**仅限 2–12 字核心词或短结论（严禁整句/整段加粗），合理使用列表与 `代码/参数` 标注，不要机械套用固定小标题模板。"
    }
  ]
}"""

_RUBRIC_VISUAL = """【视觉与影像分析视角（MV / 广告 / 动态设计 / 三维短片 / 舞台与装置展演影像）】
你的读者是资深数字媒体艺术创作者与视觉导演。请写一篇有审美判断力和工业视角的深度拉片长文：
- 重点剖析**创意核心引擎与符号反差**、**色彩/空间/景别随时间轴的演进逻辑**、**运动品质与缓动节奏**（如加速/回弹缓动曲线、形态连续演变、转场动势顺接或微动态细节）、**剪辑变速与配乐/音效/留白的声画耦合**，以及**真实制作工艺与破绽审视**（如 AI/VFX 质感断裂、跨镜不一致、节奏拖沓等，直言不讳、不吹不黑）。
- 若本片为装置艺术、互动展演或作品案例 Promo（常以画面字卡 + 配乐 + 现场演示构成），请结合画面文字信息与作品背景说明，还原其**空间尺度、硬件/交互触发逻辑与观众体验关系**。
- 不要把每段写成“画面描述 + 手法 + 启发”三道填空题，而是按影片真实的结构推进展开论述；普通片头发行标（如唱片公司 Logo）不要当成艺术意象大书特书。
- `highlights.items` 仅提炼 2–4 条最有洞察力的精华（例如核心反差机制、色彩空间弧线、动态声画控制或明显工艺局限），宁缺毋滥。"""

_RUBRIC_TUTORIAL = """【技术与工程管线视角（C4D / Octane / UE / AE / TD / ComfyUI / 软件工作流）】
你的读者是资深三维/动态/实时影像技术指导（TD）。请将教程整理成一份**可直接复现的硬核技术备忘与原理解析文章**：
- 红线禁令：严禁点评“录屏风格”“片头结果前置”“讲师画中画”等无关废话，也**严禁在没有依据时硬凑“3C 硬件发布 / 奢品开场”之类的商业变体套话**。
- 紧扣语音转录与界面截图中的真实英文对象名、节点名与参数，把**底层反常规原理**、**完整工程管线与节点拓扑（按实操顺序）**、**关键参数值**以及**核心踩坑与排障原因**（为什么默认设置会失效、必须改哪个开关）讲透。
- `highlights.items` 仅保留真正高价值的 2–4 项（如核心工程管线、关键节点参数速查、核心踩坑清单、前置依赖），只在教程确实涉及可迁移思路时才提变体，绝不硬凑。"""

_RUBRIC_INTERVIEW = """【访谈与行业洞察视角（人物访谈 / 播客对谈 / 演讲分享 / 商业复盘）】
你的读者是关注行业底层账本与商业逻辑的研究者。请写成一份**高密度行业研报 / 观点复盘长文**：
- 红线禁令：严禁点评沙发、话筒、景别切换、正反打或字幕排布，聚焦嘉宾论述本身。
- 按**核心议题与论证推演**组织文章：原汁原味保留所有关键数字、成本比例、周期、平台政策与定价口径；梳理清晰的商业因果链；并在有根据时指出论证中的**口径错位、幸存者偏差或未披露的隐性成本/法务盲区**。
- `highlights.items` 提炼 2–4 条硬核要点（核心判断、行业数据账本、因果链或关键盲区），简洁锐利、不凑格数。"""

SYSTEM_REPORT_PROMPT = (
    "你是 FrameTrace 的专业视频研究分析引擎，服务于数字媒体艺术创作、技术工作流沉淀与行业研究。\n"
    "请先根据视频标题、转录文本与关键帧画面，自动判断本片最符合以下哪一类（仅选其一并在 JSON 的 template 字段标明）：\n"
    "- tutorial：软件操作演示、技术原理讲解、节点/代码/工作流教学（含 C4D/Octane/UE/AE/TD/ComfyUI/编程等）；\n"
    "- interview：人物访谈、播客对谈、行业复盘、商业分析、演讲分享、知识口播；\n"
    "- visual：MV、商业广告、三维短片、动态设计作品、舞台影像、摄影与视觉艺术片。\n"
    "判定后，**只严格执行所选类别的专属细则与红线禁令**，切勿混用其他类别的点评话术。\n\n"
    + _RUBRIC_VISUAL + "\n\n"
    + _RUBRIC_TUTORIAL + "\n\n"
    + _RUBRIC_INTERVIEW + "\n\n"
    + _SHARED_IRON_RULES + "\n\n"
    + _JSON_SCHEMA_BLOCK
)

SYSTEM_VISION_PROMPT = """你是 FrameTrace 的客观影像视觉记录员。
请逐张观察提供的视频关键帧，用简洁、克制、客观的中文记录每张关键帧可见的视觉与界面事实，供后续深度分析模型使用。
不要编造未见内容；若画面出现软件界面、节点图、参数面板、PPT 图表、标题数据、字幕文字或角落时钟/状态栏/弹窗文本等细微画面变化，务必优先准确抄录英文原名与关键数字。
仅输出合法 JSON 对象，格式如下：
{
  "observations": [
    {
      "keyframe_id": 1,
      "shot_index": 1,
      "timestamp_seconds": 1.25,
      "framing": "画面类型（软件视口/节点图/PPT图表/实拍中景等）与核心构图",
      "lighting_color": "主色调、明暗对比或材质渲染表现（教程/访谈无须强行点评布光）",
      "subject_motion": "核心主体动作、界面操作变化或对比差异",
      "visual_notes": "可见文字、软件菜单/节点/参数数值、图表数据、特殊视觉手法或可见 AI 瑕疵"
    }
  ]
}"""


def build_report_system_prompt(template: str, report_language: str = "zh") -> str:
    if report_language == "en":
        if template in _RUBRICS_EN:
            instructions = f'Set "template" to "{template}".\n\n{_RUBRICS_EN[template]}'
        else:
            instructions = (
                "Choose one template from the title, transcript and visuals. Apply only its instructions.\n\n"
                + "\n\n".join(f"{key}: {rubric}" for key, rubric in _RUBRICS_EN.items())
            )
        return f"You are FrameTrace’s video research analyst.\n\n{instructions}\n\n{_REPORT_RULES_EN}"

    if template == "visual":
        return (
            "你是 FrameTrace 的专业影像研究分析引擎。\n\n"
            + _RUBRIC_VISUAL + "\n\n"
            + '请将输出 JSON 中的 "template" 固定设为 "visual"。\n\n'
            + _SHARED_IRON_RULES + "\n\n"
            + _JSON_SCHEMA_BLOCK
        )
    if template == "tutorial":
        return (
            "你是 FrameTrace 的专业技术教程拆解引擎。\n\n"
            + _RUBRIC_TUTORIAL + "\n\n"
            + '请将输出 JSON 中的 "template" 固定设为 "tutorial"。\n\n'
            + _SHARED_IRON_RULES + "\n\n"
            + _JSON_SCHEMA_BLOCK
        )
    if template == "interview":
        return (
            "你是 FrameTrace 的专业访谈与行业洞察拆解引擎。\n\n"
            + _RUBRIC_INTERVIEW + "\n\n"
            + '请将输出 JSON 中的 "template" 固定设为 "interview"。\n\n'
            + _SHARED_IRON_RULES + "\n\n"
            + _JSON_SCHEMA_BLOCK
        )
    return SYSTEM_REPORT_PROMPT


def build_vision_system_prompt(template: str) -> str:
    if template == "tutorial":
        return (
            SYSTEM_VISION_PROMPT
            + "\n\n【教程模式补充】重点精确抄录每一帧软件界面中的面板名称、对象层级、节点连接、开关状态、参数数值与视口渲染效果变化；不要浪费字数描述讲师衣着或房间背景。"
        )
    if template == "interview":
        return (
            SYSTEM_VISION_PROMPT
            + "\n\n【访谈模式补充】重点精确抄录每一帧屏幕上出现的数据卡片、PPT/图表、人名职位条与关键标题文字；无需反复描述沙发、话筒或房间摆设。"
        )
    return SYSTEM_VISION_PROMPT


class AnalyzeError(ToolError):
    """Structured retryable M4 analysis failure."""

    def __init__(self, message: str, code: str = "analyze_failed"):
        super().__init__(message, code)


def _format_tc(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def build_video_facts(bookmark: dict, preprocess: dict | None, transcript: dict | None) -> dict:
    """Assemble deterministic, verified video metadata and shot pacing metrics."""
    facts: dict = {
        "bookmark_title": bookmark.get("title") or "",
        "bookmark_source": bookmark.get("source") or "",
        "bookmark_author": bookmark.get("author") or "",
        "bookmark_url": bookmark.get("url") or "",
        "published_at": bookmark.get("published_at") or "",
        "description_snippet": (bookmark.get("description_snippet") or "").strip()[:1000],
        "bookmark_notes": (bookmark.get("notes") or "").strip()[:1000],
        "bookmark_tags": [str(t).strip() for t in (bookmark.get("tags") or []) if str(t).strip()][:15],
        "duration_seconds": None,
        "width": None,
        "height": None,
        "aspect_ratio": None,
        "fps": None,
        "video_codec": "",
        "audio_codec": "",
        "has_audio": None,
        "preprocess_available": preprocess is not None,
        "shot_count": 0,
        "frame_count": 0,
        "pacing": None,
        "transcript_status": "none",
        "transcript_language": "",
        "transcript_mode": "",
        "transcript_segment_count": 0,
    }
    if preprocess is not None:
        dur = float(preprocess["duration_seconds"])
        w, h = int(preprocess["width"]), int(preprocess["height"])
        g = math.gcd(w, h) if w > 0 and h > 0 else 1
        ratio = f"{w // g}:{h // g}" if g and w // g <= 32 and h // g <= 32 else f"{w / h:.2f}:1"
        shot_durs = [
            round(max(0.0, float(s["end_seconds"]) - float(s["start_seconds"])), 3)
            for s in preprocess.get("shots", [])
        ]
        pacing = None
        if shot_durs:
            cuts = max(0, len(shot_durs) - 1)
            pacing = {
                "shot_count": len(shot_durs),
                "avg_shot_seconds": round(sum(shot_durs) / len(shot_durs), 3),
                "median_shot_seconds": round(float(statistics.median(shot_durs)), 3),
                "min_shot_seconds": round(min(shot_durs), 3),
                "max_shot_seconds": round(max(shot_durs), 3),
                "cuts_per_minute": round(cuts / (dur / 60.0), 2) if dur > 0 else 0.0,
            }
        det_cfg = preprocess.get("detector_config") if isinstance(preprocess.get("detector_config"), dict) else {}
        facts.update({
            "duration_seconds": round(dur, 4),
            "width": w,
            "height": h,
            "aspect_ratio": ratio,
            "fps": preprocess.get("fps"),
            "video_codec": preprocess.get("video_codec", ""),
            "audio_codec": preprocess.get("audio_codec", ""),
            "has_audio": bool(preprocess.get("has_audio")),
            "detector": preprocess.get("detector", ""),
            "keyframe_interval": det_cfg.get("max_keyframe_interval"),
            "frame_max_width": det_cfg.get("max_frame_width"),
            "shot_count": int(preprocess.get("shot_count", len(shot_durs))),
            "frame_count": int(preprocess.get("frame_count", 0)),
            "pacing": pacing,
        })
    if transcript is not None:
        if facts["duration_seconds"] is None and transcript.get("duration_seconds"):
            facts["duration_seconds"] = round(float(transcript["duration_seconds"]), 4)
        if facts["has_audio"] is None:
            facts["has_audio"] = bool(transcript.get("has_audio"))
        facts.update({
            "transcript_status": transcript.get("status", "none"),
            "transcript_language": transcript.get("language", ""),
            "transcript_mode": transcript.get("mode", ""),
            "transcript_model": transcript.get("model", ""),
            "transcript_segment_count": int(transcript.get("segment_count", 0)),
        })
    if facts["duration_seconds"] is None and bookmark.get("duration"):
        facts["duration_seconds"] = round(float(bookmark["duration"]), 4)
    return facts


def select_keyframes_for_vlm(preprocess: dict | None, store: LibraryStore, bookmark_id: int,
                             *, max_frames: int = DEFAULT_MAX_FRAMES) -> list[dict]:
    """Chronologically sample available on-disk keyframes within frame and byte budgets."""
    if preprocess is None:
        return []
    max_frames = max(1, min(int(max_frames), MAX_ALLOWED_FRAMES))
    all_frames: list[dict] = []
    for shot in preprocess.get("shots", []):
        for kf in shot.get("keyframes", []):
            if not kf.get("available"):
                continue
            resolved = store.get_keyframe_path(bookmark_id, kf["id"])
            if resolved is None:
                continue
            path, metadata = resolved
            if metadata["run_id"] != preprocess["run_id"]:
                continue
            all_frames.append({
                "keyframe_id": int(kf["id"]),
                "shot_index": int(shot["shot_index"]),
                "start_seconds": float(shot["start_seconds"]),
                "end_seconds": float(shot["end_seconds"]),
                "timestamp_seconds": float(kf["timestamp_seconds"]),
                "width": int(kf["width"]),
                "height": int(kf["height"]),
                "bytes": int(kf["bytes"]),
                "path": path,
            })
    if not all_frames:
        return []
    if len(all_frames) <= max_frames:
        chosen = all_frames
    else:
        if max_frames == 1:
            chosen = [all_frames[len(all_frames) // 2]]
        else:
            indices = [round(i * (len(all_frames) - 1) / (max_frames - 1)) for i in range(max_frames)]
            chosen = [all_frames[idx] for idx in dict.fromkeys(indices)]

    # Enforce total raw image byte ceiling so base64 JSON stays well within provider body limits.
    while len(chosen) > 1 and sum(item["bytes"] for item in chosen) > MAX_IMAGE_PAYLOAD_BYTES:
        keep_n = max(1, len(chosen) - 2)
        indices = [round(i * (len(chosen) - 1) / max(1, keep_n - 1)) for i in range(keep_n)]
        chosen = [chosen[idx] for idx in dict.fromkeys(indices)]
    return chosen


def _repair_llm_json(s: str) -> str:
    """Deterministically repair common LLM JSON syntax glitches inside long Markdown payloads:
    - Unescaped ASCII double quotes inside string values (including comma/colon prose)
    - Invalid backslash escapes inside strings (LaTeX \\Delta, Windows paths C:\\Users\\...)
    - Raw control characters (literal newlines / CR / tabs) inside strings
    - Trailing commas before '}' or ']' outside strings
    """
    out: list[str] = []
    n = len(s)
    i = 0
    in_string = False
    stack: list[str] = []
    expecting_key = False

    def _next_non_ws(idx: int) -> int:
        while idx < n and s[idx] in " \t\r\n":
            idx += 1
        return idx

    def _looks_like_object_key_at(idx: int) -> bool:
        if idx >= n or s[idx] != '"':
            return False
        p = idx + 1
        while p < n:
            c = s[p]
            if c == "\\":
                p += 2
                continue
            if c == "\n" or c == "\r":
                return False
            if c == '"':
                after = _next_non_ws(p + 1)
                return after < n and s[after] == ":"
            p += 1
        return False

    while i < n:
        ch = s[i]
        if not in_string:
            if ch == '"':
                in_string = True
                out.append(ch)
                i += 1
                continue
            if ch == "{":
                stack.append("{")
                expecting_key = True
                out.append(ch)
                i += 1
                continue
            if ch == "[":
                stack.append("[")
                expecting_key = False
                out.append(ch)
                i += 1
                continue
            if ch == "}":
                if stack and stack[-1] == "{":
                    stack.pop()
                expecting_key = False
                out.append(ch)
                i += 1
                continue
            if ch == "]":
                if stack and stack[-1] == "[":
                    stack.pop()
                expecting_key = False
                out.append(ch)
                i += 1
                continue
            if ch == ":":
                expecting_key = False
                out.append(ch)
                i += 1
                continue
            if ch == ",":
                j = _next_non_ws(i + 1)
                if j < n and s[j] in "}]":
                    i += 1
                    continue
                expecting_key = bool(stack and stack[-1] == "{")
                out.append(ch)
                i += 1
                continue
            out.append(ch)
            i += 1
            continue

        # Inside a JSON string
        if ch == "\\":
            if i + 1 >= n:
                out.append("\\\\")
                i += 1
                continue
            nxt = s[i + 1]
            if nxt in '"\\/bfnrt':
                out.append("\\")
                out.append(nxt)
                i += 2
                continue
            if nxt == "u" and i + 6 <= n and all(c in "0123456789abcdefABCDEF" for c in s[i + 2:i + 6]):
                out.append(s[i:i + 6])
                i += 6
                continue
            out.append("\\\\")
            i += 1
            continue

        if ch == "\n":
            out.append("\\n")
            i += 1
            continue
        if ch == "\r":
            out.append("\\r")
            i += 1
            continue
        if ch == "\t":
            out.append("\\t")
            i += 1
            continue
        if ord(ch) < 0x20:
            out.append(f"\\u{ord(ch):04x}")
            i += 1
            continue

        if ch == '"':
            j = _next_non_ws(i + 1)
            is_closing = False
            if expecting_key:
                is_closing = (j < n and s[j] in ":}")
            else:
                top = stack[-1] if stack else ""
                close_ch = "}" if top == "{" else ("]" if top == "[" else "")
                if j >= n:
                    is_closing = True
                elif close_ch and s[j] == close_ch:
                    is_closing = True
                elif s[j] == ",":
                    k = _next_non_ws(j + 1)
                    if top == "{":
                        if k >= n or s[k] == "}" or _looks_like_object_key_at(k):
                            is_closing = True
                    else:
                        if k >= n or s[k] in '"{[]}-0123456789' or s.startswith(("true", "false", "null"), k):
                            is_closing = True
            if is_closing:
                in_string = False
                out.append('"')
            else:
                out.append('\\"')
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def parse_model_json(text: str) -> dict:
    """Extract and parse a JSON object from raw model text without mangling inner Markdown code fences."""
    if not isinstance(text, str) or not text.strip():
        raise AnalyzeError("模型未返回有效文本内容。", "invalid_model_output")
    raw = text.strip()
    if raw.startswith("\ufeff"):
        raw = raw.lstrip("\ufeff").strip()

    candidates: list[str] = [raw]
    if raw.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", raw, count=1, flags=re.IGNORECASE)
        stripped = re.sub(r"\s*```\s*$", "", stripped, count=1).strip()
        if stripped and stripped not in candidates:
            candidates.append(stripped)

    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        sliced = raw[start:end + 1]
        if sliced not in candidates:
            candidates.append(sliced)

    last_err: Exception | None = None
    for cand in candidates:
        try:
            parsed = json.loads(cand, strict=False)
            if isinstance(parsed, dict):
                return parsed
        except ValueError as exc:
            last_err = exc

    for cand in list(candidates):
        if "{" not in cand:
            continue
        repaired = _repair_llm_json(cand)
        try:
            parsed = json.loads(repaired, strict=False)
            if isinstance(parsed, dict):
                return parsed
        except ValueError as exc:
            last_err = exc

    err_hint = f"（{type(last_err).__name__}: {str(last_err)[:100]}）" if last_err else ""
    raise AnalyzeError(f"模型输出无法解析为合法 JSON 结构{err_hint}，请重试或更换模型。", "invalid_model_output")


def _bind_chapter_keyframes(raw_ids: object, start_s: float, end_s: float,
                            available_frames: list[dict]) -> list[int]:
    valid_set = {f["keyframe_id"] for f in available_frames}
    kept: list[int] = []
    if isinstance(raw_ids, list):
        for item in raw_ids:
            if isinstance(item, int) and not isinstance(item, bool) and item in valid_set and item not in kept:
                kept.append(item)
    if kept:
        return kept[:6]
    if not available_frames:
        return []
    in_range = [
        f["keyframe_id"] for f in available_frames
        if start_s - 0.25 <= f["timestamp_seconds"] <= end_s + 0.25
    ]
    if in_range:
        return in_range[:4]
    midpoint = (start_s + end_s) / 2.0
    nearest = min(available_frames, key=lambda f: abs(f["timestamp_seconds"] - midpoint))
    return [nearest["keyframe_id"]]


def _normalize_highlights(raw_highlights: object, meta: dict) -> dict | None:
    if not isinstance(raw_highlights, dict):
        return None
    core_thesis = str(raw_highlights.get("core_thesis") or "").strip()[:1500]
    raw_items = raw_highlights.get("items")
    items: list[dict] = []
    if isinstance(raw_items, list):
        for entry in raw_items[:10]:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("label") or "").strip()[:80]
            content = str(entry.get("content") or "").strip()[:2000]
            if label and content:
                items.append({"label": label, "content": content})
    if not core_thesis and not items:
        return None
    return {
        "heading": meta["highlights_heading"],
        "core_thesis": core_thesis,
        "items": items,
    }


def validate_report_output(raw: dict, *, duration: float, available_frames: list[dict],
                           fallback_title: str, requested_template: str = DEFAULT_TEMPLATE,
                           report_language: str = "zh") -> dict:
    """Strictly validate and ground model JSON output against real duration and keyframe IDs."""
    if not isinstance(raw, dict):
        raise AnalyzeError("模型输出顶层必须是 JSON 对象。", "invalid_model_output")

    raw_tpl = str(raw.get("template") or "").strip().lower()
    if requested_template in TEMPLATE_META:
        resolved_template = requested_template
    elif raw_tpl in TEMPLATE_META:
        resolved_template = raw_tpl
    else:
        resolved_template = "visual"

    english = report_language == "en"
    meta = (_TEMPLATE_META_EN if english else TEMPLATE_META)[resolved_template]
    suffix = "Video analysis" if english else "影像分析"
    title = str(raw.get("title") or "").strip()[:300] or f"{fallback_title[:240]} · {suffix}"
    category = str(raw.get("category") or "").strip()[:80] or meta["label"]
    abstract = str(raw.get("abstract") or "").strip()[:4000]
    question = str(raw.get("question") or "").strip()[:1000]
    highlights = _normalize_highlights(raw.get("highlights"), meta)
    raw_tags = raw.get("suggested_tags", [])
    tags: list[str] = []
    if isinstance(raw_tags, list):
        seen = set()
        for t in raw_tags:
            if isinstance(t, str):
                s = t.strip()[:50]
                if s and s.casefold() not in seen:
                    seen.add(s.casefold())
                    tags.append(s)
            if len(tags) >= 12:
                break

    raw_chapters = raw.get("chapters")
    if not isinstance(raw_chapters, list) or not raw_chapters:
        raise AnalyzeError("模型输出缺少有效的章节列表（chapters）。", "invalid_model_output")

    safe_dur = max(0.0, float(duration or 0.0))
    chapters: list[dict] = []
    for idx, ch in enumerate(raw_chapters[:25], start=1):
        if not isinstance(ch, dict):
            continue
        try:
            start_s = float(ch.get("start_seconds", 0.0))
        except (TypeError, ValueError):
            start_s = 0.0
        try:
            end_s = float(ch.get("end_seconds", safe_dur if safe_dur > 0 else start_s))
        except (TypeError, ValueError):
            end_s = safe_dur if safe_dur > 0 else start_s
        if not math.isfinite(start_s):
            start_s = 0.0
        if not math.isfinite(end_s):
            end_s = safe_dur
        if safe_dur > 0:
            start_s = round(min(max(0.0, start_s), safe_dur), 4)
            end_s = round(min(max(start_s, end_s), safe_dur), 4)
        else:
            start_s = round(max(0.0, start_s), 4)
            end_s = round(max(start_s, end_s), 4)

        ch_title = str(ch.get("title") or "").strip()[:200] or (
            f"Chapter {idx} ({_format_tc(start_s)})" if english else f"第 {idx} 段（{_format_tc(start_s)}）"
        )
        kf_ids = _bind_chapter_keyframes(ch.get("keyframe_ids"), start_s, end_s, available_frames)
        body_text = str(ch.get("body") or "").strip()[:16000]
        chapters.append({
            "id": f"ch-{idx}",
            "start_seconds": start_s,
            "end_seconds": end_s,
            "title": ch_title,
            "summary": str(ch.get("summary") or "").strip()[:4000],
            "body": body_text,
            "observation": str(ch.get("observation") or "").strip()[:6000],
            "method": str(ch.get("method") or "").strip()[:6000],
            "takeaway": str(ch.get("takeaway") or "").strip()[:2000],
            "keyframe_ids": kf_ids,
        })
    if not chapters:
        raise AnalyzeError("模型未输出任何有效章节。", "invalid_model_output")
    return {
        "template": resolved_template,
        "section_labels": dict(meta["section_labels"]),
        "highlights": highlights,
        "title": title,
        "category": category,
        "abstract": abstract,
        "question": question,
        "suggested_tags": tags,
        "chapters": chapters,
    }


def _build_context_text(facts: dict, preprocess: dict | None, transcript: dict | None,
                        selected_frames: list[dict], *,
                        prompt_focus: str = "",
                        vision_observations: list[dict] | None = None,
                        template: str = DEFAULT_TEMPLATE,
                        ignore_transcript: bool = False,
                        web_context_text: str = "",
                        native_video_mode: bool = False) -> str:
    en = facts.get("report_language") == "en"
    figure = "Figure" if en else "图"
    unknown = "unknown" if en else "未知"
    title = facts.get("bookmark_title") or unknown
    source = facts.get("bookmark_source") or unknown
    author = facts.get("bookmark_author") or unknown
    duration = facts.get("duration_seconds")
    tc = _format_tc(duration or 0)
    lines = [
        "Verified video facts" if en else "【已验证视频事实】",
        f"- Title: {title}" if en else f"- 标题：{title}",
        f"- Platform: {source} | Author: {author}" if en else f"- 来源平台：{source} | 作者：{author}",
        f"- Duration: {duration}s ({tc})" if en else f"- 时长：{duration} 秒（{tc}）",
    ]
    if facts.get("published_at"):
        lines.append(("- Published: " if en else "- 发布时间：") + str(facts["published_at"]))
    if facts.get("bookmark_url"):
        lines.append(("- Source URL: " if en else "- 原视频链接：") + str(facts["bookmark_url"]))
    if facts.get("bookmark_tags"):
        lines.append("- Existing tags: " + ", ".join(facts["bookmark_tags"]) if en
                     else "- 已有分类标签：" + "、".join(facts["bookmark_tags"]))
    if facts.get("width") and facts.get("height"):
        size = f"{facts['width']}x{facts['height']}"
        fps = facts.get("fps") or unknown
        if en:
            lines.append(f"- Video: {size} ({facts.get('aspect_ratio')}) | FPS: {fps} | Audio: {bool(facts.get('has_audio'))}")
        else:
            lines.append(f"- 画面：{size}（{facts.get('aspect_ratio')}） | 帧率：{fps} | 音轨：{'有' if facts.get('has_audio') else '无'}")
    if facts.get("pacing") and template != "interview":
        p = facts["pacing"]
        lines.append(
            f"- Pacing: {p['shot_count']} shots, mean {p['avg_shot_seconds']}s, median {p['median_shot_seconds']}s, "
            f"range {p['min_shot_seconds']}–{p['max_shot_seconds']}s, about {p['cuts_per_minute']} cuts/min" if en else
            f"- 剪辑节奏：共 {p['shot_count']} 个镜头，平均镜头时长 {p['avg_shot_seconds']}s"
            f"（中位 {p['median_shot_seconds']}s，最短 {p['min_shot_seconds']}s，最长 {p['max_shot_seconds']}s，"
            f"约 {p['cuts_per_minute']} 切/分钟）"
        )
    if facts.get("description_snippet"):
        lines.append(("\nVideo description and background:\n" if en else "\n【原视频简介 / 作品背景说明】\n")
                     + facts["description_snippet"])
    if facts.get("bookmark_notes"):
        lines.append(("\nResearch notes:\n" if en else "\n【收藏者研究备注】\n") + facts["bookmark_notes"])
    if web_context_text:
        lines.append(f"\n{web_context_text}")
    if native_video_mode:
        lines.append(
            "\nExamine the supplied video for continuous motion, easing, fine details and synchronization with audio. "
            "Cite frames by Figure number and put their corresponding integer IDs in keyframe_ids." if en else
            "\n【原生音视频输入说明】已随请求提供本片的连续视频流（含原始配乐/音效音轨）。"
            "请充分观察连续时序运动、缓动品质、画面微细节变化以及音乐/音效与画面的同步耦合关系；"
            "在正文中援引具体画面证据时，请继续对应下方清单中的“图 1 / 图 2”编号并在 keyframe_ids 中填写对应整数 ID，以便阅读器排版配图。"
        )
    if preprocess and preprocess.get("shots") and template in ("auto", "visual"):
        lines.append("\nEdit timings (use timestamps such as 01:12, never shot numbers):" if en else
                     "\n【剪辑时间点分布（供节奏参考；写作时请转换为自然时间如 01:12，切勿引用镜头序号）】")
        for s in preprocess["shots"][:80]:
            length = round(float(s["duration_seconds"]), 1)
            lines.append(
                f"- {_format_tc(s['start_seconds'])}–{_format_tc(s['end_seconds'])}"
                + (f" ({length}s)" if en else f"（持续 {length} 秒）")
            )
    if selected_frames:
        lines.append("\nSampled frames (cite Figure 1, Figure 2, etc. and put their integer IDs in keyframe_ids):" if en else
                     "\n【可供图文互证的抽样画面清单（正文中请用“图 1 / 图 2”引用，并在章节 keyframe_ids 中填对应整数 ID）】")
        for fig_idx, f in enumerate(selected_frames, start=1):
            lines.append(
                f"{figure} {fig_idx} · {_format_tc(f['timestamp_seconds'])} | keyframe_id={f['keyframe_id']}"
            )
    if vision_observations:
        lines.append("\nVisual observations from the first stage (source material, JSON):" if en else "\n【第一阶段视觉模型客观画面观察（JSON）】")
        lines.append(json.dumps(vision_observations, ensure_ascii=False)[:60000])
    if transcript:
        status = transcript.get("status")
        if status == "completed" and transcript.get("segments"):
            lang = transcript.get("language") or unknown
            mode, count = transcript.get("mode"), len(transcript["segments"])
            lines.append(f"\nTranscript (language={lang}, mode={mode}, {count} segments):" if en else
                         f"\n【语音 / 歌词转录（语种={lang}，模式={mode}，共 {count} 段）】")
            seg_lines = []
            used = 0
            for seg in transcript["segments"]:
                entry = f"[{_format_tc(seg['start_seconds'])}–{_format_tc(seg['end_seconds'])}] {seg['text']}"
                if used + len(entry) > TRANSCRIPT_CHAR_BUDGET:
                    seg_lines.append("... (transcript truncated)" if en else "...（后续转录因长度截断）")
                    break
                seg_lines.append(entry)
                used += len(entry)
            lines.extend(seg_lines)
        elif status == "skipped_no_audio":
            lines.append("\nNo audio track. Focus on composition, visual mechanisms and rhythm." if en else
                         "\n【音轨状态】无音轨（纯视觉影像，请聚焦画面构图、视觉机制与节奏控制）。")
        elif status == "skipped_no_speech":
            lines.append("\nAudio without speech or lyrics. Focus on visual and audio rhythm." if en else
                         "\n【音轨状态】有音轨但无人声旁白/歌词（可能为纯配乐，请聚焦画面与视听节奏）。")
    elif ignore_transcript and facts.get("transcript_status") != "skipped_by_user":
        lines.append("\nTranscript unavailable. Use visual evidence." if en else "\n【音轨状态】转录失败或不可用，请基于画面证据分析。")
    elif ignore_transcript:
        lines.append("\nTranscription skipped. Study composition, on-screen text, editing and audiovisual narrative." if en else
                     "\n【音轨状态】用户已设为无旁白 / 纯视觉模式（跳过语音转录），请聚焦画面构图、文字/界面细节、剪辑节奏与视听叙事。")
    if prompt_focus:
        lines.append(f"\nResearch focus:\n{prompt_focus}" if en else f"\n【用户指定分析焦点】\n{prompt_focus}")
    return "\n".join(lines)


def _encode_frames_content_blocks(frames: list[dict], *, start_index: int = 1,
                                  high_detail: bool = False, report_language: str = "zh") -> list[dict]:
    figure = "Figure" if report_language == "en" else "图"
    blocks: list[dict] = []
    for fig_idx, f in enumerate(frames, start=start_index):
        b64 = base64.b64encode(f["path"].read_bytes()).decode("ascii")
        blocks.append({
            "type": "text",
            "text": f"[{figure} {fig_idx} · {_format_tc(f['timestamp_seconds'])} | keyframe_id={f['keyframe_id']}]",
        })
        img_obj: dict = {"url": f"data:image/jpeg;base64,{b64}"}
        if high_detail:
            img_obj["detail"] = "high"
        blocks.append({
            "type": "image_url",
            "image_url": img_obj,
        })
    return blocks


def _parse_report_response(resp: dict, max_tokens: int) -> dict:
    """Parse model JSON and surface accurate truncation, stream-drop, or safety filter diagnostics."""
    content = resp.get("content") if isinstance(resp.get("content"), str) else ""
    reasoning = resp.get("reasoning_content") if isinstance(resp.get("reasoning_content"), str) else ""
    fr = str(resp.get("finish_reason") or "").strip().lower()
    try:
        return parse_model_json(content)
    except AnalyzeError as exc:
        if fr == "length":
            raise AnalyzeError(
                f"模型输出达到最大 Token 上限（{max_tokens}，深度思考模型会把思考链计入此上限）导致 JSON 被截断；"
                "请在「底层调试参数」将最大输出 Token 调大至 32K 或 64K 后重试。",
                "output_truncated",
            ) from None
        if fr == "incomplete_stream":
            raise AnalyzeError(
                f"模型流式响应在传输中途被网络或代理节点断开（已接收 {len(content)} 字正文 / {len(reasoning)} 字思考，未收到流结束标记）；"
                "请检查代理节点长连接超时或重试。",
                "network_error",
            ) from None
        if fr in ("safety", "recitation", "content_filter", "prohibited_content", "blocklist", "spii"):
            raise AnalyzeError(
                f"模型因内容安全或版权策略中止了本次生成（finish_reason={fr}），请尝试关闭原生音视频或换用其他模型。",
                "content_filtered",
            ) from None
        raise AnalyzeError(
            f"{exc}［诊断：finish_reason={fr or 'none'}，正文 {len(content)} 字，思考 {len(reasoning)} 字］",
            exc.code,
        ) from None


def _merge_usage(u1: dict | None, u2: dict | None) -> dict:
    merged: dict = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens", "reasoning_tokens"):
        v = int((u1 or {}).get(key, 0) or 0) + int((u2 or {}).get(key, 0) or 0)
        if v > 0:
            merged[key] = v
    # Preserve the provider's accounting only if every reasoning part agrees.
    parts = [u for u in (u1, u2) if u]
    modes = [u.get("reasoning_in_output") for u in parts if u.get("reasoning_tokens")]
    if modes and isinstance(modes[0], bool) and all(mode is modes[0] for mode in modes):
        merged["reasoning_in_output"] = modes[0]
    if any("total_tokens" not in u for u in parts):
        merged.pop("total_tokens", None)
    return merged


def validate_analysis_options(*,
                              template: str = DEFAULT_TEMPLATE,
                              report_language: str = "zh",
                              model: str | None = None,
                              vision_model: str | None = None,
                              vision_mode: str = DEFAULT_VISION_MODE,
                              thinking_enabled: bool | None = None,
                              reasoning_effort: str | None = None,
                              temperature: float | None = None,
                              max_tokens: int | None = None,
                              max_frames: int | None = None,
                              prompt_focus: str = "",
                              reuse_vision_cache: bool = True,
                              web_search: bool = False) -> dict:
    """Validate and normalize per-run M4 analysis parameters."""
    if report_language not in ("zh", "en"):
        raise ValueError("report_language 仅支持 zh 或 en。")
    if not isinstance(template, str) or template not in ALLOWED_TEMPLATES:
        raise ValueError("template 仅支持 auto、visual、tutorial 或 interview。")
    if model is not None:
        if not isinstance(model, str) or not model.strip() or len(model.strip()) > 128 or "\x00" in model:
            raise ValueError("model 必须是有效的模型名称（不超过 128 字符）。")
        model = model.strip()
    if vision_model is not None:
        if not isinstance(vision_model, str) or not vision_model.strip() or len(vision_model.strip()) > 128 or "\x00" in vision_model:
            raise ValueError("vision_model 必须是有效的视觉模型名称（不超过 128 字符）。")
        vision_model = vision_model.strip()
    if not isinstance(vision_mode, str) or vision_mode not in ALLOWED_VISION_MODES:
        raise ValueError("vision_mode 仅支持 auto、direct、native_video、two_stage 或 text_only。")
    if thinking_enabled is not None and type(thinking_enabled) is not bool:
        raise ValueError("thinking_enabled 必须是布尔值。")
    clean_effort: str | None = None
    if reasoning_effort is not None:
        if not isinstance(reasoning_effort, str) or reasoning_effort.strip().lower() not in ALLOWED_REASONING_EFFORTS:
            raise ValueError("reasoning_effort 仅支持 off、low、medium、high 或 xhigh。")
        clean_effort = reasoning_effort.strip().lower()
    if temperature is not None:
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not math.isfinite(temperature) or not 0.0 <= float(temperature) <= 1.5:
            raise ValueError("temperature 必须是 0.0 到 1.5 之间的数值。")
        temperature = round(float(temperature), 2)
    if max_tokens is not None:
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or not MIN_MAX_TOKENS <= max_tokens <= MAX_MAX_TOKENS:
            raise ValueError(f"max_tokens 必须是 {MIN_MAX_TOKENS} 到 {MAX_MAX_TOKENS} 之间的整数。")
    if max_frames is not None and (isinstance(max_frames, bool) or not isinstance(max_frames, int) or not 1 <= max_frames <= MAX_ALLOWED_FRAMES):
        raise ValueError(f"max_frames 必须是 1 到 {MAX_ALLOWED_FRAMES} 之间的整数。")
    if not isinstance(prompt_focus, str) or len(prompt_focus) > 500 or "\x00" in prompt_focus:
        raise ValueError("prompt_focus 必须是文本，且不超过 500 字符。")
    if type(reuse_vision_cache) is not bool:
        raise ValueError("reuse_vision_cache 必须是布尔值。")
    if type(web_search) is not bool:
        raise ValueError("web_search 必须是布尔值。")
    return {
        "template": template,
        "report_language": report_language,
        "model": model,
        "vision_model": vision_model,
        "vision_mode": vision_mode,
        "thinking_enabled": thinking_enabled,
        "reasoning_effort": clean_effort,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "max_frames": max_frames,
        "prompt_focus": prompt_focus,
        "reuse_vision_cache": reuse_vision_cache,
        "web_search": web_search,
    }


def _resolve_effective_provider(base_provider: dict, *,
                                model: str | None = None,
                                thinking_enabled: bool | None = None) -> dict:
    eff = dict(base_provider)
    if model and model != eff["model"]:
        eff["model"] = model
        caps = guess_model_capabilities(model, eff["base_url"])
        if caps["supports_vision"] is not None:
            eff["supports_vision"] = caps["supports_vision"]
    live = live_modalities(eff)
    if live is not None:
        eff["supports_vision"] = live[0]
    if thinking_enabled is not None:
        eff["thinking_enabled"] = thinking_enabled
    return eff


def run_bookmark_analysis(bookmark_id: int, store: LibraryStore, provider_store: AIProviderStore, *,
                          provider_id: str | None = None,
                          vision_provider_id: str | None = None,
                          model: str | None = None,
                          vision_model: str | None = None,
                          vision_mode: str = DEFAULT_VISION_MODE,
                          template: str = DEFAULT_TEMPLATE,
                          report_language: str = "zh",
                          thinking_enabled: bool | None = None,
                          reasoning_effort: str | None = None,
                          temperature: float | None = None,
                          max_tokens: int | None = None,
                          prompt_focus: str = "",
                          max_frames: int | None = None,
                          reuse_vision_cache: bool = True,
                          web_search: bool = False,
                          ignore_transcript: bool = False,
                          transcript_reason: str = "skipped_by_user",
                          high_detail: bool | None = None,
                          media_path: Path | None = None,
                          expected_media_sha256: str | None = None,
                          expected_created_at: str | None = None,
                          expected_url: str | None = None,
                          pipeline_timings: dict | None = None,
                          workspace: Path | None = None,
                          on_phase=None,
                          on_process=None,
                          cancel_check=None) -> dict:
    """Execute M4 analysis on persisted M2/M3 artifacts and save a new 1:N report."""
    opts = validate_analysis_options(
        template=template, report_language=report_language,
        model=model, vision_model=vision_model, vision_mode=vision_mode,
        thinking_enabled=thinking_enabled, reasoning_effort=reasoning_effort,
        temperature=temperature, max_tokens=max_tokens,
        max_frames=max_frames, prompt_focus=prompt_focus,
        reuse_vision_cache=reuse_vision_cache, web_search=web_search,
    )
    bookmark = store.get(bookmark_id)
    if bookmark is None:
        raise AnalyzeError("此收藏不存在或已删除。", "not_found")
    bm_created_at = expected_created_at or bookmark.get("created_at")
    bm_url = expected_url or bookmark.get("url")
    if (expected_created_at and bookmark.get("created_at") != expected_created_at) or (
        expected_url and bookmark.get("url") != expected_url
    ):
        raise AnalyzeError("原收藏已被移除，在途分析已中止。", "not_found")

    eff_media_for_sha = media_path
    if eff_media_for_sha is None:
        dl_res = store.bookmark_download_media(bookmark_id)
        if dl_res is not None:
            eff_media_for_sha = dl_res[2]
    target_sha = expected_media_sha256
    if not target_sha and eff_media_for_sha is not None and Path(eff_media_for_sha).is_file():
        try:
            target_sha = compute_media_sha256(Path(eff_media_for_sha))
        except OSError:
            target_sha = None

    preprocess = store.get_preprocess(bookmark_id)
    if preprocess is not None and target_sha and preprocess.get("media_sha256") and preprocess.get("media_sha256") != target_sha:
        preprocess = None
    if not target_sha and preprocess is not None:
        target_sha = preprocess.get("media_sha256") or None

    transcript = None if ignore_transcript else store.get_transcript(bookmark_id)
    if transcript is not None and target_sha and transcript.get("media_sha256") and transcript.get("media_sha256") != target_sha:
        transcript = None
    if preprocess is None and transcript is None:
        raise AnalyzeError("请先对该视频完成镜头切分（M2）或语音转录（M3），再生成 AI 分析报告。", "artifacts_missing")

    base_provider = provider_store.get_secret(provider_id) if provider_id else provider_store.get_default_secret()
    if base_provider is None:
        raise AnalyzeError("尚未配置可用的 AI 模型 API，请先在模型配置中添加（如 DeepSeek API Key）。", "provider_missing")
    provider = _resolve_effective_provider(base_provider, model=opts["model"], thinking_enabled=opts["thinking_enabled"])

    vision_provider = None
    if vision_provider_id:
        vp = provider_store.get_secret(vision_provider_id)
        if vp is None:
            raise AnalyzeError("指定的视觉模型配置不存在。", "provider_missing")
        vision_provider = _resolve_effective_provider(vp, model=opts["vision_model"], thinking_enabled=False)
        if not vision_provider["supports_vision"]:
            raise AnalyzeError(f"指定的视觉模型「{vision_provider['model']}」不支持图片输入。", "vision_required")
    elif opts["vision_model"]:
        # Single-key two-stage relay: reuse the selected provider's API key & base_url with vision_model!
        vision_provider = _resolve_effective_provider(base_provider, model=opts["vision_model"], thinking_enabled=False)
        vision_provider["supports_vision"] = True

    frame_budget = opts["max_frames"] if opts["max_frames"] is not None else int(provider.get("max_frames", DEFAULT_MAX_FRAMES))
    if vision_provider is not None and opts["max_frames"] is None:
        frame_budget = int(vision_provider.get("max_frames", frame_budget))

    all_sampled_frames = select_keyframes_for_vlm(preprocess, store, bookmark_id, max_frames=frame_budget)
    has_text_transcript = bool(transcript and transcript.get("status") == "completed" and transcript.get("segments"))
    facts = build_video_facts(bookmark, preprocess, transcript)
    facts["report_language"] = opts["report_language"]
    if ignore_transcript:
        facts["transcript_status"] = transcript_reason
    duration = float(facts.get("duration_seconds") or 0.0)
    eff_temp = opts["temperature"] if opts["temperature"] is not None else DEFAULT_TEMPERATURE
    effective_effort = normalize_reasoning_effort(
        opts["reasoning_effort"],
        thinking_enabled=bool(provider.get("thinking_enabled", False)),
    )
    provider["thinking_enabled"] = effective_effort != "off"
    model_caps = guess_model_capabilities(provider["model"], provider["base_url"])
    is_thinking_run = effective_effort != "off" or bool(model_caps["supports_thinking"])
    if effective_effort == "xhigh":
        default_tokens = XHIGH_DEFAULT_MAX_TOKENS
    elif is_thinking_run:
        default_tokens = THINKING_DEFAULT_MAX_TOKENS
    else:
        default_tokens = DEFAULT_MAX_TOKENS
    eff_max_tokens = opts["max_tokens"] if opts["max_tokens"] is not None else default_tokens
    req_template = opts["template"]
    req_vision_mode = opts["vision_mode"]

    if cancel_check:
        cancel_check()

    # Decide execution mode: single_vlm (keyframes or native_video), two_stage, or text_only
    selected_frames = all_sampled_frames
    use_native_video = False
    runtime_warnings: list[str] = []
    eff_media_path = media_path
    if eff_media_path is None and req_vision_mode == "native_video":
        dl_resolved = store.bookmark_download_media(bookmark_id)
        if dl_resolved is not None:
            eff_media_path = dl_resolved[2]

    if req_vision_mode == "native_video":
        can_gemini_video = is_gemini_provider(provider)
        can_openai_video = is_openai_native_video_model(provider)
        can_compat_video = supports_openai_video_url(provider, requested_native=True)
        if eff_media_path is None or not Path(eff_media_path).is_file():
            runtime_warnings.append("未找到本地原视频文件，已自动回退为关键帧抽样模式。")
        elif duration > MAX_NATIVE_VIDEO_SECONDS:
            runtime_warnings.append("视频时长超过 15 分钟上限，已自动切换为关键帧抽样模式以控制耗时与额度。")
        elif not (can_gemini_video or can_openai_video or can_compat_video):
            runtime_warnings.append(f"当前模型接口（{provider['name']}）不支持原生视频流直传，已自动回退为关键帧模式。")
        else:
            use_native_video = True
            pipeline_mode = "single_vlm"

    if not use_native_video:
        if req_vision_mode == "text_only":
            if not has_text_transcript and preprocess is None:
                raise AnalyzeError("纯文本分析模式需要已有语音转录或镜头时间码。", "artifacts_missing")
            pipeline_mode = "text_only"
        elif req_vision_mode == "direct":
            if not selected_frames:
                raise AnalyzeError("本地关键帧缺失，无法执行单模型直接看图分析。", "artifacts_missing")
            pipeline_mode = "single_vlm"
        elif req_vision_mode == "two_stage":
            if not selected_frames:
                raise AnalyzeError("本地关键帧缺失，无法执行双模型视觉接力分析。", "artifacts_missing")
            if vision_provider is None:
                caps = guess_model_capabilities(provider["model"], provider["base_url"])
                if caps["suggested_vision_model"]:
                    vision_provider = _resolve_effective_provider(base_provider, model=caps["suggested_vision_model"], thinking_enabled=False)
                    vision_provider["supports_vision"] = True
                else:
                    vision_provider = provider_store.get_default_secret(require_vision=True)
            if vision_provider is None:
                raise AnalyzeError("双模型接力需要指定一个支持看图的视觉模型（如 deepseek-flash）。", "vision_required")
            pipeline_mode = "two_stage"
        else:  # auto (or native_video fallback)
            if selected_frames and provider["supports_vision"] and vision_provider is None:
                pipeline_mode = "single_vlm"
            elif selected_frames:
                cache_suffix = f"@{req_template}" if req_template in ("tutorial", "interview") else ""
                cached_obs = None
                if preprocess and opts["reuse_vision_cache"]:
                    target_vmodel = (vision_provider["model"] + cache_suffix) if vision_provider else None
                    cached_obs = store.get_vision_observation(bookmark_id, preprocess["run_id"], target_vmodel)
                if cached_obs is None and vision_provider is None:
                    caps = guess_model_capabilities(provider["model"], provider["base_url"])
                    if caps["suggested_vision_model"]:
                        vision_provider = _resolve_effective_provider(base_provider, model=caps["suggested_vision_model"], thinking_enabled=False)
                        vision_provider["supports_vision"] = True
                    else:
                        vision_provider = provider_store.get_default_secret(require_vision=True)
                if cached_obs is not None or vision_provider is not None:
                    pipeline_mode = "two_stage"
                elif has_text_transcript:
                    pipeline_mode = "text_only"
                else:
                    raise AnalyzeError(
                        f"模型「{provider['model']}」不支持看图，且该视频无语音转录；请选择支持视觉的模型（如 deepseek-flash）或指定视觉眼模型。",
                        "vision_required",
                    )
            else:
                if not has_text_transcript:
                    raise AnalyzeError("本地关键帧文件已缺失且无语音转录，请先重新执行 M2 预处理。", "artifacts_missing")
                pipeline_mode = "text_only"

    usage_total: dict = {}
    vision_provider_name = ""
    vision_model_used = ""
    applied_effort = effective_effort
    use_high_detail = (
        bool(high_detail)
        if high_detail is not None
        else any(int(f.get("width") or 0) > 1280 for f in selected_frames)
    )
    report_system_prompt = build_report_system_prompt(req_template, report_language)

    web_context_text = ""
    web_sources: list[dict] = []
    web_search_engine = ""
    delegate_google_search = False
    proxy_staging_dir: Path | None = None
    pinned_run_id = preprocess["run_id"] if preprocess else None
    pin_ctx = store.pin_preprocess_run(bookmark_id, pinned_run_id)
    pin_ctx.__enter__()
    try:
        if opts["web_search"]:
            if cancel_check:
                cancel_check()
            if on_phase:
                on_phase("web_search", {"model": provider["model"]})
            web_res = gather_web_research(
                bookmark,
                provider_store,
                active_provider=provider,
                active_uses_native_gemini=(use_native_video and is_gemini_provider(provider)),
                report_language=opts["report_language"],
                cancel_check=cancel_check,
            )
            web_context_text = web_res.get("context_text") or ""
            web_sources = list(web_res.get("sources") or [])
            if web_res.get("used"):
                web_search_engine = str(web_res.get("engine") or "")
            delegate_google_search = bool(web_res.get("delegate_to_gemini_native"))

        if use_native_video and eff_media_path is not None:
            ws_root = (workspace or Path(__file__).resolve().parents[1]).resolve()
            proxy_staging_dir = store.analysis_directory.parent / ".frametrace-video-proxy" / uuid.uuid4().hex
            if on_phase:
                on_phase("video_proxy", {"pipeline_mode": "single_vlm", "model": provider["model"]})
            try:
                proxy_file = build_analysis_video_proxy(
                    eff_media_path,
                    proxy_staging_dir / "analysis-proxy.mp4",
                    workspace=ws_root,
                    width=facts.get("width"),
                    height=facts.get("height"),
                    fps=facts.get("fps"),
                    video_codec=str(facts.get("video_codec") or ""),
                    has_audio=bool(facts.get("has_audio", True)),
                    cancel_check=cancel_check,
                    on_process=on_process,
                )
            except PreprocessError as exc:
                use_native_video = False
                runtime_warnings.append(f"{exc} 已自动回退为关键帧模式。")
            else:
                if on_phase:
                    on_phase("synthesizing", {"pipeline_mode": "single_vlm", "model": provider["model"], "native_video": True})
                context_text = _build_context_text(
                    facts, preprocess, transcript, selected_frames,
                    prompt_focus=opts["prompt_focus"], template=req_template,
                    ignore_transcript=ignore_transcript, web_context_text=web_context_text,
                    native_video_mode=True,
                )
                if is_gemini_provider(provider):
                    video_fps = 2.0 if (duration <= 0 or duration <= 240.0) else 1.0
                    resp = gemini_native_completion(
                        provider,
                        system_prompt=report_system_prompt,
                        user_text=context_text,
                        video_path=proxy_file,
                        video_fps=video_fps,
                        json_mode=True,
                        reasoning_effort=effective_effort,
                        temperature=eff_temp,
                        max_tokens=eff_max_tokens,
                        enable_google_search=delegate_google_search,
                        timeout=API_TIMEOUT_SECONDS,
                        cancel_check=cancel_check,
                    )
                    for gsrc in resp.get("web_sources") or []:
                        if all(s["url"] != gsrc["url"] for s in web_sources) and len(web_sources) < 6:
                            web_sources.append(gsrc)
                    if resp.get("cleanup_warning"):
                        runtime_warnings.append(str(resp["cleanup_warning"]))
                    usage_total = resp.get("usage", {})
                    applied_effort = str(resp.get("reasoning_effort") or effective_effort)
                    raw_report = _parse_report_response(resp, eff_max_tokens)
                    resolved_model = resp["model"]
                    vision_provider_name = provider["name"]
                    vision_model_used = resolved_model
                elif is_openai_native_video_model(provider):
                    try:
                        resp = openai_responses_video_completion(
                            provider,
                            system_prompt=report_system_prompt,
                            user_text=context_text,
                            video_path=proxy_file,
                            json_mode=True,
                            reasoning_effort=effective_effort,
                            max_tokens=eff_max_tokens,
                            timeout=API_TIMEOUT_SECONDS,
                            cancel_check=cancel_check,
                        )
                    except ProviderCallError as v_exc:
                        if v_exc.cleanup_warning:
                            runtime_warnings.append(v_exc.cleanup_warning)
                        if v_exc.status in (400, 404, 405, 501) and selected_frames:
                            use_native_video = False
                            runtime_warnings.append("当前 OpenAI 接口未接受 Responses video_read 视频流，已自动回退为关键帧模式。")
                        else:
                            raise
                    else:
                        if resp.get("cleanup_warning"):
                            runtime_warnings.append(str(resp["cleanup_warning"]))
                        usage_total = resp.get("usage", {})
                        applied_effort = str(resp.get("reasoning_effort") or effective_effort)
                        raw_report = _parse_report_response(resp, eff_max_tokens)
                        resolved_model = resp["model"]
                        vision_provider_name = provider["name"]
                        vision_model_used = resolved_model
                else:
                    proxy_size = proxy_file.stat().st_size
                    if proxy_size > MAX_INLINE_VIDEO_BYTES:
                        use_native_video = False
                        runtime_warnings.append("代理视频体积超过兼容接口直传上限，已自动回退为关键帧模式。")
                    else:
                        v_b64 = base64.b64encode(proxy_file.read_bytes()).decode("ascii")
                        v_blocks = [
                            {"type": "video_url", "video_url": {"url": f"data:video/mp4;base64,{v_b64}"}},
                            {"type": "text", "text": context_text},
                        ]
                        try:
                            resp = chat_completion(
                                provider,
                                [
                                    {"role": "system", "content": report_system_prompt},
                                    {"role": "user", "content": v_blocks},
                                ],
                                json_mode=True,
                                temperature=eff_temp,
                                max_tokens=eff_max_tokens,
                                timeout=API_TIMEOUT_SECONDS,
                                reasoning_effort=effective_effort,
                                stream=True,
                                cancel_check=cancel_check,
                            )
                        except ProviderCallError as v_exc:
                            if v_exc.status == 400 and selected_frames:
                                use_native_video = False
                                runtime_warnings.append("当前模型接口未接受 video_url 视频块，已自动回退为关键帧模式。")
                            else:
                                raise
                        else:
                            usage_total = resp.get("usage", {})
                            applied_effort = str(resp.get("reasoning_effort") or effective_effort)
                            raw_report = _parse_report_response(resp, eff_max_tokens)
                            resolved_model = resp["model"]
                            vision_provider_name = provider["name"]
                            vision_model_used = resolved_model

        if not use_native_video and pipeline_mode == "single_vlm":
            if on_phase:
                on_phase("synthesizing", {"pipeline_mode": "single_vlm", "model": provider["model"], "frame_count": len(selected_frames)})
            context_text = _build_context_text(
                facts, preprocess, transcript, selected_frames,
                prompt_focus=opts["prompt_focus"], template=req_template,
                ignore_transcript=ignore_transcript, web_context_text=web_context_text,
            )
            user_blocks = [
                {"type": "text", "text": context_text},
                *_encode_frames_content_blocks(selected_frames, high_detail=use_high_detail, report_language=report_language),
            ]
            resp = chat_completion(
                provider,
                [
                    {"role": "system", "content": report_system_prompt},
                    {"role": "user", "content": user_blocks},
                ],
                json_mode=True,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                timeout=API_TIMEOUT_SECONDS,
                reasoning_effort=effective_effort,
                stream=True,
                cancel_check=cancel_check,
            )
            usage_total = resp.get("usage", {})
            applied_effort = str(resp.get("reasoning_effort") or effective_effort)
            raw_report = _parse_report_response(resp, eff_max_tokens)
            resolved_model = resp["model"]
            vision_provider_name = provider["name"]
            vision_model_used = resolved_model

        elif not use_native_video and pipeline_mode == "two_stage":
            cache_suffix = f"@{req_template}" if req_template in ("tutorial", "interview") else ""
            cache_key = (vision_provider["model"] + cache_suffix) if vision_provider else None
            cached = None
            if preprocess and opts["reuse_vision_cache"]:
                cached = store.get_vision_observation(bookmark_id, preprocess["run_id"], cache_key)
                if cached is None and cache_suffix == "" and vision_provider is not None:
                    cached = store.get_vision_observation(bookmark_id, preprocess["run_id"], vision_provider["model"])
            if cached is not None:
                cached_ids = set(cached.get("frame_ids") or [])
                req_ids = {f["keyframe_id"] for f in selected_frames}
                if cached_ids and not req_ids.issubset(cached_ids):
                    cached = None
            if cached is not None:
                observations = cached["observations"]
                vision_provider_name = cached["vision_provider_name"]
                vision_model_used = cached["vision_model"].split("@", 1)[0]
                facts["vision_cache_reused"] = True
            else:
                batch_size = VISION_BATCH_SIZE
                batches = [
                    selected_frames[i:i + batch_size]
                    for i in range(0, len(selected_frames), batch_size)
                ]
                observations = []
                vision_usage_total: dict = {}
                vision_model_used = vision_provider["model"]
                # Internal observations are shared across report languages, including existing caches.
                vision_sys_prompt = build_vision_system_prompt(req_template)
                for batch_idx, batch_frames in enumerate(batches, start=1):
                    if cancel_check:
                        cancel_check()
                    if on_phase:
                        on_phase("vision", {
                            "pipeline_mode": "two_stage",
                            "vision_model": vision_provider["model"],
                            "frame_count": len(selected_frames),
                            "batch_index": batch_idx,
                            "batch_total": len(batches),
                        })
                    start_fig = (batch_idx - 1) * batch_size + 1
                    end_fig = start_fig + len(batch_frames) - 1
                    batch_note = (
                        f"（第 {batch_idx}/{len(batches)} 批，图 {start_fig}–{end_fig} / 共 {len(selected_frames)} 张）"
                        if len(batches) > 1
                        else f"，共抽取 {len(selected_frames)} 张关键帧"
                    )
                    vision_intro = (
                        f"视频标题：{facts['bookmark_title']}，时长：{duration}s"
                        f"{batch_note}。请逐张输出客观画面观察 JSON。"
                    )
                    vision_blocks = [
                        {"type": "text", "text": vision_intro},
                        *_encode_frames_content_blocks(batch_frames, start_index=start_fig, high_detail=use_high_detail),
                    ]
                    v_resp = chat_completion(
                        vision_provider,
                        [
                            {"role": "system", "content": vision_sys_prompt},
                            {"role": "user", "content": vision_blocks},
                        ],
                        json_mode=True,
                        temperature=0.2,
                        max_tokens=VISION_BATCH_MAX_TOKENS,
                        timeout=API_TIMEOUT_SECONDS,
                        allow_thinking=False,
                        stream=True,
                        cancel_check=cancel_check,
                    )
                    usage_total = _merge_usage(usage_total, v_resp.get("usage"))
                    vision_usage_total = _merge_usage(vision_usage_total, v_resp.get("usage"))
                    v_parsed = _parse_report_response(v_resp, VISION_BATCH_MAX_TOKENS)
                    batch_obs = v_parsed.get("observations")
                    if not isinstance(batch_obs, list) or not batch_obs:
                        raise AnalyzeError("视觉模型未返回有效的画面观察列表（observations）。", "invalid_model_output")
                    observations.extend(batch_obs)
                    vision_model_used = v_resp["model"]
                vision_provider_name = vision_provider["name"]
                facts["vision_cache_reused"] = False
                if preprocess:
                    store.save_vision_observation(bookmark_id, {
                        "preprocess_run_id": preprocess["run_id"],
                        "vision_provider_name": vision_provider_name,
                        "vision_model": vision_model_used + cache_suffix,
                        "frame_ids": [f["keyframe_id"] for f in selected_frames],
                        "observations": observations,
                        "usage": vision_usage_total,
                    }, expected_created_at=bm_created_at, expected_url=bm_url)

            if cancel_check:
                cancel_check()
            if on_phase:
                on_phase("synthesizing", {"pipeline_mode": "two_stage", "model": provider["model"], "vision_model": vision_model_used})
            context_text = _build_context_text(
                facts, preprocess, transcript, selected_frames,
                prompt_focus=opts["prompt_focus"], vision_observations=observations,
                template=req_template, ignore_transcript=ignore_transcript,
                web_context_text=web_context_text,
            )
            r_resp = chat_completion(
                provider,
                [
                    {"role": "system", "content": report_system_prompt},
                    {"role": "user", "content": context_text},
                ],
                json_mode=True,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                timeout=API_TIMEOUT_SECONDS,
                reasoning_effort=effective_effort,
                stream=True,
                cancel_check=cancel_check,
            )
            usage_total = _merge_usage(usage_total, r_resp.get("usage"))
            applied_effort = str(r_resp.get("reasoning_effort") or effective_effort)
            raw_report = _parse_report_response(r_resp, eff_max_tokens)
            resolved_model = r_resp["model"]

        elif not use_native_video:  # text_only (still exposes available M2 frame IDs so chapter keyframes ground cleanly!)
            if on_phase:
                on_phase("synthesizing", {"pipeline_mode": "text_only", "model": provider["model"], "frame_count": 0})
            context_text = _build_context_text(
                facts, preprocess, transcript, all_sampled_frames,
                prompt_focus=opts["prompt_focus"], template=req_template,
                ignore_transcript=ignore_transcript, web_context_text=web_context_text,
            )
            r_resp = chat_completion(
                provider,
                [
                    {"role": "system", "content": report_system_prompt},
                    {"role": "user", "content": context_text},
                ],
                json_mode=True,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                timeout=API_TIMEOUT_SECONDS,
                reasoning_effort=effective_effort,
                stream=True,
                cancel_check=cancel_check,
            )
            usage_total = r_resp.get("usage", {})
            applied_effort = str(r_resp.get("reasoning_effort") or effective_effort)
            raw_report = _parse_report_response(r_resp, eff_max_tokens)
            resolved_model = r_resp["model"]
    except ProviderCallError as exc:
        pin_ctx.__exit__(type(exc), exc, exc.__traceback__)
        store.cleanup_unreferenced_analysis_runs(bookmark_id)
        raise AnalyzeError(str(exc), exc.code) from exc
    except BaseException as exc:
        pin_ctx.__exit__(type(exc), exc, exc.__traceback__)
        store.cleanup_unreferenced_analysis_runs(bookmark_id)
        raise
    finally:
        if proxy_staging_dir is not None and proxy_staging_dir.exists():
            shutil.rmtree(proxy_staging_dir, ignore_errors=True)

    try:
        if cancel_check:
            cancel_check()
        if on_phase:
            on_phase("saving", {})

        validated = validate_report_output(
            raw_report,
            duration=duration,
            available_frames=all_sampled_frames,
            fallback_title=bookmark.get("title") or ("Video" if report_language == "en" else "视频"),
            report_language=report_language,
            requested_template=req_template,
        )
        facts["sampled_frame_count"] = 0 if pipeline_mode == "text_only" else len(selected_frames)
        facts["sampled_keyframe_ids"] = [f["keyframe_id"] for f in all_sampled_frames]
        facts["figure_map"] = {str(f["keyframe_id"]): idx for idx, f in enumerate(all_sampled_frames, start=1)}
        facts["analysis_template"] = validated["template"]
        facts["template_requested"] = req_template
        facts["section_labels"] = validated["section_labels"]
        if validated["highlights"] is not None:
            facts["highlights"] = validated["highlights"]
        if use_native_video:
            actual_vision_mode = "native_video"
        elif pipeline_mode == "two_stage":
            actual_vision_mode = "two_stage"
        elif pipeline_mode == "text_only":
            actual_vision_mode = "text_only"
        else:
            actual_vision_mode = "direct" if req_vision_mode == "direct" else "keyframes"
        facts["model_options"] = {
            "thinking_enabled": applied_effort != "off",
            "reasoning_effort": applied_effort,
            "temperature": eff_temp,
            "max_tokens": eff_max_tokens,
            "max_frames": frame_budget,
            "vision_mode_requested": req_vision_mode,
            "vision_mode": actual_vision_mode,
            "web_search": bool(opts["web_search"]),
        }
        facts["native_video_used"] = bool(use_native_video)
        if web_search_engine:
            facts["web_search_engine"] = web_search_engine
        if web_sources:
            facts["web_sources"] = web_sources
        if runtime_warnings:
            facts["warnings"] = runtime_warnings
        if isinstance(pipeline_timings, dict) and pipeline_timings:
            facts["timings"] = dict(pipeline_timings)

        try:
            frames = [kf for shot in (preprocess or {}).get("shots", []) for kf in shot["keyframes"]]
            store.snapshot_inputs(facts, validated["chapters"], pinned_run_id, frames, transcript)
            return store.save_report(bookmark_id, {
                "preprocess_run_id": preprocess["run_id"] if preprocess else None,
                "media_sha256": (preprocess or transcript or {}).get("media_sha256", "") or (target_sha or ""),
                "provider_id": provider["id"],
                "provider_name": provider["name"],
                "model": resolved_model,
                "vision_provider_name": vision_provider_name,
                "vision_model": vision_model_used,
                "pipeline_mode": pipeline_mode,
                "prompt_focus": opts["prompt_focus"].strip()[:500],
                "title": validated["title"],
                "category": validated["category"],
                "abstract": validated["abstract"],
                "question": validated["question"],
                "suggested_tags": validated["suggested_tags"],
                "facts": facts,
                "chapters": validated["chapters"],
                "usage": usage_total,
            }, expected_created_at=bm_created_at, expected_url=bm_url)
        except ValueError as exc:
            raise AnalyzeError(str(exc), "not_found") from exc
    finally:
        pin_ctx.__exit__(None, None, None)
        store.cleanup_unreferenced_analysis_runs(bookmark_id)


class AnalyzeManager:
    """Bounded async job manager for M4 multi-model report generation."""

    def __init__(self, store: LibraryStore, provider_store: AIProviderStore):
        self.store = store
        self.provider_store = provider_store
        self._tasks: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(2)
        self._workers: dict[str, threading.Thread] = {}
        self._closing = False

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(t) for t in reversed(list(self._tasks.values()))]

    def get(self, task_id: str) -> dict | None:
        with self._lock:
            t = self._tasks.get(task_id)
            return dict(t) if t else None

    def start(self, bookmark_id: int, *,
              provider_id: str | None = None,
              vision_provider_id: str | None = None,
              model: str | None = None,
              vision_model: str | None = None,
              vision_mode: str = DEFAULT_VISION_MODE,
              template: str = DEFAULT_TEMPLATE,
              report_language: str = "zh",
              thinking_enabled: bool | None = None,
              reasoning_effort: str | None = None,
              temperature: float | None = None,
              max_tokens: int | None = None,
              prompt_focus: str = "",
              max_frames: int | None = None,
              reuse_vision_cache: bool = True,
              web_search: bool = False) -> dict:
        if isinstance(bookmark_id, bool) or not isinstance(bookmark_id, int) or bookmark_id <= 0:
            raise ValueError("收藏编号必须是有效正整数。")
        if provider_id is not None and (not isinstance(provider_id, str) or not re.fullmatch(r"[a-f0-9]{16,32}", provider_id)):
            raise ValueError("provider_id 无效。")
        if vision_provider_id is not None and (not isinstance(vision_provider_id, str) or not re.fullmatch(r"[a-f0-9]{16,32}", vision_provider_id)):
            raise ValueError("vision_provider_id 无效。")
        opts = validate_analysis_options(
            template=template, report_language=report_language,
            model=model, vision_model=vision_model, vision_mode=vision_mode,
            thinking_enabled=thinking_enabled, reasoning_effort=reasoning_effort,
            temperature=temperature, max_tokens=max_tokens,
            max_frames=max_frames, prompt_focus=prompt_focus,
            reuse_vision_cache=reuse_vision_cache, web_search=web_search,
        )

        # Fail fast before queuing if bookmark, artifacts, or provider are missing.
        bm_initial = self.store.get(bookmark_id)
        if bm_initial is None:
            raise AnalyzeError("此收藏不存在或已删除。", "not_found")
        if self.store.get_preprocess_summary(bookmark_id) is None and self.store.get_transcript_summary(bookmark_id) is None:
            raise AnalyzeError("请先完成视频切镜头（M2）或语音转录（M3）后再生成 AI 报告。", "artifacts_missing")
        provider = self.provider_store.get_secret(provider_id) if provider_id else self.provider_store.get_default_secret()
        if provider is None:
            raise AnalyzeError("尚未配置 AI 模型 API，请先在模型配置中填写。", "provider_missing")
        if vision_provider_id:
            vp = self.provider_store.get_secret(vision_provider_id)
            if vp is None:
                raise AnalyzeError("指定的视觉模型配置不存在。", "provider_missing")
            eff_vp = _resolve_effective_provider(vp, model=opts["vision_model"], thinking_enabled=False)
            if not eff_vp["supports_vision"]:
                raise AnalyzeError("指定的视觉模型不支持图片输入。", "vision_required")

        if not self._slots.acquire(blocking=False):
            raise AnalyzeError("已有 2 个 AI 分析任务正在运行，请稍后再试。", "busy")

        effective_model = opts["model"] or provider["model"]
        task_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        task = {
            "id": task_id,
            "bookmark_id": bookmark_id,
            "status": "queued",
            "phase": "queued",
            "provider_id": provider["id"],
            "provider_name": provider["name"],
            "model": effective_model,
            "template": opts["template"],
            "report_language": opts["report_language"],
            "pipeline_mode": None,
            "report_id": None,
            "message": f"等待使用「{provider['name']} / {effective_model}」生成分析报告。",
            "created_at": now,
        }
        with self._lock:
            if self._closing:
                self._slots.release()
                raise AnalyzeError("服务正在停止，无法创建新任务。", "closing")
            if len(self._tasks) >= 100:
                for key, item in list(self._tasks.items()):
                    if key not in self._workers and item["status"] in ("completed", "failed", "cancelled"):
                        del self._tasks[key]
                        break
            self._tasks[task_id] = task
            worker = threading.Thread(
                target=self._run,
                args=(task_id, bookmark_id, bm_initial["created_at"], bm_initial["url"], provider["id"], vision_provider_id, opts),
                daemon=True,
                name="analyze-" + task_id[:8],
            )
            self._workers[task_id] = worker
            worker.start()
            return dict(task)

    def cancel_for_bookmark(self, bookmark_id: int) -> None:
        with self._lock:
            for task in self._tasks.values():
                if task.get("bookmark_id") == bookmark_id and task["status"] in ("queued", "running"):
                    task.update(status="cancelling", message="原收藏已移除，正在取消 AI 分析任务。")

    def cancel(self, task_id: str) -> dict | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            if task["status"] in ("queued", "running"):
                task.update(status="cancelling", message="正在取消 AI 分析任务。")
            return dict(task)

    def close(self) -> None:
        with self._lock:
            self._closing = True
            workers = list(self._workers.values())
            for task in self._tasks.values():
                if task["status"] in ("queued", "running"):
                    task.update(status="failed", message="服务已停止，分析任务已终止。")
        for worker in workers:
            if worker is not threading.current_thread():
                worker.join(timeout=5)

    def _update(self, task_id: str, **values) -> None:
        with self._lock:
            task = self._tasks[task_id]
            if task["status"] in ("completed", "failed", "cancelling", "cancelled"):
                return
            task.update(values)

    def _check_cancel(self, task_id: str) -> None:
        with self._lock:
            if self._closing or self._tasks[task_id]["status"] == "cancelling":
                raise AnalyzeError("AI 分析任务已取消。", "cancelled")

    def _run(self, task_id: str, bookmark_id: int, bm_created_at: str, bm_url: str,
             provider_id: str, vision_provider_id: str | None, opts: dict) -> None:
        try:
            self._update(task_id, status="running", phase="preparing", message="正在汇总镜头关键帧与转录素材。")

            def on_phase(phase: str, info: dict):
                messages = {
                    "vision": "正在由视觉模型提炼客观画面与界面事实。",
                    "synthesizing": "正在深度撰写结构化研究报告。",
                    "saving": "正在保存分析报告。",
                }
                patch = {"phase": phase, "message": messages.get(phase, "正在分析。")}
                if info.get("pipeline_mode"):
                    patch["pipeline_mode"] = info["pipeline_mode"]
                self._update(task_id, **patch)

            report = run_bookmark_analysis(
                bookmark_id,
                self.store,
                self.provider_store,
                provider_id=provider_id,
                vision_provider_id=vision_provider_id,
                model=opts["model"],
                vision_model=opts["vision_model"],
                vision_mode=opts["vision_mode"],
                template=opts["template"],
                report_language=opts["report_language"],
                thinking_enabled=opts["thinking_enabled"],
                reasoning_effort=opts["reasoning_effort"],
                temperature=opts["temperature"],
                max_tokens=opts["max_tokens"],
                prompt_focus=opts["prompt_focus"],
                max_frames=opts["max_frames"],
                reuse_vision_cache=opts["reuse_vision_cache"],
                web_search=opts["web_search"],
                expected_created_at=bm_created_at,
                expected_url=bm_url,
                on_phase=on_phase,
                cancel_check=lambda: self._check_cancel(task_id),
            )
            with self._lock:
                task = self._tasks[task_id]
                if task["status"] == "cancelling":
                    task.update(status="cancelled", phase="cancelled", message="AI 分析任务已取消。")
                else:
                    task.update(
                        status="completed",
                        phase="completed",
                        pipeline_mode=report["pipeline_mode"],
                        report_id=report["id"],
                        model=report["model"],
                        completed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        message=f"已完成分析报告「{report['title']}」（{report['model']}，共 {report['chapter_count']} 章）。",
                    )
        except Exception as exc:
            with self._lock:
                task = self._tasks[task_id]
                cancelled = task["status"] == "cancelling" or (isinstance(exc, AnalyzeError) and exc.code == "cancelled")
                if cancelled:
                    task.update(status="cancelled", phase="cancelled", message="AI 分析任务已取消，原有报告保持不变。")
                else:
                    code = exc.code if isinstance(exc, (AnalyzeError, ToolError)) else "analyze_failed"
                    msg = str(exc) if isinstance(exc, (AnalyzeError, ValueError, ToolError)) else "AI 分析失败，请重试。"
                    task.update(status="failed", phase="failed", error_code=code, message=msg[:400])
        finally:
            with self._lock:
                self._workers.pop(task_id, None)
            self._slots.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FrameTrace M4 多模型视频内容分析 CLI")
    parser.add_argument("bookmark_id", type=int, help="收藏 ID")
    parser.add_argument("--data-dir", default="data", help="数据目录（默认 data）")
    parser.add_argument("--provider-id", default=None, help="指定主模型配置 ID")
    parser.add_argument("--vision-provider-id", default=None, help="可选视觉模型配置 ID（用于双模型接力）")
    parser.add_argument("--model", default=None, help="覆盖本次调用的模型 ID")
    parser.add_argument("--vision-model", default=None, help="覆盖视觉眼模型 ID（可复用同一 Key）")
    parser.add_argument("--vision-mode", default=DEFAULT_VISION_MODE, choices=ALLOWED_VISION_MODES, help="看图模式")
    parser.add_argument("--template", default=DEFAULT_TEMPLATE, choices=ALLOWED_TEMPLATES, help="分析模板")
    parser.add_argument("--thinking", action="store_true", default=None, help="开启深度思考模式")
    parser.add_argument("--temperature", type=float, default=None, help="采样温度（0.0-1.5）")
    parser.add_argument("--max-tokens", type=int, default=None, help="最大输出 Token（1024-65536）")
    parser.add_argument("--focus", default="", help="可选用户自定义分析焦点")
    parser.add_argument("--max-frames", type=int, default=None, help="可选送图上限（1-48）")
    args = parser.parse_args(argv)

    workspace = Path(__file__).resolve().parents[1]
    data_dir = (workspace / args.data_dir).resolve()
    store = LibraryStore(data_dir / "frametrace.db", data_dir / "downloads", data_dir / "analysis")
    providers = AIProviderStore(data_dir, workspace)
    try:
        report = run_bookmark_analysis(
            args.bookmark_id,
            store,
            providers,
            provider_id=args.provider_id,
            vision_provider_id=args.vision_provider_id,
            model=args.model,
            vision_model=args.vision_model,
            vision_mode=args.vision_mode,
            template=args.template,
            thinking_enabled=args.thinking,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            prompt_focus=args.focus,
            max_frames=args.max_frames,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except (AnalyzeError, ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
