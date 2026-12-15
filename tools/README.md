# FrameTrace Local Tools

This directory holds local runtime tools used by FrameTrace:

- `tools/yt-dlp.exe`: standalone `yt-dlp` binary used for metadata resolution, search, and downloads (installed via `setup-yt-dlp.cmd`).
- `tools/cobalt/api`: local unmodified `imputnet/cobalt` 11.7.1 Node service started via `server.py --cobalt` / `start-frametrace.cmd`.
- `tools/douyin-api`: local unmodified `Evil0ctal/Douyin_TikTok_Download_API` 5.1.13 (`dtk`) with an isolated Python 3.12 `.venv`, started as a `127.0.0.1` loopback bridge via `server.py --douyin-api` / `start-frametrace.cmd` (reads local user Cookie from `data/douyin_cookie.txt`).

Binary and vendored runtime directories under `tools/` are ignored by Git (`.gitignore`).
