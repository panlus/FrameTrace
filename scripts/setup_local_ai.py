"""In-place initializer for FrameTrace local AI preprocessing/transcription and optional Douyin sidecar.

Creates machine-local virtual environments (`tools/analysis/.venv` and optionally `tools/douyin-api/.venv`)
on the end user's device so `pyvenv.cfg` never contains stale build-host paths, and automatically selects
NVIDIA CUDA (`cu128`), Apple Silicon / macOS, or lightweight CPU PyTorch & ONNX Runtime wheels.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
MAC_APP = sys.platform == "darwin" and ROOT.parts[-3:] == ("Contents", "Resources", "FrameTrace")

AUDIOREAD = "audioread>=3.0"
M2_M3_COMMON_PACKAGES = (
    "scenedetect-headless>=0.6.4",
    "av>=14.0.0",
    "transnetv2-pytorch>=1.0.4",
    "faster-whisper>=1.1.0",
    "audio-separator>=0.30.0",
    AUDIOREAD,
)


def detect_compute_backend() -> dict[str, str]:
    """Detect NVIDIA GPU (CUDA), macOS (MPS/CPU), or Windows/Linux CPU."""
    if sys.platform == "darwin":
        arch = platform.machine().lower()
        label = "Apple Silicon (MPS / CPU)" if arch in ("arm64", "aarch64") else f"macOS ({arch})"
        return {"backend": "macos", "label": label, "gpu_name": ""}

    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi is None and os.name == "nt":
        candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/nvidia-smi.exe"
        if candidate.is_file():
            nvidia_smi = str(candidate)

    if nvidia_smi:
        try:
            proc = subprocess.run(
                [nvidia_smi, "--query-gpu=name,driver_version", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
            if proc.returncode == 0:
                first_line = next((ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()), "")
                if first_line:
                    gpu_name = first_line.split(",", 1)[0].strip()
                    return {
                        "backend": "cuda",
                        "label": f"NVIDIA CUDA GPU ({gpu_name})",
                        "gpu_name": gpu_name,
                    }
        except (OSError, subprocess.SubprocessError):
            pass

    return {"backend": "cpu", "label": "CPU 通用模式（未检测到 NVIDIA 独显）", "gpu_name": ""}


def select_base_python(workspace: Path) -> Path:
    """Prefer bundled Python 3.12 runtime on Windows, otherwise keep the interpreter selected by the caller."""
    if os.name == "nt":
        bundled = workspace / "runtime/python/python.exe"
        if bundled.is_file():
            return bundled.resolve()
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            py312 = Path(local_app) / "Programs/Python/Python312/python.exe"
            if py312.is_file():
                return py312.resolve()
    return Path(sys.executable).resolve()


def _venv_python_path(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def build_install_plan(workspace: Path, *, backend: str, include_analysis: bool = True, include_douyin: bool = False) -> list[dict]:
    """Build deterministic command steps (testable offline via --dry-run)."""
    base_py = select_base_python(workspace)
    steps: list[dict] = []

    if include_analysis:
        analysis_venv = workspace / "tools/analysis/.venv"
        venv_py = _venv_python_path(analysis_venv)
        steps.append({
            "title": "创建本地 AI 镜头切分与语音转录虚拟环境 (tools/analysis/.venv)",
            "cmd": [str(base_py), "-m", "venv", str(analysis_venv)],
        })
        steps.append({
            "title": "升级虚拟环境 pip",
            "cmd": [str(venv_py), "-m", "pip", "install", "--upgrade", "pip"],
        })
        if backend == "cuda":
            steps.append({
                "title": "安装 PyTorch CUDA 12.8 GPU 加速运行时",
                "cmd": [
                    str(venv_py), "-m", "pip", "install",
                    "torch", "torchvision",
                    "--index-url", "https://download.pytorch.org/whl/cu128",
                ],
            })
            onnx_pkg = "onnxruntime-gpu"
        elif backend == "cpu" and os.name == "nt":
            steps.append({
                "title": "安装 PyTorch 轻量 CPU 运行时",
                "cmd": [
                    str(venv_py), "-m", "pip", "install",
                    "torch", "torchvision",
                    "--index-url", "https://download.pytorch.org/whl/cpu",
                ],
            })
            onnx_pkg = "onnxruntime"
        else:
            steps.append({
                "title": "安装 PyTorch 运行时",
                "cmd": [str(venv_py), "-m", "pip", "install", "torch", "torchvision"],
            })
            onnx_pkg = "onnxruntime"

        steps.append({
            "title": "安装镜头切分与 Whisper 语音/人声分离组件",
            "cmd": [str(venv_py), "-m", "pip", "install", *M2_M3_COMMON_PACKAGES, onnx_pkg],
        })

    if include_douyin:
        douyin_root = workspace / "tools/douyin-api"
        douyin_venv = douyin_root / ".venv"
        dy_py = _venv_python_path(douyin_venv)
        steps.append({
            "title": "创建可选抖音解析虚拟环境 (tools/douyin-api/.venv)",
            "cmd": [str(base_py), "-m", "venv", str(douyin_venv)],
        })
        steps.append({
            "title": "安装抖音解析组件依赖",
            "cmd": [str(dy_py), "-m", "pip", "install", "--upgrade", "pip", str(douyin_root)],
        })

    return steps


def _check_analysis_components(venv_dir: Path, workspace: Path) -> tuple[bool, list[str]]:
    """Verify shot-detection, ASR, vocal-separation, and worker entrypoints separately."""
    code_root = ROOT if MAC_APP else workspace
    venv_py = _venv_python_path(venv_dir)
    if not venv_py.is_file():
        return False, ["tools/analysis/.venv"]
    check_code = (
        "import importlib, json, sys\n"
        "missing = []\n"
        "for mod, label in [\n"
        "    ('scenedetect', 'PySceneDetect 镜头切分'),\n"
        "    ('av', 'PyAV 视频解码'),\n"
        "    ('torch', 'PyTorch 深度学习运行时'),\n"
        "    ('transnetv2_pytorch', 'TransNetV2 深度切镜'),\n"
        "    ('faster_whisper', 'Faster-Whisper 语音转录'),\n"
        "    ('audioread', 'audioread 音频读取'),\n"
        "    ('audio_separator.separator', 'Audio-Separator 人声分离'),\n"
        "    ('onnxruntime', 'ONNX Runtime 推理引擎'),\n"
        "]:\n"
        "    try:\n"
        "        module = importlib.import_module(mod)\n"
        "        if mod == 'audio_separator.separator' and not callable(getattr(module, 'Separator', None)):\n"
        "            missing.append(label)\n"
        "        elif mod == 'audio_separator.separator':\n"
        "            from frametrace.transcribe_worker import check_vocal_imports\n"
        "            check_vocal_imports()\n"
        "    except Exception:\n"
        "        missing.append(label)\n"
        "print(json.dumps({'missing': missing}, ensure_ascii=True))\n"
    )
    try:
        proc = subprocess.run(
            [str(venv_py), "-X", "utf8", "-B", "-c", check_code],
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONNOUSERSITE": "1"},
            cwd=code_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
        if proc.returncode != 0:
            return False, ["分析环境自检失败"]
        doc = __import__("json").loads((proc.stdout or "").strip().splitlines()[-1])
        missing = list(doc.get("missing") or [])
        for worker_name in ("scene_worker.py", "transcribe_worker.py"):
            if not (code_root / "frametrace" / worker_name).is_file():
                missing.append(worker_name)
        return len(missing) == 0, missing
    except Exception:
        return False, ["分析环境无法启动"]


def _venv_looks_healthy(venv_dir: Path, required_pkg: str) -> bool:
    venv_py = _venv_python_path(venv_dir)
    if not venv_py.is_file():
        return False
    try:
        proc = subprocess.run(
            [str(venv_py), "-c", f"import {required_pkg}; print('OK')"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return proc.returncode == 0 and "OK" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FrameTrace 本地 AI 分析环境与可选抖音环境就地初始化工具")
    parser.add_argument("--workspace", type=str, default=str(ROOT), help="FrameTrace 安装根目录")
    parser.add_argument("--backend", choices=("auto", "cuda", "cpu", "macos"), default="auto", help="计算后端（默认自动检测）")
    parser.add_argument("--with-douyin", action="store_true", help="同时初始化可选抖音解析环境")
    parser.add_argument("--douyin-only", action="store_true", help="仅初始化可选抖音解析环境")
    parser.add_argument("--force", action="store_true", help="即使环境已存在也强制重建")
    parser.add_argument("--pause-on-error", action="store_true", help="失败时暂停显示补装说明（供安装向导调用）")
    parser.add_argument("--dry-run", action="store_true", help="仅输出检测到的硬件与安装计划，不实际联网安装")
    args = parser.parse_args(argv)

    workspace = Path(args.workspace).resolve()
    hw = detect_compute_backend()
    backend = hw["backend"] if args.backend == "auto" else args.backend
    include_analysis = not args.douyin_only
    include_douyin = bool(args.with_douyin or args.douyin_only)

    print("============================================================")
    print(" FrameTrace 帧迹 · 本地 AI 环境就地初始化向导")
    print("============================================================")
    print(f"安装目录 : {workspace}")
    print(f"基础解释器: {select_base_python(workspace)}")
    print(f"硬件检测 : {hw['label']} -> 采用后端 [{backend}]")

    missing_items = []
    if include_analysis and not args.force and not args.dry_run:
        analysis_venv = workspace / "tools/analysis/.venv"
        healthy, missing_items = _check_analysis_components(analysis_venv, workspace)
        if healthy:
            print("检测到 tools/analysis/.venv 全部切镜、转录与人声分离组件均已就绪，跳过重复安装（如需重装请加 --force）。")
            include_analysis = False
        elif analysis_venv.is_dir():
            print(f"检测到 tools/analysis/.venv 缺少组件（{', '.join(missing_items)}），将自动补齐...")

    if include_douyin and (workspace / "tools/douyin-api/guest/httpx/__init__.py").is_file():
        print("已内置抖音公开作品解析组件。")
        if args.douyin_only:
            return 0
        include_douyin = False
    if include_douyin and not (workspace / "tools/douyin-api/pyproject.toml").is_file():
        print("提示：当前分发包未包含 tools/douyin-api 源码目录，已跳过抖音解析环境初始化。")
        if args.douyin_only:
            return 1
        include_douyin = False
    elif include_douyin and not args.force and not args.dry_run:
        douyin_venv = workspace / "tools/douyin-api/.venv"
        if _venv_looks_healthy(douyin_venv, "dtk"):
            print("检测到 tools/douyin-api/.venv 已就绪且工作正常，跳过重复安装。")
            include_douyin = False

    steps = build_install_plan(
        workspace,
        backend=backend,
        include_analysis=include_analysis,
        include_douyin=include_douyin,
    )
    if "audioread 音频读取" in missing_items:
        # Missing module files with surviving dist-info otherwise count as already installed.
        steps.insert(2, {
            "title": "修复人声分离的 audioread 音频读取组件",
            "cmd": [str(_venv_python_path(analysis_venv)), "-m", "pip", "install",
                    "--force-reinstall", "--no-deps", AUDIOREAD],
        })
    if not steps:
        print("所有请求的环境均已就绪，无需执行额外安装。")
        return 0

    if args.dry_run:
        for idx, step in enumerate(steps, start=1):
            print(f"[Dry-Run {idx}/{len(steps)}] {step['title']}")
            print("  $", " ".join(step["cmd"]))
        return 0

    if include_analysis and args.force and (workspace / "tools/analysis/.venv").is_dir():
        shutil.rmtree(workspace / "tools/analysis/.venv", ignore_errors=True)
    if include_douyin and args.force and (workspace / "tools/douyin-api/.venv").is_dir():
        shutil.rmtree(workspace / "tools/douyin-api/.venv", ignore_errors=True)

    if include_analysis:
        (workspace / "tools/analysis/cache").mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTHONNOUSERSITE", None)

    for idx, step in enumerate(steps, start=1):
        print(f"\n[{idx}/{len(steps)}] {step['title']} ...")
        proc = subprocess.run(step["cmd"], cwd=workspace, env=env)
        if proc.returncode != 0:
            print(f"\n步骤失败（退出码 {proc.returncode}）：{step['title']}", file=sys.stderr)
            print("提示：FrameTrace 主程序已安装完成，基础视频采集与下载不受影响。", file=sys.stderr)
            retry = "setup-local-ai.cmd --douyin-only" if args.douyin_only else "setup-local-ai.cmd"
            if os.name != "nt":
                retry = "./setup-macos.command"
            print("请检查网络连接后从菜单栏重新安装本地 AI。" if MAC_APP else
                  f"请检查网络连接后，在安装目录运行 {retry} 补装。", file=sys.stderr)
            if args.pause_on_error:
                try:
                    input("\n按回车键继续完成安装向导...")
                except EOFError:
                    pass
            return proc.returncode

    if include_analysis:
        healthy, missing_after = _check_analysis_components(workspace / "tools/analysis/.venv", workspace)
        if not healthy:
            print(f"\n安装后自检未全部通过，仍缺少：{', '.join(missing_after)}", file=sys.stderr)
            retry = "setup-local-ai.cmd" if os.name == "nt" else "./setup-macos.command（本地 AI 选 y）"
            print("请从菜单栏重新安装本地 AI。" if MAC_APP else f"请重新运行 {retry} 补装。", file=sys.stderr)
            if args.pause_on_error:
                try:
                    input("\n按回车键继续完成安装向导...")
                except EOFError:
                    pass
            return 1

    if include_douyin and not _venv_looks_healthy(workspace / "tools/douyin-api/.venv", "dtk"):
        retry = "setup-local-ai.cmd --douyin-only" if os.name == "nt" else "./setup-macos.command"
        print(f"抖音组件自检未通过，请重新运行 {retry} 补装。", file=sys.stderr)
        if args.pause_on_error:
            try:
                input("按回车键继续完成安装向导...")
            except EOFError:
                pass
        return 1
    print("\n============================================================")
    if args.douyin_only:
        print(" 抖音解析组件安装完成。请按说明配置抖音 Cookie 后重启 FrameTrace。")
    else:
        print(" 本地环境初始化完成！现在启动或刷新 FrameTrace 即可使用本地切镜头与语音转录。")
    print("============================================================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
