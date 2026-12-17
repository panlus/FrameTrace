# FrameTrace 帧迹

[中文](README.md) · English · [Build from source](docs/BUILD.md)

**Turn video references into illustrated notes you can revisit shot by shot.** A local desktop app for Windows and macOS by Panlus Jing. The interface is in Chinese.

Remember a sweep of light but not the film it came from? Organize clips in folders, tag them, detect shots and generate a report with keyframes. Search across notes, transcripts and reports to find the chapter and timecode.

## Get FrameTrace

[Latest release and SHA-256 manifest](https://github.com/panlus/FrameTrace/releases/latest) · [macOS preview builds](https://github.com/panlus/FrameTrace/actions/workflows/macos.yml)

In 1.1.6, Discover accepts links and share text only. Local search remains available. The installers bundle public Douyin support and media tools. Local AI is optional.

- Windows x64 users can run `FrameTrace-Setup-1.1.6.exe` after exiting the tray and backing up data.
- macOS 14+ preview users can choose the arm64 DMG for Apple Silicon or x86_64 for Intel. The app is ad hoc signed, without Developer ID or Apple notarization. macOS may block launch. Verify the checksum, drag the app to Applications, eject the image and launch from Applications.

Quit before replacing the app. To migrate from the old ZIP, back up first and copy the old data folder to `~/Library/Application Support/FrameTrace/data/` before first launch. Never overwrite an existing library. Keep original media and check absolute paths.

## Which link should I use?

| Platform | Link | Setup and downloads |
| --- | --- | --- |
| YouTube, Bilibili, Vimeo | Single videos, BV/av pages or numeric Vimeo pages. Save b23.tv links directly or use the expanded URL for metadata. | For Bilibili and Vimeo, use 下载 ▾ in the library to choose Chrome, Edge or Firefox for one download. Browser sessions are never selected automatically. |
| Xiaohongshu | Paste the shared link or the video note URL from the address bar. Both `/explore/` and `/discovery/item/` are supported. | No cookie setup required. Only if an xhslink.com short link fails, open it in a browser and paste the full note URL after redirection. |
| Douyin | A single video page or v.douyin.com link. | You can bookmark first. Public share support is bundled. |
| MANA | `manamana.net/video/detail?id=NUMBER` | Public video pages need no extra setup. |
| Instagram, X, Reddit | Single public video posts, excluding galleries. | Downloads require Cobalt, bundled in 1.1.6. |
| TikTok, Pinterest | Full `tiktok.com/@user/video/NUMBER` or `pinterest.com/pin/NUMBER` links. | Downloads prefer Cobalt and can use yt-dlp if it is absent or for some compatibility failures. |

**Douyin** uses public shares by default. Optional local authorization is private. Never share your configuration or screenshots of it.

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
