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


def detect_compute_backend(*, english: bool = False) -> dict[str, str]:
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

    label = "CPU mode (no NVIDIA GPU detected)" if english else "CPU 通用模式（未检测到 NVIDIA 独显）"
    return {"backend": "cpu", "label": label, "gpu_name": ""}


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


def build_install_plan(
    workspace: Path, *, backend: str, include_analysis: bool = True,
    include_douyin: bool = False, english: bool = False,
) -> list[dict]:
    """Build deterministic command steps (testable offline via --dry-run)."""
    base_py = select_base_python(workspace)
    steps: list[dict] = []

    if include_analysis:
        analysis_venv = workspace / "tools/analysis/.venv"
        venv_py = _venv_python_path(analysis_venv)
        steps.append({
            "title": ("Create the local AI environment (tools/analysis/.venv)"
                      if english else "创建本地 AI 镜头切分与语音转录虚拟环境 (tools/analysis/.venv)"),
            "cmd": [str(base_py), "-m", "venv", str(analysis_venv)],
        })
        steps.append({
            "title": "Update pip in the virtual environment" if english else "升级虚拟环境 pip",
            "cmd": [str(venv_py), "-m", "pip", "install", "--upgrade", "pip"],
        })
        if backend == "cuda":
            steps.append({
                "title": ("Install PyTorch with CUDA 12.8 GPU support"
                          if english else "安装 PyTorch CUDA 12.8 GPU 加速运行时"),
                "cmd": [
                    str(venv_py), "-m", "pip", "install",
                    "torch", "torchvision",
                    "--index-url", "https://download.pytorch.org/whl/cu128",
                ],
            })
            onnx_pkg = "onnxruntime-gpu"
        elif backend == "cpu" and os.name == "nt":
            steps.append({
                "title": "Install the CPU-only PyTorch runtime" if english else "安装 PyTorch 轻量 CPU 运行时",
                "cmd": [
                    str(venv_py), "-m", "pip", "install",
                    "torch", "torchvision",
                    "--index-url", "https://download.pytorch.org/whl/cpu",
                ],
            })
            onnx_pkg = "onnxruntime"
        else:
            steps.append({
                "title": "Install PyTorch" if english else "安装 PyTorch 运行时",
                "cmd": [str(venv_py), "-m", "pip", "install", "torch", "torchvision"],
            })
            onnx_pkg = "onnxruntime"

        steps.append({
            "title": ("Install shot detection, Whisper transcription and vocal separation"
                      if english else "安装镜头切分与 Whisper 语音/人声分离组件"),
            "cmd": [str(venv_py), "-m", "pip", "install", *M2_M3_COMMON_PACKAGES, onnx_pkg],
        })

    if include_douyin:
        douyin_root = workspace / "tools/douyin-api"
        douyin_venv = douyin_root / ".venv"
        dy_py = _venv_python_path(douyin_venv)
        steps.append({
            "title": ("Create the optional Douyin environment (tools/douyin-api/.venv)"
                      if english else "创建可选抖音解析虚拟环境 (tools/douyin-api/.venv)"),
            "cmd": [str(base_py), "-m", "venv", str(douyin_venv)],
        })
        steps.append({
            "title": "Install Douyin dependencies" if english else "安装抖音解析组件依赖",
            "cmd": [str(dy_py), "-m", "pip", "install", "--upgrade", "pip", str(douyin_root)],
        })

    return steps


def _analysis_labels(english: bool) -> dict[str, str]:
    return {
        "scenedetect": "PySceneDetect shot detection" if english else "PySceneDetect 镜头切分",
        "av": "PyAV video decoding" if english else "PyAV 视频解码",
        "torch": "PyTorch runtime" if english else "PyTorch 深度学习运行时",
        "transnetv2_pytorch": "TransNetV2 shot detection" if english else "TransNetV2 深度切镜",
        "faster_whisper": "Faster-Whisper transcription" if english else "Faster-Whisper 语音转录",
        "audioread": "audioread audio input" if english else "audioread 音频读取",
        "audio_separator.separator": "Audio-Separator vocal separation" if english else "Audio-Separator 人声分离",
        "onnxruntime": "ONNX Runtime inference" if english else "ONNX Runtime 推理引擎",
    }


def _check_analysis_components(
    venv_dir: Path, workspace: Path, *, english: bool = False,
) -> tuple[bool, list[str]]:
    """Verify shot-detection, ASR, vocal-separation, and worker entrypoints separately."""
    code_root = ROOT if MAC_APP else workspace
    venv_py = _venv_python_path(venv_dir)
    if not venv_py.is_file():
        return False, ["tools/analysis/.venv"]
    check_code = (
        "import importlib, json, sys\n"
        "missing = []\n"
        f"for mod, label in {_analysis_labels(english)!r}.items():\n"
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
            return False, ["Local AI check failed" if english else "分析环境自检失败"]
        doc = __import__("json").loads((proc.stdout or "").strip().splitlines()[-1])
        missing = list(doc.get("missing") or [])
        for worker_name in ("scene_worker.py", "transcribe_worker.py"):
            if not (code_root / "frametrace" / worker_name).is_file():
                missing.append(worker_name)
        return len(missing) == 0, missing
    except Exception:
        return False, ["Could not start the local AI environment" if english else "分析环境无法启动"]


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


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    # Resolve the language before printing --help. The installer can override
    # it for this run without changing the user's application preference.
    selector = argparse.ArgumentParser(add_help=False)
    location = selector.add_argument("--workspace", default=str(ROOT))
    selector.add_argument("--language", choices=("zh", "en"), help=argparse.SUPPRESS)
    options, _ = selector.parse_known_args(argv)
    language = options.language
    if language is None:
        from frametrace.settings import desktop_language
        language = desktop_language(Path(options.workspace).resolve() / "data")

    english = language == "en"
    location.help = "FrameTrace installation directory" if english else "FrameTrace 安装根目录"
    parser = argparse.ArgumentParser(
        parents=[selector],
        description=("Set up local AI and optional Douyin support for FrameTrace"
                     if english else "FrameTrace 本地 AI 分析环境与可选抖音环境就地初始化工具"),
    )
    parser.set_defaults(language=language)
    parser.add_argument("--backend", choices=("auto", "cuda", "cpu", "macos"), default="auto",
                        help="Compute backend (default: auto)" if english else "计算后端（默认自动检测）")
    parser.add_argument("--with-douyin", action="store_true",
                        help="Also set up Douyin support" if english else "同时初始化可选抖音解析环境")
    parser.add_argument("--douyin-only", action="store_true",
                        help="Set up Douyin support only" if english else "仅初始化可选抖音解析环境")
    parser.add_argument("--force", action="store_true",
                        help="Rebuild existing environments" if english else "即使环境已存在也强制重建")
    parser.add_argument("--pause-on-error", action="store_true",
                        help="Wait for Enter after a failure" if english else "失败时暂停显示补装说明（供安装向导调用）")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show hardware and planned commands without installing anything"
                        if english else "仅输出检测到的硬件与安装计划，不实际联网安装")
    return parser.parse_args(argv)


def _pause_on_error(args: argparse.Namespace) -> None:
    if args.pause_on_error:
        try:
            input("\nPress Enter to continue setup..." if args.language == "en" else "\n按回车键继续完成安装向导...")
        except EOFError:
            pass


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    english = args.language == "en"
    workspace = Path(args.workspace).resolve()
    hw = detect_compute_backend(english=english)
    backend = hw["backend"] if args.backend == "auto" else args.backend
    include_analysis = not args.douyin_only
    include_douyin = bool(args.with_douyin or args.douyin_only)

    print("============================================================")
    print(" FrameTrace · Local AI setup" if english else " FrameTrace 帧迹 · 本地 AI 环境就地初始化向导")
    print("============================================================")
    print("Installation directory:" if english else "安装目录：", workspace)
    print("Base interpreter:" if english else "基础解释器：", select_base_python(workspace))
    print(f"Hardware: {hw['label']} -> Backend [{backend}]" if english else f"硬件检测：{hw['label']} -> 采用后端 [{backend}]")

    missing_items = []
    if include_analysis and not args.force and not args.dry_run:
        analysis_venv = workspace / "tools/analysis/.venv"
        healthy, missing_items = _check_analysis_components(analysis_venv, workspace, english=english)
        if healthy:
            print("Shot detection, transcription and vocal separation are ready in tools/analysis/.venv. "
                  "Use --force to reinstall." if english else
                  "检测到 tools/analysis/.venv 全部切镜、转录与人声分离组件均已就绪，跳过重复安装（如需重装请加 --force）。")
            include_analysis = False
        elif analysis_venv.is_dir():
            missing = ", ".join(missing_items)
            print(f"Repairing missing components in tools/analysis/.venv ({missing})..." if english else
                  f"检测到 tools/analysis/.venv 缺少组件（{missing}），将自动补齐...")

    if include_douyin and (workspace / "tools/douyin-api/guest/httpx/__init__.py").is_file():
        print("Support for public Douyin posts is built in." if english else "已内置抖音公开作品解析组件。")
        if args.douyin_only:
            return 0
        include_douyin = False
    if include_douyin and not (workspace / "tools/douyin-api/pyproject.toml").is_file():
        print("This package does not include tools/douyin-api. Skipping Douyin setup." if english else
              "提示：当前分发包未包含 tools/douyin-api 源码目录，已跳过抖音解析环境初始化。")
        if args.douyin_only:
            return 1
        include_douyin = False
    elif include_douyin and not args.force and not args.dry_run:
        douyin_venv = workspace / "tools/douyin-api/.venv"
        if _venv_looks_healthy(douyin_venv, "dtk"):
            print("Douyin support is ready in tools/douyin-api/.venv. Skipping installation." if english else
                  "检测到 tools/douyin-api/.venv 已就绪且工作正常，跳过重复安装。")
            include_douyin = False

    steps = build_install_plan(
        workspace,
        backend=backend,
        include_analysis=include_analysis,
        include_douyin=include_douyin,
        english=english,
    )
    if _analysis_labels(english)["audioread"] in missing_items:
        # Missing module files with surviving dist-info otherwise count as already installed.
        steps.insert(2, {
            "title": "Repair audioread for vocal separation" if english else "修复人声分离的 audioread 音频读取组件",
            "cmd": [str(_venv_python_path(analysis_venv)), "-m", "pip", "install",
                    "--force-reinstall", "--no-deps", AUDIOREAD],
        })
    if not steps:
        print("All requested components are ready. Nothing to install." if english else
              "所有请求的环境均已就绪，无需执行额外安装。")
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
            print(f"\nStep failed (exit code {proc.returncode}): {step['title']}" if english else
                  f"\n步骤失败（退出码 {proc.returncode}）：{step['title']}", file=sys.stderr)
            print("FrameTrace is installed. You can still save and download videos." if english else
                  "提示：FrameTrace 主程序已安装完成，基础视频采集与下载不受影响。", file=sys.stderr)
            if MAC_APP:
                print("Check your network connection and reinstall local AI from the menu bar." if english else
                      "请检查网络连接后从菜单栏重新安装本地 AI。", file=sys.stderr)
            else:
                retry = "setup-local-ai.cmd --douyin-only" if args.douyin_only else "setup-local-ai.cmd"
                if os.name != "nt":
                    retry = "./setup-macos.command"
                print(f"Check your network connection and run {retry} in the installation directory." if english else
                      f"请检查网络连接后，在安装目录运行 {retry} 补装。", file=sys.stderr)
            _pause_on_error(args)
            return proc.returncode

    if include_analysis:
        healthy, missing_after = _check_analysis_components(workspace / "tools/analysis/.venv", workspace, english=english)
        if not healthy:
            missing = ", ".join(missing_after)
            print(f"\nPost-install check failed. Still missing: {missing}" if english else
                  f"\n安装后自检未全部通过，仍缺少：{missing}", file=sys.stderr)
            if MAC_APP:
                print("Reinstall local AI from the menu bar." if english else "请从菜单栏重新安装本地 AI。", file=sys.stderr)
            else:
                retry = "setup-local-ai.cmd" if os.name == "nt" else (
                    "./setup-macos.command (choose y for local AI)" if english else "./setup-macos.command（本地 AI 选 y）")
                print(f"Run {retry} again to repair the installation." if english else
                      f"请重新运行 {retry} 补装。", file=sys.stderr)
            _pause_on_error(args)
            return 1

    if include_douyin and not _venv_looks_healthy(workspace / "tools/douyin-api/.venv", "dtk"):
        retry = "setup-local-ai.cmd --douyin-only" if os.name == "nt" else "./setup-macos.command"
        print(f"Douyin check failed. Run {retry} again to repair the installation." if english else
              f"抖音组件自检未通过，请重新运行 {retry} 补装。", file=sys.stderr)
        _pause_on_error(args)
        return 1
    print("\n============================================================")
    if args.douyin_only:
        print(" Douyin setup complete. Configure your Douyin cookies and restart FrameTrace." if english else
              " 抖音解析组件安装完成。请按说明配置抖音 Cookie 后重启 FrameTrace。")
    else:
        print(" Local AI setup complete. Start or refresh FrameTrace to use shot detection and transcription."
              if english else " 本地环境初始化完成！现在启动或刷新 FrameTrace 即可使用本地切镜头与语音转录。")
    print("============================================================")
    return 0


if __name__ == "__main__":
    # Standalone and -I launches need the bundled code, never modules from --workspace.
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
