"""Explicit, online-only installation of the official project-local Windows yt-dlp.

Nothing imports or runs this installer during application startup. No pip, PATH,
cookies, user configuration, or ffmpeg installation is involved.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit


LATEST_EXE = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
RELEASE_ROOT = "https://github.com/yt-dlp/yt-dlp/releases/download/"
ASSET_HOSTS = frozenset({
    "github.com", "release-assets.githubusercontent.com",
    "objects.githubusercontent.com", "github-releases.githubusercontent.com",
})
MAX_EXE_BYTES = 150 * 1024 * 1024
MAX_SUMS_BYTES = 2 * 1024 * 1024
REQUEST_TIMEOUT = 30
TRANSFER_TIMEOUT = 300
VERSION_TIMEOUT = 15
TAG_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"


class SetupError(RuntimeError):
    pass


def validate_url(url: str) -> str | None:
    """Validate every requested/redirected URL; return a pinned release tag."""
    try:
        parsed = urlsplit(url)
        if (not isinstance(url, str) or any(ord(c) <= 32 or ord(c) == 127 for c in url)
                or "\\" in url or parsed.scheme != "https"
                or parsed.hostname not in ASSET_HOSTS or parsed.port not in (None, 443)
                or parsed.username is not None or parsed.password is not None or parsed.fragment):
            raise SetupError("Download URL is not an approved official HTTPS release asset.")
        if parsed.hostname == "github.com":
            if parsed.query:
                raise SetupError("Unexpected query on the official release URL.")
            if parsed.path == "/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe":
                return None
            match = re.fullmatch(
                rf"/yt-dlp/yt-dlp/releases/download/({TAG_PATTERN})/(?:yt-dlp\.exe|SHA2-256SUMS)",
                parsed.path,
            )
            if not match:
                raise SetupError("Download is outside the official yt-dlp release path.")
            return match[1]
        return None
    except (ValueError, TypeError) as exc:
        raise SetupError("Invalid release URL.") from exc


class OfficialRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 6
    max_repeats = 2

    def __init__(self, initial_url: str):
        super().__init__()
        self.release_tag = validate_url(initial_url)
        self.redirects = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.redirects += 1
        if self.redirects > self.max_redirections:
            raise SetupError("Too many release redirects.")
        tag = validate_url(newurl)
        if tag:
            if self.release_tag is not None and self.release_tag != tag:
                raise SetupError("Release changed during download; existing tool was retained.")
            self.release_tag = tag
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url: str, destination: Path, maximum: int) -> str | None:
    redirects = OfficialRedirects(url)
    # Deliberately do not import system proxy settings, cookies or auth handlers.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), redirects)
    request = urllib.request.Request(url, headers={"User-Agent": "FrameTrace-local-setup/0.10"})
    deadline = time.monotonic() + TRANSFER_TIMEOUT
    with opener.open(request, timeout=REQUEST_TIMEOUT) as response:
        validate_url(response.geturl())
        if response.status != 200:
            raise SetupError(f"Release download returned HTTP {response.status}.")
        advertised = response.headers.get("Content-Length")
        if advertised is not None and (not advertised.isdigit() or int(advertised) > maximum):
            raise SetupError("Release asset exceeds its permitted size.")
        count = 0
        with destination.open("wb") as output:
            while True:
                if time.monotonic() > deadline:
                    raise SetupError("Release download exceeded its time limit.")
                chunk = response.read(min(65536, maximum + 1 - count))
                if not chunk:
                    break
                count += len(chunk)
                if count > maximum:
                    raise SetupError("Release asset exceeds its permitted size.")
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        if count == 0 or (advertised is not None and count != int(advertised)):
            raise SetupError("Release asset is empty or incomplete.")
    return redirects.release_tag


def _plain_path(path: Path) -> bool:
    return not path.is_symlink() and not (hasattr(path, "is_junction") and path.is_junction())


def _safe_tools(root: Path) -> tuple[Path, Path]:
    root = root.absolute()
    if root.resolve() != root or not _plain_path(root):
        raise SetupError("Project root must be a regular local directory.")
    tools = root / "tools"
    if not _plain_path(tools):
        raise SetupError("Project tools directory cannot be a link or junction.")
    tools.mkdir(exist_ok=True)
    if not tools.is_dir() or tools.resolve() != tools:
        raise SetupError("Project tools directory escapes the project.")
    target = tools / "yt-dlp.exe"
    if not _plain_path(target) or (target.exists() and (not target.is_file() or target.stat().st_nlink != 1)):
        raise SetupError("Existing yt-dlp.exe must be a regular, unlinked file.")
    return tools, target


def _stage(directory: Path, suffix: str) -> Path:
    fd, name = tempfile.mkstemp(prefix=".yt-dlp-setup-", suffix=suffix, dir=directory)
    os.close(fd)
    return Path(name)


def install(root: Path) -> dict[str, str]:
    tools, target = _safe_tools(root)
    staged: list[Path] = []
    try:
        exe = _stage(tools, ".exe")
        staged.append(exe)
        tag = download(LATEST_EXE, exe, MAX_EXE_BYTES)
        if not tag or not re.fullmatch(TAG_PATTERN, tag):
            raise SetupError("Could not pin the release version; existing tool was retained.")
        sums = _stage(tools, ".sha256")
        staged.append(sums)
        download(RELEASE_ROOT + tag + "/SHA2-256SUMS", sums, MAX_SUMS_BYTES)
        digest = _digest(exe)
        matches = re.findall(r"(?m)^([a-fA-F0-9]{64})[ \t]+\*?yt-dlp\.exe[ \t]*\r?$", sums.read_text(encoding="utf-8"))
        if len(matches) != 1 or matches[0].lower() != digest:
            raise SetupError("Official SHA256 checksum did not match; existing tool was retained.")
        with exe.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise SetupError("Downloaded file is not a Windows PE executable.")
        # The standalone binary may unpack itself; keep that temporary runtime
        # inside this project too, rather than using the user's TEMP directory.
        with tempfile.TemporaryDirectory(prefix=".yt-dlp-check-", dir=tools) as runtime:
            child_env = os.environ.copy()
            child_env.update(TEMP=runtime, TMP=runtime, TMPDIR=runtime)
            result = subprocess.run(
                [str(exe), "--ignore-config", "--no-cache-dir", "--version"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=VERSION_TIMEOUT, shell=False, cwd=tools, env=child_env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        version = result.stdout.strip()
        if result.returncode != 0 or not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}(?:[A-Za-z0-9._+-]{0,64})?", version):
            raise SetupError("Downloaded yt-dlp failed its bounded version check.")
        # Check again immediately before publishing, leaving the previous exe in
        # place on every failure before the atomic replacement.
        _safe_tools(root)
        os.replace(exe, target)
        return {"path": str(target), "version": version, "sha256": digest, "release": tag}
    finally:
        for path in staged:
            if path.exists() and _plain_path(path) and path.parent.resolve() == tools:
                try:
                    path.unlink()
                except OSError:
                    print("Could not remove installer staging file:", path.name)


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    print("FrameTrace: downloading the OFFICIAL Windows yt-dlp into this project only.")
    try:
        result = install(root)
    except (SetupError, OSError, urllib.error.URLError, subprocess.SubprocessError, UnicodeError) as exc:
        print(f"Setup failed: {exc}")
        print("Any previous yt-dlp.exe was retained. No system PATH changes were made.")
        print("Manual alternative: download yt-dlp.exe from https://github.com/yt-dlp/yt-dlp/releases")
        print("Verify SHA2-256SUMS, place it in this project's tools folder, then restart FrameTrace.")
        return 1
    print("Installed:", result["path"])
    print("Version:", result["version"])
    print("SHA256:", result["sha256"])
    print("Restart FrameTrace with start-frametrace.cmd, then use the bookmark's metadata button.")
    print("Metadata extraction does not require ffmpeg and does not download videos.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
