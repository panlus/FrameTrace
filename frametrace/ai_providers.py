"""Local multi-provider AI profile store and OpenAI-compatible Chat Completions client.

Secrets live only in data/ai_providers.json (gitignored) and are never returned raw by public
APIs, logged to console, or persisted inside analysis reports.
"""
from __future__ import annotations

import base64
import ctypes
from datetime import datetime, timezone
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPHandler, HTTPSHandler, Request, build_opener, urlopen
import uuid

from . import __version__

MAX_PROVIDERS = 32
MAX_FILE_BYTES = 128 * 1024
DEFAULT_MAX_FRAMES = 24
MAX_ALLOWED_FRAMES = 64
ALLOWED_REASONING_EFFORTS = ("off", "low", "medium", "high", "xhigh")
STREAM_CHUNK_TIMEOUT = 300.0

PROVIDER_PRESETS: tuple[dict, ...] = (
    {
        "preset_id": "deepseek-flash",
        "name": "DeepSeek Flash（视觉多模态）",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-flash",
        "supports_vision": True,
        "thinking_enabled": False,
        "max_frames": 24,
        "requires_api_key": True,
        "notes": "支持直接看关键帧（DeepSeek-V4.1-Flash，1M 上下文），可直接单模型直出图文报告。",
    },
    {
        "preset_id": "deepseek-v4-pro",
        "name": "DeepSeek V4 Pro（深度推理）",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-v4-pro",
        "supports_vision": False,
        "thinking_enabled": True,
        "max_frames": 24,
        "requires_api_key": True,
        "notes": "纯文本旗舰推理，可搭配 DeepSeek Flash 或本地 Ollama 作为视觉眼做双模型接力解读。",
    },
    {
        "preset_id": "gemini-openai",
        "name": "Google Gemini（OpenAI 兼容）",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-3.8-flash",
        "supports_vision": True,
        "thinking_enabled": False,
        "max_frames": 24,
        "requires_api_key": True,
        "notes": "使用 Google AI Studio API Key 通过官方 OpenAI 兼容入口调用，支持直接拉取当前账号下的最新模型。",
    },
    {
        "preset_id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o",
        "supports_vision": True,
        "thinking_enabled": False,
        "max_frames": 24,
        "requires_api_key": True,
        "notes": "标准 OpenAI Chat Completions 视觉接口。",
    },
    {
        "preset_id": "minimax",
        "name": "MiniMax",
        "base_url": "https://api.minimax.cn/v1",
        "model": "MiniMax-M4",
        "supports_vision": True,
        "thinking_enabled": True,
        "max_frames": 24,
        "requires_api_key": True,
        "notes": "MiniMax 官方 OpenAI 兼容多模态推理接口（MiniMax-M4 / M3.1-Flash）。",
    },
    {
        "preset_id": "dashscope-qwen-vl",
        "name": "阿里云百炼 Qwen-VL",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-vl-max",
        "supports_vision": True,
        "thinking_enabled": False,
        "max_frames": 24,
        "requires_api_key": True,
        "notes": "通义千问视觉大模型 OpenAI 兼容接口。",
    },
    {
        "preset_id": "openrouter",
        "name": "OpenRouter（多模型聚合）",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemini-3.8-flash",
        "supports_vision": True,
        "thinking_enabled": False,
        "max_frames": 24,
        "requires_api_key": True,
        "notes": "单一 Key 切换 Claude / Gemini / GPT / Qwen 等多款视觉与推理模型。",
    },
    {
        "preset_id": "ollama-local",
        "name": "本机 Ollama（RTX 4090 / 4060）",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5vl:7b",
        "supports_vision": True,
        "thinking_enabled": False,
        "max_frames": 16,
        "requires_api_key": False,
        "notes": "本机免 Key 离线推理，可单模型直出或作为零成本视觉眼配合云端推理模型。",
    },
)


class ProviderStoreError(Exception):
    """Local AI provider configuration file cannot safely be read or written."""


class ProviderCallError(Exception):
    """Outbound OpenAI-compatible API call failed."""

    def __init__(self, message: str, code: str = "provider_error", *, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.cleanup_warning = ""


_DPAPI_PREFIX = "dpapi:"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _get_dpapi_funcs():
    if os.name != "nt":
        return None
    try:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), ctypes.c_wchar_p,
            ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = ctypes.c_int
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = ctypes.c_int
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        return crypt32, kernel32
    except OSError:
        return None


_DPAPI_FUNCS = _get_dpapi_funcs()


def dpapi_available() -> bool:
    return _DPAPI_FUNCS is not None


def _dpapi_protect(secret: str) -> str:
    if not secret:
        return ""
    if _DPAPI_FUNCS is None:
        return secret
    crypt32, kernel32 = _DPAPI_FUNCS
    raw = secret.encode("utf-8")
    buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob), "FrameTrace-AI-Key", None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob),
    ):
        raise ProviderStoreError("Windows DPAPI 加密 API Key 失败，请检查本机用户凭证服务。")
    try:
        cipher = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)
    return _DPAPI_PREFIX + base64.b64encode(cipher).decode("ascii")


def _dpapi_unprotect(token: str) -> str:
    if not token:
        return ""
    if not token.startswith(_DPAPI_PREFIX):
        return token
    if _DPAPI_FUNCS is None:
        raise ProviderStoreError("当前系统不支持解密 Windows DPAPI 格式的 API Key。")
    crypt32, kernel32 = _DPAPI_FUNCS
    try:
        cipher = base64.b64decode(token[len(_DPAPI_PREFIX):].encode("ascii"), validate=True)
    except ValueError as exc:
        raise ProviderStoreError("加密的 API Key 数据已损坏，请检查 data/ai_providers.json。") from exc
    buf = ctypes.create_string_buffer(cipher, len(cipher))
    in_blob = _DATA_BLOB(len(cipher), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob),
    ):
        raise ProviderStoreError("无法解密本机 DPAPI 保存的 API Key（可能在不同 Windows 账户或主机下打开）。")
    try:
        plain = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProviderStoreError("解密后的 API Key 编码无效。") from exc


def normalize_model_id(model_id: str) -> str:
    """Strip vendor resource prefixes like Google's leading `models/` cleanly."""
    cleaned = (model_id or "").strip()
    if cleaned.lower().startswith("models/") and len(cleaned) > 7:
        return cleaned[7:]
    return cleaned


_CLAUDE_VISION_RE = re.compile(r"claude-(?:(?:opus|sonnet|haiku)-)?(?:3|4|5|6)(?:$|[.-])")
_CLAUDE_THINKING_RE = re.compile(r"claude-(?:3\.7|(?:(?:opus|sonnet|haiku)-)?(?:4|5|6)(?:$|[.-]))")
_LIVE_VIDEO_MODALITY_LOCK = threading.Lock()
_LIVE_VIDEO_MODALITY_CACHE: dict[tuple[str, str], tuple[bool, bool]] = {}


def live_modalities(provider: dict) -> tuple[bool, bool] | None:
    host = (urlsplit(provider.get("base_url", "")).hostname or "").lower()
    if _is_openrouter_host(host):
        with _LIVE_VIDEO_MODALITY_LOCK:
            return _LIVE_VIDEO_MODALITY_CACHE.get((host, normalize_model_id(provider.get("model", "")).lower()))
    return None


def _is_openrouter_host(host: str) -> bool:
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def _provider_extra_headers(host: str) -> dict[str, str]:
    if _is_openrouter_host(host):
        return {
            "HTTP-Referer": "https://frametrace.local",
            "X-Title": "FrameTrace",
        }
    return {}


def guess_model_capabilities(model_id: str, base_url: str = "") -> dict:
    """Best-effort capability hints for model IDs fetched dynamically from /v1/models."""
    mid = normalize_model_id(model_id).lower()
    bare = mid.rsplit("/", 1)[-1] if "/" in mid else mid
    core = bare.split(":", 1)[0]
    host = (urlsplit(base_url).hostname or "").lower() if base_url else ""

    vision: bool | None = None
    if any(k in core for k in ("deepseek-v4-pro", "deepseek-reasoner", "deepseek-chat", "deepseek-r1", "deepseek-coder")):
        vision = False
    elif "deepseek-flash" in core or "deepseek-vl" in core:
        vision = True
    elif _CLAUDE_VISION_RE.search(core) or any(k in core for k in (
        "gpt-4o", "gpt-4.1", "gpt-5", "gpt-6", "gpt-7", "gemini-4", "gemini-3", "gemini-2", "gemini-1.5",
        "minimax-m4", "minimax-m3", "qwen-vl", "qwen2.5vl", "qwen2.5-vl", "qwen3-vl",
        "pixtral", "llava", "glm-4v", "internvl", "minicpm-v", "vision", "-vl",
    )):
        vision = True
    elif any(k in core for k in ("o1-mini", "o3-mini", "gpt-3.5", "qwq-")):
        vision = False

    thinking = bool(_CLAUDE_THINKING_RE.search(core)) or any(k in core for k in (
        "deepseek-v4", "deepseek-flash", "deepseek-reasoner", "deepseek-r1", "deepseek-chat",
        "gpt-5", "gpt-6", "gpt-7", "o1", "o3", "o4", "gemini-4", "gemini-3", "gemini-2.5",
        "minimax-m4", "minimax-m3", "qwq", "qwen3", "thinking", "reason",
    ))

    # Default vision eye suggestion on the same host when a text-only model is chosen
    suggested_vision_model = ""
    if vision is False and host == "api.deepseek.com":
        suggested_vision_model = "deepseek-flash"
    return {
        "supports_vision": vision,
        "supports_thinking": thinking,
        "suggested_vision_model": suggested_vision_model,
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def mask_api_key(secret: str) -> str:
    if not isinstance(secret, str) or not secret:
        return ""
    if len(secret) <= 8:
        return "***"
    return f"{secret[:3]}***{secret[-4:]}"


def is_loopback_base_url(base_url: str) -> bool:
    parts = urlsplit(base_url)
    return parts.scheme == "http" and (parts.hostname or "").lower() in ("127.0.0.1", "localhost")


def validate_base_url(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Base URL 必须是文本。")
    raw = value.strip()
    if not raw or len(raw) > 500 or any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in raw):
        raise ValueError("Base URL 格式无效或包含非法字符。")
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Base URL 不得包含账号密码、查询参数或片段。")
    host = (parts.hostname or "").lower()
    if not host:
        raise ValueError("Base URL 缺少有效主机名。")
    if scheme == "http":
        if host not in ("127.0.0.1", "localhost") or parts.port is None or not 1 <= parts.port <= 65535:
            raise ValueError("明文 http:// 仅允许用于带端口的本机回环服务（如 http://127.0.0.1:11434/v1）；远程服务请使用 https://。")
    elif scheme == "https":
        if host == "localhost" or host.endswith(".local"):
            raise ValueError("远程 https Base URL 不得指向本机保留域名。")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host or not re.fullmatch(r"[a-z0-9.-]{1,253}", host):
                raise ValueError("Base URL 主机名无效。")
        else:
            if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified or ip.is_link_local:
                raise ValueError("Base URL 不得指向内网或保留 IP 地址。")
    else:
        raise ValueError("Base URL 仅支持 https://（远程）或 http://127.0.0.1:<端口>（本机服务）。")
    path = parts.path.rstrip("/")
    if ".." in path.split("/"):
        raise ValueError("Base URL 路径无效。")
    netloc = f"{host}:{parts.port}" if parts.port else host
    return urlunsplit((scheme, netloc, path, "", ""))


def _validate_short_text(value: object, field: str, maximum: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f"{field}必须是有效文本，且不超过 {maximum} 个字符。")
    cleaned = value.strip()
    if not cleaned and not allow_empty:
        raise ValueError(f"{field}不能为空。")
    return cleaned


def _validate_api_key(value: object, *, loopback: bool) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > 512 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("API Key 格式无效或超过 512 字符限制。")
    cleaned = value.strip()
    if not cleaned and not loopback:
        raise ValueError("远程模型配置必须填写 API Key。")
    return cleaned


def _validate_max_frames(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_ALLOWED_FRAMES:
        raise ValueError(f"max_frames 必须是 1 到 {MAX_ALLOWED_FRAMES} 之间的整数。")
    return value


class AIProviderStore:
    """Atomic JSON store for user-configured OpenAI-compatible AI model profiles."""

    def __init__(self, data_dir: Path, workspace: Path):
        self.workspace = Path(workspace).absolute()
        self.path = Path(data_dir).absolute() / "ai_providers.json"
        self._lock = threading.RLock()
        self._check_path(self.path)

    def _check_path(self, target: Path) -> None:
        try:
            relative = target.relative_to(self.workspace)
        except ValueError as exc:
            raise ProviderStoreError("模型配置文件必须位于 FrameTrace 工作区内。") from exc
        if any(part in (".", "..") for part in relative.parts):
            raise ProviderStoreError("模型配置文件路径无效。")
        current = self.workspace
        for component in (None, *relative.parts):
            if component is not None:
                current = current / component
            try:
                info = current.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                raise ProviderStoreError("模型配置目录及文件不得使用符号链接或重解析点。")
            if current == target and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                raise ProviderStoreError("模型配置文件必须是独立的普通文件。")

    @staticmethod
    def _public(record: dict) -> dict:
        key = record.get("api_key", "")
        return {
            "id": record["id"],
            "name": record["name"],
            "base_url": record["base_url"],
            "model": record["model"],
            "supports_vision": bool(record["supports_vision"]),
            "thinking_enabled": bool(record.get("thinking_enabled", False)),
            "max_frames": int(record.get("max_frames", DEFAULT_MAX_FRAMES)),
            "is_default": bool(record.get("is_default", False)),
            "has_api_key": bool(key),
            "api_key_masked": mask_api_key(key),
            "is_local": is_loopback_base_url(record["base_url"]),
            "created_at": record["created_at"],
            "updated_at": record["updated_at"],
        }

    def _validate_stored_record(self, raw: object) -> tuple[dict, bool]:
        if not isinstance(raw, dict):
            raise ValueError("Invalid stored provider record")
        pid = raw.get("id")
        if not isinstance(pid, str) or not re.fullmatch(r"[a-f0-9]{16,32}", pid):
            raise ValueError("Invalid provider id")
        base_url = validate_base_url(raw.get("base_url"))
        loopback = is_loopback_base_url(base_url)
        needs_migration = False
        if isinstance(raw.get("api_key_enc"), str) and raw["api_key_enc"]:
            raw_key = _dpapi_unprotect(raw["api_key_enc"])
        else:
            raw_key = raw.get("api_key", "")
            if isinstance(raw_key, str) and raw_key and dpapi_available():
                needs_migration = True
        return {
            "id": pid,
            "name": _validate_short_text(raw.get("name"), "配置名称", 80),
            "base_url": base_url,
            "model": _validate_short_text(raw.get("model"), "模型名称", 128),
            "api_key": _validate_api_key(raw_key, loopback=loopback),
            "supports_vision": bool(raw.get("supports_vision", True)),
            "thinking_enabled": bool(raw.get("thinking_enabled", False)),
            "max_frames": _validate_max_frames(raw.get("max_frames", DEFAULT_MAX_FRAMES)),
            "is_default": bool(raw.get("is_default", False)),
            "created_at": str(raw.get("created_at") or _now()),
            "updated_at": str(raw.get("updated_at") or _now()),
        }, needs_migration

    @staticmethod
    def _serialize_record(record: dict) -> dict:
        serialized = {k: v for k, v in record.items() if k != "api_key"}
        key = record.get("api_key", "")
        if key and dpapi_available():
            serialized["api_key_enc"] = _dpapi_protect(key)
        else:
            serialized["api_key"] = key
        return serialized

    def _read_all(self) -> list[dict]:
        self._check_path(self.path)
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(MAX_FILE_BYTES + 1)
        except FileNotFoundError:
            return []
        if len(raw) > MAX_FILE_BYTES:
            raise ProviderStoreError("模型配置文件超过大小限制，请检查 data/ai_providers.json。")
        needs_migration = False
        try:
            doc = json.loads(raw.decode("utf-8"))
            if not isinstance(doc, dict) or not isinstance(doc.get("providers"), list):
                raise ValueError("Invalid structure")
            records = []
            for item in doc["providers"]:
                rec, mig = self._validate_stored_record(item)
                records.append(rec)
                if mig:
                    needs_migration = True
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderStoreError("模型配置文件内容无效，请检查 data/ai_providers.json；原文件未被覆盖。") from exc
        if len(records) > MAX_PROVIDERS:
            raise ProviderStoreError("模型配置数量超过上限。")
        if needs_migration and dpapi_available():
            try:
                self._write_all(records)
            except ProviderStoreError:
                pass
        return records

    def _write_all(self, records: list[dict]) -> None:
        temporary = self.path.with_name(f".ai-providers-{uuid.uuid4().hex}.tmp")
        try:
            self._check_path(self.path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            serialized = [self._serialize_record(r) for r in records]
            payload = {"version": 2 if dpapi_available() else 1, "providers": serialized}
            encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            if os.name != "nt":
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(encoded)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temporary, 0o600)
            else:
                with temporary.open("xb") as stream:
                    stream.write(encoded)
                    stream.flush()
                    os.fsync(stream.fileno())
            self._check_path(self.path)
            self._check_path(temporary)
            os.replace(temporary, self.path)
        except OSError as exc:
            raise ProviderStoreError("无法保存模型配置，请检查 data 目录权限。") from exc
        finally:
            try:
                temporary.lstat()
            except FileNotFoundError:
                pass
            else:
                self._check_path(temporary)
                temporary.unlink()

    def has_any(self) -> bool:
        with self._lock:
            try:
                return bool(self._read_all())
            except (ProviderStoreError, OSError):
                return False

    def list(self) -> dict:
        with self._lock:
            try:
                records = self._read_all()
            except OSError as exc:
                raise ProviderStoreError("无法读取模型配置，请检查 data 目录权限。") from exc
        default_id = next((r["id"] for r in records if r["is_default"]), records[0]["id"] if records else None)
        return {
            "providers": [self._public(r) for r in records],
            "default_id": default_id,
            "presets": list(PROVIDER_PRESETS),
            "storage_encrypted": dpapi_available(),
        }

    def get_public(self, provider_id: str) -> dict | None:
        secret = self.get_secret(provider_id)
        return self._public(secret) if secret else None

    def get_secret(self, provider_id: str) -> dict | None:
        if not isinstance(provider_id, str) or not re.fullmatch(r"[a-f0-9]{16,32}", provider_id):
            return None
        with self._lock:
            for rec in self._read_all():
                if rec["id"] == provider_id:
                    return dict(rec)
        return None

    def get_default_secret(self, *, require_vision: bool = False) -> dict | None:
        with self._lock:
            records = self._read_all()
        if not records:
            return None
        if require_vision:
            candidates = [r for r in records if r["supports_vision"]]
            if not candidates:
                return None
            chosen = next((r for r in candidates if r["is_default"]), candidates[0])
            return dict(chosen)
        chosen = next((r for r in records if r["is_default"]), records[0])
        return dict(chosen)

    def create(self, data: object) -> dict:
        allowed = {"name", "base_url", "model", "api_key", "supports_vision", "thinking_enabled", "max_frames", "is_default"}
        if not isinstance(data, dict) or set(data) - allowed:
            raise ValueError("模型配置仅接受 name、base_url、model、api_key、supports_vision、thinking_enabled、max_frames 和 is_default。")
        name = _validate_short_text(data.get("name"), "配置名称", 80)
        base_url = validate_base_url(data.get("base_url"))
        model = _validate_short_text(data.get("model"), "模型名称", 128)
        loopback = is_loopback_base_url(base_url)
        api_key = _validate_api_key(data.get("api_key", ""), loopback=loopback)
        supports_vision = data.get("supports_vision", True)
        if type(supports_vision) is not bool:
            raise ValueError("supports_vision 必须是布尔值。")
        thinking_enabled = data.get("thinking_enabled", False)
        if type(thinking_enabled) is not bool:
            raise ValueError("thinking_enabled 必须是布尔值。")
        max_frames = _validate_max_frames(data.get("max_frames", DEFAULT_MAX_FRAMES))
        is_default = data.get("is_default", False)
        if type(is_default) is not bool:
            raise ValueError("is_default 必须是布尔值。")

        now = _now()
        with self._lock:
            records = self._read_all()
            if len(records) >= MAX_PROVIDERS:
                raise ValueError(f"最多可保存 {MAX_PROVIDERS} 个模型配置。")
            if any(r["name"].casefold() == name.casefold() for r in records):
                raise ValueError("同名模型配置已存在，请更换名称。")
            if not records:
                is_default = True
            if is_default:
                for r in records:
                    r["is_default"] = False
            rec = {
                "id": uuid.uuid4().hex[:24],
                "name": name,
                "base_url": base_url,
                "model": model,
                "api_key": api_key,
                "supports_vision": supports_vision,
                "thinking_enabled": thinking_enabled,
                "max_frames": max_frames,
                "is_default": is_default,
                "created_at": now,
                "updated_at": now,
            }
            records.append(rec)
            self._write_all(records)
            return self._public(rec)

    def update(self, provider_id: str, patch: object) -> dict | None:
        if not isinstance(provider_id, str) or not re.fullmatch(r"[a-f0-9]{16,32}", provider_id):
            return None
        allowed = {"name", "base_url", "model", "api_key", "supports_vision", "thinking_enabled", "max_frames", "is_default"}
        if not isinstance(patch, dict) or not patch or set(patch) - allowed:
            raise ValueError("请提供至少一个合法的模型配置更新字段。")
        with self._lock:
            records = self._read_all()
            target = next((r for r in records if r["id"] == provider_id), None)
            if target is None:
                return None
            updated = dict(target)
            if "name" in patch:
                new_name = _validate_short_text(patch["name"], "配置名称", 80)
                if any(r["id"] != provider_id and r["name"].casefold() == new_name.casefold() for r in records):
                    raise ValueError("同名模型配置已存在，请更换名称。")
                updated["name"] = new_name
            if "base_url" in patch:
                updated["base_url"] = validate_base_url(patch["base_url"])
            if "model" in patch:
                updated["model"] = _validate_short_text(patch["model"], "模型名称", 128)
            loopback = is_loopback_base_url(updated["base_url"])
            if "api_key" in patch and patch["api_key"] is not None:
                updated["api_key"] = _validate_api_key(patch["api_key"], loopback=loopback)
            elif not loopback and not updated["api_key"]:
                raise ValueError("切换到远程模型地址时必须提供 API Key。")
            if "supports_vision" in patch:
                if type(patch["supports_vision"]) is not bool:
                    raise ValueError("supports_vision 必须是布尔值。")
                updated["supports_vision"] = patch["supports_vision"]
            if "thinking_enabled" in patch:
                if type(patch["thinking_enabled"]) is not bool:
                    raise ValueError("thinking_enabled 必须是布尔值。")
                updated["thinking_enabled"] = patch["thinking_enabled"]
            if "max_frames" in patch:
                updated["max_frames"] = _validate_max_frames(patch["max_frames"])
            if "is_default" in patch:
                if type(patch["is_default"]) is not bool:
                    raise ValueError("is_default 必须是布尔值。")
                if patch["is_default"]:
                    for r in records:
                        r["is_default"] = False
                    updated["is_default"] = True
                else:
                    updated["is_default"] = False
            updated["updated_at"] = _now()
            new_records = [updated if r["id"] == provider_id else r for r in records]
            if new_records and not any(r["is_default"] for r in new_records):
                new_records[0]["is_default"] = True
            self._write_all(new_records)
            return self._public(updated)

    def delete(self, provider_id: str) -> bool:
        if not isinstance(provider_id, str) or not re.fullmatch(r"[a-f0-9]{16,32}", provider_id):
            return False
        with self._lock:
            records = self._read_all()
            remaining = [r for r in records if r["id"] != provider_id]
            if len(remaining) == len(records):
                return False
            if remaining and not any(r["is_default"] for r in remaining):
                remaining[0]["is_default"] = True
            self._write_all(remaining)
            return True


def _completions_endpoint(base_url: str) -> str:
    clean = validate_base_url(base_url).rstrip("/")
    if clean.endswith("/chat/completions"):
        return clean
    return clean + "/chat/completions"


def _models_endpoint(base_url: str) -> str:
    clean = validate_base_url(base_url).rstrip("/")
    if clean.endswith("/chat/completions"):
        clean = clean[: -len("/chat/completions")]
    if clean.endswith("/models"):
        return clean
    return clean + "/models"


_NON_CHAT_MODEL_TOKENS = (
    "embedding", "embed-", "text-embedding", "whisper", "tts-", "-tts", "dall-e",
    "moderation", "rerank", "bge-", "transcribe", "speech-", "imagen-", "veo-", "lyria",
    ":batch",
)

_NON_RECOMMENDED_TOKENS = (
    "gemma-", "learnlm", "aqa", "bison", "gecko", "palm",
    "gemini-1.0", "gemini-1.5", "gemini-2.0", "gemini-2.5", "gemini-pro", "gemini-ultra",
    "deep-research", "robotics", "computer-use", "nano-banana", "-live", "live-",
    "audio", "realtime", "image-gen", "image-preview",
    "-001", "-002", "-exp-", "experimental", "ft:", "gpt-3.5", "gpt-4-0", "gpt-4-32k",
    "davinci", "babbage", "curie", "ada", "codex-mini",
)

_DATED_SNAPSHOT_RE = re.compile(r"(?:-20\d{2}-\d{2}(?:-\d{2})?|-(?:0125|0613|1106|0409|0806|0513|09-20\d{2}|12-20\d{2}))$")


def _classify_model_for_menu(mid: str, *, is_configured: bool = False) -> tuple[bool, int]:
    """Return (recommended, priority_rank) so dropdowns highlight clean flagship models first."""
    low = normalize_model_id(mid).lower()
    bare = low.rsplit("/", 1)[-1] if "/" in low else low
    core, _, variant = bare.partition(":")
    noisy = any(tok in core for tok in _NON_RECOMMENDED_TOKENS) or bool(_DATED_SNAPSHOT_RE.search(core))
    recommended = not noisy

    if core.startswith("gemini-4"):
        rank = 10
    elif core.startswith(("gpt-6", "gpt-7", "claude-opus-5", "claude-sonnet-5", "claude-5")):
        rank = 11
    elif core in ("deepseek-v4-pro", "deepseek-flash", "deepseek-reasoner", "deepseek-chat") or core.startswith("deepseek-v4"):
        rank = 12
    elif core.startswith(("minimax-m4", "minimax-m3", "claude-opus-4", "claude-sonnet-4", "claude-4")):
        rank = 13
    elif core.startswith("gpt-5"):
        rank = 14
    elif core.startswith(("gemini-3.8", "gemini-3.7")):
        rank = 15
    elif core.startswith(("gpt-4.1", "gpt-4o")):
        rank = 16
    elif core.startswith(("o3", "o4", "claude-3.7", "claude-haiku-5", "claude-haiku-4")):
        rank = 18
    elif core.startswith("gemini-3"):
        rank = 20
    elif core.startswith("deepseek-"):
        rank = 22
    elif core.startswith(("qwen3", "qwen-vl", "qwen2.5-vl")):
        rank = 25
    else:
        rank = 50
    if variant and recommended:
        rank += 3
    if is_configured and recommended:
        rank = min(rank, 5)
    elif not recommended:
        rank += 100
    return recommended, rank


def list_provider_models(provider: dict, *, timeout: float = 15.0) -> dict:
    """Query GET {base_url}/models (or /models/user on OpenRouter) with graceful preset fallback."""
    base_url = validate_base_url(provider["base_url"])
    endpoint = _models_endpoint(base_url)
    api_key = provider.get("api_key", "")
    configured_model = normalize_model_id(str(provider.get("model") or ""))
    host = (urlsplit(base_url).hostname or "").lower()

    headers = {
        "Accept": "application/json",
        "User-Agent": f"FrameTrace/{__version__}",
        **_provider_extra_headers(host),
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    context = ssl.create_default_context() if endpoint.startswith("https://") else None

    endpoints_to_try = [endpoint]
    if _is_openrouter_host(host) and api_key and endpoint.endswith("/models"):
        endpoints_to_try = [f"{endpoint}/user", endpoint]

    source = "live"
    raw_items: list[tuple[str, str, bool | None, bool | None, bool | None]] = []
    fallback_note = ""

    def _fetch_models_doc(url: str) -> dict | list:
        req = Request(url, headers=headers, method="GET")
        with urlopen(req, timeout=timeout, context=context) as resp:
            raw = resp.read(8 * 1024 * 1024)
        return json.loads(raw.decode("utf-8"))

    doc = None
    last_http_exc: HTTPError | None = None
    last_http_detail = ""
    for idx, candidate_url in enumerate(endpoints_to_try):
        has_fallback_url = idx + 1 < len(endpoints_to_try)
        try:
            doc = _fetch_models_doc(candidate_url)
            break
        except HTTPError as exc:
            err_bytes = b""
            try:
                err_bytes = exc.read(8192)
            except OSError:
                pass
            finally:
                try:
                    exc.close()
                except OSError:
                    pass
            detail = _parse_api_error_message(err_bytes)
            if exc.code in (401, 403):
                suffix = f"（{detail}）" if detail else ""
                raise ProviderCallError(f"API Key 无效或无权读取模型列表{suffix}，请核对配置。", "auth_failed", status=exc.code) from None
            if has_fallback_url:
                continue
            last_http_exc = exc
            last_http_detail = detail
            break
        except (URLError, TimeoutError, OSError, UnicodeDecodeError, ValueError):
            if has_fallback_url:
                continue
            source = "fallback"
            fallback_note = "暂无法实时拉取 /models，已回退到当前配置与已知预设模型（仍可手动输入任意模型 ID）。"
            break

    if last_http_exc is not None:
        suffix = f"（{last_http_detail}）" if last_http_detail else ""
        if last_http_exc.code in (404, 405, 501):
            source = "fallback"
            fallback_note = "该接口未开放 /models 列表，已回退到当前配置与已知预设模型。"
        else:
            raise ProviderCallError(f"拉取模型列表失败（HTTP {last_http_exc.code}{suffix}）。", "http_error", status=last_http_exc.code) from None

    if doc is not None:
        entries = doc.get("data") if isinstance(doc, dict) and isinstance(doc.get("data"), list) else (
            doc.get("models") if isinstance(doc, dict) and isinstance(doc.get("models"), list) else []
        )
        for item in entries:
            if not isinstance(item, dict):
                continue
            mid = normalize_model_id(str(item.get("id") or item.get("name") or ""))
            if not mid or len(mid) > 160:
                continue
            lower = mid.lower()
            if any(tok in lower for tok in _NON_CHAT_MODEL_TOKENS):
                continue
            arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
            raw_out = arch.get("output_modalities") if isinstance(arch.get("output_modalities"), list) else None
            if raw_out:
                out_set = {str(x).strip().lower() for x in raw_out if isinstance(x, str)}
                if out_set and "text" not in out_set:
                    continue
            meta_vision: bool | None = None
            meta_video: bool | None = None
            raw_in = arch.get("input_modalities") if isinstance(arch.get("input_modalities"), list) else None
            if raw_in:
                in_set = {str(x).strip().lower() for x in raw_in if isinstance(x, str)}
                if in_set:
                    meta_vision = "image" in in_set
                    meta_video = "video" in in_set
            meta_thinking: bool | None = None
            raw_params = item.get("supported_parameters") if isinstance(item.get("supported_parameters"), list) else None
            if raw_params:
                p_set = {str(x).strip().lower() for x in raw_params if isinstance(x, str)}
                if p_set:
                    meta_thinking = ("reasoning" in p_set or "include_reasoning" in p_set)
            owned = str(item.get("owned_by") or "").strip()[:80]
            raw_items.append((mid, owned, meta_vision, meta_video, meta_thinking))

    # Build deduplicated ordered model list: flagship/recommended first, legacy/snapshots secondary
    seen: set[str] = set()
    models: list[dict] = []

    def add_model(
        mid: str,
        owned_by: str = "",
        *,
        from_live: bool = False,
        meta_vision: bool | None = None,
        meta_video: bool | None = None,
        meta_thinking: bool | None = None,
    ) -> None:
        clean_id = normalize_model_id(mid)
        if not clean_id or clean_id in seen:
            return
        seen.add(clean_id)
        caps = guess_model_capabilities(clean_id, base_url)
        sv = meta_vision if meta_vision is not None else caps["supports_vision"]
        st = meta_thinking if meta_thinking is not None else caps["supports_thinking"]
        is_cfg = clean_id == configured_model
        if is_cfg and sv is None:
            sv = bool(provider.get("supports_vision", True))
        rec, rank = _classify_model_for_menu(clean_id, is_configured=is_cfg)
        if meta_video is not None and meta_vision is not None and _is_openrouter_host(host):
            with _LIVE_VIDEO_MODALITY_LOCK:
                if len(_LIVE_VIDEO_MODALITY_CACHE) >= 2048:
                    _LIVE_VIDEO_MODALITY_CACHE.clear()
                _LIVE_VIDEO_MODALITY_CACHE[(host, clean_id.lower())] = (meta_vision, meta_video)
        models.append({
            "id": clean_id,
            "owned_by": owned_by,
            "supports_vision": sv,
            "supports_video_input": meta_video,
            "supports_thinking": st,
            "suggested_vision_model": caps["suggested_vision_model"],
            "from_live": from_live,
            "is_configured": is_cfg,
            "recommended": rec,
            "_rank": rank,
        })

    if source == "live" and raw_items:
        for mid, owned, mv, mvid, mt in raw_items:
            add_model(mid, owned, from_live=True, meta_vision=mv, meta_video=mvid, meta_thinking=mt)
        if configured_model and configured_model not in seen:
            add_model(configured_model, "", from_live=False)
    else:
        if configured_model:
            add_model(configured_model, "", from_live=False)
        for preset in PROVIDER_PRESETS:
            if (urlsplit(preset["base_url"]).hostname or "").lower() == host:
                add_model(preset["model"], preset["name"], from_live=False)

    models.sort(key=lambda m: (m["_rank"], m["id"]))
    # Guarantee at least some recommended entries (e.g. custom local/Ollama models)
    if models and not any(m["recommended"] for m in models):
        for m in models[:12]:
            m["recommended"] = True
    for m in models:
        m.pop("_rank", None)

    return {
        "provider_id": provider.get("id", ""),
        "name": provider.get("name", ""),
        "source": source,
        "note": fallback_note,
        "models": models[:300],
    }


def list_models_for_draft(base_url: object, api_key: object = "", *,
                          model: object = "", supports_vision: bool = True,
                          timeout: float = 15.0) -> dict:
    """Validate draft endpoint/key and query GET {base_url}/models before saving a provider."""
    clean_url = validate_base_url(base_url)
    loopback = is_loopback_base_url(clean_url)
    clean_key = _validate_api_key(api_key, loopback=loopback)
    clean_model = _validate_short_text(model, "模型名称", 128, allow_empty=True) if model is not None else ""
    return list_provider_models({
        "id": "",
        "name": "",
        "base_url": clean_url,
        "api_key": clean_key,
        "model": clean_model,
        "supports_vision": bool(supports_vision),
    }, timeout=timeout)


def _extract_content_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return ""


def _extract_error_from_doc(doc: object) -> str:
    if isinstance(doc, list):
        for item in doc:
            found = _extract_error_from_doc(item)
            if found:
                return found
        return ""
    if not isinstance(doc, dict):
        return ""
    err = doc.get("error")
    if isinstance(err, dict):
        for key in ("message", "detail", "msg"):
            if isinstance(err.get(key), str) and err[key].strip():
                return err[key].strip()[:240]
    elif isinstance(err, str) and err.strip():
        return err.strip()[:240]
    base_resp = doc.get("base_resp")
    if isinstance(base_resp, dict) and isinstance(base_resp.get("status_msg"), str) and base_resp["status_msg"].strip():
        return base_resp["status_msg"].strip()[:240]
    for key in ("message", "detail", "msg"):
        if isinstance(doc.get(key), str) and doc[key].strip():
            return doc[key].strip()[:240]
    return ""


def _parse_api_error_message(body_bytes: bytes) -> str:
    text = body_bytes.decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    try:
        doc = json.loads(text)
        extracted = _extract_error_from_doc(doc)
        if extracted:
            return extracted
    except ValueError:
        pass
    # Fallback for non-JSON or unfamiliar error payloads (avoid leaking HTML boilerplate)
    compact = re.sub(r"<[^>]+>", " ", text)
    compact = re.sub(r"\s+", " ", compact).strip()
    return compact[:240]


def _extract_usage(raw_usage: object) -> dict:
    if not isinstance(raw_usage, dict):
        return {}
    usage = {
        key: raw_usage[key]
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        if isinstance(raw_usage.get(key), int) and not isinstance(raw_usage.get(key), bool)
    }
    reasoning_tokens: int | None = None
    details = raw_usage.get("completion_tokens_details")
    if isinstance(details, dict):
        rt = details.get("reasoning_tokens")
        if isinstance(rt, int) and not isinstance(rt, bool) and rt > 0:
            reasoning_tokens = rt
    if reasoning_tokens is None:
        for key in ("reasoning_tokens", "thoughts_token_count"):
            rt = raw_usage.get(key)
            if isinstance(rt, int) and not isinstance(rt, bool) and rt > 0:
                reasoning_tokens = rt
                break
    if reasoning_tokens is None and all(k in usage for k in ("prompt_tokens", "completion_tokens", "total_tokens")):
        inferred = usage["total_tokens"] - usage["prompt_tokens"] - usage["completion_tokens"]
        if inferred > 0:
            reasoning_tokens = inferred
    if reasoning_tokens is not None and reasoning_tokens > 0:
        usage["reasoning_tokens"] = reasoning_tokens
    return usage


def _payload_has_video_url(payload: dict) -> bool:
    msgs = payload.get("messages")
    if not isinstance(msgs, list):
        return False
    for msg in msgs:
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "video_url":
                    return True
    return False


def _strip_image_detail(messages: list[dict]) -> tuple[list[dict], bool]:
    changed = False
    cleaned: list[dict] = []
    for msg in messages:
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            cleaned.append(msg)
            continue
        new_blocks = []
        for block in content:
            if (
                isinstance(block, dict)
                and block.get("type") == "image_url"
                and isinstance(block.get("image_url"), dict)
                and "detail" in block["image_url"]
            ):
                img_obj = {k: v for k, v in block["image_url"].items() if k != "detail"}
                new_blocks.append({**block, "image_url": img_obj})
                changed = True
            else:
                new_blocks.append(block)
        cleaned.append({**msg, "content": new_blocks})
    return cleaned, changed


def _read_sse_completion(resp, *, deadline: float, cancel_check=None) -> dict:
    """Consume an OpenAI-compatible Server-Sent Events stream into a standard completion document."""
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    model_seen = ""
    finish_reason = None
    usage_seen: dict = {}
    total_bytes = 0
    max_stream_bytes = 16 * 1024 * 1024
    got_any_chunk = False
    saw_done = False

    while True:
        if cancel_check is not None and cancel_check():
            raise ProviderCallError("深度分析任务已取消。", "cancelled")
        if time.monotonic() > deadline:
            raise TimeoutError("stream deadline exceeded")
        raw_line = resp.readline(256 * 1024)
        if not raw_line:
            break
        total_bytes += len(raw_line)
        if total_bytes > max_stream_bytes:
            raise ProviderCallError("模型流式响应超出 16 MB 上限。", "invalid_response")
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if not data_str:
            continue
        if data_str == "[DONE]":
            saw_done = True
            break
        try:
            chunk = json.loads(data_str)
        except ValueError:
            continue
        if not isinstance(chunk, dict):
            continue
        if isinstance(chunk.get("error"), dict):
            msg = str(chunk["error"].get("message") or "流式接口返回错误").strip()[:240]
            raise ProviderCallError(f"模型接口流式报错：{msg}", "http_error")
        got_any_chunk = True
        if isinstance(chunk.get("model"), str) and chunk["model"].strip():
            model_seen = chunk["model"].strip()
        if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
            usage_seen = chunk["usage"]
        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            continue
        first = choices[0] if isinstance(choices[0], dict) else {}
        delta = first.get("delta") if isinstance(first.get("delta"), dict) else (
            first.get("message") if isinstance(first.get("message"), dict) else {}
        )
        c_piece = _extract_content_text(delta)
        if c_piece:
            content_parts.append(c_piece)
        r_piece = delta.get("reasoning_content")
        if not isinstance(r_piece, str):
            r_piece = delta.get("reasoning") if isinstance(delta.get("reasoning"), str) else ""
        if r_piece:
            reasoning_parts.append(r_piece)
        if first.get("finish_reason") is not None:
            finish_reason = first.get("finish_reason")

    if not got_any_chunk and not content_parts and not reasoning_parts:
        raise ProviderCallError("模型流式响应意外中断，未收到有效内容，请重试。", "network_error")
    if finish_reason is None and not saw_done:
        finish_reason = "incomplete_stream"
    return {
        "model": model_seen,
        "choices": [{
            "message": {
                "content": "".join(content_parts),
                "reasoning_content": "".join(reasoning_parts),
            },
            "finish_reason": finish_reason,
        }],
        "usage": usage_seen,
    }


def _enable_socket_keepalive(sock) -> None:
    """Enable OS-level TCP keepalive probes (15s idle, 5s interval) to survive NAT/TUN idle drops."""
    if sock is None:
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except (OSError, AttributeError):
        return
    if hasattr(socket, "SIO_KEEPALIVE_VALS"):
        try:
            sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 15000, 5000))
            return
        except (OSError, AttributeError):
            pass
    for opt_name, value in (("TCP_KEEPIDLE", 15), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 6)):
        opt = getattr(socket, opt_name, None)
        if opt is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, opt, value)
            except (OSError, AttributeError):
                pass


class _KeepAliveHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        _enable_socket_keepalive(self.sock)


class _KeepAliveHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        _enable_socket_keepalive(self.sock)


class _KeepAliveHTTPHandler(HTTPHandler):
    def http_open(self, req):
        return self.do_open(_KeepAliveHTTPConnection, req)


class _KeepAliveHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_KeepAliveHTTPSConnection, req, context=self._context)


def _send_completion_request(endpoint: str, api_key: str, payload: dict, *, timeout: float, cancel_check=None) -> dict:
    body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    want_stream = bool(payload.get("stream"))
    host = (urlsplit(endpoint).hostname or "").lower()
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream, application/json" if want_stream else "application/json",
        "User-Agent": f"FrameTrace/{__version__}",
        **_provider_extra_headers(host),
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = Request(endpoint, data=body, headers=headers, method="POST")
    context = ssl.create_default_context() if endpoint.startswith("https://") else None
    opener = build_opener(_KeepAliveHTTPHandler(), _KeepAliveHTTPSHandler(context=context))
    started = time.monotonic()
    deadline = started + timeout
    socket_timeout = min(timeout, STREAM_CHUNK_TIMEOUT) if want_stream else timeout
    try:
        with opener.open(req, timeout=socket_timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if want_stream and "text/event-stream" in ctype:
                return _read_sse_completion(resp, deadline=deadline, cancel_check=cancel_check)
            raw = resp.read(16 * 1024 * 1024)
    except HTTPError as exc:
        err_bytes = b""
        try:
            err_bytes = exc.read(16384)
        except OSError:
            pass
        finally:
            try:
                exc.close()
            except OSError:
                pass
        detail = _parse_api_error_message(err_bytes)
        lower = detail.lower()
        suffix = f"（{detail}）" if detail else ""
        if exc.code in (401, 403):
            raise ProviderCallError(f"API Key 无效或无权访问该模型{suffix}，请核对配置。", "auth_failed", status=exc.code) from None
        if exc.code == 402:
            if any(k in lower for k in ("max_tokens", "max_completion_tokens", "max_output_tokens", "can only afford")):
                raise ProviderCallError(
                    f"当前 API 账户可用额度不足以预留本次最大输出上限（max_tokens）{suffix}；可在分析弹窗「底层调试参数」中调低「最大输出 Token」（如 8K 或 16K），或充值后重试。",
                    "insufficient_balance",
                    status=exc.code,
                ) from None
            raise ProviderCallError(f"API 账户余额不足{suffix}，请充值后重试。", "insufficient_balance", status=exc.code) from None
        if exc.code == 404:
            raise ProviderCallError(f"模型名称或 Base URL 路径不存在{suffix}，请核对配置。", "model_not_found", status=exc.code) from None
        if exc.code == 429:
            raise ProviderCallError(f"API 请求过于频繁或配额已达上限{suffix}，请稍后重试。", "rate_limited", status=exc.code) from None
        if exc.code == 400 and _payload_has_video_url(payload):
            if not any(
                opt_k in lower
                for opt_k in ("reasoning_effort", "stream_options", "include_usage", "response_format", "json_object", "max_tokens", "max_completion_tokens", "temperature")
            ):
                raise ProviderCallError(
                    f"该模型接口不接受 video_url 视频块{suffix}。",
                    "video_unsupported",
                    status=400,
                ) from None
        if exc.code == 400 and any(k in lower for k in ("image_url", "vision", "multimodal", "unknown variant `image")) and "detail" not in lower:
            raise ProviderCallError(f"该模型不支持图片输入{suffix}，请在模型配置中关闭 supports_vision 或换用视觉模型。", "vision_unsupported", status=400) from None
        raise ProviderCallError(f"模型接口返回 HTTP {exc.code}{suffix}。", "http_error", status=exc.code) from None
    except (URLError, TimeoutError, OSError) as exc:
        elapsed = int(round(time.monotonic() - started))
        raise ProviderCallError(f"无法连接模型接口或请求超时（{type(exc).__name__}，已耗时 {elapsed}s）。", "network_error") from None

    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProviderCallError("模型接口返回了无效 JSON 响应。", "invalid_response") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("choices"), list) or not doc["choices"]:
        raise ProviderCallError("模型响应缺少有效的 choices 内容。", "invalid_response")
    return doc


def _step_down_max_tokens(current: int) -> int | None:
    """Step down max_tokens along 65536 -> 32768 -> 16384 -> 8192 instead of dropping straight to 8K."""
    for tier in (32768, 16384, 8192):
        if current > tier:
            return tier
    return None


def _is_openai_reasoning_family(model_id: str) -> bool:
    """OpenAI GPT-5/6 and o-series models require max_completion_tokens and often reject custom temperature."""
    low = normalize_model_id(model_id).lower()
    if "/" in low:
        low = low.rsplit("/", 1)[-1]
    return bool(re.match(r"^(?:gpt-5|gpt-6|o1|o3|o4)(?:$|[.-])", low))


def normalize_reasoning_effort(value: object, *, thinking_enabled: bool = False) -> str:
    if value is None:
        return "high" if thinking_enabled else "off"
    if not isinstance(value, str):
        raise ValueError("reasoning_effort 仅支持 off、low、medium、high 或 xhigh。")
    cleaned = value.strip().lower()
    if cleaned not in ALLOWED_REASONING_EFFORTS:
        raise ValueError("reasoning_effort 仅支持 off、low、medium、high 或 xhigh。")
    return cleaned


def chat_completion(provider: dict, messages: list[dict], *,
                    json_mode: bool = False,
                    temperature: float | None = 0.2,
                    max_tokens: int = 8192,
                    timeout: float = 180.0,
                    allow_thinking: bool = True,
                    reasoning_effort: str | None = None,
                    stream: bool = False,
                    cancel_check=None) -> dict:
    """Invoke an OpenAI-compatible Chat Completions endpoint cleanly via Python stdlib."""
    endpoint = _completions_endpoint(provider["base_url"])
    api_key = provider.get("api_key", "")
    effective_effort = (
        normalize_reasoning_effort(reasoning_effort, thinking_enabled=bool(provider.get("thinking_enabled", False)))
        if allow_thinking
        else "off"
    )
    thinking = effective_effort != "off"
    host = (urlsplit(endpoint).hostname or "").lower()
    req_model = normalize_model_id(provider["model"]) if host == "generativelanguage.googleapis.com" else provider["model"]
    openai_reasoning_family = _is_openai_reasoning_family(req_model)
    token_key = "max_completion_tokens" if openai_reasoning_family else "max_tokens"

    payload: dict = {
        "model": req_model,
        "messages": messages,
        token_key: max_tokens,
    }
    if thinking:
        if host == "api.deepseek.com":
            payload["thinking"] = {"type": "enabled"}
        else:
            # Universal OpenAI-compatible reasoning_effort (OpenAI / Gemini / MiniMax / OpenRouter / etc.);
            # unsupported tiers or endpoints downgrade automatically on HTTP 400 below.
            payload["reasoning_effort"] = effective_effort
    elif temperature is not None and not openai_reasoning_family:
        payload["temperature"] = temperature
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if stream:
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}

    started = time.monotonic()
    current_payload = dict(payload)
    doc: dict = {}
    max_attempts = 10
    retried_incomplete = False
    for attempt in range(max_attempts):
        try:
            if cancel_check is not None:
                doc = _send_completion_request(endpoint, api_key, current_payload, timeout=timeout, cancel_check=cancel_check)
            else:
                doc = _send_completion_request(endpoint, api_key, current_payload, timeout=timeout)
            first_c = doc["choices"][0] if isinstance(doc.get("choices"), list) and doc["choices"] and isinstance(doc["choices"][0], dict) else {}
            first_txt = _extract_content_text(first_c.get("message") if isinstance(first_c.get("message"), dict) else {})
            if (
                json_mode
                and first_c.get("finish_reason") == "incomplete_stream"
                and not first_txt.rstrip().endswith("}")
                and not retried_incomplete
                and (time.monotonic() - started) < min(180.0, timeout * 0.4)
            ):
                retried_incomplete = True
                continue
            break
        except ProviderCallError as exc:
            if exc.status != 400 or exc.code in ("video_unsupported", "vision_unsupported") or attempt == max_attempts - 1:
                raise
            err_lower = str(exc).lower()
            retry_payload = dict(current_payload)
            changed = False
            if json_mode and "response_format" in retry_payload and ("response_format" in err_lower or "json_object" in err_lower):
                retry_payload.pop("response_format", None)
                changed = True
            if "stream_options" in retry_payload and ("stream_options" in err_lower or "include_usage" in err_lower):
                retry_payload.pop("stream_options", None)
                changed = True
            elif retry_payload.get("stream") and "stream" in err_lower:
                retry_payload.pop("stream", None)
                retry_payload.pop("stream_options", None)
                changed = True
            if "reasoning_effort" in retry_payload and any(
                k in err_lower for k in ("reasoning_effort", "xhigh", "thinking", "unknown", "invalid", "unsupported", "enum", "expected")
            ):
                if retry_payload["reasoning_effort"] == "xhigh":
                    retry_payload["reasoning_effort"] = "high"
                else:
                    retry_payload.pop("reasoning_effort", None)
                changed = True
            if "detail" in err_lower and isinstance(retry_payload.get("messages"), list):
                stripped_msgs, stripped = _strip_image_detail(retry_payload["messages"])
                if stripped:
                    retry_payload["messages"] = stripped_msgs
                    changed = True
            if "max_tokens" in retry_payload and "max_completion_tokens" in err_lower:
                retry_payload["max_completion_tokens"] = retry_payload.pop("max_tokens")
                changed = True
            elif "max_completion_tokens" in retry_payload and "max_completion_tokens" in err_lower and any(
                k in err_lower for k in ("unsupported", "unknown", "unrecognized", "unexpected", "invalid", "not permitted")
            ):
                retry_payload["max_tokens"] = retry_payload.pop("max_completion_tokens")
                changed = True
            for tkey in ("max_tokens", "max_completion_tokens"):
                if tkey in retry_payload and (
                    tkey in err_lower
                    or "range of max_tokens" in err_lower
                    or "maximum output" in err_lower
                    or "max_output_tokens" in err_lower
                    or "maxoutputtokens" in err_lower
                ):
                    lowered = _step_down_max_tokens(int(retry_payload[tkey] or 0))
                    if lowered is not None:
                        retry_payload[tkey] = lowered
                        changed = True
            if "temperature" in retry_payload and "temperature" in err_lower:
                retry_payload.pop("temperature", None)
                changed = True
            # Progressive fallback when an endpoint returns HTTP 400 without naming the rejected optional parameter
            if not changed:
                if retry_payload.get("reasoning_effort") == "xhigh":
                    retry_payload["reasoning_effort"] = "high"
                    changed = True
                elif "stream_options" in retry_payload:
                    retry_payload.pop("stream_options", None)
                    changed = True
                elif "reasoning_effort" in retry_payload:
                    retry_payload.pop("reasoning_effort", None)
                    changed = True
                elif isinstance(retry_payload.get("messages"), list):
                    stripped_msgs, stripped = _strip_image_detail(retry_payload["messages"])
                    if stripped:
                        retry_payload["messages"] = stripped_msgs
                        changed = True
                if not changed and json_mode and "response_format" in retry_payload:
                    retry_payload.pop("response_format", None)
                    changed = True
                elif not changed and retry_payload.get("stream"):
                    retry_payload.pop("stream", None)
                    retry_payload.pop("stream_options", None)
                    changed = True
                elif not changed:
                    for tkey in ("max_tokens", "max_completion_tokens"):
                        if tkey in retry_payload:
                            lowered = _step_down_max_tokens(int(retry_payload[tkey] or 0))
                            if lowered is not None:
                                retry_payload[tkey] = lowered
                                changed = True
                                break
            if not changed:
                raise
            current_payload = retry_payload

    latency_ms = int((time.monotonic() - started) * 1000)
    choice = doc["choices"][0] if isinstance(doc["choices"][0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    content = _extract_content_text(message)
    reasoning = message.get("reasoning_content") if isinstance(message.get("reasoning_content"), str) else ""
    usage = _extract_usage(doc.get("usage"))
    applied_effort = (
        current_payload.get("reasoning_effort")
        if "reasoning_effort" in current_payload
        else ("high" if "thinking" in current_payload else "off")
    )
    return {
        "content": content,
        "reasoning_content": reasoning,
        "model": normalize_model_id(str(doc.get("model") or req_model)),
        "finish_reason": choice.get("finish_reason"),
        "usage": usage,
        "latency_ms": latency_ms,
        "reasoning_effort": applied_effort,
    }


def test_provider_connection(provider: dict, *, timeout: float = 30.0) -> dict:
    """Send a minimal text ping to verify base_url, API key, and model ID."""
    result = chat_completion(
        provider,
        [{"role": "user", "content": "Reply with exactly: OK"}],
        json_mode=False,
        temperature=None,
        max_tokens=512,
        timeout=timeout,
        allow_thinking=False,
    )
    reply_text = (result["content"] or result["reasoning_content"] or "").strip()[:80]
    return {
        "ok": True,
        "provider_id": provider["id"],
        "name": provider["name"],
        "model": result["model"],
        "latency_ms": result["latency_ms"],
        "reply": reply_text,
        "usage": result["usage"],
    }


def _safe_http_url(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    val = raw.strip()
    if not val or len(val) > 2048:
        return ""
    try:
        parts = urlsplit(val)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.username or parts.password:
        return ""
    return val


def is_gemini_provider(provider: dict) -> bool:
    """Return True when provider points to Google Gemini (or a loopback test twin at /v1beta/openai)."""
    base_url = str(provider.get("base_url") or "").strip()
    if not base_url:
        return False
    parts = urlsplit(base_url)
    host = (parts.hostname or "").lower()
    path = parts.path.rstrip("/").lower()
    return host == "generativelanguage.googleapis.com" or path.endswith("/v1beta/openai")


def is_openai_native_video_model(provider: dict) -> bool:
    """Return True when an OpenAI Responses API model supports native video_read (e.g. gpt-6.3-astra)."""
    if not provider.get("supports_vision", True):
        return False
    base_url = str(provider.get("base_url") or "").strip()
    if not base_url:
        return False
    host = (urlsplit(base_url).hostname or "").lower()
    if host in ("api.deepseek.com", "api.anthropic.com") or is_gemini_provider(provider):
        return False
    if any(h in host for h in ("minimax.cn", "minimax.io", "aliyuncs.com", "openrouter.ai", "volces.com")):
        return False
    low = normalize_model_id(str(provider.get("model") or "")).lower()
    return bool(re.match(r"^(?:gpt-6\.(?:[3-9]|[1-9]\d)|gpt-[7-9])(?:$|[.-])", low))


def _openai_v1_base(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    for suffix in ("/chat/completions", "/responses"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[:-len(suffix)]
    if not cleaned.endswith("/v1"):
        parts = urlsplit(cleaned)
        if not parts.path or parts.path == "/":
            return f"{parts.scheme}://{parts.netloc}/v1"
    return cleaned


def supports_openai_video_url(provider: dict, *, requested_native: bool = False) -> bool:
    """Return True when an OpenAI-compatible endpoint is known or configured to accept video_url."""
    live = live_modalities(provider)
    if live is not None:
        return live[1]
    if not provider.get("supports_vision", True):
        return False
    base_url = str(provider.get("base_url") or "").strip()
    model = str(provider.get("model") or "").lower()
    parts = urlsplit(base_url)
    host = (parts.hostname or "").lower()
    if host in ("api.openai.com", "api.deepseek.com", "api.anthropic.com"):
        return False
    if _is_openrouter_host(host):
        clean_low = normalize_model_id(model).lower()
        if requested_native:
            return True
        bare = clean_low.rsplit("/", 1)[-1].split(":", 1)[0]
        if re.match(r"^(?:gpt-6\.(?:[3-9]|[1-9]\d)|gpt-[7-9])(?:$|[.-])", bare):
            return True
        return any(tok in bare for tok in ("gemini", "qwen2.5-vl", "qwen3-vl", "qwen-vl", "minimax", "video"))
    if any(h in host for h in ("minimax.cn", "minimax.io", "aliyuncs.com", "volces.com")):
        return True
    if is_loopback_base_url(base_url) and any(tok in model for tok in ("minimax", "qwen", "vl", "video")):
        return True
    return False


def _gemini_api_origin(base_url: str) -> str:
    parts = urlsplit(base_url.strip())
    return f"{parts.scheme}://{parts.netloc}"


def _extract_gemini_grounding_sources(grounding_meta: object) -> list[dict]:
    if not isinstance(grounding_meta, dict):
        return []
    chunks = grounding_meta.get("groundingChunks")
    if not isinstance(chunks, list):
        return []
    seen: set[str] = set()
    sources: list[dict] = []
    for ch in chunks:
        if not isinstance(ch, dict):
            continue
        web = ch.get("web")
        if not isinstance(web, dict):
            continue
        uri = _safe_http_url(web.get("uri") or web.get("url"))
        if not uri or uri in seen:
            continue
        seen.add(uri)
        title = str(web.get("title") or uri).strip()[:160]
        sources.append({"title": title, "url": uri})
        if len(sources) >= 6:
            break
    return sources


def _extract_gemini_usage(raw_meta: object) -> dict:
    if not isinstance(raw_meta, dict):
        return {}
    out: dict = {}
    mapping = (
        ("promptTokenCount", "prompt_tokens"),
        ("candidatesTokenCount", "completion_tokens"),
        ("thoughtsTokenCount", "reasoning_tokens"),
        ("totalTokenCount", "total_tokens"),
    )
    for src_k, dst_k in mapping:
        val = raw_meta.get(src_k)
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            out[dst_k] = val
    return out


def _read_gemini_sse(resp, *, deadline: float, cancel_check=None) -> dict:
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    finish_reason: str | None = None
    usage_seen: dict = {}
    sources_seen: list[dict] = []
    seen_urls: set[str] = set()
    total_bytes = 0
    max_stream_bytes = 16 * 1024 * 1024
    got_any_chunk = False
    saw_done = False

    while True:
        if cancel_check is not None and cancel_check():
            raise ProviderCallError("深度分析任务已取消。", "cancelled")
        if time.monotonic() > deadline:
            raise TimeoutError("stream deadline exceeded")
        raw_line = resp.readline(256 * 1024)
        if not raw_line:
            break
        total_bytes += len(raw_line)
        if total_bytes > max_stream_bytes:
            raise ProviderCallError("模型流式响应超出 16 MB 上限。", "invalid_response")
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if not data_str or data_str == "[DONE]":
            if data_str == "[DONE]":
                break
            continue
        try:
            chunk = json.loads(data_str)
        except ValueError:
            continue
        if not isinstance(chunk, dict):
            continue
        if isinstance(chunk.get("error"), dict):
            msg = str(chunk["error"].get("message") or "Gemini 流式接口返回错误").strip()[:240]
            raise ProviderCallError(f"模型接口流式报错：{msg}", "http_error")
        got_any_chunk = True
        if isinstance(chunk.get("usageMetadata"), dict):
            usage_seen = _extract_gemini_usage(chunk["usageMetadata"])
        pfb = chunk.get("promptFeedback")
        if isinstance(pfb, dict) and pfb.get("blockReason"):
            finish_reason = str(pfb["blockReason"]).strip().lower()
        candidates = chunk.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            continue
        cand = candidates[0] if isinstance(candidates[0], dict) else {}
        content_obj = cand.get("content") if isinstance(cand.get("content"), dict) else {}
        parts = content_obj.get("parts") if isinstance(content_obj.get("parts"), list) else []
        for part in parts:
            if not isinstance(part, dict):
                continue
            txt = part.get("text")
            if isinstance(txt, str) and txt:
                if part.get("thought") is True:
                    reasoning_parts.append(txt)
                else:
                    content_parts.append(txt)
        fr = cand.get("finishReason")
        if isinstance(fr, str) and fr:
            finish_reason = "length" if fr.upper() == "MAX_TOKENS" else ("stop" if fr.upper() == "STOP" else fr.lower())
        for src in _extract_gemini_grounding_sources(cand.get("groundingMetadata")):
            if src["url"] not in seen_urls and len(sources_seen) < 6:
                seen_urls.add(src["url"])
                sources_seen.append(src)

    if not got_any_chunk and not content_parts and not reasoning_parts:
        raise ProviderCallError("模型流式响应意外中断，未收到有效内容，请重试。", "network_error")
    if finish_reason is None:
        finish_reason = "incomplete_stream"
    return {
        "content": "".join(content_parts),
        "reasoning_content": "".join(reasoning_parts),
        "finish_reason": finish_reason,
        "usage": usage_seen,
        "web_sources": sources_seen,
    }


def _gemini_http_error(exc: HTTPError) -> ProviderCallError:
    err_bytes = b""
    try:
        err_bytes = exc.read(16384)
    except OSError:
        pass
    finally:
        try:
            exc.close()
        except OSError:
            pass
    detail = _parse_api_error_message(err_bytes)
    suffix = f"（{detail}）" if detail else ""
    if exc.code in (401, 403):
        return ProviderCallError(f"API Key 无效或无权访问该模型{suffix}，请核对配置。", "auth_failed", status=exc.code)
    if exc.code == 404:
        return ProviderCallError(f"Gemini 模型名称不存在{suffix}，请核对配置。", "model_not_found", status=exc.code)
    if exc.code == 429:
        return ProviderCallError(f"API 请求过于频繁或配额已达上限{suffix}，请稍后重试。", "rate_limited", status=exc.code)
    return ProviderCallError(f"模型接口返回 HTTP {exc.code}{suffix}。", "http_error", status=exc.code)


def gemini_native_completion(
    provider: dict,
    *,
    system_prompt: str = "",
    user_text: str,
    video_path: Path | None = None,
    video_fps: float = 2.0,
    json_mode: bool = True,
    reasoning_effort: str | None = None,
    temperature: float | None = 0.3,
    max_tokens: int = 32768,
    enable_google_search: bool = False,
    timeout: float = 600.0,
    cancel_check=None,
) -> dict:
    """Invoke Google Gemini native Files API + streamGenerateContent?alt=sse using stdlib only."""
    origin = _gemini_api_origin(provider["base_url"])
    api_key = provider.get("api_key", "")
    clean_model = normalize_model_id(provider["model"])
    effective_effort = normalize_reasoning_effort(
        reasoning_effort,
        thinking_enabled=bool(provider.get("thinking_enabled", False)),
    )
    context = ssl.create_default_context() if origin.startswith("https://") else None
    opener = build_opener(_KeepAliveHTTPHandler(), _KeepAliveHTTPSHandler(context=context))
    started = time.monotonic()
    deadline = started + timeout

    uploaded_file_name = ""
    uploaded_file_uri = ""
    try:
        if video_path is not None:
            if cancel_check and cancel_check():
                raise ProviderCallError("深度分析任务已取消。", "cancelled")
            video_bytes = Path(video_path).read_bytes()
            size_str = str(len(video_bytes))
            init_headers = {
                "Content-Type": "application/json",
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": size_str,
                "X-Goog-Upload-Header-Content-Type": "video/mp4",
                "User-Agent": f"FrameTrace/{__version__}",
            }
            if api_key:
                init_headers["x-goog-api-key"] = api_key
            init_body = json.dumps({"file": {"display_name": Path(video_path).name[:64]}}).encode("utf-8")
            init_req = Request(f"{origin}/upload/v1beta/files", data=init_body, headers=init_headers, method="POST")
            try:
                with opener.open(init_req, timeout=min(60.0, timeout)) as init_resp:
                    upload_url = init_resp.headers.get("X-Goog-Upload-URL") or init_resp.headers.get("x-goog-upload-url") or ""
            except HTTPError as exc:
                raise _gemini_http_error(exc) from None
            except (URLError, TimeoutError, OSError) as exc:
                raise ProviderCallError(f"无法连接 Gemini 视频上传接口（{type(exc).__name__}）。", "network_error") from None
            if not upload_url:
                raise ProviderCallError("Gemini 视频上传接口未返回会话地址（X-Goog-Upload-URL）。", "invalid_response")

            put_headers = {
                "Content-Length": size_str,
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
                "User-Agent": f"FrameTrace/{__version__}",
            }
            if api_key:
                put_headers["x-goog-api-key"] = api_key
            put_req = Request(upload_url, data=video_bytes, headers=put_headers, method="PUT")
            try:
                with opener.open(put_req, timeout=min(180.0, timeout)) as put_resp:
                    put_doc = json.loads(put_resp.read(1024 * 1024).decode("utf-8"))
            except HTTPError as exc:
                raise _gemini_http_error(exc) from None
            except (URLError, TimeoutError, OSError, ValueError) as exc:
                raise ProviderCallError(f"上传分析代理视频失败（{type(exc).__name__}）。", "network_error") from None

            file_info = put_doc.get("file") if isinstance(put_doc, dict) and isinstance(put_doc.get("file"), dict) else put_doc
            if not isinstance(file_info, dict):
                raise ProviderCallError("Gemini 文件上传返回格式无效。", "invalid_response")
            uploaded_file_name = str(file_info.get("name") or "").strip()
            uploaded_file_uri = str(file_info.get("uri") or "").strip()
            state = str(file_info.get("state") or "ACTIVE").upper()
            if not uploaded_file_uri:
                raise ProviderCallError("Gemini 文件上传未返回有效 fileUri。", "invalid_response")

            poll_deadline = min(deadline, time.monotonic() + 120.0)
            while state == "PROCESSING":
                if cancel_check and cancel_check():
                    raise ProviderCallError("深度分析任务已取消。", "cancelled")
                if time.monotonic() > poll_deadline:
                    raise ProviderCallError("Gemini 云端视频解码等待超时，请重试。", "network_error")
                time.sleep(1.5)
                poll_path = uploaded_file_name if uploaded_file_name.startswith("files/") else f"files/{uploaded_file_name}"
                poll_headers = {"Accept": "application/json", "User-Agent": f"FrameTrace/{__version__}"}
                if api_key:
                    poll_headers["x-goog-api-key"] = api_key
                poll_req = Request(f"{origin}/v1beta/{poll_path}", headers=poll_headers, method="GET")
                try:
                    with opener.open(poll_req, timeout=20.0) as poll_resp:
                        poll_doc = json.loads(poll_resp.read(512 * 1024).decode("utf-8"))
                    p_info = poll_doc.get("file") if isinstance(poll_doc.get("file"), dict) else poll_doc
                    state = str((p_info or {}).get("state") or "ACTIVE").upper()
                except HTTPError as exc:
                    raise _gemini_http_error(exc) from None
                except (URLError, TimeoutError, OSError, ValueError):
                    continue
            if state not in ("ACTIVE", ""):
                raise ProviderCallError(f"Gemini 云端视频处理失败（状态：{state}）。", "http_error")

        level_map = {"low": "LOW", "medium": "MEDIUM", "high": "HIGH", "xhigh": "XHIGH"}
        use_thinking_level: str | None = level_map.get(effective_effort) if effective_effort != "off" else None
        use_json_mime = bool(json_mode)
        use_video_meta = video_path is not None
        use_search = bool(enable_google_search)

        gen_url = f"{origin}/v1beta/models/{clean_model}:streamGenerateContent?alt=sse"
        parsed_stream: dict = {}
        eff_max_output = int(max_tokens)
        for attempt in range(7):
            parts_list: list[dict] = []
            if uploaded_file_uri:
                v_part: dict = {"fileData": {"mimeType": "video/mp4", "fileUri": uploaded_file_uri}}
                if use_video_meta:
                    v_part["videoMetadata"] = {"fps": round(max(0.2, min(float(video_fps), 5.0)), 2)}
                parts_list.append(v_part)
            parts_list.append({"text": user_text})

            gen_cfg: dict = {"maxOutputTokens": eff_max_output}
            if use_json_mime:
                gen_cfg["responseMimeType"] = "application/json"
            if use_thinking_level:
                gen_cfg["thinkingConfig"] = {"thinkingLevel": use_thinking_level, "includeThoughts": True}
            elif temperature is not None:
                gen_cfg["temperature"] = temperature

            req_doc: dict = {
                "contents": [{"role": "user", "parts": parts_list}],
                "generationConfig": gen_cfg,
            }
            if system_prompt:
                req_doc["systemInstruction"] = {"parts": [{"text": system_prompt}]}
            if use_search:
                req_doc["tools"] = [{"google_search": {}}]

            gen_headers = {
                "Content-Type": "application/json",
                "Accept": "text/event-stream, application/json",
                "User-Agent": f"FrameTrace/{__version__}",
            }
            if api_key:
                gen_headers["x-goog-api-key"] = api_key
            gen_req = Request(
                gen_url,
                data=json.dumps(req_doc, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                headers=gen_headers,
                method="POST",
            )
            try:
                with opener.open(gen_req, timeout=min(timeout, STREAM_CHUNK_TIMEOUT)) as gen_resp:
                    ctype = (gen_resp.headers.get("Content-Type") or "").lower()
                    if "text/event-stream" in ctype:
                        parsed_stream = _read_gemini_sse(gen_resp, deadline=deadline, cancel_check=cancel_check)
                    else:
                        raw_doc = json.loads(gen_resp.read(16 * 1024 * 1024).decode("utf-8"))
                        cands = raw_doc.get("candidates") if isinstance(raw_doc, dict) else None
                        cand0 = cands[0] if isinstance(cands, list) and cands and isinstance(cands[0], dict) else {}
                        p_list = (cand0.get("content") or {}).get("parts") or []
                        c_txt = "".join(p.get("text", "") for p in p_list if isinstance(p, dict) and not p.get("thought"))
                        r_txt = "".join(p.get("text", "") for p in p_list if isinstance(p, dict) and p.get("thought"))
                        fr = str(cand0.get("finishReason") or "")
                        parsed_stream = {
                            "content": c_txt,
                            "reasoning_content": r_txt,
                            "finish_reason": "length" if fr.upper() == "MAX_TOKENS" else "stop",
                            "usage": _extract_gemini_usage(raw_doc.get("usageMetadata") if isinstance(raw_doc, dict) else None),
                            "web_sources": _extract_gemini_grounding_sources(cand0.get("groundingMetadata")),
                        }
                break
            except HTTPError as exc:
                call_err = _gemini_http_error(exc)
                if call_err.status != 400 or attempt == 6:
                    raise call_err from None
                err_low = str(call_err).lower()
                lowered = _step_down_max_tokens(eff_max_output)
                if lowered is not None and (
                    "maxoutputtokens" in err_low or "max_output_tokens" in err_low or "maximum output" in err_low
                ):
                    eff_max_output = lowered
                elif use_thinking_level == "XHIGH":
                    use_thinking_level = "HIGH"
                elif use_search and use_json_mime:
                    use_json_mime = False
                elif use_video_meta:
                    use_video_meta = False
                elif use_thinking_level is not None:
                    use_thinking_level = None
                elif lowered is not None:
                    eff_max_output = lowered
                else:
                    raise call_err from None
            except (URLError, TimeoutError, OSError) as exc:
                elapsed = int(round(time.monotonic() - started))
                raise ProviderCallError(f"无法连接 Gemini 原生接口或请求超时（{type(exc).__name__}，已耗时 {elapsed}s）。", "network_error") from None

        cleanup_warning = ""
        if uploaded_file_name:
            del_path = uploaded_file_name if uploaded_file_name.startswith("files/") else f"files/{uploaded_file_name}"
            del_headers = {"User-Agent": f"FrameTrace/{__version__}"}
            if api_key:
                del_headers["x-goog-api-key"] = api_key
            try:
                del_req = Request(f"{origin}/v1beta/{del_path}", headers=del_headers, method="DELETE")
                with opener.open(del_req, timeout=10.0):
                    pass
                uploaded_file_name = ""
            except Exception as del_exc:
                uploaded_file_name = ""
                cleanup_warning = "云端临时视频文件（Gemini Files API）自动删除未确认成功，将按平台默认有效期自动过期销毁。"
                print(f"FrameTrace notice: Gemini file cleanup failed ({type(del_exc).__name__})", file=sys.stderr)

        applied_effort = use_thinking_level.lower() if use_thinking_level else "off"
        out_doc = {
            "content": parsed_stream.get("content", ""),
            "reasoning_content": parsed_stream.get("reasoning_content", ""),
            "model": clean_model,
            "finish_reason": parsed_stream.get("finish_reason"),
            "usage": parsed_stream.get("usage", {}),
            "latency_ms": int((time.monotonic() - started) * 1000),
            "reasoning_effort": applied_effort,
            "web_sources": parsed_stream.get("web_sources", []),
        }
        if cleanup_warning:
            out_doc["cleanup_warning"] = cleanup_warning
        return out_doc
    finally:
        if uploaded_file_name:
            del_path = uploaded_file_name if uploaded_file_name.startswith("files/") else f"files/{uploaded_file_name}"
            del_headers = {"User-Agent": f"FrameTrace/{__version__}"}
            if api_key:
                del_headers["x-goog-api-key"] = api_key
            try:
                del_req = Request(f"{origin}/v1beta/{del_path}", headers=del_headers, method="DELETE")
                with opener.open(del_req, timeout=10.0):
                    pass
            except Exception as del_exc:
                print(f"FrameTrace notice: Gemini file cleanup failed ({type(del_exc).__name__})", file=sys.stderr)


def _openai_responses_usage(raw_usage: object) -> dict:
    if not isinstance(raw_usage, dict):
        return {}
    out: dict = {}
    prompt = raw_usage.get("input_tokens")
    comp = raw_usage.get("output_tokens")
    total = raw_usage.get("total_tokens")
    if isinstance(prompt, int) and not isinstance(prompt, bool):
        out["prompt_tokens"] = prompt
    if isinstance(comp, int) and not isinstance(comp, bool):
        out["completion_tokens"] = comp
    if isinstance(total, int) and not isinstance(total, bool):
        out["total_tokens"] = total
    details = raw_usage.get("output_tokens_details")
    if isinstance(details, dict):
        rt = details.get("reasoning_tokens")
        if isinstance(rt, int) and not isinstance(rt, bool):
            out["reasoning_tokens"] = rt
    return out


def _extract_responses_output_text(resp_obj: object) -> str:
    if not isinstance(resp_obj, dict):
        return ""
    if isinstance(resp_obj.get("output_text"), str) and resp_obj["output_text"]:
        return resp_obj["output_text"]
    parts: list[str] = []
    for item in resp_obj.get("output") or []:
        if not isinstance(item, dict):
            continue
        for block in item.get("content") or []:
            if isinstance(block, dict) and block.get("type") in ("output_text", "text"):
                txt = block.get("text")
                if isinstance(txt, str) and txt:
                    parts.append(txt)
    return "".join(parts)


def _read_openai_responses_stream(resp, *, deadline: float, cancel_check=None) -> dict:
    content_type = (resp.headers.get("Content-Type") or "").lower()
    if "text/event-stream" not in content_type:
        doc = json.loads(resp.read(16 * 1024 * 1024).decode("utf-8"))
        if not isinstance(doc, dict):
            raise ProviderCallError("OpenAI Responses 接口返回了无效 JSON。", "invalid_response")
        status = str(doc.get("status") or "").lower()
        finish = "length" if status == "incomplete" and (doc.get("incomplete_details") or {}).get("reason") == "max_output_tokens" else "stop"
        return {
            "content": _extract_responses_output_text(doc),
            "reasoning_content": "",
            "finish_reason": finish,
            "usage": _openai_responses_usage(doc.get("usage")),
            "model": str(doc.get("model") or ""),
        }

    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    usage: dict = {}
    finish_reason: str | None = None
    model_seen = ""
    completed_text = ""

    for raw_line in resp:
        if cancel_check and cancel_check():
            raise ProviderCallError("深度分析任务已取消。", "cancelled")
        if time.monotonic() > deadline:
            raise ProviderCallError("OpenAI Responses 流式响应总耗时超出上限。", "timeout")
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line or not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            ev = json.loads(payload)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("type") or "")
        if ev_type == "response.output_text.delta":
            delta = ev.get("delta")
            if isinstance(delta, str) and delta:
                text_parts.append(delta)
        elif ev_type == "response.reasoning_summary_text.delta":
            delta = ev.get("delta")
            if isinstance(delta, str) and delta:
                reasoning_parts.append(delta)
        elif ev_type in ("response.completed", "response.incomplete"):
            r_obj = ev.get("response") if isinstance(ev.get("response"), dict) else {}
            if isinstance(r_obj.get("model"), str) and r_obj["model"]:
                model_seen = r_obj["model"]
            u = _openai_responses_usage(r_obj.get("usage"))
            if u:
                usage = u
            fallback_txt = _extract_responses_output_text(r_obj)
            if fallback_txt:
                completed_text = fallback_txt
            if ev_type == "response.incomplete":
                reason = str((r_obj.get("incomplete_details") or {}).get("reason") or "")
                finish_reason = "length" if reason == "max_output_tokens" else (reason or "incomplete")
            else:
                finish_reason = "stop"
        elif ev_type in ("error", "response.failed"):
            err_obj = ev.get("error") or (ev.get("response") or {}).get("error") or {}
            msg = str(err_obj.get("message") or ev.get("message") or "OpenAI Responses 流式推理失败。")[:300]
            raise ProviderCallError(f"OpenAI Responses 接口返回错误：{msg}", "upstream_error")

    content = "".join(text_parts) or completed_text
    if not content and finish_reason is None:
        raise ProviderCallError("OpenAI Responses 流式连接提前中断，未收到完整输出。", "incomplete_stream")
    return {
        "content": content,
        "reasoning_content": "".join(reasoning_parts),
        "finish_reason": finish_reason or "incomplete_stream",
        "usage": usage,
        "model": model_seen,
    }


def _multipart_file_body(file_name: str, file_bytes: bytes, *, purpose: str = "user_data") -> tuple[str, bytes]:
    boundary = f"----FrameTraceBoundary{uuid.uuid4().hex}"
    safe_name = re.sub(r'["\\\r\n]', "_", file_name or "analysis-proxy.mp4")[:80]
    parts = [
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="purpose"\r\n\r\n'
        f"{purpose}\r\n".encode("utf-8"),
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
        f"Content-Type: video/mp4\r\n\r\n".encode("utf-8"),
        file_bytes,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


def openai_responses_video_completion(
    provider: dict,
    *,
    system_prompt: str = "",
    user_text: str,
    video_path: Path,
    json_mode: bool = True,
    reasoning_effort: str | None = None,
    max_tokens: int = 32768,
    timeout: float = 600.0,
    cancel_check=None,
) -> dict:
    """Invoke OpenAI Files API (purpose=user_data) + Responses API (/v1/responses, video_read)."""
    v1_base = _openai_v1_base(provider["base_url"])
    api_key = provider.get("api_key", "")
    clean_model = normalize_model_id(provider["model"])
    effective_effort = normalize_reasoning_effort(
        reasoning_effort,
        thinking_enabled=bool(provider.get("thinking_enabled", False)),
    )
    context = ssl.create_default_context() if v1_base.startswith("https://") else None
    opener = build_opener(_KeepAliveHTTPHandler(), _KeepAliveHTTPSHandler(context=context))
    started = time.monotonic()
    deadline = started + timeout
    auth_headers = {"User-Agent": f"FrameTrace/{__version__}"}
    if api_key:
        auth_headers["Authorization"] = f"Bearer {api_key}"

    uploaded_file_id = ""
    try:
        if cancel_check and cancel_check():
            raise ProviderCallError("深度分析任务已取消。", "cancelled")
        video_bytes = Path(video_path).read_bytes()
        ctype, body = _multipart_file_body(Path(video_path).name, video_bytes, purpose="user_data")
        upload_req = Request(
            f"{v1_base}/files",
            data=body,
            headers={**auth_headers, "Content-Type": ctype, "Content-Length": str(len(body))},
            method="POST",
        )
        try:
            with opener.open(upload_req, timeout=min(180.0, timeout)) as up_resp:
                up_doc = json.loads(up_resp.read(1024 * 1024).decode("utf-8"))
        except HTTPError as exc:
            try:
                raw_err = exc.read(16384)
            finally:
                try:
                    exc.close()
                except OSError:
                    pass
            detail = _parse_api_error_message(raw_err) or f"HTTP {exc.code}"
            raise ProviderCallError(f"OpenAI 视频文件上传失败（HTTP {exc.code}）：{detail}", "upstream_error", status=exc.code) from None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise ProviderCallError(f"无法连接 OpenAI 文件上传接口（{type(exc).__name__}）。", "network_error") from None

        uploaded_file_id = str(up_doc.get("id") or "").strip() if isinstance(up_doc, dict) else ""
        if not uploaded_file_id:
            raise ProviderCallError("OpenAI 文件上传接口未返回有效 file_id。", "invalid_response")

        eff_max_output = max(256, min(int(max_tokens), 65536))
        use_effort: str | None = effective_effort if effective_effort != "off" else None
        use_json_format = bool(json_mode)
        parsed_stream: dict | None = None

        for _attempt in range(6):
            if cancel_check and cancel_check():
                raise ProviderCallError("深度分析任务已取消。", "cancelled")
            req_doc: dict = {
                "model": clean_model,
                "tools": [{"type": "video_read", "execution": "server"}],
                "input": [{
                    "role": "user",
                    "content": [
                        {"type": "input_video_reference", "file_id": uploaded_file_id, "execution": "server"},
                        {"type": "input_text", "text": user_text},
                    ],
                }],
                "max_output_tokens": eff_max_output,
                "stream": True,
            }
            if system_prompt:
                req_doc["instructions"] = system_prompt
            if use_json_format:
                req_doc["text"] = {"format": {"type": "json_object"}}
            if use_effort:
                req_doc["reasoning"] = {"effort": use_effort}

            req_bytes = json.dumps(req_doc, ensure_ascii=False).encode("utf-8")
            resp_req = Request(
                f"{v1_base}/responses",
                data=req_bytes,
                headers={**auth_headers, "Content-Type": "application/json", "Accept": "text/event-stream"},
                method="POST",
            )
            try:
                remaining = max(30.0, deadline - time.monotonic())
                with opener.open(resp_req, timeout=min(300.0, remaining)) as resp:
                    parsed_stream = _read_openai_responses_stream(resp, deadline=deadline, cancel_check=cancel_check)
                break
            except HTTPError as exc:
                try:
                    raw_err = exc.read(16384)
                finally:
                    try:
                        exc.close()
                    except OSError:
                        pass
                detail = _parse_api_error_message(raw_err) or f"HTTP {exc.code}"
                err_low = detail.lower()
                call_err = ProviderCallError(
                    f"OpenAI Responses 视频接口返回 HTTP {exc.code}：{detail}",
                    "upstream_error",
                    status=exc.code,
                )
                if exc.code != 400:
                    raise call_err from None
                lowered = _step_down_max_tokens(eff_max_output)
                if lowered is not None and ("max_output_tokens" in err_low or "maximum" in err_low):
                    eff_max_output = lowered
                elif use_effort == "xhigh":
                    use_effort = "high"
                elif use_effort is not None and "reasoning" in err_low:
                    use_effort = None
                elif use_json_format and ("json_object" in err_low or "text.format" in err_low):
                    use_json_format = False
                else:
                    raise call_err from None
            except (URLError, TimeoutError, OSError) as exc:
                elapsed = int(round(time.monotonic() - started))
                raise ProviderCallError(f"无法连接 OpenAI Responses 接口或超时（{type(exc).__name__}，已耗时 {elapsed}s）。", "network_error") from None

        if parsed_stream is None:
            raise ProviderCallError("OpenAI Responses 视频推理未返回结果。", "invalid_response")
        cleanup_warning = ""
        if uploaded_file_id:
            try:
                del_req = Request(f"{v1_base}/files/{uploaded_file_id}", headers=auth_headers, method="DELETE")
                with opener.open(del_req, timeout=15.0):
                    pass
                uploaded_file_id = ""
            except Exception as del_exc:
                uploaded_file_id = ""
                cleanup_warning = "云端临时视频文件（OpenAI Files API）自动删除未确认成功，可前往平台后台核查。"
                print(f"FrameTrace notice: OpenAI file cleanup failed ({type(del_exc).__name__})", file=sys.stderr)
        out_doc = {
            "content": parsed_stream.get("content", ""),
            "reasoning_content": parsed_stream.get("reasoning_content", ""),
            "model": parsed_stream.get("model") or clean_model,
            "finish_reason": parsed_stream.get("finish_reason"),
            "usage": parsed_stream.get("usage", {}),
            "latency_ms": int((time.monotonic() - started) * 1000),
            "reasoning_effort": use_effort or "off",
        }
        if cleanup_warning:
            out_doc["cleanup_warning"] = cleanup_warning
        return out_doc
    finally:
        pending_error = sys.exception()
        if uploaded_file_id:
            try:
                del_req = Request(f"{v1_base}/files/{uploaded_file_id}", headers=auth_headers, method="DELETE")
                with opener.open(del_req, timeout=15.0):
                    pass
            except Exception as del_exc:
                if isinstance(pending_error, ProviderCallError):
                    pending_error.cleanup_warning = "云端临时视频文件（OpenAI Files API）自动删除未确认成功，可前往平台后台核查。"
                print(f"FrameTrace notice: OpenAI file cleanup failed ({type(del_exc).__name__})", file=sys.stderr)
