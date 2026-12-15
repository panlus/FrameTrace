"""Generate assets/frametrace.ico and compile zero-console FrameTrace.exe using built-in Windows csc.exe."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from frametrace.launcher import write_brand_ico


def find_csc() -> Path:
    candidates = [
        Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
        Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = shutil.which("csc")
    if found:
        return Path(found)
    raise FileNotFoundError("未找到 Windows 内置 C# 编译器 csc.exe。")


def build_launcher(output_exe: Path | None = None, icon_path: Path | None = None) -> tuple[Path, Path]:
    ico = write_brand_ico(icon_path or (ROOT / "assets/frametrace.ico"))
    exe = Path(output_exe) if output_exe else (ROOT / "FrameTrace.exe")
    exe.parent.mkdir(parents=True, exist_ok=True)
    cs_source = ROOT / "scripts/FrameTraceLauncher.cs"
    csc = find_csc()
    cmd = [
        str(csc),
        "/nologo",
        "/optimize+",
        "/target:winexe",
        "/platform:anycpu",
        f"/win32icon:{ico}",
        f"/out:{exe}",
        str(cs_source),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    )
    if proc.returncode != 0 or not exe.is_file():
        detail = (proc.stdout or "") + "\n" + (proc.stderr or "")
        raise RuntimeError(f"csc.exe 编译 FrameTrace.exe 失败（退出码 {proc.returncode}）：\n{detail.strip()}")
    return ico, exe


def main() -> int:
    ico, exe = build_launcher()
    print(f"Icon generated: {ico} ({ico.stat().st_size} bytes)")
    print(f"Launcher compiled: {exe} ({exe.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
