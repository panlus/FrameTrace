"""FrameTrace release entry. Build Windows Setup on Windows and the app/DMG on macOS.

The old script ZIP is available only as an explicit compatibility export.
"""
from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from frametrace import __version__
from frametrace.cobalt import Cobalt, find_node
from frametrace.downloads import find_ffmpeg
from frametrace.preprocess import find_ffprobe
from frametrace.tools import find_yt_dlp
from scripts.build_launcher_exe import build_launcher
from server import _verified_react_build

FORBIDDEN_TOP_LEVEL_DIRS = frozenset({
    "data",
    "snapshots",
    "react-ui",
    "tests",
    "release",
    "venv",
    ".agents",
    ".interface-design",
})

FORBIDDEN_ANYWHERE_DIRS = frozenset({
    "snapshots",
    "react-ui",
    "node_modules",
    ".npm-cache",
    ".venv",
    ".git",
    ".agents",
    ".interface-design",
    "__pycache__",
})

FORBIDDEN_FILE_NAMES = frozenset({
    "pyvenv.cfg",
    "douyin_login.py",
    "ai_providers.json",
    "local_ai.json",
    "douyin_cookie.txt",
    "settings.json",
    ".launcher-instance.json",
    "Thumbs.db",
    ".DS_Store",
})

FORBIDDEN_SUFFIXES = frozenset({
    ".db",
    ".sqlite",
    ".sqlite3",
    ".pyc",
    ".pyo",
    ".log",
    ".mp4",
    ".mkv",
    ".webm",
    ".mov",
    ".avi",
})


def sha256_file(path: Path) -> str:
    with Path(path).open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _is_link_or_junction(path: Path) -> bool:
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


NODE_LICENSE_SHA256 = {
    "v24.16.0": "4573185d56580da2b890ba34a85a409257640f1c5632eade4300137266194d18",
}


def verify_node_license(node_dir: Path, executable: str = "node.exe") -> None:
    version = subprocess.check_output([str(node_dir / executable), "--version"], text=True, timeout=10).strip()
    license_file = node_dir / "LICENSE"
    if (version not in NODE_LICENSE_SHA256 or not license_file.is_file()
            or hashlib.sha256(license_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != NODE_LICENSE_SHA256[version]):
        raise RuntimeError(f"Missing or mismatched Node.js license for {version}")


def verify_clean_stage(stage_dir: Path, *, allow_cobalt_node_modules: bool = False) -> dict:
    """Audit every file and directory inside a staged release tree; fail closed on any leak."""
    stage_dir = Path(stage_dir).resolve()
    if not stage_dir.is_dir():
        raise RuntimeError(f"Stage directory does not exist: {stage_dir}")

    violations: list[str] = []
    file_count = 0
    total_bytes = 0

    if (stage_dir / "runtime/node/node.exe").exists():
        verify_node_license(stage_dir / "runtime/node")
    if (stage_dir / "runtime/python/Scripts").exists():
        violations.append("forbidden host-bound wrapper directory: runtime/python/Scripts")

    if (stage_dir / "tools/cobalt/.git").exists():
        allowed_git = {"HEAD", "config", "logs", "logs/HEAD"}
        for p in (stage_dir / "tools/cobalt/.git").rglob("*"):
            if p.relative_to(stage_dir / "tools/cobalt/.git").as_posix() not in allowed_git:
                violations.append(f"unexpected cobalt git metadata: {p.relative_to(stage_dir).as_posix()}")

    for current_root, dirs, files in os.walk(stage_dir, followlinks=False):
        rel_root = Path(current_root).relative_to(stage_dir)
        for d in list(dirs):
            rel_dir = rel_root / d
            rel_posix = rel_dir.as_posix()
            full_dir = Path(current_root) / d
            if _is_link_or_junction(full_dir):
                violations.append(f"forbidden symlink/junction directory: {rel_posix}")
                dirs.remove(d)
                continue
            is_top = rel_root == Path(".")
            is_allowed_cobalt_nm = (
                allow_cobalt_node_modules
                and d == "node_modules"
                and rel_posix.startswith("tools/cobalt/")
            ) or rel_posix in ("tools/cobalt/.git", "tools/cobalt/.git/logs")
            if (
                (is_top and d in FORBIDDEN_TOP_LEVEL_DIRS)
                or rel_posix.lower() == "tools/douyin-api/browser"
                or (d in FORBIDDEN_ANYWHERE_DIRS and not is_allowed_cobalt_nm)
                or d.startswith("_待删除_")
                or d.startswith("待删除_")
                or d.startswith(".dist-")
                or d.startswith(".tmp")
            ):
                violations.append(f"forbidden directory: {rel_posix}")
        for f in files:
            rel_file = rel_root / f
            full_file = Path(current_root) / f
            if _is_link_or_junction(full_file):
                violations.append(f"forbidden symlink file: {rel_file.as_posix()}")
                continue
            file_count += 1
            total_bytes += full_file.stat().st_size
            low = f.lower()
            if f in FORBIDDEN_FILE_NAMES or low in {x.lower() for x in FORBIDDEN_FILE_NAMES}:
                violations.append(f"forbidden file: {rel_file.as_posix()}")
            if Path(low).suffix in FORBIDDEN_SUFFIXES or ".db-" in low:
                violations.append(f"forbidden suffix: {rel_file.as_posix()}")
            if low.endswith("._pth"):
                violations.append(f"unexpected _pth restriction file: {rel_file.as_posix()}")

    if not _verified_react_build(stage_dir / "frontend"):
        violations.append("staged frontend/dist failed _verified_react_build SHA-256 check")

    if violations:
        joined = "\n  - ".join(violations[:30])
        raise RuntimeError(f"Release hygiene audit FAILED for {stage_dir}:\n  - {joined}")

    return {"files": file_count, "bytes": total_bytes}


def _strip_pycache(root: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(root):
        for d in list(dirnames):
            if d == "__pycache__":
                shutil.rmtree(Path(dirpath) / d, ignore_errors=True)
                dirnames.remove(d)
        for f in filenames:
            if f.endswith((".pyc", ".pyo")):
                (Path(dirpath) / f).unlink(missing_ok=True)


def _copy_lf_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    raw = src.read_bytes().replace(b"\r\n", b"\n")
    dst.write_bytes(raw)


def stage_common_app_files(workspace: Path, stage_dir: Path, *, windows_guest: bool = False, cobalt_source: Path | None = None) -> None:
    """Copy strictly allowlisted cross-platform FrameTrace application files."""
    if not _verified_react_build(workspace / "frontend"):
        raise RuntimeError("Workspace frontend/dist is not a verified React build; aborting release.")

    stage_dir.mkdir(parents=True, exist_ok=True)
    for top_file in ("server.py", "LICENSE", "THIRD-PARTY-NOTICES.md"):
        shutil.copy2(workspace / top_file, stage_dir / top_file)

    # The developer and historical sections link to source-only docs and snapshots.
    guide = (workspace / "README.md").read_text(encoding="utf-8").split("<!-- source-only -->", 1)[0]
    (stage_dir / "README.md").write_text(guide.rstrip().removesuffix("---").rstrip() + "\n", encoding="utf-8")

    # Icon
    ico_src = workspace / "assets/frametrace.ico"
    if not ico_src.is_file():
        build_launcher()
    (stage_dir / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ico_src, stage_dir / "assets/frametrace.ico")

    # Python package source (*.py only)
    ft_dst = stage_dir / "frametrace"
    ft_dst.mkdir(parents=True, exist_ok=True)
    for py_file in sorted((workspace / "frametrace").glob("*.py")):
        if py_file.name.lower() != "douyin_login.py":
            shutil.copy2(py_file, ft_dst / py_file.name)

    # Frontend: legacy fallback assets + verified dist manifest entries ONLY
    fe_src = workspace / "frontend"
    fe_dst = stage_dir / "frontend"
    fe_dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(fe_src.iterdir()):
        if item.is_file() and item.suffix.lower() in {".html", ".css", ".svg", ".ico"}:
            shutil.copy2(item, fe_dst / item.name)
    if (fe_src / "js").is_dir():
        (fe_dst / "js").mkdir(parents=True, exist_ok=True)
        for js_file in sorted((fe_src / "js").glob("*.js")):
            shutil.copy2(js_file, fe_dst / "js" / js_file.name)

    dist_src = fe_src / "dist"
    dist_dst = fe_dst / "dist"
    dist_dst.mkdir(parents=True, exist_ok=True)
    manifest_path = dist_src / ".frametrace-build.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    shutil.copy2(manifest_path, dist_dst / ".frametrace-build.json")
    for rel_asset in sorted(manifest["files"]):
        src_asset = (dist_src / rel_asset).resolve()
        dst_asset = dist_dst / rel_asset
        dst_asset.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_asset, dst_asset)

    # Only the license texts, never the frontend source tree or development dependencies.
    if "Copyright (c) 2026 Panlus Jing" not in (stage_dir / "LICENSE").read_text(encoding="utf-8"):
        raise RuntimeError("Missing FrameTrace copyright")
    bundle = (dist_dst / "assets/third-party-licenses.md").read_text(encoding="utf-8")
    for package in ("react", "react-dom", "lucide-react", "motion", "border-beam", "react-markdown", "remark-gfm"):
        if f"## {package} - " not in bundle:
            raise RuntimeError(f"Missing frontend license: {package}")
    for component in ("ShapeGrid", "Stack"):
        rel = Path("react-bits") / component / "LICENSE.md"
        source = workspace / "react-ui/src/vendor" / rel
        text = source.read_text(encoding="utf-8")
        if not all(line in text for line in ("MIT + Commons Clause", "Copyright (c) 2026 David Haz", "do not sell, sublicense, or redistribute", "NO EVENT")):
            raise RuntimeError(f"Invalid React Bits license: {component}")
        target = stage_dir / "licenses" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    for package in ("tailwindcss", "tw-animate-css", "@radix-ui/colors"):
        source = workspace / "react-ui/node_modules" / package / "LICENSE"
        target = stage_dir / "licenses" / package / "LICENSE"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

    # Runtime helper scripts
    scripts_dst = stage_dir / "scripts"
    scripts_dst.mkdir(parents=True, exist_ok=True)
    for script_name in ("setup_ytdlp.py", "setup_local_ai.py"):
        shutil.copy2(workspace / "scripts" / script_name, scripts_dst / script_name)

    # Only DTK metadata and src. Never copy the sibling browser/ or developer .venv.
    tools_dst = stage_dir / "tools"
    tools_dst.mkdir(parents=True, exist_ok=True)
    if (workspace / "tools/README.md").is_file():
        shutil.copy2(workspace / "tools/README.md", tools_dst / "README.md")

    dy_src = workspace / "tools/douyin-api"
    if not windows_guest and (dy_src / "pyproject.toml").is_file() and (dy_src / "src").is_dir():
        dy_dst = tools_dst / "douyin-api"
        dy_dst.mkdir(parents=True, exist_ok=True)
        for meta_name in ("pyproject.toml", "LICENSE", "NOTICE"):
            if (dy_src / meta_name).is_file():
                shutil.copy2(dy_src / meta_name, dy_dst / meta_name)
        shutil.copytree(
            dy_src / "src",
            dy_dst / "src",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.log"),
        )

    # Unmodified Cobalt source. Native dependencies are added for the target host only.
    cb_src = cobalt_source or workspace / "tools/cobalt"
    if (cb_src / "api/src/cobalt.js").is_file():
        cb_dst = tools_dst / "cobalt"
        cb_dst.mkdir(parents=True, exist_ok=True)
        # Unmodified @imput/version-info reads commit/branch/remote from .git at startup;
        # ship a synthetic metadata-only stub (no objects, no personal identity).
        git_stub = cb_dst / ".git"
        (git_stub / "logs").mkdir(parents=True, exist_ok=True)
        commit = "a636575b09de1fc55d9b8cd98cac88f5f2f16b42"
        (git_stub / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8", newline="\n")
        (git_stub / "config").write_text(
            '[remote "origin"]\n\turl = https://github.com/imputnet/cobalt.git\n', encoding="utf-8", newline="\n")
        (git_stub / "logs/HEAD").write_text(
            f"{'0' * 40} {commit} FrameTrace <release@frametrace.invalid> 0 +0000\tclone: from https://github.com/imputnet/cobalt.git\n",
            encoding="utf-8", newline="\n")
        for meta_name in ("LICENSE", "README.md", "package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml"):
            if (cb_src / meta_name).is_file():
                shutil.copy2(cb_src / meta_name, cb_dst / meta_name)
        shutil.copytree(
            cb_src / "api",
            cb_dst / "api",
            ignore=shutil.ignore_patterns("node_modules", ".git", "__pycache__", "*.pyc", "*.pyo", "*.log"),
        )
        if (cb_src / "packages").is_dir():
            shutil.copytree(
                cb_src / "packages",
                cb_dst / "packages",
                ignore=shutil.ignore_patterns("node_modules", ".git", "__pycache__", "*.pyc", "*.pyo", "*.log"),
            )


def find_preferred_windows_python_base(explicit_base: str | None = None) -> Path:
    """Prefer Python 3.12 on Windows for 100% prebuilt wheel compatibility with M2/M3 AI packages."""
    if explicit_base:
        p = Path(explicit_base).resolve()
        if not (p / "python.exe").is_file():
            raise FileNotFoundError(f"Specified --python-base lacks python.exe: {p}")
        return p

    candidates: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        candidates.append(Path(local_app) / "Programs/Python/Python312")
        candidates.append(Path(local_app) / "Programs/Python/Python313")
        candidates.append(Path(local_app) / "Programs/Python/Python314")
    candidates.extend([
        Path(r"C:\Python312"),
        Path(r"C:\Python313"),
        Path(r"C:\Python314"),
        Path(sys.base_prefix),
    ])
    for cand in candidates:
        if (cand / "python.exe").is_file() and (cand / "pythonw.exe").is_file() and (cand / "Lib").is_dir():
            return cand.resolve()
    raise FileNotFoundError("Could not locate a complete Windows Python installation for bundling.")


def stage_windows_python_runtime(python_base: Path, runtime_dst: Path) -> None:
    """Assemble a clean, self-contained, relocatable Python runtime with tkinter, sqlite3, markdown, pystray, Pillow."""
    runtime_dst.mkdir(parents=True, exist_ok=True)

    # 1. Root executables & runtime DLLs (never copy *._pth so venv & site-packages work normally)
    for item in sorted(python_base.iterdir()):
        if item.is_file():
            low = item.name.lower()
            if low in ("python.exe", "pythonw.exe", "license.txt") or (
                low.endswith(".dll") and (low.startswith("python") or low.startswith("vcruntime"))
            ):
                shutil.copy2(item, runtime_dst / item.name)

    # 2. DLLs/ and tcl/ (required for sqlite3, ssl, ctypes, and tkinter native dialogs)
    for subdir in ("DLLs", "tcl"):
        src_sub = python_base / subdir
        if src_sub.is_dir():
            shutil.copytree(
                src_sub,
                runtime_dst / subdir,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.pdb"),
            )

    # 3. Lib/ standard library (keep venv & ensurepip; exclude site-packages, test suites, idlelib, turtledemo)
    lib_src = python_base / "Lib"
    lib_dst = runtime_dst / "Lib"
    lib_dst.mkdir(parents=True, exist_ok=True)
    excluded_lib_entries = {"site-packages", "test", "tests", "idlelib", "turtledemo", "__pycache__"}
    for item in sorted(lib_src.iterdir()):
        if item.name in excluded_lib_entries or item.name == "turtle.py" or item.name.endswith((".pyc", ".pyo")):
            continue
        if item.is_dir():
            shutil.copytree(
                item,
                lib_dst / item.name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "test", "tests"),
            )
        elif item.is_file():
            shutil.copy2(item, lib_dst / item.name)

    sp_dst = lib_dst / "site-packages"
    sp_dst.mkdir(parents=True, exist_ok=True)

    bundled_py = runtime_dst / "python.exe"
    clean_env = {
        k: v for k, v in os.environ.items()
        if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "COMSPEC", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
    }
    clean_env["PYTHONNOUSERSITE"] = "1"
    clean_env["PYTHONUTF8"] = "1"
    clean_env["PYTHONDONTWRITEBYTECODE"] = "1"

    # Bootstrap pip inside the staged runtime and install ONLY our 3 authorized runtime packages
    subprocess.run(
        [str(bundled_py), "-B", "-m", "ensurepip", "--upgrade"],
        check=True,
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    subprocess.run(
        [
            str(bundled_py), "-B", "-m", "pip", "install",
            "--no-cache-dir", "--no-warn-script-location",
            "markdown==3.11.4", "pystray==0.19.5", "Pillow>=11.0.0",
        ],
        check=True,
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=180,
    )

    # Strip Scripts/ wrapper .exe files (pip3.exe, markdown_py.exe) because pip embeds
    # the build-machine staging python.exe path inside launcher .exe stubs; `python -m pip` remains intact.
    shutil.rmtree(runtime_dst / "Scripts", ignore_errors=True)
    _strip_pycache(runtime_dst)

    # Verify the staged Python runtime in strict isolated mode (-I -B)
    verify_proc = subprocess.run(
        [
            str(bundled_py), "-I", "-B", "-c",
            "import ctypes, ensurepip, markdown, PIL, pystray, sqlite3, ssl, tkinter, venv; "
            "from PIL import Image, ImageDraw; "
            "assert 'ENABLE_FTS5' in [r[0] for r in sqlite3.connect(':memory:').execute('pragma compile_options')]; "
            "print('BUNDLED_RUNTIME_OK')",
        ],
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if verify_proc.returncode != 0 or "BUNDLED_RUNTIME_OK" not in (verify_proc.stdout or ""):
        raise RuntimeError(f"Bundled Python runtime verification failed:\n{verify_proc.stdout}\n{verify_proc.stderr}")


def _iter_node_modules_entries(nm_dir: Path):
    if not nm_dir.is_dir():
        return
    for item in sorted(nm_dir.iterdir()):
        if item.name.startswith("."):
            continue
        if item.name.startswith("@") and item.is_dir() and not _is_link_or_junction(item):
            for scoped in sorted(item.iterdir()):
                if not scoped.name.startswith("."):
                    yield f"{item.name}/{scoped.name}", scoped
        else:
            yield item.name, item


def _copy_npm_package_files(pkg_name: str, src_pkg: Path, dst_pkg: Path) -> None:
    """Copy a single npm package's own files (no nested node_modules or redundant 227 MB ffmpeg-static binary)."""
    dst_pkg.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(src_pkg, followlinks=False):
        rel_root = Path(root).relative_to(src_pkg)
        for d in list(dirs):
            sub = Path(root) / d
            if (
                d in {"node_modules", ".git", "__pycache__"}
                or _is_link_or_junction(sub)
            ):
                dirs.remove(d)
                continue
            (dst_pkg / rel_root / d).mkdir(parents=True, exist_ok=True)
        for f in files:
            low = f.lower()
            full_f = Path(root) / f
            if _is_link_or_junction(full_f):
                continue
            if low in FORBIDDEN_FILE_NAMES or Path(low).suffix in FORBIDDEN_SUFFIXES:
                continue
            # Cobalt reads FFMPEG_BIN injected by frametrace/cobalt.py -> tools/ffmpeg.exe
            if pkg_name == "ffmpeg-static" and low in {"ffmpeg.exe", "ffmpeg"}:
                continue
            target_f = dst_pkg / rel_root / f
            target_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(full_f, target_f)


def stage_windows_cobalt_runtime(workspace: Path, stage_dir: Path) -> None:
    """Bundle standalone node.exe + hoisted junction-free tools/cobalt/node_modules and smoke-test Cobalt 11.7.1."""
    node_bin = find_node(workspace)
    if not node_bin or not Path(node_bin).is_file():
        raise FileNotFoundError("Missing node.exe; cannot bundle Cobalt runtime for Windows release.")
    node_src = Path(node_bin).resolve(strict=True)
    node_dst_dir = stage_dir / "runtime/node"
    node_dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(node_src, node_dst_dir / "node.exe")
    shutil.copyfile(workspace / "installer/node-v24.16.0-LICENSE", node_dst_dir / "LICENSE")
    verify_node_license(node_dst_dir)

    materialize_cobalt(workspace / "tools/cobalt", stage_dir)
    verify_cobalt(stage_dir)


def materialize_cobalt(cb_src: Path, stage_dir: Path) -> None:
    api_nm = cb_src / "api/node_modules"
    if not api_nm.is_dir():
        raise FileNotFoundError("Missing tools/cobalt/api/node_modules; run pnpm install in tools/cobalt first.")

    nm_dst = stage_dir / "tools/cobalt/node_modules"
    nm_dst.mkdir(parents=True, exist_ok=True)

    # Materialize pnpm workspace/store junctions into a clean hoisted junction-free node_modules tree.
    hoisted: dict[str, Path] = {}
    queue: deque[tuple[str, Path, Path]] = deque()
    materialized: set[tuple[Path, Path]] = set()

    for pkg_name, entry in _iter_node_modules_entries(api_nm):
        target = entry.resolve(strict=True)
        hoisted[pkg_name] = target
        queue.append((pkg_name, target, nm_dst / pkg_name))

    while queue:
        pkg_name, src_pkg, dst_pkg = queue.popleft()
        key = (src_pkg, dst_pkg)
        if key in materialized:
            continue
        materialized.add(key)
        _copy_npm_package_files(pkg_name, src_pkg, dst_pkg)

        enclosing_nm = src_pkg.parent.parent if "/" in pkg_name else src_pkg.parent
        if enclosing_nm.name != "node_modules":
            continue
        for dep_name, dep_entry in _iter_node_modules_entries(enclosing_nm):
            if dep_name == pkg_name:
                continue
            dep_target = dep_entry.resolve(strict=True)
            if dep_name not in hoisted:
                hoisted[dep_name] = dep_target
                queue.append((dep_name, dep_target, nm_dst / dep_name))
            elif hoisted[dep_name] == dep_target:
                queue.append((dep_name, dep_target, nm_dst / dep_name))
            else:
                # Multi-version transitive dependency (e.g. express -> debug@2.6.9 / mime@1.6.0)
                nested_dst = dst_pkg / "node_modules" / dep_name
                queue.append((dep_name, dep_target, nested_dst))


def verify_cobalt(stage_dir: Path) -> None:
    client = Cobalt.start(stage_dir)
    try:
        info = client.api().get("cobalt", {})
        if info.get("version") != "11.7.1":
            raise RuntimeError(f"Unexpected staged Cobalt version: {info}")
    finally:
        client.close()


def stage_windows_release(workspace: Path, stage_dir: Path, *, python_base: Path) -> dict:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_common_app_files(workspace, stage_dir, windows_guest=True)

    build_launcher(stage_dir / "FrameTrace.exe", stage_dir / "assets/frametrace.ico")

    for cmd_file in ("start-frametrace.cmd", "setup-local-ai.cmd", "setup-yt-dlp.cmd"):
        shutil.copy2(workspace / cmd_file, stage_dir / cmd_file)

    # Bundle yt-dlp.exe, ffmpeg.exe, ffprobe.exe (dereferencing any WinGet symlinks!)
    yt_dlp = find_yt_dlp(workspace)
    if not yt_dlp or not Path(yt_dlp).is_file():
        raise FileNotFoundError("Missing yt-dlp.exe; cannot build Windows release.")
    ffmpeg = find_ffmpeg(workspace)
    ffprobe = find_ffprobe(ffmpeg, workspace)
    if not ffmpeg or not ffprobe:
        raise FileNotFoundError("Missing ffmpeg.exe / ffprobe.exe; cannot build Windows release.")

    shutil.copy2(Path(yt_dlp).resolve(strict=True), stage_dir / "tools/yt-dlp.exe")
    ffmpeg_real = ffmpeg.resolve(strict=True)
    shutil.copy2(ffmpeg_real, stage_dir / "tools/ffmpeg.exe")
    shutil.copy2(ffprobe.resolve(strict=True), stage_dir / "tools/ffprobe.exe")
    ffmpeg_dist_root = ffmpeg_real.parent.parent
    if (ffmpeg_dist_root / "LICENSE").is_file():
        shutil.copy2(ffmpeg_dist_root / "LICENSE", stage_dir / "tools/GPL-3.0-LICENSE.txt")
    if (ffmpeg_dist_root / "README.txt").is_file():
        shutil.copy2(ffmpeg_dist_root / "README.txt", stage_dir / "tools/FFMPEG-BUILD-README.txt")

    stage_windows_cobalt_runtime(workspace, stage_dir)
    stage_windows_python_runtime(python_base, stage_dir / "runtime/python")
    from scripts.build_douyin import stage_guest
    stage_guest(stage_dir)
    _strip_pycache(stage_dir)
    return verify_clean_stage(stage_dir, allow_cobalt_node_modules=True)


def stage_macos_release(workspace: Path, stage_dir: Path, zip_target: Path) -> dict:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_common_app_files(workspace, stage_dir)

    _copy_lf_file(workspace / "FrameTrace.command", stage_dir / "FrameTrace.command")
    _copy_lf_file(workspace / "setup-macos.command", stage_dir / "setup-macos.command")
    _strip_pycache(stage_dir)
    audit = verify_clean_stage(stage_dir)

    zip_target.parent.mkdir(parents=True, exist_ok=True)
    if zip_target.exists():
        zip_target.unlink()

    root_prefix = f"FrameTrace-macOS-{__version__}"
    with zipfile.ZipFile(zip_target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(stage_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(stage_dir).as_posix()
            arcname = f"{root_prefix}/{rel}"
            info = zipfile.ZipInfo(arcname)
            mtime = time.localtime(file_path.stat().st_mtime)
            info.date_time = mtime[:6]
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix permissions in external_attr
            is_exec = file_path.suffix == ".command"
            mode = 0o100755 if is_exec else 0o100644
            info.external_attr = mode << 16
            data = file_path.read_bytes()
            if is_exec:
                data = data.replace(b"\r\n", b"\n")
            zf.writestr(info, data)

    return {
        **audit,
        "zip_path": zip_target.name,
        "zip_bytes": zip_target.stat().st_size,
        "zip_sha256": sha256_file(zip_target),
    }


def find_iscc() -> Path:
    candidates: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        candidates.append(Path(local_app) / "Programs/Inno Setup 6/ISCC.exe")
    candidates.extend([
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ])
    for cand in candidates:
        if cand.is_file():
            return cand
    found = shutil.which("iscc") or shutil.which("ISCC")
    if found:
        return Path(found)
    raise FileNotFoundError("Inno Setup 6 compiler (ISCC.exe) not found.")


def ensure_utf8_bom(path: Path) -> None:
    raw = path.read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        path.write_bytes(b"\xef\xbb\xbf" + raw)


def compile_inno_installer(workspace: Path, stage_dir: Path, release_dir: Path) -> dict:
    iscc = find_iscc()
    iss = workspace / "installer/FrameTrace.iss"
    isl = workspace / "installer/ChineseSimplified.isl"
    ensure_utf8_bom(iss)
    ensure_utf8_bom(isl)

    cmd = [
        str(iscc),
        f"/DMyAppVersion={__version__}",
        f"/DSourceStage={stage_dir.resolve()}",
        f"/DReleaseOutDir={release_dir.resolve()}",
        str(iss.resolve()),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(f"ISCC.exe failed (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}")

    installer_exe = release_dir / f"FrameTrace-Setup-{__version__}.exe"
    if not installer_exe.is_file():
        raise RuntimeError(f"Expected installer output missing: {installer_exe}")
    return {
        "installer_path": installer_exe.name,
        "installer_bytes": installer_exe.stat().st_size,
        "installer_sha256": sha256_file(installer_exe),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build clean FrameTrace Windows installer & macOS release.")
    parser.add_argument("--out-dir", type=str, default=str(ROOT / "release"), help="Release output directory")
    parser.add_argument("--python-base", type=str, default=None, help="Base Windows Python dir for runtime bundling")
    parser.add_argument("--skip-installer", action="store_true", help="Build app only on macOS or skip ISCC on Windows")
    parser.add_argument("--mac-inputs", type=Path, help="Verified macOS runtime inputs and SHA256SUMS")
    parser.add_argument("--mac-identity", help="Developer ID Application identity (default: local ad hoc)")
    parser.add_argument("--notary-profile", help="Explicitly submit signed DMG via notarytool keychain profile")
    parser.add_argument("--legacy-mac-zip", action="store_true", help="Export the historical script ZIP only")
    args = parser.parse_args(argv)

    release_dir = Path(args.out_dir).resolve()
    win_stage = release_dir / "stage" / f"FrameTrace-win64-{__version__}"
    mac_stage = release_dir / "stage" / f"FrameTrace-macos-{__version__}"
    mac_zip = release_dir / f"FrameTrace-macOS-{__version__}.zip"

    mac_info: dict = {}
    if args.legacy_mac_zip:
        if args.mac_inputs or args.mac_identity or args.notary_profile:
            parser.error("Cannot combine legacy ZIP and native app options")
        if mac_zip.exists() or mac_stage.exists():
            parser.error("Legacy output exists. Select a fresh --out-dir.")
        mac_info = stage_macos_release(ROOT, mac_stage, mac_zip)
    elif sys.platform == "darwin" or args.mac_inputs or args.mac_identity or args.notary_profile:
        if sys.platform != "darwin" or not args.mac_inputs:
            parser.error("Native FrameTrace.app requires macOS and --mac-inputs")
        from scripts.build_macos import build
        mac_info = build(ROOT, release_dir, args.mac_inputs.resolve(), identity=args.mac_identity,
                         profile=args.notary_profile, app_only=args.skip_installer)
    elif os.name != "nt":
        parser.error("Build on Windows or macOS")

    win_info: dict = {}
    installer_info: dict = {}
    if os.name == "nt" and not args.legacy_mac_zip:
        py_base = find_preferred_windows_python_base(args.python_base)
        print(f"[2/3] Assembling self-contained Windows release (Python base: {py_base})...")
        win_info = stage_windows_release(ROOT, win_stage, python_base=py_base)
        print(f"      Windows clean audit PASS ({win_info['files']} files, {win_info['bytes'] / 1e6:.2f} MB uncompressed)")

        if not args.skip_installer:
            print(f"[3/3] Compiling Inno Setup 6 Chinese installer (FrameTrace-Setup-{__version__}.exe)...")
            installer_info = compile_inno_installer(ROOT, win_stage, release_dir)
            print(f"      Installer built: {installer_info['installer_path']} ({installer_info['installer_bytes'] / 1e6:.2f} MB)")

    manifest = {
        "app": "FrameTrace",
        "version": __version__,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "hygiene_verified": True,
        "macos": mac_info,
        "windows_stage": win_info,
        "windows_installer": installer_info,
    }
    prefix = "legacy-macos-" if args.legacy_mac_zip else "macos-" if mac_info else ""
    manifest_path = release_dir / f"{prefix}release-manifest-{__version__}.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Release manifest written: {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
