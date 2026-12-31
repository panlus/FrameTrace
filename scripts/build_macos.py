"""Native-only macOS assembly. No dependency installation on the end user's first launch."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

from frametrace import __version__
from scripts import build_release as release
from scripts.build_douyin import stage_guest

COBALT = "a636575b09de1fc55d9b8cd98cac88f5f2f16b42"
INPUTS = ("python.tar.gz", "node.tar.gz", "ffmpeg", "ffprobe", "ffmpeg-LICENSE", "cobalt.zip")
PYTHON = "runtime/python/bin/python3.12"
NODE = "runtime/node/bin/node"
INSTALL_GUIDE = "Install - 安装与移除.txt"
INSTALL_TEXT = """FrameTrace · 帧迹

安装与首次启动
把 FrameTrace.app 拖入「应用程序」。推出磁盘映像后，从「应用程序」打开帧迹。
关闭窗口后，帧迹仍在运行。点按菜单栏中的帧迹图标可以重新打开主界面或退出。

更新与移除
先在菜单栏选择「退出帧迹」。更新时替换「应用程序」里的 FrameTrace.app。
移除时将该 App 移到废纸篓。更新和移除都会保留本机资料库与语言偏好。

Install and open
Drag FrameTrace.app to Applications. Eject the disk image, then open FrameTrace from Applications.
Closing the window leaves FrameTrace running. Use its menu bar icon to reopen the window or quit.

Update or remove
Choose “Quit FrameTrace” in the menu bar first. To update, replace FrameTrace.app in Applications.
To remove it, move the app to the Trash. Both actions keep your local library and language preference.

本机资料与设置 / Local data and settings
~/Library/Application Support/FrameTrace/data/
"""


def run(*args, **kwargs):
    return subprocess.run([str(arg) for arg in args], check=True, timeout=kwargs.pop("timeout", 600), **kwargs)


def verify_inputs(source: Path) -> dict:
    sums = {}
    for line in (source / "SHA256SUMS").read_text("utf8").splitlines():
        match = re.fullmatch(r"([a-fA-F0-9]{64}) [ *]([^/\\]+)", line)
        if not match or match[2] not in INPUTS or match[2] in sums:
            raise ValueError("Expected one SHA-256 per macOS input")
        sums[match[2]] = match[1].lower()
    for name in INPUTS:
        path = source / name
        if (path.is_symlink() or not path.is_file() or not path.stat().st_size
                or release.sha256_file(path) != sums.get(name)):
            raise ValueError(f"Missing or mismatched macOS input: {name}")
    return sums


def bundle_info() -> dict:
    return dict(CFBundleIdentifier="com.panlus.frametrace", CFBundleDisplayName="FrameTrace",
                CFBundleName="FrameTrace", CFBundleExecutable="FrameTrace", CFBundlePackageType="APPL",
                CFBundleIconFile="FrameTrace.icns", CFBundleShortVersionString=__version__,
                CFBundleVersion=__version__, LSUIElement=True, NSHighResolutionCapable=True,
                NSPrincipalClass="NSApplication", LSMinimumSystemVersion="14.0",
                CFBundleDevelopmentRegion="en", CFBundleLocalizations=["en", "zh-Hans"])


def _unpack(source: Path, dest: Path) -> Path:
    dest.mkdir()
    with tarfile.open(source, "r:gz") as archive:
        archive.extractall(dest, filter="data")
    (root,) = dest.iterdir()
    if not root.is_dir() or root.is_symlink():
        raise ValueError(f"Invalid distribution: {source.name}")
    return root


def _stage_python(src: Path, root: Path) -> Path:
    runtime = root / "runtime/python"
    python = root / PYTHON
    python.parent.mkdir(parents=True)
    shutil.copy2(src / "bin/python3.12", python)
    shutil.copytree(src / "lib", runtime / "lib",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.a", "pkgconfig"))
    for path in src.glob("LICENSE*"):
        if path.is_file():
            shutil.copy2(path, runtime)
    if (src / "licenses").is_dir():
        shutil.copytree(src / "licenses", runtime / "licenses")
    if not (runtime / "lib/python3.12/LICENSE.txt").is_file() and not list(runtime.glob("LICENSE*")):
        raise RuntimeError("Missing Python license")
    run(python, "-I", "-B", "-c",
        "import sys, sqlite3, ssl, venv, ensurepip; assert sys.version_info[:2]==(3,12)")
    pip = [python, "-I", "-B", "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
           "--only-binary=:all:", "--no-compile", "--no-warn-script-location"]
    run(*pip, "Markdown==3.11.4", "Pillow==13.0.0", "pyobjc-framework-Cocoa", "pyobjc-framework-Quartz",
        "six", "certifi", "yt-dlp[default]==2026.10.21")
    # pystray on Darwin uses AppKit, Foundation and MachSignals, not every PyObjC framework.
    run(*pip, "--no-deps", "pystray==0.19.5")
    stage_guest(root, python=python)
    # pip console scripts contain staging paths. Keep only the relocatable interpreter.
    for path in python.parent.iterdir():
        if path != python:
            path.unlink()
    tool = root / "tools/yt-dlp"
    tool.write_text('#!/bin/sh\nexec "${0%/*}/../runtime/python/bin/python3.12" -I -B -m yt_dlp "$@"\n',
                    encoding="utf8", newline="\n")
    tool.chmod(0o755)
    return python


def _stage_cobalt(src: Path, node: Path, root: Path, arch: str) -> None:
    target = root / NODE
    target.parent.mkdir(parents=True)
    shutil.copy2(node / "bin/node", target)
    shutil.copy2(node / "LICENSE", target.parent.parent / "LICENSE")
    release.verify_node_license(target.parent.parent, "bin/node")
    # Use the exact same Node ABI to install and run isolated-vm. Never run ffmpeg-static's downloader.
    env = dict(os.environ, PATH=str(node / "bin") + os.pathsep + os.environ["PATH"])
    runner = [target, node / "lib/node_modules/npm/bin/npx-cli.js", "--yes", "pnpm@9.6.0",
              "--filter", "@imput/cobalt-api..."]
    run(*runner, "install", "--prod", "--frozen-lockfile", "--ignore-scripts", cwd=src, env=env)
    native = src / "api/node_modules/isolated-vm"
    node_arch = "arm64" if arch == "arm64" else "x64"
    if not (native / "prebuilds" / f"darwin-{node_arch}").is_dir():
        run(*runner, "rebuild", "isolated-vm", cwd=src, env=env)
    release.materialize_cobalt(src, root)
    nm = root / "tools/cobalt/node_modules"
    # Intel builds isolated-vm from source. Ship the loadable addon, never
    # node-gyp object files, makefiles or paths to the runner's SDK.
    build_dir = nm / "isolated-vm/build"
    if build_dir.is_dir():
        addons = list((build_dir / "Release").glob("*.node"))
        if not addons:
            raise RuntimeError("Missing compiled isolated-vm addon")
        for path in build_dir.rglob("*"):
            if path.is_file() and path not in addons:
                path.unlink()
        for path in sorted(build_dir.rglob("*"), reverse=True):
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()
    for path in list(nm.rglob("prebuilds")):
        for folder in path.iterdir():
            if folder.is_dir() and folder.name != f"darwin-{node_arch}":
                shutil.rmtree(folder)
    run(target, "--no-node-snapshot", "-e", "require('isolated-vm')", cwd=root / "tools/cobalt/api")


def _launcher(workspace: Path, app: Path, python_src: Path, tmp: Path) -> None:
    contents = app / "Contents"
    resources = contents / "Resources"
    root = resources / "FrameTrace"
    (contents / "Info.plist").write_bytes(plistlib.dumps(bundle_info()))
    exe = contents / "MacOS/FrameTrace"
    exe.parent.mkdir()
    lib = root / "runtime/python/lib"
    dylib = "libpython3.12.dylib"
    if not (lib / dylib).is_file():
        raise RuntimeError("Use the shared CPython 3.12 install_only distribution")
    run("/usr/bin/xcrun", "clang", "-fobjc-arc", "-framework", "Cocoa", "-mmacosx-version-min=14.0",
        "-I", python_src / "include/python3.12", workspace / "scripts/FrameTraceMac.m",
        "-L", lib, "-lpython3.12", "-Wl,-headerpad_max_install_names", "-o", exe)
    deps = subprocess.check_output(["/usr/bin/otool", "-L", exe], text=True)
    (old,) = [line.strip().split(" (compatibility")[0] for line in deps.splitlines()[1:] if dylib in line]
    run("/usr/bin/install_name_tool", "-change", old,
        "@executable_path/../Resources/FrameTrace/runtime/python/lib/" + dylib, exe)
    # Reuse the launcher's brand artwork at every native icon scale.
    iconset = tmp / "FrameTrace.iconset"
    iconset.mkdir()
    run(root / PYTHON, "-I", "-B", "-c",
        "import sys; sys.path.insert(0,sys.argv[1]); from frametrace.launcher import build_brand_icon_image\n"
        "for n in (16,32,128,256,512):\n"
        " for scale,suffix in [(1,''),(2,'@2x')]:\n"
        "  build_brand_icon_image(n*scale).save(f'{sys.argv[2]}/icon_{n}x{n}{suffix}.png')",
        root, iconset)
    run("/usr/bin/iconutil", "-c", "icns", iconset, "-o", resources / "FrameTrace.icns")


def _check_dependencies(path: Path, arch: str) -> None:
    tool = ["/usr/bin/otool", "-arch", arch]
    lines = subprocess.check_output([*tool, "-L", path], text=True).splitlines()[1:]
    for index, line in enumerate(lines):
        name = line.strip().split(" (compatibility version", 1)[0]
        if not name.startswith("/") or name.startswith(("/System/Library/", "/usr/lib/")):
            continue
        # otool -L includes a dylib's own LC_ID_DYLIB before the actual loads.
        # Delocated wheels (e.g. Pillow) can have /DLC/... IDs and relative loads.
        if index == 0:
            ids = subprocess.check_output([*tool, "-D", path], text=True).splitlines()[1:]
            if [item.strip() for item in ids] == [name]:
                continue
        raise RuntimeError(f"Non-relocatable dependency in {path.name}: {line}")


def _sign(app: Path, identity: str | None, tmp: Path, arch: str) -> None:
    sign = ["/usr/bin/codesign", "--force", "--sign", identity or "-"]
    if identity:
        sign.extend(["--options", "runtime", "--timestamp"])
    entitlements = tmp / "node.plist"
    entitlements.write_bytes(plistlib.dumps({"com.apple.security.cs.allow-jit": True}))
    root = app / "Contents/Resources/FrameTrace"
    magic = {bytes.fromhex(x) for x in ("cffaedfe", "feedfacf", "cafebabe", "bebafeca", "cafebabf")}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            header = stream.read(4)
        if header not in magic:
            if path.suffix in (".dylib", ".so", ".node") or path in (root / PYTHON, root / NODE,
                                                                   root / "tools/ffmpeg", root / "tools/ffprobe"):
                raise RuntimeError(f"Expected macOS binary: {path.name}")
            continue
        run("/usr/bin/lipo", path, "-verify_arch", arch)
        _check_dependencies(path, arch)
        options = ["--entitlements", entitlements] if path == root / NODE else []
        run(*sign, *options, path)
    run(*sign, app)
    run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)


def disk_operation(operation: str, *args) -> None:
    # DiskImages can hold a just-created image briefly on hosted runners.
    # Never retry a checksum failure or continue without a successful verify.
    for delay in (0, 2, 4, 8, 16):
        if delay:
            time.sleep(delay)
        try:
            run("/usr/bin/hdiutil", operation, *args, stderr=subprocess.PIPE, text=True, timeout=180)
            return
        except subprocess.CalledProcessError as exc:
            message = exc.stderr or ""
            print(message, file=sys.stderr, flush=True)
            if delay == 16 or not any(reason in message for reason in
                                      ("Resource temporarily unavailable", "Resource busy")):
                raise


def _disk_image(folder: Path, output: Path, identity: str | None, profile: str | None) -> None:
    (folder / "Applications").symlink_to("/Applications", target_is_directory=True)
    (folder / INSTALL_GUIDE).write_text(INSTALL_TEXT, encoding="utf-8")
    run("/usr/bin/hdiutil", "create", "-volname", "FrameTrace", "-format", "UDZO",
        "-srcfolder", folder, "-o", output)
    if identity:
        run("/usr/bin/codesign", "--sign", identity, "--timestamp", output)
        run("/usr/bin/codesign", "--verify", "--strict", output)
    if profile:
        result = run("/usr/bin/xcrun", "notarytool", "submit", output, "--keychain-profile", profile,
                     "--wait", "--output-format", "json", timeout=3600, capture_output=True, text=True)
        report = json.loads(result.stdout)
        if report.get("status") != "Accepted":
            raise RuntimeError(f"Notarization failed. Check submission {report.get('id')}")
        run("/usr/bin/xcrun", "stapler", "staple", output)
        run("/usr/bin/xcrun", "stapler", "validate", output)
    disk_operation("verify", output)


def build(workspace: Path, out: Path, source: Path, *, identity=None, profile=None, app_only=False) -> dict:
    arch = platform.machine()
    if sys.platform != "darwin" or arch not in ("arm64", "x86_64"):
        raise RuntimeError("Build the native DMG on macOS for the target architecture")
    if identity == "-" or (profile and (not identity or app_only)):
        raise ValueError("Notarization requires a Developer ID and DMG")
    target = out / ("FrameTrace.app" if app_only else "FrameTrace.dmg")
    if target.exists() or target.is_symlink() or (out / f"macos-release-manifest-{__version__}.json").exists():
        raise FileExistsError("Use a fresh --out-dir; previous macOS outputs are preserved")
    sums = verify_inputs(source)
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=out, prefix=".mac-") as scratch:
        tmp = Path(scratch)
        folder = tmp / "image"
        app = folder / "FrameTrace.app"
        root = app / "Contents/Resources/FrameTrace"
        with zipfile.ZipFile(source / "cobalt.zip") as archive:
            archive.extractall(tmp / "source")
        cobalt = tmp / "source" / ("cobalt-" + COBALT)
        if json.loads((cobalt / "api/package.json").read_text("utf8"))["version"] != "11.7.1":
            raise ValueError("Unexpected Cobalt version")
        release.stage_common_app_files(workspace, root, windows_guest=True, cobalt_source=cobalt)
        for tool in ("ffmpeg", "ffprobe", "ffmpeg-LICENSE"):
            dest = root / "tools" / tool
            shutil.copyfile(source / tool, dest)
            if tool != "ffmpeg-LICENSE":
                dest.chmod(0o755)
        python_src = _unpack(source / "python.tar.gz", tmp / "python")
        _stage_python(python_src, root)
        _stage_cobalt(cobalt, _unpack(source / "node.tar.gz", tmp / "node"), root, arch)
        _launcher(workspace, app, python_src, tmp)
        release._strip_pycache(root)
        release.verify_clean_stage(root, allow_cobalt_node_modules=True)
        _sign(app, identity, tmp, arch)
        run(app / "Contents/MacOS/FrameTrace", "--self-test", cwd=tmp, timeout=180)
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)
        audit = release.verify_clean_stage(root, allow_cobalt_node_modules=True)
        artifact = app
        if not app_only:
            artifact = tmp / target.name
            _disk_image(folder, artifact, identity, profile)
            audit.update(dmg_sha256=release.sha256_file(artifact), dmg_bytes=artifact.stat().st_size)
        artifact.rename(target)
    return dict(audit, artifact=target.name, architecture=arch, inputs=sums,
                signing="Developer ID" if identity else "ad hoc", notarized=bool(profile))
