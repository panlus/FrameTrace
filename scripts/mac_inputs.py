"""Fetch versioned, SHA-256 pinned public inputs for build_release --mac-inputs."""
import hashlib
from pathlib import Path
import platform
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.build_macos import COBALT, INPUTS

PINS = {
    "darwin-arm64.LICENSE": "cb48bf09a11f5fb576cddb0431c8f5ed0a60157a9ec942adffc13907cbe083f2",
    "darwin-arm64.README": "05ba4b92c96605434b1aaae3eedf5a2c280c9607bf78ffca9a5b536d9af2dc6a",
    "darwin-x64.LICENSE": "2e1d16c72fd74e12063776371da757322f8b77589386532f4fd8634bde7de1af",
    "darwin-x64.README": "e88a0325f8e5b75210355e37341824f074d3cd82def2125be54c914b62848a36",
    "ffmpeg-darwin-arm64": "a90e3db6a3fd35f6074b013f948b1aa45b31c6375489d39e572bea3f18336584",
    "ffmpeg-darwin-x64": "ebdddc936f61e14049a2d4b549a412b8a40deeff6540e58a9f2a2da9e6b18894",
    "ffprobe-darwin-arm64": "bb2db6f5d8cef919da12fbf592119a987202a8c060a886f3cab091f9cab90b64",
    "ffprobe-darwin-x64": "fa3add0ce901f7241abe0dfc0155d958fc834aca3f8ce61f87cc712ae669c1e0",
    "cpython-3.12.16+20261215-aarch64-apple-darwin-install_only.tar.gz": "8f49cf65aeaf5f9e412ba809c8fd298bdd062e51995dcbe68fc566d70495ead4",
    "cpython-3.12.16+20261215-x86_64-apple-darwin-install_only.tar.gz": "b97d29d167d50b9e266b853edfcf8a2ff7923fb063cdf72c7e8f62e4ea9fc2f6",
    "node-v24.16.0-darwin-arm64.tar.gz": "39189dab4eeb15706c424af0ac08a3044c9e48f7db12a7d77f6b7aafc7dd5df6",
    "node-v24.16.0-darwin-x64.tar.gz": "298b4c7b3cb80765c8703e42b90324a4ece3b6634947b89e769c3c980ab55185",
    "a636575b09de1fc55d9b8cd98cac88f5f2f16b42": "a43ca2146d0dd95a70b032a6dba329ce5b8c3ec48942cdb9a3ff1303651228d1"
}


def prepare(dest: Path):
    arch = platform.machine()
    if sys.platform != "darwin" or arch not in ("arm64", "x86_64"):
        raise RuntimeError("Use a native Mac runner")
    dest.mkdir()
    cpu, node = ("aarch64", "arm64") if arch == "arm64" else ("x86_64", "x64")
    ff = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/"

    def fetch(base, name, output):
        sha = PINS[name]
        target = dest / output
        subprocess.run(["/usr/bin/curl", "-fsSL", "--proto", "=https", "--retry", "3", "--max-time", "300",
                        "-o", target, base + name.replace("+", "%2B")], check=True)
        with target.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                raise ValueError(f"Unexpected digest: {name}")
        print("Verified", name, sha, flush=True)

    fetch("https://github.com/astral-sh/python-build-standalone/releases/download/20261215/",
          f"cpython-3.12.16+20261215-{cpu}-apple-darwin-install_only.tar.gz", "python.tar.gz")
    fetch("https://nodejs.org/dist/v24.16.0/", f"node-v24.16.0-darwin-{node}.tar.gz", "node.tar.gz")
    for name in ("ffmpeg", "ffprobe"):
        fetch(ff, f"{name}-darwin-{node}", name)
    for name in ("LICENSE", "README"):
        fetch(ff, f"darwin-{node}.{name}", name)
    (dest / "ffmpeg-LICENSE").write_bytes(
        (ff + "\nhttps://github.com/eugeneware/ffmpeg-static\nhttps://ffmpeg.org/releases/\n").encode()
        + (dest / "README").read_bytes() + b"\n" + (dest / "LICENSE").read_bytes())
    fetch("https://codeload.github.com/imputnet/cobalt/zip/", COBALT, "cobalt.zip")
    with (dest / "SHA256SUMS").open("w", encoding="ascii") as sums:
        for name in INPUTS:
            with (dest / name).open("rb") as stream:
                print(hashlib.file_digest(stream, "sha256").hexdigest(), name, sep="  ", file=sums)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
