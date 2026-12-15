# FrameTrace 帧迹

[中文](README.md) · English · [Build from source](docs/BUILD.md)

**Turn video references into illustrated notes you can revisit shot by shot.** A local desktop app for Windows and macOS by Panlus Jing. The interface is in Chinese.

Remember a sweep of light but not the film it came from? Organize clips in folders, tag them, detect shots and generate a report with keyframes. Search across notes, transcripts and reports to find the chapter and timecode.

## Get FrameTrace

**[v1.1.5](https://github.com/panlus/FrameTrace/releases/tag/v1.1.5) is available.** Choose your platform below and verify your download against the [SHA-256 manifest](https://github.com/panlus/FrameTrace/releases/download/v1.1.5/release-manifest-1.1.5.json).

| Platform | Download | First run |
| --- | --- | --- |
| Windows x64 | [FrameTrace-Setup-1.1.5.exe](https://github.com/panlus/FrameTrace/releases/download/v1.1.5/FrameTrace-Setup-1.1.5.exe) | Choose a writable folder in the installer. Python, Node.js, Cobalt, yt-dlp and FFmpeg are bundled. Local analysis and Douyin support are optional installs. |
| macOS | [FrameTrace-macOS-1.1.5.zip](https://github.com/panlus/FrameTrace/releases/download/v1.1.5/FrameTrace-macOS-1.1.5.zip) | Unzip to a writable folder. Run `setup-macos.command` online once, then launch `FrameTrace.command`. This script-based package needs Python 3.12+ and local tools. Homebrew is recommended. Testing on a Mac is still pending. |

**Before upgrading**, quit FrameTrace and back up `data/` and any custom media folders. In 1.1.4, use Settings → Software updates (设置 → 软件更新) to check now. For earlier versions, download the package directly. Installation is manual.

## What's new in 1.1.5

- On Windows, the tray and a second launch first try to restore the current library window. Close that window and click the tray to reopen it.
- Open **支持的平台与设置** beside the link field in Discover or in Settings. Paste a link, resolve it, then click 收藏 to save. You can configure optional tools later. Keyword search in Discover uses YouTube only.
- For Douyin, open the local configuration from a failed lookup, clip card or download task. Check the file, then retry the original action. Finding a field locally does not confirm access to the platform.
- Automatic PDF export tries another available browser by default if rendering fails. You can also use Browser print (浏览器打印), review the images and save as PDF.

## Which link should I use?

| Platform | Link | Setup and downloads |
| --- | --- | --- |
| YouTube, Bilibili, Vimeo | Single videos, BV/av pages or numeric Vimeo pages. Save b23.tv links directly or use the expanded URL for metadata. | For Bilibili and Vimeo, use 下载 ▾ in the library to choose Chrome, Edge or Firefox for one download. Browser sessions are never selected automatically. |
| Xiaohongshu | Paste the shared link or the video note URL from the address bar. Both `/explore/` and `/discovery/item/` are supported. | No cookie setup required. Only if an xhslink.com short link fails, open it in a browser and paste the full note URL after redirection. |
| Douyin | A single video page or v.douyin.com link. | You can bookmark first. Resolving and downloading require the optional component and local configuration. |
| MANA | `manamana.net/video/detail?id=NUMBER` | Public video pages need no extra setup. |
| Instagram, X, Reddit | Single public video posts, excluding galleries. | Downloads require Cobalt, bundled on Windows and initialized by the macOS setup script. |
| TikTok, Pinterest | Full `tiktok.com/@user/video/NUMBER` or `pinterest.com/pin/NUMBER` links. | Downloads prefer Cobalt and can use yt-dlp if it is absent or for some compatibility failures. |

**Douyin setup**　If the component is missing on Windows, run `.\setup-local-ai.cmd --douyin-only` from the installation folder. On macOS run `setup-macos.command` with Python 3.12 or 3.13, skip AI setup and select Douyin. Restart after installation. If a local field is missing, choose 打开本机配置 to edit `douyin_cookie.txt` in the current library. Enter only the required field. This is a local plain-text file. Keep its contents and screenshots private.

## Try one clip

1. **Collect.** Paste a video link you have permission to use into Discover (发现). Save it to a folder and tag it. Organizing references requires no model key.
2. **Ask a question.** Download the clip, install local analysis tools and configure a model in Settings (设置). Open Analysis / Report (分析 / 报告) and ask “How does the bright line guide the eye toward the crest?” Include a transcript if the clip has dialogue.
3. **Return to the shot.** Use library-wide search (全库检索) to find a phrase. Compare the timecoded chapter with its keyframes. Export Markdown, a ZIP with images, or PDF when supported locally.

![Eight synthetic motion studies organized by folder and tag](docs/images/library.png)

*Library. The covers, titles and platform records are synthetic. No real footage was used.*

![A report showing a timecoded outline and the first blue wave keyframe](docs/images/report.png)

*Report reader. The three chapters use synthetic frames and hand-written text. No model was called.*

## Data and network access

- Bookmarks, notes, frames, transcripts and reports stay in the local `data/` directory. Videos go to your download folder. Resolving links and downloading contact the source platform and depend on access rights and site restrictions.
- Shot detection and transcription run locally. Installing dependencies and fetching models requires internet access. Cloud analysis can send metadata, notes, transcripts, selected frames or compressed audio and video to your provider. Optional web search sends queries. Review provider terms and costs before use.
- On startup, the default interface checks GitHub for a stable release at most once every seven days, including failed attempts. Checks send no library files or model keys. A blue dot indicates an update. You can snooze or skip it, check manually or disable automatic checks in Settings → Software updates (软件更新). Downloads and installation are manual.

## Feedback and development

Please report your OS version, steps and expected result in [Issues](https://github.com/panlus/FrameTrace/issues). Redact local paths and omit API keys, cookies and private media.

[Build and test guide (Chinese)](docs/BUILD.md) · [MIT license](LICENSE) · [Third-party notices](THIRD-PARTY-NOTICES.md)

Original work © 2026 Panlus Jing. Third-party terms remain in effect, including MIT + Commons Clause for React Bits ShapeGrid and Stack.
