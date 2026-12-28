"""Opt-in user actions and throttled, metadata-only GitHub release checks."""
import http.client
import json
import re
import sys
import time
from pathlib import Path
from urllib.request import HTTPSHandler, OpenerDirector, ProxyHandler, Request

from . import __version__
from .settings import SettingsStore

REPOSITORY = "panlus/FrameTrace"
DAY = 86400
LIMIT = 1024 * 1024


def version_tuple(tag):
    if isinstance(tag, str) and re.fullmatch(r"v?(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", tag):
        return tuple(map(int, tag.removeprefix("v").split(".")))
    return None


def latest_release():
    # Use the environment/system proxy and HTTPS only. No redirect handler:
    # inspect every HTTP status ourselves without following a Location header.
    opener = OpenerDirector()
    opener.add_handler(ProxyHandler())
    opener.add_handler(HTTPSHandler())
    request = Request(f"https://api.github.com/repos/{REPOSITORY}/releases/latest",
                      headers={"Accept": "application/vnd.github+json", "User-Agent": "FrameTrace"})
    with opener.open(request, timeout=10) as response:
        if response.status == 404:
            return None
        if response.status != 200:
            raise ValueError("Unexpected GitHub response")
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("Oversized GitHub response")
        return json.loads(raw.decode("utf-8"))


def release_link(tag, asset=False):
    # Derive both links locally. Neither the remote payload nor the cache chooses a URL.
    root = f"https://github.com/{REPOSITORY}/releases"
    version = tag.removeprefix("v")
    if asset and sys.platform == "win32":
        return f"{root}/download/{tag}/FrameTrace-Setup-{version}.exe"
    if asset and sys.platform == "darwin":
        return f"{root}/download/{tag}/FrameTrace.dmg"
    return f"{root}/tag/{tag}"


def release_result(data):
    if data is None:
        return {"result": "unavailable"}
    if not isinstance(data, dict):
        raise ValueError("Invalid release")
    tag = data.get("tag_name")
    if data.get("draft") is not False or data.get("prerelease") is not False or not version_tuple(tag):
        return {"result": "unavailable"}
    notes = data.get("body")
    assets = data.get("assets")
    urls = {item["browser_download_url"] for item in assets or []
            if isinstance(item, dict) and isinstance(item.get("browser_download_url"), str)}
    return {"result": "ok", "tag": tag,
            "notes": notes.strip()[:2000] if isinstance(notes, str) else "",
            "platform": sys.platform if release_link(tag, True) in urls else ""}


class UpdateStore(SettingsStore):
    filename = "updates.json"

    def __init__(self, data_dir: Path, workspace: Path):
        super().__init__(data_dir, workspace)
        self.defaults = {"enabled": True, "attempt": 0, "result": "idle", "tag": "", "notes": "",
                         "platform": "", "skipped": "", "later": "", "until": 0}

    def _validate(self, patch):
        if not isinstance(patch, dict) or any(
            key not in self.defaults or type(value) is not type(self.defaults[key])
            for key, value in patch.items()
        ):
            raise ValueError("无效的更新设置。")
        for key in ("tag", "skipped", "later"):
            if patch.get(key) and not version_tuple(patch[key]):
                raise ValueError("无效的版本。")
        return patch

    def _response(self, settings):
        return settings

    def status(self):
        state = self.get()
        tag = state["tag"]
        status = state["result"]
        result = {"enabled": state["enabled"], "current": __version__, "status": status, "notify": False}
        if status == "ok":
            if not tag or version_tuple(tag) <= version_tuple(__version__):
                return dict(result, status="current")
            version = tag.removeprefix("v")
            visible = state["enabled"] and version != state["skipped"] and (
                version != state["later"] or time.time() >= state["until"])
            url = release_link(tag, state["platform"] == sys.platform)
            return dict(result, status="available", version=version, notify=visible, notes=state["notes"],
                        url=url, platform={"win32": "Windows", "darwin": "macOS"}.get(sys.platform)
                        if url != release_link(tag) else None)
        return result

    def perform(self, body):
        # Only update requests share this lock. Library and settings requests remain independent.
        with self._lock:
            if body in ({"action": "auto"}, {"action": "check"}):
                state = self.get()
                now = int(time.time())
                if body["action"] == "auto" and (not state["enabled"] or
                        (state["attempt"] and now - state["attempt"] < 7 * DAY)):
                    return self.status()
                # Throttle even interrupted checks without discarding a known update.
                self.update({"attempt": now})
                try:
                    result = release_result(latest_release())
                    result.get("notes", "").encode("utf-8")
                except (OSError, http.client.HTTPException, ValueError, TypeError, RecursionError):
                    cached = self.status()
                    if cached["status"] == "available":
                        # Report this failure but keep the notification and download usable.
                        return dict(cached, status="error")
                    result = {"result": "error"}
                if result["result"] != "ok":
                    result.update(notes="", tag="", platform="")
                self.update(result)
            elif isinstance(body, dict) and set(body) == {"action", "enabled"} and body["action"] == "enable":
                self.update({"enabled": body["enabled"]})
            elif (isinstance(body, dict) and set(body) == {"action", "version"}
                  and body["action"] in ("later", "skip") and body["version"]
                  and body["version"] == self.status().get("version")):
                version = body["version"]
                self.update({"skipped": version} if body["action"] == "skip" else
                            {"later": version, "until": int(time.time()) + DAY, "skipped": ""})
            else:
                raise ValueError("无效的更新操作。")
            return self.status()
