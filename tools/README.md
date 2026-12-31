# FrameTrace Local Tools

This directory holds local runtime tools used by FrameTrace:

- yt-dlp 2026.10.21 is bundled on both platforms. `tools/yt-dlp.exe` on Windows and `tools/yt-dlp` in the Mac app provide metadata resolution and downloads.
- `tools/cobalt/api`: local unmodified `imputnet/cobalt` 11.7.1 Node service started via `server.py --cobalt` / `start-frametrace.cmd`.
- `tools/douyin-api`: FrameTrace uses the unmodified Evil0ctal DTK HTTP adapter. The legacy script environment uses DTK 5.1.13 (`ed4ec42`). The Windows installer and macOS app pin DTK 5.2.0 (`f8333fe`) in `scripts/build_douyin.py`.
- The loopback bridge uses the public share page by default. Only desktop detail requests use optional local authorization from `data/douyin_cookie.txt`.

Binary and vendored runtime directories under `tools/` are ignored by Git (`.gitignore`).
