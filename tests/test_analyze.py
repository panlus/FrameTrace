import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
import unittest

from frametrace.ai_providers import (
    AIProviderStore, ProviderStoreError, guess_model_capabilities,
    mask_api_key, normalize_model_id, validate_base_url,
)
from frametrace.analyze import ALLOWED_TEMPLATES, build_report_system_prompt, parse_model_json, validate_report_output
from frametrace.storage import compute_media_sha256
from server import WORKSPACE, create_server
from tests.helpers import video, workspace_temp


class _FakeOpenAIServer:
    """Real loopback HTTP server speaking OpenAI /v1/chat/completions for zero-mock E2E tests."""

    def __init__(self):
        self.requests: list[dict] = []
        self.reject_response_format_once = False
        self.force_status: int | None = None
        self.force_finish_reason: str | None = None
        self.delay_chat_seconds: float = 0.0
        self.models_override: list[dict] | None = None
        self.return_body_prose: bool = False
        self.stream_sse: bool = False
        self.sse_chunk_delay: float = 0.0
        self.sse_reasoning_tokens: int = 5180
        self.search_results: list[dict] | None = None
        self.chat_timestamps: list[tuple[float, float]] = []
        parent = self

        class FakeHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                auth = self.headers.get("Authorization", "")
                parent.requests.append({"method": "GET", "path": self.path, "auth": auth})
                if parent.force_status:
                    body = json.dumps({"error": {"message": "Forced test failure"}}).encode("utf-8")
                    self.send_response(parent.force_status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path.rstrip("/").endswith("/models"):
                    default_models = [
                        {"id": "deepseek-flash", "owned_by": "deepseek"},
                        {"id": "deepseek-v4-pro", "owned_by": "deepseek"},
                        {"id": "deepseek-chat", "owned_by": "deepseek"},
                        {"id": "deepseek-reasoner", "owned_by": "deepseek"},
                        {"id": "text-embedding-3-small", "owned_by": "deepseek"},
                    ]
                    doc = {
                        "object": "list",
                        "data": parent.models_override if parent.models_override is not None else default_models,
                    }
                    body = json.dumps(doc).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                auth = self.headers.get("Authorization", "")
                parent.requests.append({"path": self.path, "auth": auth, "payload": payload})

                if self.path.rstrip("/").endswith("/tools/search"):
                    if parent.search_results is None:
                        self.send_response(404)
                        self.end_headers()
                        return
                    body = json.dumps({"results": parent.search_results}, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if parent.force_status:
                    body = json.dumps({"error": {"message": "Forced test failure"}}).encode("utf-8")
                    self.send_response(parent.force_status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if parent.reject_response_format_once and "response_format" in payload:
                    parent.reject_response_format_once = False
                    body = json.dumps({"error": {"message": "response_format is not supported"}}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if parent.delay_chat_seconds > 0:
                    t0 = time.monotonic()
                    time.sleep(parent.delay_chat_seconds)
                    parent.chat_timestamps.append((t0, time.monotonic()))

                if parent.force_finish_reason == "length":
                    resp = {
                        "id": "chatcmpl-trunc",
                        "model": payload.get("model", "mock-model"),
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"title": "半截'}, "finish_reason": "length"}],
                        "usage": {"prompt_tokens": 120, "completion_tokens": 8192, "total_tokens": 8312},
                    }
                    body = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                model = payload.get("model", "mock-model")
                messages = payload.get("messages", [])
                user_msg = messages[-1]["content"] if messages else ""
                has_images = isinstance(user_msg, list) and any(
                    isinstance(b, dict) and b.get("type") == "image_url" for b in user_msg
                )
                sys_msg = messages[0]["content"] if messages and messages[0].get("role") == "system" else ""

                if isinstance(user_msg, str) and "Reply with exactly: OK" in user_msg:
                    content = "OK"
                elif "Write every reader-facing field in English" in sys_msg:
                    content = json.dumps({
                        "template": "visual", "title": "How a cut redirects attention",
                        "abstract": "The opening establishes a stable reference.",
                        "question": "Where does the eye land?", "suggested_tags": ["Editing"],
                        "highlights": {"core_thesis": "The cut changes the focal point."},
                        "chapters": [{"body": "The frame is balanced (Figure 1).", "keyframe_ids": [1]}],
                    })
                elif "客观影像视觉记录员" in sys_msg:
                    content = json.dumps({
                        "observations": [
                            {
                                "keyframe_id": 1,
                                "shot_index": 1,
                                "timestamp_seconds": 1.25,
                                "framing": "中景，主体居中偏右",
                                "lighting_color": "低照度冷青主光配暖色边缘光",
                                "subject_motion": "缓慢推进",
                                "visual_notes": "几何线条引导视线",
                            }
                        ]
                    }, ensure_ascii=False)
                else:
                    # Infer template from system prompt to mirror real model behavior
                    tpl = "visual"
                    if '固定设为 "tutorial"' in sys_msg:
                        tpl = "tutorial"
                    elif '固定设为 "interview"' in sys_msg:
                        tpl = "interview"
                    if parent.return_body_prose:
                        chapters_payload = [
                            {
                                "start_seconds": 0.0,
                                "end_seconds": 3.0,
                                "title": "建立空间支点",
                                "keyframe_ids": [1],
                                "summary": "开场建立稳定参照系。",
                                "body": "在 00:01 左右的开场画面中（见图 1），创作者采用**冷暖克制对比**稳定空间重心。\n\n- 第一层：建立构图参照\n- 第二层：保留足够负空间",
                            },
                            {
                                "start_seconds": 3.0,
                                "end_seconds": 6.0,
                                "title": "节奏推进与回收",
                                "keyframe_ids": [2],
                                "summary": "后半段加快切点并留白收尾。",
                                "body": "进入 00:04 段落（见图 2），切点开始加速并最终**回收至单一焦点**。",
                            },
                        ]
                    else:
                        chapters_payload = [
                            {
                                "start_seconds": 0.0,
                                "end_seconds": 3.0,
                                "title": "建立空间支点",
                                "keyframe_ids": [1],
                                "summary": "开场建立稳定参照系。",
                                "observation": "冷暖对比克制，视觉重心偏右。",
                                "method": "先立构图再加缓慢位移。",
                                "takeaway": "让观众先看清空间关系。",
                            },
                            {
                                "start_seconds": 3.0,
                                "end_seconds": 99.0,  # Intentionally exceeds duration -> must clamp!
                                "title": "节奏推进与回收",
                                "keyframe_ids": [999999],  # Hallucinated ID -> must rebind to real frame!
                                "summary": "后半段加快切点并留白收尾。",
                                "observation": "高亮面积回收至单一焦点。",
                                "method": "按切点对齐画面重心。",
                                "takeaway": "停顿是节奏的一部分。",
                            },
                        ]
                    report = {
                        "template": tpl,
                        "title": f"{model} 视角：空间节奏与光影拆解",
                        "category": "技术教程" if tpl == "tutorial" else ("访谈复盘" if tpl == "interview" else "动态设计"),
                        "abstract": f"由 {model} 生成的结构化影像摘要（has_images={has_images}）。",
                        "question": "如何利用镜头切分节奏与明暗对比组织视线流动？",
                        "highlights": {
                            "core_thesis": f"基于 {tpl} 模板提炼的核心原理与高密度结论（model={model}）。",
                            "items": [
                                {"label": "核心管线" if tpl == "tutorial" else ("核心数据账本" if tpl == "interview" else "创意机制"), "content": "要点 1：具体可复现机制与硬核数据支撑。"},
                                {"label": "难点与避坑" if tpl == "tutorial" else ("盲区与追问" if tpl == "interview" else "现存局限"), "content": "要点 2：明确指出关键约束与边界条件。"},
                            ],
                        },
                        "suggested_tags": ["构图", "节奏", model],
                        "chapters": chapters_payload,
                    }
                    # Wrap in markdown fence to test robust JSON extraction too!
                    content = "```json\n" + json.dumps(report, ensure_ascii=False) + "\n```"

                if parent.stream_sse and payload.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()

                    def _emit(obj: dict):
                        self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8"))
                        self.wfile.flush()

                    try:
                        _emit({"model": model, "choices": [{"index": 0, "delta": {"reasoning_content": "逐步核对画面细节…"}, "finish_reason": None}]})
                        if parent.sse_chunk_delay > 0:
                            time.sleep(parent.sse_chunk_delay)
                        step = max(32, len(content) // 5)
                        for offset in range(0, len(content), step):
                            _emit({"model": model, "choices": [{"index": 0, "delta": {"content": content[offset:offset + step]}, "finish_reason": None}]})
                            if parent.sse_chunk_delay > 0:
                                time.sleep(parent.sse_chunk_delay)
                        _emit({"model": model, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                        _emit({
                            "model": model,
                            "choices": [],
                            "usage": {
                                "prompt_tokens": 56240,
                                "completion_tokens": 8420,
                                "total_tokens": 64660,
                                "completion_tokens_details": {"reasoning_tokens": parent.sse_reasoning_tokens},
                            },
                        })
                        self.wfile.write(b"data: [DONE]\n\n")
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                        pass
                    return

                resp = {
                    "id": "chatcmpl-test",
                    "model": model,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 240, "total_tokens": 360},
                }
                body = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


class AIProviderStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("ai-providers-")
        self.root = Path(self.temp.name)
        self.store = AIProviderStore(self.root, WORKSPACE)

    def tearDown(self):
        self.temp.cleanup()

    def test_base_url_validation_and_masking(self):
        self.assertEqual(validate_base_url("https://api.deepseek.com/v1/"), "https://api.deepseek.com/v1")
        self.assertEqual(validate_base_url("http://127.0.0.1:11434/v1"), "http://127.0.0.1:11434/v1")
        self.assertEqual(validate_base_url("http://localhost:1234/v1/"), "http://localhost:1234/v1")
        for bad in (
            "http://api.deepseek.com/v1",       # cleartext remote
            "http://127.0.0.1/v1",              # loopback missing port
            "https://169.254.169.254/latest",   # cloud metadata IP
            "https://10.0.0.1/v1",              # private IP
            "https://user:pass@api.deepseek.com/v1",
            "https://api.deepseek.com/v1?x=1",
            "ftp://api.deepseek.com",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_base_url(bad)
        self.assertEqual(mask_api_key("sk-1234567890abcd"), "sk-***abcd")
        self.assertEqual(mask_api_key("short"), "***")
        self.assertEqual(mask_api_key(""), "")

    def test_crud_secret_redaction_and_corrupt_protection(self):
        p1 = self.store.create({
            "name": "DeepSeek Flash",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-flash",
            "api_key": "sk-secret-deepseek-9999",
            "supports_vision": True,
        })
        self.assertTrue(p1["is_default"])
        self.assertTrue(p1["has_api_key"])
        self.assertEqual(p1["api_key_masked"], "sk-***9999")
        self.assertNotIn("api_key", p1)

        # Remote without key rejected; loopback without key allowed
        with self.assertRaises(ValueError):
            self.store.create({"name": "NoKey", "base_url": "https://api.openai.com/v1", "model": "gpt-4o", "api_key": ""})
        p2 = self.store.create({
            "name": "Local Ollama",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen2.5vl:7b",
            "api_key": "",
            "supports_vision": True,
        })
        self.assertFalse(p2["is_default"])
        self.assertTrue(p2["is_local"])

        # Updating model without api_key preserves stored secret
        updated = self.store.update(p1["id"], {"model": "deepseek-v4-pro", "supports_vision": False, "thinking_enabled": True})
        self.assertEqual(updated["model"], "deepseek-v4-pro")
        self.assertEqual(self.store.get_secret(p1["id"])["api_key"], "sk-secret-deepseek-9999")

        # Deleting default promotes remaining provider
        self.assertTrue(self.store.delete(p1["id"]))
        listed = self.store.list()
        self.assertEqual(listed["default_id"], p2["id"])
        self.assertTrue(listed["providers"][0]["is_default"])

        # Corrupt file raises ProviderStoreError without overwriting
        self.store.path.write_text("{corrupt", encoding="utf-8")
        with self.assertRaises(ProviderStoreError):
            self.store.list()
        self.assertEqual(self.store.path.read_text(encoding="utf-8"), "{corrupt")

    def test_dpapi_encryption_at_rest_and_legacy_plaintext_migration(self):
        from frametrace.ai_providers import dpapi_available
        if not dpapi_available():
            self.skipTest("Windows DPAPI not available on this OS")

        created = self.store.create({
            "name": "DeepSeek Encrypted",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-flash",
            "api_key": "sk-super-secret-dpapi-7777",
            "supports_vision": True,
        })
        raw_disk = self.store.path.read_text(encoding="utf-8")
        self.assertNotIn("sk-super-secret-dpapi-7777", raw_disk)
        self.assertIn("api_key_enc", raw_disk)
        self.assertIn("dpapi:", raw_disk)
        self.assertEqual(self.store.get_secret(created["id"])["api_key"], "sk-super-secret-dpapi-7777")
        self.assertTrue(self.store.list()["storage_encrypted"])

        # Simulate legacy v1 plaintext file and verify transparent auto-migration on read
        legacy_payload = {
            "version": 1,
            "providers": [{
                "id": "a" * 24,
                "name": "Legacy Plaintext",
                "base_url": "https://api.deepseek.com/v1",
                "model": "deepseek-flash",
                "api_key": "sk-legacy-plaintext-1234",
                "supports_vision": True,
                "thinking_enabled": False,
                "max_frames": 24,
                "is_default": True,
                "created_at": "2026-12-04T00:00:00+00:00",
                "updated_at": "2026-12-04T00:00:00+00:00",
            }],
        }
        self.store.path.write_text(json.dumps(legacy_payload), encoding="utf-8")
        migrated_secret = self.store.get_secret("a" * 24)
        self.assertEqual(migrated_secret["api_key"], "sk-legacy-plaintext-1234")
        after_disk = self.store.path.read_text(encoding="utf-8")
        self.assertNotIn("sk-legacy-plaintext-1234", after_disk)
        self.assertIn("dpapi:", after_disk)


class AnalyzeUnitTests(unittest.TestCase):
    def test_english_prompt_and_fallbacks_for_every_template(self):
        for template in ALLOWED_TEMPLATES:
            with self.subTest(template=template):
                zh = build_report_system_prompt(template)
                en = build_report_system_prompt(template, "en")
                self.assertEqual(zh, build_report_system_prompt(template, "zh"))
                self.assertIn("专业中文", zh)
                self.assertIn("Write every reader-facing field in English", en)
                self.assertIn("Figure 2", en)
                self.assertNotRegex(en, r"[\u4e00-\u9fff]")
                if template == "auto":
                    self.assertIn("Choose one template", en)
                else:
                    self.assertIn(f'Set "template" to "{template}"', en)
                report = validate_report_output(
                    {"template": "interview", "highlights": {"core_thesis": "Sample"}, "chapters": [{}]},
                    duration=4, available_frames=[], fallback_title="Demo", requested_template=template,
                    report_language="en",
                )
                self.assertEqual(report["template"], "interview" if template == "auto" else template)
                self.assertEqual(report["chapters"][0]["title"], "Chapter 1 (00:00)")
                self.assertNotRegex(json.dumps(report, ensure_ascii=False), r"[\u4e00-\u9fff]")

    def test_search_context_preserves_original_sources_and_queries(self):
        from unittest.mock import Mock, patch
        from frametrace.web_research import gather_web_research

        store = Mock()
        store.list.return_value = {"providers": [{"id": "ds"}]}
        store.get_secret.return_value = {"base_url": "http://127.0.0.1/v1", "name": "DeepSeek"}
        bookmark = {"title": "光场", "author": "艺术工作室"}
        source = {"title": "光场展览图录", "url": "https://example.org/catalogue"}
        with patch("frametrace.web_research.deepseek_search",
                   return_value=[{**source, "score": 1.5, "summary": "作品原文摘录"}]) as search:
            zh = gather_web_research(bookmark, store)
            en = gather_web_research(bookmark, store, report_language="en")
        self.assertEqual([call.args[1] for call in search.call_args_list], ["光场 艺术工作室"] * 2)
        for result in (zh, en):
            self.assertEqual(result["sources"], [source])
            self.assertIn("作品原文摘录", result["context_text"])
        self.assertIn("【联网检索外部参考", zh["context_text"])
        self.assertIn("1. 《光场展览图录》（https://example.org/catalogue）：作品原文摘录", zh["context_text"])
        self.assertIn("External references", en["context_text"])
        self.assertIn("1. 光场展览图录 (https://example.org/catalogue)", en["context_text"])

    def test_gemini_search_brief_uses_report_language(self):
        from unittest.mock import Mock, patch
        from frametrace.web_research import gather_web_research

        store = Mock()
        store.list.return_value = {"providers": []}
        provider = {"base_url": "http://127.0.0.1/v1beta/openai"}
        bookmark = {"title": "光场", "author": "艺术工作室", "description_snippet": "装置", "notes": "看灯光"}
        sources = [{"title": "图录", "url": "https://example.org/catalogue"}]
        for lang, brief in (("zh", "资料摘要"), ("en", "Verified background.")):
            with self.subTest(lang=lang), patch(
                "frametrace.web_research.gemini_native_completion",
                return_value={"content": brief, "web_sources": sources},
            ) as gemini:
                result = gather_web_research(bookmark, store, active_provider=provider, report_language=lang)
                gemini.assert_called_once()
                request = gemini.call_args.kwargs
                self.assertTrue(request["enable_google_search"])
                self.assertIn("in English" if lang == "en" else "资料检索员", request["system_prompt"])
                self.assertIn("Title: 光场" if lang == "en" else "标题：光场", request["user_text"])
                for value in bookmark.values():
                    self.assertIn(value, request["user_text"])
                self.assertIn("External references" if lang == "en" else "联网检索外部参考", result["context_text"])
                self.assertTrue(result["context_text"].endswith("\n" + brief))
                self.assertEqual(result["sources"], sources)

    def test_parse_model_json_and_grounding(self):
        parsed = parse_model_json('Here is the JSON:\n```json\n{"title": "T", "chapters": [{"title": "C1", "start_seconds": 0, "end_seconds": 5}]}\n```')
        self.assertEqual(parsed["title"], "T")
        frames = [
            {"keyframe_id": 10, "timestamp_seconds": 1.0},
            {"keyframe_id": 20, "timestamp_seconds": 4.5},
        ]
        validated = validate_report_output(
            {"title": "Report", "chapters": [{"title": "Ch1", "start_seconds": -1, "end_seconds": 99, "keyframe_ids": [999]}]},
            duration=6.0,
            available_frames=frames,
            fallback_title="Fallback",
        )
        ch = validated["chapters"][0]
        self.assertEqual((ch["start_seconds"], ch["end_seconds"]), (0.0, 6.0))
        self.assertEqual(ch["keyframe_ids"], [10, 20])

    def test_parse_model_json_resilience_inner_fences_quotes_backslashes_and_stream_drop(self):
        from frametrace.analyze import AnalyzeError, _parse_report_response

        # 1. Raw JSON containing inner Markdown triple-backtick code fences inside chapter body
        raw_with_inner_fence = json.dumps({
            "template": "visual",
            "title": "《吴爱花》MV 拉片",
            "chapters": [{
                "start_seconds": 0,
                "end_seconds": 30,
                "title": "副歌段落",
                "body": "歌词摘录：\n```text\nNever control\n```\n声画对位继续推进。",
            }],
        }, ensure_ascii=False)
        p1 = parse_model_json(raw_with_inner_fence)
        self.assertIn("```text\nNever control\n```", p1["chapters"][0]["body"])

        # 2. Outer ```json fence wrapping JSON that ALSO contains inner ```glsl code fence with braces
        wrapped_nested = "```json\n" + json.dumps({
            "template": "tutorial",
            "title": "GLSL 节点拆解",
            "chapters": [{
                "start_seconds": 0,
                "end_seconds": 20,
                "title": "片元着色器",
                "body": "核心代码：\n```glsl\nvoid main() { gl_FragColor = vec4(1.0); }\n```\n解析完毕。",
            }],
        }, ensure_ascii=False) + "\n```"
        p2 = parse_model_json(wrapped_nested)
        self.assertIn("void main()", p2["chapters"][0]["body"])

        # 3. Unescaped interior quotes (plain, before colon, comma-separated), invalid backslashes & trailing commas
        malformed = (
            '{\n'
            '  "template": "visual",\n'
            '  "title": "合成偶像与 "Never control" 的声画反讽",\n'
            '  "chapters": [\n'
            '    {\n'
            '      "start_seconds": 0.0,\n'
            '      "end_seconds": 45.0,\n'
            '      "title": "弹窗 "Warning": 权限越界",\n'
            '      "body": "路径 C:\\Users\\Y 与熵变 \\Delta S < 0，图形从 "圆点", "圆环", "窗口" 依次展开。",\n'
            '    },\n'
            '  ],\n'
            '}'
        )
        p3 = parse_model_json(malformed)
        self.assertIn('"Never control"', p3["title"])
        self.assertIn('"Warning":', p3["chapters"][0]["title"])
        self.assertIn(r"C:\Users\Y", p3["chapters"][0]["body"])
        self.assertIn(r"\Delta S", p3["chapters"][0]["body"])
        self.assertIn('"圆点", "圆环", "窗口"', p3["chapters"][0]["body"])

        # 4. Mid-stream network disconnect vs content filter diagnostics
        with self.assertRaises(AnalyzeError) as drop_ctx:
            _parse_report_response({
                "content": '{"template": "visual", "title": "半截输出',
                "reasoning_content": "思考过程...",
                "finish_reason": "incomplete_stream",
            }, 32768)
        self.assertEqual(drop_ctx.exception.code, "network_error")
        self.assertIn("流式响应在传输中途被网络或代理节点断开", str(drop_ctx.exception))

        with self.assertRaises(AnalyzeError) as safety_ctx:
            _parse_report_response({
                "content": "",
                "reasoning_content": "思考过程...",
                "finish_reason": "recitation",
            }, 32768)
        self.assertEqual(safety_ctx.exception.code, "content_filtered")

    def test_max_tokens_defaults_and_stepped_400_fallback(self):
        from unittest.mock import patch
        from frametrace.ai_providers import ProviderCallError, _step_down_max_tokens, chat_completion
        from frametrace.analyze import (
            MAX_MAX_TOKENS,
            THINKING_DEFAULT_MAX_TOKENS,
            XHIGH_DEFAULT_MAX_TOKENS,
            validate_analysis_options,
        )

        self.assertEqual(THINKING_DEFAULT_MAX_TOKENS, 32768)
        self.assertEqual(XHIGH_DEFAULT_MAX_TOKENS, 32768)
        self.assertEqual(MAX_MAX_TOKENS, 65536)
        self.assertEqual(validate_analysis_options(max_tokens=65536)["max_tokens"], 65536)
        with self.assertRaises(ValueError):
            validate_analysis_options(max_tokens=65537)

        self.assertEqual(_step_down_max_tokens(65536), 32768)
        self.assertEqual(_step_down_max_tokens(32768), 16384)
        self.assertEqual(_step_down_max_tokens(16384), 8192)
        self.assertIsNone(_step_down_max_tokens(8192))

        seen_limits: list[int] = []

        def fake_send(_endpoint, _key, payload, **_kwargs):
            limit = int(payload["max_tokens"])
            seen_limits.append(limit)
            if limit > 16384:
                raise ProviderCallError("模型接口返回 HTTP 400（max_tokens exceeds maximum output limit）。", "http_error", status=400)
            return {
                "model": payload["model"],
                "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            }

        provider = {
            "base_url": "https://api.minimaxi.com/v1",
            "api_key": "sk-test",
            "model": "MiniMax-M4",
            "thinking_enabled": True,
        }
        with patch("frametrace.ai_providers._send_completion_request", side_effect=fake_send):
            res = chat_completion(
                provider,
                [{"role": "user", "content": "hi"}],
                max_tokens=65536,
                reasoning_effort="high",
            )
        self.assertEqual(seen_limits, [65536, 32768, 16384])
        self.assertEqual(res["content"], '{"ok": true}')


class AnalyzeMultiModelApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("analyze-api-")
        self.root = Path(self.temp.name)
        self.fake_llm = _FakeOpenAIServer()
        self.server = create_server(port=0, data_dir=self.root, tool_path=None, ui="auto")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.fake_llm.close()
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        req_headers = dict(headers or {})
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(method, path, body=payload, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            ct = resp.getheader("Content-Type", "")
            return resp.status, json.loads(raw) if "application/json" in ct and raw else raw
        finally:
            conn.close()

    def _wait_job(self, task_id: str, timeout: float = 15.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            st, data = self.request("GET", f"/api/analysis-jobs/{task_id}")
            self.assertEqual(st, 200)
            task = data["task"]
            if task["status"] in ("completed", "failed", "cancelled"):
                return task
            time.sleep(0.05)
        self.fail("Analysis job timed out")

    def _seed_bookmark_with_m2_and_m3(self, url: str, *, with_transcript: bool = True) -> dict:
        _, created = self.request("POST", "/api/library", video(url, title="商业视觉参考片"))
        bm = created["item"]
        run_id = "a" * 32
        jpg_body = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\xb4\x01\x40\x01\x01\x11\x00\xff\xd9"
        frames_dir = self.root / "analysis" / f"bookmark-{bm['id']}" / run_id
        frames_dir.mkdir(parents=True, exist_ok=True)
        (frames_dir / "shot_0001_f01.jpg").write_bytes(jpg_body)
        (frames_dir / "shot_0002_f01.jpg").write_bytes(jpg_body)
        self.server.store.save_preprocess(bm["id"], {
            "run_id": run_id,
            "download_task_id": "d" * 32,
            "media_relpath": "demo.mp4",
            "media_sha256": "e" * 64,
            "duration_seconds": 6.0,
            "width": 1920,
            "height": 1080,
            "fps": 24.0,
            "video_codec": "h264",
            "audio_codec": "aac" if with_transcript else "",
            "has_audio": with_transcript,
            "detector": "transnetv2",
            "detector_config": {"device": "cuda"},
            "shots": [
                {
                    "shot_index": 1, "start_seconds": 0.0, "end_seconds": 3.0,
                    "keyframes": [{"frame_index": 1, "timestamp_seconds": 1.5, "relpath": f"bookmark-{bm['id']}/{run_id}/shot_0001_f01.jpg", "width": 320, "height": 180, "bytes": len(jpg_body)}],
                },
                {
                    "shot_index": 2, "start_seconds": 3.0, "end_seconds": 6.0,
                    "keyframes": [{"frame_index": 1, "timestamp_seconds": 4.5, "relpath": f"bookmark-{bm['id']}/{run_id}/shot_0002_f01.jpg", "width": 320, "height": 180, "bytes": len(jpg_body)}],
                },
            ],
        })
        if with_transcript:
            self.server.store.save_transcript(bm["id"], {
                "download_task_id": "d" * 32,
                "media_relpath": "demo.mp4",
                "media_sha256": "e" * 64,
                "duration_seconds": 6.0,
                "has_audio": True,
                "status": "completed",
                "language": "zh",
                "language_probability": 0.99,
                "engine": "faster-whisper",
                "model": "large-v3-turbo",
                "mode": "speech",
                "device": "cuda",
                "compute_type": "float16",
                "segments": [
                    {"start_seconds": 0.5, "end_seconds": 2.5, "text": "先建立稳定的构图支点。"},
                    {"start_seconds": 3.2, "end_seconds": 5.6, "text": "再用切点推动节奏。"},
                ],
            })
        return bm

    def test_report_language_follows_submission_not_transcript_or_later_changes(self):
        bm = self._seed_bookmark_with_m2_and_m3("https://www.youtube.com/watch?v=lang0000001")
        provider = self.request("POST", "/api/ai-providers", {
            "name": "Test VLM", "base_url": self.fake_llm.base_url, "model": "deepseek-flash",
            "api_key": "sk-local-language-test", "supports_vision": True,
        })[1]["provider"]
        route = f"/api/library/{bm['id']}/reports"
        for bad in ("auto", "fr", None, ["en"]):
            self.assertEqual(self.request("POST", route, {"report_language": bad})[0], 400)

        def submit(**options):
            status, response = self.request("POST", route, {"provider_id": provider["id"], **options})
            self.assertEqual(status, 202, response)
            return response["task"]

        def finish(task):
            done = self._wait_job(task["id"])
            self.assertEqual(done["status"], "completed", done)
            return self.request("GET", f"/api/reports/{done['report_id']}")[1]["report"]

        self.server.settings.update({"language": "zh"})
        first = submit(report_language="en", template="tutorial")
        self.assertEqual(first["report_language"], "en")
        en = finish(first)
        self.assertEqual(en["facts"]["report_language"], "en")
        self.assertEqual(en["facts"]["transcript_language"], "zh")
        self.assertEqual(en["category"], "Technical tutorial")
        self.assertEqual(en["suggested_tags"], ["Editing"])
        self.assertIn("Figure 1", en["chapters"][0]["body"])
        messages = self.fake_llm.requests[-1]["payload"]["messages"]
        self.assertIn('Set "template" to "tutorial"', messages[0]["content"])
        blocks = [b["text"] for b in messages[-1]["content"] if b["type"] == "text"]
        self.assertIn("先建立稳定的构图支点。", blocks[0])
        self.assertIn("Figure 1", blocks[0])
        self.assertIn("[Figure 1", blocks[1])

        # Simulate a client without the new field and a switch while the model is running.
        second = submit(vision_mode="text_only")
        self.server.settings.update({"language": "en"})
        zh = finish(second)
        self.assertEqual(zh["facts"]["report_language"], "zh")
        self.assertIn("专业中文", self.fake_llm.requests[-1]["payload"]["messages"][0]["content"])
        last = finish(submit(vision_mode="text_only", template="interview"))
        self.assertEqual(last["facts"]["report_language"], "en")
        self.assertEqual(last["section_labels"]["observation"], "Claims, quotations and data")
        self.assertIn('Set "template" to "interview"', self.fake_llm.requests[-1]["payload"]["messages"][0]["content"])
        original = self.request("GET", f"/api/reports/{en['id']}")[1]["report"]
        self.assertEqual(original["chapters"], en["chapters"])
        self.assertEqual(original["facts"], en["facts"])

    def test_multi_provider_single_vlm_two_stage_cache_and_1n_reports_e2e(self):
        # Cross-site blocked & /api/analyze stays 501
        self.assertEqual(self.request("GET", "/api/ai-providers", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("POST", "/api/analyze", {"url": video()["url"]})[0], 501)
        health0 = self.request("GET", "/api/health")[1]
        self.assertFalse(health0["capabilities"]["ai_providers_configured"])
        self.assertFalse(health0["capabilities"]["analysis"])

        # Add 2 custom providers (one Vision model like DeepSeek Flash, one Reasoning model like DeepSeek V4 Pro)
        st, p_vis_resp = self.request("POST", "/api/ai-providers", {
            "name": "DeepSeek Flash Vision",
            "base_url": self.fake_llm.base_url,
            "model": "deepseek-flash",
            "api_key": "sk-vision-secret-1111",
            "supports_vision": True,
        })
        self.assertEqual(st, 201)
        p_vis = p_vis_resp["provider"]
        self.assertNotIn("api_key", p_vis)
        self.assertEqual(p_vis["api_key_masked"], "sk-***1111")

        st, p_pro_resp = self.request("POST", "/api/ai-providers", {
            "name": "DeepSeek V4 Pro",
            "base_url": self.fake_llm.base_url,
            "model": "deepseek-v4-pro",
            "api_key": "sk-pro-secret-2222",
            "supports_vision": False,
            "thinking_enabled": True,
        })
        self.assertEqual(st, 201)
        p_pro = p_pro_resp["provider"]

        self.assertTrue(self.request("GET", "/api/health")[1]["capabilities"]["ai_providers_configured"])

        # Connectivity test hits loopback OpenAI server with Bearer key
        st_ping, ping = self.request("POST", f"/api/ai-providers/{p_vis['id']}/test", {})
        self.assertEqual(st_ping, 200)
        self.assertTrue(ping["ok"])
        self.assertEqual(ping["reply"], "OK")
        self.assertEqual(self.fake_llm.requests[-1]["auth"], "Bearer sk-vision-secret-1111")

        # Seed bookmark with M2 shots/keyframes + M3 transcript
        bm = self._seed_bookmark_with_m2_and_m3("https://www.youtube.com/watch?v=dQw4w9WgXcQ", with_transcript=True)

        # Report #1: Single-VLM pass (also test response_format 400 fallback!)
        self.fake_llm.reject_response_format_once = True
        st, job1 = self.request("POST", f"/api/library/{bm['id']}/reports", {
            "provider_id": p_vis["id"], "report_language": "zh",
        })
        self.assertEqual(st, 202)
        done1 = self._wait_job(job1["task"]["id"])
        self.assertEqual(done1["status"], "completed")
        self.assertEqual(done1["pipeline_mode"], "single_vlm")
        r1_id = done1["report_id"]

        st, r1_data = self.request("GET", f"/api/reports/{r1_id}")
        self.assertEqual(st, 200)
        r1 = r1_data["report"]
        self.assertEqual(r1["model"], "deepseek-flash")
        self.assertEqual(r1["pipeline_mode"], "single_vlm")
        self.assertTrue(r1["ai_generated"])
        self.assertEqual(r1["facts"]["pacing"]["shot_count"], 2)
        # Chapter 2 clamped to 6.0s and hallucinated frame 999999 replaced with real frame!
        ch2 = r1["chapters"][1]
        self.assertEqual(ch2["end_seconds"], 6.0)
        self.assertNotIn(999999, ch2["keyframe_ids"])
        self.assertEqual(len(ch2["keyframes"]), 1)
        self.assertTrue(ch2["keyframes"][0]["available"])
        self.assertTrue(ch2["keyframes"][0]["url"].startswith(f"/api/library/{bm['id']}/keyframes/"))
        # API secret must never appear in persisted report
        self.assertNotIn("sk-vision-secret-1111", json.dumps(r1))

        # Bookmark now honestly shows report_available=True and report_count=1
        bm_now = self.request("GET", f"/api/library/{bm['id']}")[1]["item"]
        self.assertTrue(bm_now["report_available"])
        self.assertEqual(bm_now["report_count"], 1)

        # Report #2: Two-stage relay (Vision Eye deepseek-flash -> Reasoning Brain deepseek-v4-pro)
        reqs_before_r2 = len(self.fake_llm.requests)
        st, job2 = self.request("POST", f"/api/library/{bm['id']}/reports", {
            "provider_id": p_pro["id"],
            "vision_provider_id": p_vis["id"],
            "prompt_focus": "重点拆解布光与切点节奏",
            "report_language": "zh",
        })
        self.assertEqual(st, 202)
        done2 = self._wait_job(job2["task"]["id"])
        self.assertEqual(done2["status"], "completed")
        self.assertEqual(done2["pipeline_mode"], "two_stage")
        r2_id = done2["report_id"]
        self.assertNotEqual(r2_id, r1_id)
        # Exactly 2 outbound calls: Stage 1 (with images) + Stage 2 (text-only to deepseek-v4-pro)
        stage_reqs = self.fake_llm.requests[reqs_before_r2:]
        self.assertEqual(len(stage_reqs), 2)
        self.assertEqual(stage_reqs[0]["payload"]["model"], "deepseek-flash")
        self.assertEqual(stage_reqs[1]["payload"]["model"], "deepseek-v4-pro")
        self.assertIsInstance(stage_reqs[1]["payload"]["messages"][-1]["content"], str)  # text-only to pro!

        r2 = self.request("GET", f"/api/reports/{r2_id}")[1]["report"]
        self.assertFalse(r2["facts"]["vision_cache_reused"])
        self.assertEqual(r2["vision_model"], "deepseek-flash")
        self.assertEqual(r2["prompt_focus"], "重点拆解布光与切点节奏")

        # Report #3: Re-analyze with deepseek-v4-pro -> MUST REUSE cached vision observations (only 1 outbound call!)
        reqs_before_r3 = len(self.fake_llm.requests)
        st, job3 = self.request("POST", f"/api/library/{bm['id']}/reports", {
            "provider_id": p_pro["id"],
            "vision_provider_id": p_vis["id"],
            "prompt_focus": "重点拆解商业卖点转化",
            "report_language": "en",
        })
        self.assertEqual(st, 202)
        done3 = self._wait_job(job3["task"]["id"])
        self.assertEqual(done3["status"], "completed")
        self.assertEqual(len(self.fake_llm.requests) - reqs_before_r3, 1)  # Vision pass skipped via cache!
        r3 = self.request("GET", f"/api/reports/{done3['report_id']}")[1]["report"]
        self.assertTrue(r3["facts"]["vision_cache_reused"])
        self.assertEqual(r3["facts"]["report_language"], "en")
        self.assertIn("Figure 1", r3["chapters"][0]["body"])
        self.assertIn("中景，主体居中偏右", self.fake_llm.requests[-1]["payload"]["messages"][-1]["content"])

        # All 3 reports coexist for the same bookmark; search and single deletion work cleanly
        bm_reports = self.request("GET", f"/api/library/{bm['id']}/reports")[1]["reports"]
        self.assertEqual(len(bm_reports), 3)
        search_pro = self.request("GET", "/api/reports?q=deepseek-v4-pro")[1]["reports"]
        self.assertEqual(len(search_pro), 2)

        self.assertEqual(self.request("DELETE", f"/api/reports/{r1_id}")[0], 200)
        self.assertEqual(len(self.request("GET", f"/api/library/{bm['id']}/reports")[1]["reports"]), 2)
        self.assertEqual(self.request("GET", f"/api/library/{bm['id']}")[1]["item"]["report_count"], 2)

        # Pure visual video (no transcript) with only non-vision model fails honestly with vision_required
        self.assertEqual(self.request("DELETE", f"/api/ai-providers/{p_vis['id']}")[0], 200)
        bm_silent = self._seed_bookmark_with_m2_and_m3("https://vimeo.com/98765432", with_transcript=False)
        st, job_fail = self.request("POST", f"/api/library/{bm_silent['id']}/reports", {"provider_id": p_pro["id"]})
        self.assertEqual(st, 202)
        failed = self._wait_job(job_fail["task"]["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error_code"], "vision_required")

    def test_live_models_single_key_relay_templates_and_overrides(self):
        # Configure ONE provider (single DeepSeek key)
        st, p_resp = self.request("POST", "/api/ai-providers", {
            "name": "DeepSeek Single Key",
            "base_url": self.fake_llm.base_url,
            "model": "deepseek-flash",
            "api_key": "sk-single-key-5555",
            "supports_vision": True,
        })
        self.assertEqual(st, 201)
        provider = p_resp["provider"]

        # Live GET /api/ai-providers/{id}/models fetches & annotates models, filtering embeddings
        st_m, models_doc = self.request("GET", f"/api/ai-providers/{provider['id']}/models")
        self.assertEqual(st_m, 200, models_doc)
        self.assertEqual(models_doc["source"], "live")
        ids = [m["id"] for m in models_doc["models"]]
        self.assertIn("deepseek-flash", ids)
        self.assertIn("deepseek-v4-pro", ids)
        self.assertIn("deepseek-reasoner", ids)
        self.assertNotIn("text-embedding-3-small", ids)
        pro_meta = next(m for m in models_doc["models"] if m["id"] == "deepseek-v4-pro")
        self.assertIs(pro_meta["supports_vision"], False)
        self.assertTrue(pro_meta["supports_thinking"])

        bm = self._seed_bookmark_with_m2_and_m3("https://www.youtube.com/watch?v=tut00000001", with_transcript=True)

        # Single-key two-stage relay: override model=deepseek-v4-pro + vision_model=deepseek-flash + template=tutorial
        before = len(self.fake_llm.requests)
        st, job = self.request("POST", f"/api/library/{bm['id']}/reports", {
            "provider_id": provider["id"],
            "model": "deepseek-v4-pro",
            "vision_model": "deepseek-flash",
            "report_language": "zh",
            "template": "tutorial",
            "thinking_enabled": True,
            "temperature": 0.4,
            "max_tokens": 4096,
        })
        self.assertEqual(st, 202, job)
        done = self._wait_job(job["task"]["id"])
        self.assertEqual(done["status"], "completed", done)
        self.assertEqual(done["pipeline_mode"], "two_stage")
        calls = [r for r in self.fake_llm.requests[before:] if r.get("method") != "GET"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["payload"]["model"], "deepseek-flash")
        self.assertEqual(calls[1]["payload"]["model"], "deepseek-v4-pro")
        self.assertEqual(calls[1]["payload"]["max_tokens"], 4096)

        rep = self.request("GET", f"/api/reports/{done['report_id']}")[1]["report"]
        self.assertEqual(rep["template"], "tutorial")
        self.assertEqual(rep["vision_model"], "deepseek-flash")
        self.assertIsNotNone(rep["highlights"])
        self.assertEqual(rep["section_labels"]["observation"], "操作步骤、节点与关键参数")
        self.assertEqual(rep["facts"]["model_options"]["thinking_enabled"], True)

        # Interview template with explicit text_only mode sends 0 images while grounding M2 keyframes
        before_iv = len(self.fake_llm.requests)
        st2, job2 = self.request("POST", f"/api/library/{bm['id']}/reports", {
            "provider_id": provider["id"],
            "model": "deepseek-chat",
            "vision_mode": "text_only",
            "report_language": "zh",
            "template": "interview",
            "thinking_enabled": False,
            "temperature": 0.25,
        })
        self.assertEqual(st2, 202, job2)
        done2 = self._wait_job(job2["task"]["id"])
        self.assertEqual(done2["status"], "completed", done2)
        self.assertEqual(done2["pipeline_mode"], "text_only")
        iv_calls = [r for r in self.fake_llm.requests[before_iv:] if r.get("method") != "GET"]
        self.assertEqual(len(iv_calls), 1)
        self.assertIsInstance(iv_calls[0]["payload"]["messages"][-1]["content"], str)
        self.assertEqual(iv_calls[0]["payload"]["temperature"], 0.25)
        rep2 = self.request("GET", f"/api/reports/{done2['report_id']}")[1]["report"]
        self.assertEqual(rep2["template"], "interview")
        self.assertEqual(rep2["section_labels"]["observation"], "核心观点、原话与关键数据")
        self.assertGreaterEqual(len(rep2["chapters"][0]["keyframes"]), 1)

    def test_m52_model_filtering_draft_endpoint_deep_research_body_and_truncation(self):
        # 1. Normalization and Gemini 3/4 capability detection
        self.assertEqual(normalize_model_id("models/gemini-4-neon"), "gemini-4-neon")
        self.assertEqual(normalize_model_id("gemini-3.8-flash"), "gemini-3.8-flash")
        caps_g4 = guess_model_capabilities("models/gemini-4-neon")
        self.assertTrue(caps_g4["supports_vision"])
        self.assertTrue(caps_g4["supports_thinking"])

        # 2. Draft POST /api/ai-providers/models strips models/, ranks newest flagships, marks legacy non-recommended
        self.fake_llm.models_override = [
            {"id": "models/gemini-1.5-pro-001", "owned_by": "google"},
            {"id": "models/gemini-2.0-flash-lite-preview-02-05", "owned_by": "google"},
            {"id": "models/gemini-3.8-flash", "owned_by": "google"},
            {"id": "models/gemini-4-neon", "owned_by": "google"},
            {"id": "models/gemini-2.5-flash", "owned_by": "google"},
            {"id": "models/imagen-3.0-generate-002", "owned_by": "google"},
            {"id": "models/text-embedding-004", "owned_by": "google"},
        ]
        try:
            st_draft, draft_doc = self.request("POST", "/api/ai-providers/models", {
                "base_url": self.fake_llm.base_url,
                "api_key": "AQ.test-key-1234",
                "model": "gemini-3.8-flash",
                "supports_vision": True,
            })
            self.assertEqual(st_draft, 200, draft_doc)
            self.assertEqual(draft_doc["source"], "live")
            by_id = {m["id"]: m for m in draft_doc["models"]}
            self.assertIn("gemini-4-neon", by_id)
            self.assertIn("gemini-3.8-flash", by_id)
            self.assertNotIn("models/gemini-4-neon", by_id)
            self.assertNotIn("imagen-3.0-generate-002", by_id)
            self.assertNotIn("text-embedding-004", by_id)
            self.assertTrue(by_id["gemini-4-neon"]["recommended"])
            self.assertTrue(by_id["gemini-3.8-flash"]["recommended"])
            self.assertFalse(by_id["gemini-1.5-pro-001"]["recommended"])
            self.assertFalse(by_id["gemini-2.0-flash-lite-preview-02-05"]["recommended"])
            # Newest flagship should rank ahead of older models
            order = [m["id"] for m in draft_doc["models"]]
            self.assertLess(order.index("gemini-4-neon"), order.index("gemini-1.5-pro-001"))
        finally:
            self.fake_llm.models_override = None

        # 3. Upstream 404 detail passthrough on test connectivity
        st_p, p_resp = self.request("POST", "/api/ai-providers", {
            "name": "Gemini Test",
            "base_url": self.fake_llm.base_url,
            "model": "models/gemini-4-neon",
            "api_key": "AQ.test-key-9999",
            "supports_vision": True,
            "thinking_enabled": True,
        })
        self.assertEqual(st_p, 201, p_resp)
        provider = p_resp["provider"]
        self.fake_llm.force_status = 404
        try:
            st_err, err_doc = self.request("POST", f"/api/ai-providers/{provider['id']}/test", {})
            self.assertEqual(st_err, 404)
            self.assertIn("Forced test failure", err_doc["error"]["message"])
        finally:
            self.fake_llm.force_status = None

        # 4. Deep Research Markdown body + human-readable context + figure_number + thinking auto 16384 budget
        bm = self._seed_bookmark_with_m2_and_m3("https://www.youtube.com/watch?v=m52body0001", with_transcript=True)
        self.fake_llm.return_body_prose = True
        before = len(self.fake_llm.requests)
        try:
            st_j, job = self.request("POST", f"/api/library/{bm['id']}/reports", {
                "report_language": "zh",
                "provider_id": provider["id"],
                "thinking_enabled": True,
            })
            self.assertEqual(st_j, 202, job)
            done = self._wait_job(job["task"]["id"])
            self.assertEqual(done["status"], "completed", done)
        finally:
            self.fake_llm.return_body_prose = False

        calls = [r for r in self.fake_llm.requests[before:] if r.get("method") != "GET"]
        self.assertEqual(len(calls), 1)
        # Thinking model auto-defaults max_tokens to 32768!
        self.assertEqual(calls[0]["payload"]["max_tokens"], 32768)
        # Context uses human-readable mm:ss and 图 1 labels, NOT Shot #1 or t=1.5s
        user_content = calls[0]["payload"]["messages"][-1]["content"]
        joined_text = "\n".join(b["text"] for b in user_content if isinstance(b, dict) and b.get("type") == "text")
        self.assertIn("图 1", joined_text)
        self.assertIn("00:02", joined_text)
        self.assertNotIn("Shot #1", joined_text)
        self.assertNotIn("t=1.5s", joined_text)

        rep = self.request("GET", f"/api/reports/{done['report_id']}")[1]["report"]
        self.assertEqual(rep["model"], "gemini-4-neon")
        self.assertIn("**冷暖克制对比**", rep["chapters"][0]["body"])
        self.assertEqual(rep["chapters"][0]["keyframes"][0]["figure_number"], 1)
        self.assertEqual(rep["chapters"][1]["keyframes"][0]["figure_number"], 2)

        # 5. Truncation finish_reason == "length" surfaces explicit output_truncated error
        self.fake_llm.force_finish_reason = "length"
        try:
            st_t, job_t = self.request("POST", f"/api/library/{bm['id']}/reports", {
                "provider_id": provider["id"],
                "max_tokens": 8192,
            })
            self.assertEqual(st_t, 202)
            failed = self._wait_job(job_t["task"]["id"])
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["error_code"], "output_truncated")
            self.assertIn("8192", failed["message"])
        finally:
            self.fake_llm.force_finish_reason = None

    def test_m53_openai_gpt6_gemini4_connectivity_and_prompt_bolding_guard(self):
        from unittest.mock import patch
        from frametrace.ai_providers import (
            ProviderCallError,
            _classify_model_for_menu,
            chat_completion,
            guess_model_capabilities,
            test_provider_connection,
        )
        from frametrace.analyze import SYSTEM_REPORT_PROMPT

        # 1. GPT-6 capability & menu flagship ranking
        caps_gpt6 = guess_model_capabilities("gpt-6.2-sol", "https://api.openai.com/v1")
        self.assertTrue(caps_gpt6["supports_vision"])
        self.assertTrue(caps_gpt6["supports_thinking"])
        rec_gpt6, rank_gpt6 = _classify_model_for_menu("gpt-6.2-sol")
        _, rank_gpt4o = _classify_model_for_menu("gpt-4o")
        self.assertTrue(rec_gpt6)
        self.assertLess(rank_gpt6, rank_gpt4o)

        # 2. test_provider_connection for OpenAI GPT-6 sends max_completion_tokens (>= 256) and omits temperature
        st_p, p_resp = self.request("POST", "/api/ai-providers", {
            "name": "OpenAI GPT-6 Test",
            "base_url": self.fake_llm.base_url,
            "model": "gpt-6.2-sol",
            "api_key": "sk-test-openai-62",
            "supports_vision": True,
            "thinking_enabled": True,
        })
        self.assertEqual(st_p, 201, p_resp)
        provider = p_resp["provider"]
        before = len(self.fake_llm.requests)
        st_conn, conn_doc = self.request("POST", f"/api/ai-providers/{provider['id']}/test", {})
        self.assertEqual(st_conn, 200, conn_doc)
        self.assertEqual(conn_doc["reply"], "OK")
        ping_calls = [r for r in self.fake_llm.requests[before:] if r.get("method") != "GET"]
        self.assertEqual(len(ping_calls), 1)
        ping_payload = ping_calls[0]["payload"]
        self.assertIn("max_completion_tokens", ping_payload)
        self.assertNotIn("max_tokens", ping_payload)
        self.assertGreaterEqual(ping_payload["max_completion_tokens"], 256)
        self.assertNotIn("temperature", ping_payload)

        # 3. 400 fallback auto-swaps max_tokens -> max_completion_tokens and drops rejected temperature
        seen_payloads: list[dict] = []

        def fake_send(endpoint, api_key, payload, *, timeout):
            seen_payloads.append(dict(payload))
            if "max_tokens" in payload:
                raise ProviderCallError("Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.", "http_error", status=400)
            if "temperature" in payload:
                raise ProviderCallError("Unsupported value: 'temperature' does not support 0.2.", "http_error", status=400)
            return {"model": payload["model"], "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}], "usage": {}}

        with patch("frametrace.ai_providers._send_completion_request", side_effect=fake_send):
            res = chat_completion(
                {"base_url": "https://api.openai.com/v1", "api_key": "sk-123", "model": "custom-future-model", "thinking_enabled": False},
                [{"role": "user", "content": "Reply with exactly: OK"}],
                temperature=0.2,
                max_tokens=512,
            )
        self.assertEqual(res["content"], "OK")
        self.assertEqual(len(seen_payloads), 3)
        self.assertIn("max_tokens", seen_payloads[0])
        self.assertIn("max_completion_tokens", seen_payloads[1])
        self.assertIn("temperature", seen_payloads[1])
        self.assertIn("max_completion_tokens", seen_payloads[2])
        self.assertNotIn("temperature", seen_payloads[2])

        # 4. Prompt bolding discipline forbids bolding full sentences/paragraphs & gentle style guidance
        self.assertIn("2–12 字", SYSTEM_REPORT_PROMPT)
        self.assertIn("严禁加粗整句", SYSTEM_REPORT_PROMPT)
        self.assertIn("不是……而是……", SYSTEM_REPORT_PROMPT)

    def test_m531_two_stage_vision_batching_and_64_frame_limit(self):
        from frametrace.ai_providers import MAX_ALLOWED_FRAMES
        from frametrace.analyze import VISION_BATCH_MAX_TOKENS, VISION_BATCH_SIZE, run_bookmark_analysis

        self.assertEqual(MAX_ALLOWED_FRAMES, 64)
        self.assertEqual(VISION_BATCH_SIZE, 12)
        self.assertEqual(VISION_BATCH_MAX_TOKENS, 8192)

        # Seed a bookmark with 15 keyframes (> VISION_BATCH_SIZE=12) to verify multi-batch Stage 1 vision calls
        bm, _ = self.server.store.save(video(url="https://www.youtube.com/watch?v=batch150001", title="Opus Batch Test"))
        task_id = "b" * 32
        dl_dir = self.root / "downloads" / task_id
        dl_dir.mkdir(parents=True, exist_ok=True)
        (dl_dir / "batch.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        self.server.store.record_download(bm["url"], task_id, [f"{task_id}/batch.mp4"])
        run_id = "b" * 32
        run_dir = self.root / "analysis" / f"bookmark-{bm['id']}" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        shots = []
        jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 16 + b"\xff\xd9"
        for idx in range(1, 16):
            fn = f"kf_{idx:03d}.jpg"
            (run_dir / fn).write_bytes(jpg_bytes)
            shots.append({
                "shot_index": idx,
                "start_seconds": float((idx - 1) * 5),
                "end_seconds": float(idx * 5),
                "duration_seconds": 5.0,
                "keyframes": [{
                    "frame_index": 1,
                    "timestamp_seconds": float((idx - 1) * 5 + 2.5),
                    "filename": fn,
                    "relpath": f"bookmark-{bm['id']}/{run_id}/{fn}",
                    "width": 1280,
                    "height": 720,
                    "bytes": len(jpg_bytes),
                }],
            })
        self.server.store.save_preprocess(bm["id"], {
            "run_id": run_id,
            "download_task_id": task_id,
            "media_relpath": f"{task_id}/batch.mp4",
            "media_sha256": compute_media_sha256(dl_dir / "batch.mp4"),
            "duration_seconds": 75.0,
            "width": 1280,
            "height": 720,
            "fps": 30.0,
            "video_codec": "h264",
            "audio_codec": "aac",
            "has_audio": True,
            "detector": "pyscenedetect",
            "detector_config": {"max_keyframe_interval": 5.0},
            "shots": shots,
        })
        st_p, p_resp = self.request("POST", "/api/ai-providers", {
            "name": "DeepSeek Batch Test",
            "base_url": self.fake_llm.base_url,
            "model": "deepseek-v4-pro",
            "api_key": "sk-batch-test-1234",
            "supports_vision": False,
            "thinking_enabled": True,
        })
        self.assertEqual(st_p, 201, p_resp)
        provider = p_resp["provider"]

        before = len(self.fake_llm.requests)
        report = run_bookmark_analysis(
            bm["id"],
            self.server.store,
            self.server.ai_providers,
            provider_id=provider["id"],
            vision_model="deepseek-flash",
            vision_mode="two_stage",
            max_frames=64,
            ignore_transcript=True,
        )
        calls = [r for r in self.fake_llm.requests[before:] if r.get("method") != "GET"]
        # 15 frames / 12 per batch -> 2 vision calls + 1 synthesis call = 3 total calls!
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0]["payload"]["model"], "deepseek-flash")
        self.assertEqual(calls[1]["payload"]["model"], "deepseek-flash")
        self.assertEqual(calls[0]["payload"]["max_tokens"], VISION_BATCH_MAX_TOKENS)
        self.assertEqual(calls[1]["payload"]["max_tokens"], VISION_BATCH_MAX_TOKENS)
        # Batch 2 preserves global figure numbering starting at 图 13
        batch2_text = " ".join(b["text"] for b in calls[1]["payload"]["messages"][-1]["content"] if b.get("type") == "text")
        self.assertIn("图 13", batch2_text)
        self.assertEqual(calls[2]["payload"]["model"], "deepseek-v4-pro")
        self.assertIn("无旁白 / 纯视觉模式", calls[2]["payload"]["messages"][-1]["content"])
        self.assertEqual(report["facts"]["transcript_status"], "skipped_by_user")

    def test_reasoning_accounting_follows_provider_fields_only(self):
        from frametrace.ai_providers import _extract_usage, _extract_gemini_usage, _openai_responses_usage
        from frametrace.analyze import _merge_usage

        chat = _extract_usage({"completion_tokens": 60, "completion_tokens_details": {"reasoning_tokens": 30}, "total_tokens": 100})
        responses = _openai_responses_usage({"output_tokens": 60, "output_tokens_details": {"reasoning_tokens": 30}, "total_tokens": 100})
        gemini = _extract_gemini_usage({"candidatesTokenCount": 30, "thoughtsTokenCount": 30, "totalTokenCount": 100})
        self.assertIs(chat["reasoning_in_output"], True)
        self.assertIs(responses["reasoning_in_output"], True)
        self.assertIs(gemini["reasoning_in_output"], False)
        self.assertEqual(_merge_usage(chat, responses)["total_tokens"], 200)
        self.assertIs(_merge_usage(chat, responses)["reasoning_in_output"], True)
        self.assertNotIn("reasoning_in_output", _merge_usage(chat, gemini))
        raw = _extract_usage({"reasoning_tokens": 9, "completion_tokens": 20})
        self.assertNotIn("reasoning_in_output", raw)
        self.assertNotIn("reasoning_in_output", _merge_usage(raw, responses))
        self.assertNotIn("total_tokens", _merge_usage(raw, chat))

    def test_m532_minimax_universal_effort_sse_streaming_and_downgrade_chain(self):
        from unittest.mock import patch
        from frametrace.ai_providers import (
            PROVIDER_PRESETS,
            ProviderCallError,
            _classify_model_for_menu,
            _extract_usage,
            chat_completion,
            guess_model_capabilities,
        )
        from frametrace.analyze import XHIGH_DEFAULT_MAX_TOKENS, run_bookmark_analysis

        # 1. MiniMax preset, capability detection & menu flagship ranking
        self.assertIn("minimax", [p["preset_id"] for p in PROVIDER_PRESETS])
        caps_mm = guess_model_capabilities("MiniMax-M4", "https://api.minimax.cn/v1")
        self.assertTrue(caps_mm["supports_vision"])
        self.assertTrue(caps_mm["supports_thinking"])
        rec_mm, rank_mm = _classify_model_for_menu("MiniMax-M4")
        self.assertTrue(rec_mm)
        self.assertLessEqual(rank_mm, 20)

        # 2. A total may include other categories. Never infer reasoning from a gap.
        gem_usage = _extract_usage({"prompt_tokens": 37090, "completion_tokens": 4393, "total_tokens": 51117})
        self.assertNotIn("reasoning_tokens", gem_usage)
        self.assertEqual(gem_usage["total_tokens"], 51117)

        # 3. Universal reasoning_effort on non-OpenAI/non-Gemini host + 400 downgrade chain:
        #    xhigh -> high -> strip reasoning_effort + strip stream_options + strip stream + strip image detail
        seen_payloads: list[dict] = []

        def fake_send_chain(endpoint, api_key, payload, *, timeout, cancel_check=None):
            seen_payloads.append(json.loads(json.dumps(payload)))
            if payload.get("reasoning_effort") == "xhigh":
                raise ProviderCallError("Invalid reasoning_effort value 'xhigh'", "http_error", status=400)
            if payload.get("reasoning_effort") == "high":
                raise ProviderCallError("Unknown parameter: reasoning_effort", "http_error", status=400)
            if "stream_options" in payload:
                raise ProviderCallError("Unsupported parameter: stream_options", "http_error", status=400)
            if payload.get("stream"):
                raise ProviderCallError("Streaming is not supported on this endpoint", "http_error", status=400)
            msgs = payload.get("messages", [])
            has_detail = any(
                isinstance(b, dict) and b.get("type") == "image_url" and "detail" in b.get("image_url", {})
                for m in msgs if isinstance(m.get("content"), list) for b in m["content"]
            )
            if has_detail:
                raise ProviderCallError("Unsupported field image_url.detail", "http_error", status=400)
            return {
                "model": payload["model"],
                "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }

        with patch("frametrace.ai_providers._send_completion_request", side_effect=fake_send_chain):
            res = chat_completion(
                {"base_url": "https://api.minimax.cn/v1", "api_key": "sk-mm-123", "model": "MiniMax-M4", "thinking_enabled": True},
                [{"role": "user", "content": [
                    {"type": "text", "text": "check frame"},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA==", "detail": "high"}},
                ]}],
                reasoning_effort="xhigh",
                stream=True,
                max_tokens=4096,
            )
        self.assertEqual(res["content"], "OK")
        self.assertEqual(res["reasoning_effort"], "off")
        self.assertEqual(len(seen_payloads), 6)
        self.assertEqual(seen_payloads[0].get("reasoning_effort"), "xhigh")
        self.assertEqual(seen_payloads[1].get("reasoning_effort"), "high")
        self.assertNotIn("reasoning_effort", seen_payloads[2])
        self.assertNotIn("stream_options", seen_payloads[3])
        self.assertNotIn("stream", seen_payloads[4])
        self.assertNotIn("detail", seen_payloads[5]["messages"][0]["content"][1]["image_url"])

        # 4. reasoning_effort="off" must omit reasoning_effort completely (never send "none")
        off_payloads: list[dict] = []

        def fake_send_off(endpoint, api_key, payload, *, timeout, cancel_check=None):
            off_payloads.append(dict(payload))
            return {"model": payload["model"], "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}], "usage": {}}

        with patch("frametrace.ai_providers._send_completion_request", side_effect=fake_send_off):
            res_off = chat_completion(
                {"base_url": "https://api.minimax.cn/v1", "api_key": "sk-mm-123", "model": "MiniMax-M4", "thinking_enabled": False},
                [{"role": "user", "content": "hi"}],
                reasoning_effort="off",
                max_tokens=256,
            )
        self.assertEqual(res_off["reasoning_effort"], "off")
        self.assertNotIn("reasoning_effort", off_payloads[0])

        # 5. Real TCP SSE text/event-stream E2E through run_bookmark_analysis + xhigh 24K lift + conditional detail=high
        from frametrace.ai_providers import STREAM_CHUNK_TIMEOUT
        from frametrace.analyze import SYSTEM_REPORT_PROMPT
        self.assertEqual(STREAM_CHUNK_TIMEOUT, 300.0)
        self.assertIn("虚构、科幻", SYSTEM_REPORT_PROMPT)

        bm, _ = self.server.store.save(video(url="https://www.youtube.com/watch?v=sse53200001", title="SSE Stream Test"))
        task_id = "d" * 32
        dl_dir = self.root / "downloads" / task_id
        dl_dir.mkdir(parents=True, exist_ok=True)
        (dl_dir / "sse.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        self.server.store.record_download(bm["url"], task_id, [f"{task_id}/sse.mp4"])
        run_id = "d" * 32
        run_dir = self.root / "analysis" / f"bookmark-{bm['id']}" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 16 + b"\xff\xd9"
        (run_dir / "kf_001.jpg").write_bytes(jpg_bytes)
        self.server.store.save_preprocess(bm["id"], {
            "run_id": run_id,
            "download_task_id": task_id,
            "media_relpath": f"{task_id}/sse.mp4",
            "media_sha256": compute_media_sha256(dl_dir / "sse.mp4"),
            "duration_seconds": 10.0,
            "width": 3840,
            "height": 2160,
            "fps": 30.0,
            "video_codec": "h264",
            "audio_codec": "aac",
            "has_audio": False,
            "detector": "pyscenedetect",
            "detector_config": {"max_keyframe_interval": 10.0, "max_width": 1280},
            "shots": [{
                "shot_index": 1,
                "start_seconds": 0.0,
                "end_seconds": 10.0,
                "duration_seconds": 10.0,
                "keyframes": [{
                    "frame_index": 1,
                    "timestamp_seconds": 5.0,
                    "filename": "kf_001.jpg",
                    "relpath": f"bookmark-{bm['id']}/{run_id}/kf_001.jpg",
                    "width": 1280,
                    "height": 720,
                    "bytes": len(jpg_bytes),
                }],
            }],
        })
        st_p, p_resp = self.request("POST", "/api/ai-providers", {
            "name": "MiniMax SSE Test",
            "base_url": self.fake_llm.base_url,
            "model": "MiniMax-M4",
            "api_key": "sk-minimax-sse-secret",
            "supports_vision": True,
            "thinking_enabled": True,
        })
        self.assertEqual(st_p, 201, p_resp)
        provider = p_resp["provider"]

        before = len(self.fake_llm.requests)
        self.fake_llm.stream_sse = True
        try:
            # 1280px standard frame with default high_detail=False omits detail="high" to save tokens
            report_std = run_bookmark_analysis(
                bm["id"],
                self.server.store,
                self.server.ai_providers,
                provider_id=provider["id"],
                reasoning_effort="high",
                ignore_transcript=True,
                high_detail=False,
            )
            # Explicit high_detail=True (used when 1920px HD mode selected) sends detail="high" + xhigh 24K budget
            report = run_bookmark_analysis(
                bm["id"],
                self.server.store,
                self.server.ai_providers,
                provider_id=provider["id"],
                reasoning_effort="xhigh",
                ignore_transcript=True,
                high_detail=True,
            )
            # 6. Mid-stream cancellation stops immediately during SSE streaming
            checks = {"n": 0}

            def cancel_after_first():
                checks["n"] += 1
                return checks["n"] >= 2

            with self.assertRaises(ProviderCallError) as ctx:
                chat_completion(
                    {"base_url": self.fake_llm.base_url, "api_key": "sk-minimax-sse-secret", "model": "MiniMax-M4", "thinking_enabled": True},
                    [{"role": "user", "content": "Stream test"}],
                    reasoning_effort="high",
                    stream=True,
                    cancel_check=cancel_after_first,
                )
            self.assertEqual(ctx.exception.code, "cancelled")
        finally:
            self.fake_llm.stream_sse = False

        calls = [r for r in self.fake_llm.requests[before:] if r.get("method") != "GET"]
        self.assertGreaterEqual(len(calls), 2)
        std_img_blocks = [b for b in calls[0]["payload"]["messages"][-1]["content"] if isinstance(b, dict) and b.get("type") == "image_url"]
        self.assertEqual(len(std_img_blocks), 1)
        self.assertNotIn("detail", std_img_blocks[0]["image_url"])
        self.assertEqual(report_std["facts"]["model_options"]["reasoning_effort"], "high")

        req_payload = calls[1]["payload"]
        self.assertTrue(req_payload.get("stream"))
        self.assertEqual(req_payload.get("stream_options"), {"include_usage": True})
        self.assertEqual(req_payload.get("reasoning_effort"), "xhigh")
        self.assertEqual(req_payload.get("max_tokens"), XHIGH_DEFAULT_MAX_TOKENS)
        img_blocks = [b for b in req_payload["messages"][-1]["content"] if isinstance(b, dict) and b.get("type") == "image_url"]
        self.assertEqual(len(img_blocks), 1)
        self.assertEqual(img_blocks[0]["image_url"].get("detail"), "high")

        self.assertEqual(report["usage"].get("reasoning_tokens"), 5180)
        self.assertEqual(report["facts"]["model_options"]["reasoning_effort"], "xhigh")

        # 7. Google Gemini list-wrapped 400 error body [{"error": {"message": ...}}] & opaque 400 progressive fallback
        from frametrace.ai_providers import _parse_api_error_message
        gemini_err_bytes = json.dumps([{
            "error": {"code": 400, "message": "Invalid reasoning_effort value 'xhigh'", "status": "INVALID_ARGUMENT"}
        }]).encode("utf-8")
        self.assertIn("xhigh", _parse_api_error_message(gemini_err_bytes))
        minimax_err_bytes = json.dumps({"base_resp": {"status_code": 2013, "status_msg": "invalid params"}}).encode("utf-8")
        self.assertEqual(_parse_api_error_message(minimax_err_bytes), "invalid params")

        opaque_seen: list[dict] = []

        def fake_opaque_400(endpoint, api_key, payload, *, timeout, cancel_check=None):
            opaque_seen.append(json.loads(json.dumps(payload)))
            if payload.get("reasoning_effort") == "xhigh":
                raise ProviderCallError("模型接口返回 HTTP 400。", "http_error", status=400)
            return {"model": payload["model"], "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}], "usage": {}}

        with patch("frametrace.ai_providers._send_completion_request", side_effect=fake_opaque_400):
            res_fb = chat_completion(
                {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "api_key": "AQ.test", "model": "gemini-4-carbon", "thinking_enabled": True},
                [{"role": "user", "content": "hi"}],
                reasoning_effort="xhigh",
                stream=True,
                max_tokens=1024,
            )
        self.assertEqual(res_fb["content"], "OK")
        self.assertEqual(res_fb["reasoning_effort"], "high")
        self.assertEqual(len(opaque_seen), 2)
        self.assertEqual(opaque_seen[0].get("reasoning_effort"), "xhigh")
        self.assertEqual(opaque_seen[1].get("reasoning_effort"), "high")

    def test_m55_metadata_injection_deepseek_web_search_and_native_gemini_video(self):
        from frametrace.analyze import run_bookmark_analysis

        # 1. Seed a digital-art installation promo bookmark WITH description_snippet, notes, and tags
        bm, _ = self.server.store.save(video(
            url="https://vimeo.com/987654321",
            source="vimeo",
            title="Resonant Field — Interactive Spatial Light Installation Promo 4K",
            author="Studio Pan",
            notes="重点看毫米波雷达触发延迟与粒子缓动衔接",
            tags=["互动装置", "TouchDesigner"],
        ))
        self.server.store.enrich(bm["id"], {
            "url": bm["url"],
            "title": bm["title"],
            "verified": True,
            "published_at": "2026-10-18",
            "description_snippet": "Commissioned for Ars 2026. Uses 4x 60GHz mmWave radars, TouchDesigner fluid solver, and 8-channel spatial audio.",
        })
        task_id = "e" * 32
        dl_dir = self.root / "downloads" / task_id
        dl_dir.mkdir(parents=True, exist_ok=True)
        mp4_path = dl_dir / "promo.mp4"
        mp4_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 512)
        self.server.store.record_download(bm["url"], task_id, [f"{task_id}/promo.mp4"])

        run_id = "e" * 32
        run_dir = self.root / "analysis" / f"bookmark-{bm['id']}" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 16 + b"\xff\xd9"
        (run_dir / "kf_001.jpg").write_bytes(jpg_bytes)
        self.server.store.save_preprocess(bm["id"], {
            "run_id": run_id,
            "download_task_id": task_id,
            "media_relpath": f"{task_id}/promo.mp4",
            "media_sha256": compute_media_sha256(mp4_path),
            "duration_seconds": 45.0,
            "width": 1280,
            "height": 720,
            "fps": 24.0,
            "video_codec": "h264",
            "audio_codec": "aac",
            "has_audio": True,
            "detector": "pyscenedetect",
            "detector_config": {"max_keyframe_interval": 10.0, "max_width": 1280},
            "shots": [{
                "shot_index": 1,
                "start_seconds": 0.0,
                "end_seconds": 45.0,
                "duration_seconds": 45.0,
                "keyframes": [{
                    "frame_index": 1,
                    "timestamp_seconds": 12.0,
                    "filename": "kf_001.jpg",
                    "relpath": f"bookmark-{bm['id']}/{run_id}/kf_001.jpg",
                    "width": 1280,
                    "height": 720,
                    "bytes": len(jpg_bytes),
                }],
            }],
        })

        # Create DeepSeek provider (provides free /v1/tools/search) & OpenAI provider (no native video)
        p_ds = self.request("POST", "/api/ai-providers", {
            "name": "DeepSeek Search Host",
            "base_url": self.fake_llm.base_url,
            "model": "deepseek-flash",
            "api_key": "sk-ds-search-m55",
            "supports_vision": True,
        })[1]["provider"]
        p_oa = self.request("POST", "/api/ai-providers", {
            "name": "OpenAI Keyframe Host",
            "base_url": self.fake_llm.base_url,
            "model": "gpt-6.2-astra",
            "api_key": "sk-oa-m55",
            "supports_vision": True,
            "thinking_enabled": True,
        })[1]["provider"]

        # 2. Verify metadata injection + DeepSeek /v1/tools/search filtering + graceful fallback when OpenAI asked for native_video
        self.fake_llm.search_results = [
            {
                "rerank_score": 2.6,
                "title": "Resonant Field Exhibition Catalogue — Studio Pan",
                "url": "https://example.org/resonant-field",
                "summary": "Official exhibition notes: 60GHz radar array drives real-time particle damping coupled to sub-bass impulses.",
            },
            {
                "rerank_score": 0.3,
                "title": "Irrelevant Low Score Page",
                "url": "https://spam.example.org/low",
                "summary": "Unrelated content that must be filtered out.",
            },
        ]
        before = len(self.fake_llm.requests)
        try:
            rep_fb = run_bookmark_analysis(
                bm["id"],
                self.server.store,
                self.server.ai_providers,
                provider_id=p_oa["id"],
                vision_mode="native_video",
                report_language="en",
                web_search=True,
                ignore_transcript=True,
            )
        finally:
            self.fake_llm.search_results = None

        post_calls = [r for r in self.fake_llm.requests[before:] if r.get("method") != "GET"]
        search_calls = [r for r in post_calls if r["path"].endswith("/tools/search")]
        chat_calls = [r for r in post_calls if r["path"].endswith("/chat/completions")]
        self.assertGreaterEqual(len(search_calls), 1)
        self.assertEqual(len(chat_calls), 1)

        user_blocks = chat_calls[0]["payload"]["messages"][-1]["content"]
        prompt_joined = "\n".join(b["text"] for b in user_blocks if isinstance(b, dict) and b.get("type") == "text")
        self.assertIn("Write every reader-facing field in English", chat_calls[0]["payload"]["messages"][0]["content"])
        self.assertIn("[Figure 1", prompt_joined)
        self.assertIn("60GHz mmWave radars", prompt_joined)
        self.assertIn("重点看毫米波雷达触发延迟与粒子缓动衔接", prompt_joined)
        self.assertIn("External references", prompt_joined)
        self.assertNotIn("联网检索外部参考", prompt_joined)
        self.assertIn("Resonant Field Exhibition Catalogue", prompt_joined)
        self.assertNotIn("Irrelevant Low Score Page", prompt_joined)

        self.assertFalse(rep_fb["facts"].get("native_video_used", False))
        self.assertTrue(any("不支持原生视频流直传" in w for w in rep_fb["facts"].get("warnings", [])))
        self.assertEqual(rep_fb["facts"].get("web_search_engine"), "deepseek_search")
        self.assertEqual(rep_fb["facts"]["web_sources"][0]["url"], "https://example.org/resonant-field")

        # 3. Verify true native Gemini Files API (resumable start -> PUT bytes -> poll PROCESSING->ACTIVE -> SSE thought+json -> DELETE)
        gem_events: list[dict] = []

        class _FakeGeminiNativeHandler(BaseHTTPRequestHandler):
            poll_count = 0

            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b"{}"
                gem_events.append({
                    "method": "POST",
                    "path": self.path,
                    "api_key": self.headers.get("x-goog-api-key", ""),
                    "proto": self.headers.get("X-Goog-Upload-Protocol", ""),
                    "body": json.loads(raw.decode("utf-8")),
                })
                if self.path == "/upload/v1beta/files":
                    host_port = self.server.server_address[1]
                    self.send_response(200)
                    self.send_header("X-Goog-Upload-URL", f"http://127.0.0.1:{host_port}/upload/v1beta/files/session-m55")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if ":streamGenerateContent" in self.path:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    report_doc = {
                        "template": "visual",
                        "title": "原生音视频实测：雷达触发缓动与重低音声画共振",
                        "category": "互动装置",
                        "abstract": "结合连续视频流与原声音轨，准确捕捉重低音瞬态与粒子弹性回弹曲线的耦合。",
                        "question": "空间互动装置 Promo 如何在无旁白条件下传达传感器触发因果？",
                        "highlights": {
                            "core_thesis": "以 **Sub-bass 声学脉冲** 同步锚定画面粒子爆发帧，清晰外化毫米波雷达交互延迟。",
                            "items": [{"label": "动态与声画", "content": "在 `00:12` 处呈现典型的指数减速缓动与音频留白。"}],
                        },
                        "suggested_tags": ["互动装置", "声画同步"],
                        "chapters": [{
                            "start_seconds": 0.0,
                            "end_seconds": 45.0,
                            "title": "声学脉冲与粒子阻尼",
                            "keyframe_ids": [rep_fb["chapters"][0]["keyframe_ids"][0]],
                            "summary": "连续帧流揭示了静态截图无法分辨的阻尼回弹。",
                            "body": "如 **图 1（00:12）** 所在段落所示，粒子群在重低音落点后经历快速扩散与阻尼收敛。",
                        }],
                    }
                    chunks = [
                        {"candidates": [{"content": {"parts": [{"text": "先核对音轨重音与粒子速度变化…", "thought": True}]}}]},
                        {"candidates": [{"content": {"parts": [{"text": json.dumps(report_doc, ensure_ascii=False)}]}, "finishReason": "STOP", "groundingMetadata": {"groundingChunks": [{"web": {"title": "Ars Archive", "uri": "https://ars.example.org/2026"}}]}}], "usageMetadata": {"promptTokenCount": 14200, "candidatesTokenCount": 680, "thoughtsTokenCount": 2340, "totalTokenCount": 17220}},
                    ]
                    for ch in chunks:
                        self.wfile.write(f"data: {json.dumps(ch, ensure_ascii=False)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    return
                self.send_response(404)
                self.end_headers()

            def do_PUT(self):
                length = int(self.headers.get("Content-Length", "0"))
                data = self.rfile.read(length)
                gem_events.append({"method": "PUT", "path": self.path, "size": len(data)})
                host_port = self.server.server_address[1]
                doc = {"file": {"name": "files/vid-m55", "uri": f"http://127.0.0.1:{host_port}/v1beta/files/vid-m55", "state": "PROCESSING"}}
                body = json.dumps(doc).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                _FakeGeminiNativeHandler.poll_count += 1
                gem_events.append({"method": "GET", "path": self.path})
                host_port = self.server.server_address[1]
                doc = {"file": {"name": "files/vid-m55", "uri": f"http://127.0.0.1:{host_port}/v1beta/files/vid-m55", "state": "ACTIVE"}}
                body = json.dumps(doc).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_DELETE(self):
                gem_events.append({"method": "DELETE", "path": self.path})
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        gem_httpd = ThreadingHTTPServer(("127.0.0.1", 0), _FakeGeminiNativeHandler)
        gem_port = gem_httpd.server_address[1]
        gem_thread = threading.Thread(target=gem_httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        gem_thread.start()
        try:
            p_gem = self.request("POST", "/api/ai-providers", {
                "name": "Gemini Native Video Test",
                "base_url": f"http://127.0.0.1:{gem_port}/v1beta/openai",
                "model": "models/gemini-4-carbon",
                "api_key": "AQ.gem-native-m55",
                "supports_vision": True,
                "thinking_enabled": True,
            })[1]["provider"]

            rep_nv = run_bookmark_analysis(
                bm["id"],
                self.server.store,
                self.server.ai_providers,
                provider_id=p_gem["id"],
                vision_mode="native_video",
                report_language="en",
                reasoning_effort="high",
                web_search=True,
                ignore_transcript=True,
            )
        finally:
            gem_httpd.shutdown()
            gem_httpd.server_close()
            gem_thread.join(timeout=3)

        methods = [e["method"] for e in gem_events]
        self.assertEqual(methods, ["POST", "PUT", "GET", "POST", "DELETE"])
        gen_call = [e for e in gem_events if e["method"] == "POST" and ":streamGenerateContent" in e["path"]][0]
        self.assertEqual(gen_call["api_key"], "AQ.gem-native-m55")
        self.assertNotIn("AQ.gem-native-m55", gen_call["path"])
        self.assertIn("Write every reader-facing field in English", gen_call["body"]["systemInstruction"]["parts"][0]["text"])
        parts_sent = gen_call["body"]["contents"][0]["parts"]
        self.assertIn("Figure 1", parts_sent[-1]["text"])
        self.assertEqual(parts_sent[0]["fileData"]["mimeType"], "video/mp4")
        self.assertEqual(parts_sent[0]["videoMetadata"]["fps"], 2.0)
        self.assertEqual(gen_call["body"]["generationConfig"]["thinkingConfig"], {"thinkingLevel": "HIGH", "includeThoughts": True})
        self.assertEqual(gen_call["body"]["tools"], [{"google_search": {}}])

        self.assertTrue(rep_nv["facts"].get("native_video_used"))
        self.assertEqual(rep_nv["facts"]["model_options"]["vision_mode"], "native_video")
        self.assertEqual(rep_nv["usage"]["reasoning_tokens"], 2340)
        self.assertEqual(rep_nv["facts"]["web_sources"][0]["url"], "https://ars.example.org/2026")
        proxy_root = self.root / ".frametrace-video-proxy"
        if proxy_root.exists():
            self.assertEqual(list(proxy_root.iterdir()), [])

    def test_openai_gpt63_responses_native_video_upload_stream_and_cleanup(self):
        from frametrace.ai_providers import is_openai_native_video_model, openai_responses_video_completion

        self.assertTrue(is_openai_native_video_model({"base_url": "https://api.openai.com/v1", "model": "gpt-6.3-astra", "supports_vision": True}))
        self.assertTrue(is_openai_native_video_model({"base_url": "https://api.openai.com/v1", "model": "gpt-7.0", "supports_vision": True}))
        self.assertFalse(is_openai_native_video_model({"base_url": "https://api.openai.com/v1", "model": "gpt-6.2-astra", "supports_vision": True}))
        self.assertFalse(is_openai_native_video_model({"base_url": "https://api.openai.com/v1", "model": "gpt-4o", "supports_vision": True}))
        self.assertFalse(is_openai_native_video_model({"base_url": "https://api.deepseek.com/v1", "model": "gpt-6.3-astra", "supports_vision": True}))

        events: list[dict] = []

        class _OpenAIRespHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if self.path == "/v1/files":
                    events.append({"method": "POST", "path": self.path, "has_purpose": b'name="purpose"\r\n\r\nuser_data' in raw})
                    out = json.dumps({"id": "file-astra-123", "object": "file"}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                elif self.path == "/v1/responses":
                    doc = json.loads(raw.decode("utf-8"))
                    events.append({"method": "POST", "path": self.path, "body": doc})
                    sse = (
                        'data: {"type":"response.output_text.delta","delta":"{\\"title\\":\\"Astra 原生流测试\\"}"}\n\n'
                        'data: {"type":"response.completed","response":{"model":"gpt-6.3-astra","status":"completed","usage":{"input_tokens":500,"output_tokens":120,"total_tokens":620,"output_tokens_details":{"reasoning_tokens":80}}}}\n\n'
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(sse)))
                    self.end_headers()
                    self.wfile.write(sse)

            def do_DELETE(self):
                events.append({"method": "DELETE", "path": self.path})
                out = json.dumps({"id": "file-astra-123", "deleted": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAIRespHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            proxy_mp4 = self.root / "astra-sample.mp4"
            proxy_mp4.write_bytes(b"mp4-fixture")
            provider = {
                "name": "OpenAI",
                "base_url": f"http://127.0.0.1:{httpd.server_port}/v1",
                "api_key": "sk-test-astra",
                "model": "gpt-6.3-astra",
                "supports_vision": True,
                "thinking_enabled": True,
            }
            res = openai_responses_video_completion(
                provider,
                system_prompt="你是影像研究者。",
                user_text="请分析视频动态与声音。",
                video_path=proxy_mp4,
                json_mode=True,
                reasoning_effort="high",
                max_tokens=16384,
                timeout=30.0,
            )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

        self.assertEqual([e["method"] for e in events], ["POST", "POST", "DELETE"])
        self.assertTrue(events[0]["has_purpose"])
        req_body = events[1]["body"]
        self.assertEqual(req_body["model"], "gpt-6.3-astra")
        self.assertEqual(req_body["tools"], [{"type": "video_read", "execution": "server"}])
        self.assertEqual(req_body["input"][0]["content"][0], {"type": "input_video_reference", "file_id": "file-astra-123", "execution": "server"})
        self.assertEqual(req_body["reasoning"], {"effort": "high"})
        self.assertEqual(events[2]["path"], "/v1/files/file-astra-123")
        self.assertIn("Astra 原生流测试", res["content"])
        self.assertEqual(res["usage"]["reasoning_tokens"], 80)

    def test_openrouter_user_catalog_metadata_ranking_and_video_gating(self):
        """OpenRouter uses /models/user with fallback, parses modalities/reasoning, ranks vendor/ slugs, and gates video_url."""
        from io import BytesIO
        from unittest.mock import patch
        from urllib.error import HTTPError
        from frametrace.ai_providers import (
            _classify_model_for_menu,
            _provider_extra_headers,
            guess_model_capabilities,
            list_provider_models,
            supports_openai_video_url,
        )

        # 1. Capability heuristics & vendor/ prefix flagship ranking
        caps_opus = guess_model_capabilities("anthropic/claude-opus-5.5", "https://openrouter.ai/api/v1")
        self.assertTrue(caps_opus["supports_vision"])
        self.assertTrue(caps_opus["supports_thinking"])
        rec_opus, rank_opus = _classify_model_for_menu("anthropic/claude-opus-5.5")
        rec_g4, rank_g4 = _classify_model_for_menu("google/gemini-4-carbon")
        rec_gpt6, rank_gpt6 = _classify_model_for_menu("openai/gpt-6.3-astra")
        rec_misc, rank_misc = _classify_model_for_menu("acme/random-chat-7b")
        self.assertTrue(rec_opus and rec_g4 and rec_gpt6)
        self.assertLess(rank_g4, rank_misc)
        self.assertLess(rank_opus, rank_misc)
        self.assertLess(rank_gpt6, rank_misc)

        # 2. Native video gating per model on OpenRouter (Gemini/Qwen-VL/GPT-6.3+ yes; Claude no).
        # v1.1.2: backend heuristic unified with CleanAnalyzeDialog.tsx (gpt-6.3+ allowed; HTTP 400 falls back in 1 step).
        self.assertFalse(supports_openai_video_url({
            "base_url": "https://openrouter.ai/api/v1",
            "model": "anthropic/claude-opus-5.5",
            "supports_vision": True,
        }))
        self.assertTrue(supports_openai_video_url({
            "base_url": "https://openrouter.ai/api/v1",
            "model": "openai/gpt-6.3-astra",
            "supports_vision": True,
        }))
        self.assertTrue(supports_openai_video_url({
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-4-carbon",
            "supports_vision": True,
        }))
        self.assertEqual(_provider_extra_headers("openrouter.ai").get("X-Title"), "FrameTrace")
        self.assertEqual(_provider_extra_headers("api.openai.com"), {})

        # 3. /models/user preferred with Guardrail-filtered catalog + architecture/supported_parameters parsing
        seen_urls: list[str] = []
        seen_headers: list[dict] = []
        catalog_doc = {
            "data": [
                {
                    "id": "anthropic/claude-opus-5.5",
                    "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
                    "supported_parameters": ["max_tokens", "reasoning", "temperature"],
                },
                {
                    "id": "google/gemini-4-carbon",
                    "architecture": {"input_modalities": ["text", "image", "video", "audio"], "output_modalities": ["text"]},
                    "supported_parameters": ["max_tokens", "reasoning", "response_format"],
                },
                {
                    "id": "meta-llama/llama-3.3-70b-instruct",
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                    "supported_parameters": ["max_tokens", "temperature"],
                },
                {
                    "id": "black-forest-labs/flux-pro",
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["image"]},
                    "supported_parameters": [],
                },
            ]
        }

        class _FakeResp:
            def __init__(self, payload: bytes):
                self._buf = BytesIO(payload)
            def read(self, n=-1):
                return self._buf.read(n)
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen_user(req, timeout=15.0, context=None):
            seen_urls.append(req.full_url)
            seen_headers.append(dict(req.header_items()))
            return _FakeResp(json.dumps(catalog_doc).encode("utf-8"))

        with patch("frametrace.ai_providers.urlopen", side_effect=fake_urlopen_user):
            res = list_provider_models({
                "id": "p_or",
                "name": "OpenRouter",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key": "sk-or-v1-test",
                "model": "anthropic/claude-opus-5.5",
                "supports_vision": True,
            })

        self.assertEqual(seen_urls, ["https://openrouter.ai/api/v1/models/user"])
        self.assertEqual(seen_headers[0].get("X-title"), "FrameTrace")
        by_id = {m["id"]: m for m in res["models"]}
        self.assertNotIn("black-forest-labs/flux-pro", by_id)
        self.assertTrue(by_id["anthropic/claude-opus-5.5"]["supports_vision"])
        self.assertFalse(by_id["anthropic/claude-opus-5.5"]["supports_video_input"])
        self.assertTrue(by_id["anthropic/claude-opus-5.5"]["supports_thinking"])
        self.assertTrue(by_id["google/gemini-4-carbon"]["supports_vision"])
        self.assertTrue(by_id["google/gemini-4-carbon"]["supports_video_input"])
        self.assertTrue(by_id["google/gemini-4-carbon"]["supports_thinking"])
        self.assertFalse(by_id["meta-llama/llama-3.3-70b-instruct"]["supports_vision"])
        self.assertFalse(by_id["meta-llama/llama-3.3-70b-instruct"]["supports_video_input"])
        self.assertFalse(by_id["meta-llama/llama-3.3-70b-instruct"]["supports_thinking"])

        # 4. Graceful fallback from /models/user (404) -> /models
        fallback_urls: list[str] = []

        def fake_urlopen_fallback(req, timeout=15.0, context=None):
            fallback_urls.append(req.full_url)
            if req.full_url.endswith("/models/user"):
                raise HTTPError(req.full_url, 404, "Not Found", {}, BytesIO(b'{"error":{"message":"not found"}}'))
            return _FakeResp(json.dumps({"data": [catalog_doc["data"][0]]}).encode("utf-8"))

        with patch("frametrace.ai_providers.urlopen", side_effect=fake_urlopen_fallback):
            res_fb = list_provider_models({
                "id": "p_or",
                "name": "OpenRouter",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key": "sk-or-v1-test",
                "model": "anthropic/claude-opus-5.5",
                "supports_vision": True,
            })
        self.assertEqual(fallback_urls, ["https://openrouter.ai/api/v1/models/user", "https://openrouter.ai/api/v1/models"])
        self.assertEqual(res_fb["source"], "live")
        self.assertEqual([m["id"] for m in res_fb["models"]], ["anthropic/claude-opus-5.5"])


if __name__ == "__main__":
    unittest.main()
