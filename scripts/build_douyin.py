"""Assemble the bundled guest runtime from pinned public sources, never a developer venv."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import urllib.request
import zipfile

DTK = ("Evil0ctal/Douyin_TikTok_Download_API", "f8333fe68d088d99df334adf1153df94c632d892",
       "f65266affac1ecbe5b7f5b82a71aadcd35eab2f32932ca054d277f59e70d7ab0")


def _source(tmp: Path, pin: tuple[str, str, str]) -> Path:
    repo, rev, expected = pin
    archive = tmp / (rev + ".zip")
    with urllib.request.urlopen(f"https://codeload.github.com/{repo}/zip/{rev}", timeout=90) as response:
        archive.write_bytes(response.read())
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise RuntimeError(f"Unexpected source archive for {repo}")
    with zipfile.ZipFile(archive) as z:
        z.extractall(tmp)
    return tmp / (repo.split("/")[-1] + "-" + rev)


def stage_guest(stage: Path, *, python: Path | None = None) -> None:
    python = python or stage / "runtime/python/python.exe"
    dest = stage / "tools/douyin-api"
    lib = dest / "guest"
    with tempfile.TemporaryDirectory(dir=stage.parent) as scratch:
        tmp = Path(scratch)
        dtk = _source(tmp, DTK)
        for name in ("LICENSE", "NOTICE", "pyproject.toml"):
            dest.mkdir(exist_ok=True)
            shutil.copy2(dtk / name, dest / name)
        shutil.copytree(dtk / "src", dest / "src")
        lock = tomllib.loads((dtk / "uv.lock").read_text("utf8"))
        constraints = tmp / "constraints.txt"
        constraints.write_text("".join(f"{p['name']}=={p['version']}\n" for p in lock["package"]
                                       if "registry" in p["source"]), encoding="utf8")
        # Only the dependencies used by the HTTP bridge and native DTK adapter.
        subprocess.run([str(python), "-I", "-B", "-m", "pip", "install", "--disable-pip-version-check",
                        "--only-binary=:all:", "--no-compile", "--target", str(tmp / "deps"),
                        "-c", str(constraints), "wreq", "pydantic", "httpx", "structlog", "rich"],
                       check=True, timeout=600)
        lib.mkdir()
        for folder in (tmp / "deps").iterdir():
            if folder.name not in ("bin", "Scripts"):
                if folder.is_dir():
                    shutil.copytree(folder, lib / folder.name, ignore=shutil.ignore_patterns(".agents"))
                else:
                    shutil.copy2(folder, lib)
        subprocess.run([str(python), "-I", "-B", "-c",
                        "import sys; sys.path[:0]=sys.argv[1:]; import dtk.media.plan, douyin_bridge; assert douyin_bridge.DTK_VERSION=='5.2.0'",
                        str(lib), str(dest / "src"), str(stage / "frametrace")], check=True, timeout=60)
