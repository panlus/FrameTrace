"""Test fixtures stay inside the project; no system temporary files."""

from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def workspace_temp(prefix="test-"):
    parent = ROOT / "tests" / ".tmp"
    parent.mkdir(parents=True, exist_ok=True)
    return TemporaryDirectory(prefix=prefix, dir=parent)


def video(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", **overrides):
    data = {
        "url": url,
        "source": "youtube",
        "title": "镜头语言与光线研究",
        "author": "Panlus",
        "thumbnail_url": None,
        "duration": None,
        "verified": False,
        "notes": "",
        "tags": [],
    }
    data.update(overrides)
    return data
