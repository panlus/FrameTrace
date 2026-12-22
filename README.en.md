<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/frametrace-dark.png">
    <img alt="FrameTrace 帧迹" width="288" src="https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/frametrace-light.png">
  </picture>
</h1>

Collect video references from 11 platforms, generate illustrated shot breakdowns and find scenes by a line of dialogue. **Saving clips requires no AI.**

**New in 1.1.7** — You can read, search and export existing reports after removing a bookmark or clearing the analysis cache. Open 设置 → 本地分析环境 to install or repair the optional analysis tools.

**[Download the latest release · 1.1.7](https://github.com/panlus/FrameTrace/releases/latest)** · [Changelog (中文)](CHANGELOG.md) · [Report an issue](https://github.com/panlus/FrameTrace/issues) · [中文](README.md)

![FrameTrace 1.1.6 in dark mode showing eight references with folders and tags](docs/images/library.png)

*The 1.1.6 library shown here uses original fractal artwork and sample titles, platforms and download records. The interface is in Chinese.*

## Choose your download

**Before upgrading, quit FrameTrace and back up the entire `data/` folder and any custom download folder.** Version 1.1.7 upgrades the library to schema v12. Version 1.1.6 cannot open the upgraded library. Keep your pre-upgrade backup in case you need to roll back.

| Computer | Download 1.1.7 |
| --- | --- |
| Windows x64 · stable | [Windows installer (.exe)](https://github.com/panlus/FrameTrace/releases/download/v1.1.7/FrameTrace-Setup-1.1.7.exe) |
| macOS 14+ · Apple Silicon (M series) · preview | [Apple Silicon (arm64.dmg)](https://github.com/panlus/FrameTrace/releases/download/v1.1.7/FrameTrace-macOS-1.1.7-arm64.dmg) |
| macOS 14+ · Intel · preview | [Intel (x86_64.dmg)](https://github.com/panlus/FrameTrace/releases/download/v1.1.7/FrameTrace-macOS-1.1.7-x86_64.dmg) |

<details>
<summary>Installation, signatures and checksums</summary>

Check your download against the [SHA-256 manifest](https://github.com/panlus/FrameTrace/releases/download/v1.1.7/release-manifest-1.1.7.json). Both platforms include the basic download tools.

- **Windows** — Run the unsigned installer, choose a writable folder and open FrameTrace 帧迹.
- **Mac** — Check the chip or processor in About This Mac. Open the DMG, drag FrameTrace.app to Applications, eject the disk image and launch from Applications. The app has an ad hoc signature and no Developer ID signature. The DMG is unsigned. Neither is notarized by Apple, so macOS may block launch.

</details>

<details>
<summary>Updates and migration from the old Mac ZIP</summary>

Quit from the system tray or menu bar and back up `data/` and any custom download folder. On Windows, run the new installer. On Mac, replacing the app keeps the same user data.

**To return to 1.1.6**, quit FrameTrace, save a separate copy of your newer data, reinstall 1.1.6 and restore the backup you made before upgrading. Reinstalling the older app alone cannot roll back the library. Your earlier backup will lack any changes made since the upgrade.

**Moving from the old Mac ZIP?** Before you first launch the app, use Finder to copy the entire old `data` folder into `~/Library/Application Support/FrameTrace/`. Keep the `data` folder itself. Avoid overwriting or merging an existing library. Keep the old directory and external media until you have checked all file paths.

By default, FrameTrace checks GitHub for a stable release at most once every seven days. You decide when to download and install. Use 设置 → 软件更新 to check manually or disable automatic checks.

</details>

## Start with one clip

1. **Save.** In Discover (发现), paste one video link or share text containing one link. Click 解析链接, then 收藏 on the result to save it. Discover no longer searches external sites by keyword.
2. **Download.** In Library (资料库), organize clips into folders and add tags without an API key. To analyze a clip, click 下载 on its card. A link can resolve even when permissions or network conditions prevent a download.
3. **Install the optional analysis tools.** In 1.1.7, open 设置 → 本地分析环境 to check, install or repair components and download the default speech model. You can also use 初始化本地 AI 分析环境 in the Windows Start menu or 安装或修复本地 AI… in the Mac menu bar.
4. **Configure and analyze.** Go to 设置 → AI 模型与分析 API → 添加模型配置. Choose a provider, enter a key if required, select a model and click 添加并保存. On the downloaded clip, click 分析 / 报告 → 开始深度分析.
5. **Read and export.** Open 报告 → 阅读报告 to review timecodes and keyframes by chapter. Choose 导出报告 for plain Markdown, a ZIP with images or PDF. PDF needs a compatible local browser. You can also choose 浏览器打印.
6. **Find a scene.** Click 全库检索 or press `Ctrl + K` on Windows or `⌘ K` on Mac to search notes, reports and transcripts. In the example below, searching for 浪尖 (wave crest) and choosing 直达章节 on the 蓝色浪尖的落点 result takes you back to the first illustration.

![FrameTrace 1.1.6 report reader showing chapter timecodes and a blue fractal keyframe](docs/images/report.png)

*This report uses an original sample clip and handwritten chapters. No model was called.*

<details>
<summary>Which links work on the 11 platforms?</summary>

Open 支持的平台与设置 in Discover or Settings to check download requirements and installed tools.

| Platform | Link to paste |
| --- | --- |
| YouTube, Bilibili, Vimeo | A single video page. For Bilibili, try the full BV or av page if a short link lacks details. For Vimeo, use the numeric video page. |
| Douyin, Xiaohongshu | A Douyin video or short link, or a Xiaohongshu video note. Douyin tries public sharing by default. If a short note link fails, copy the full address after the redirect. |
| MANA | A project page such as `manamana.net/video/detail?id=123`. |
| Instagram, X / Twitter, Reddit | A public post with a single video. Avoid albums. |
| TikTok, Pinterest | The full URL of one video or video Pin. Avoid profile and board links. |

For Bilibili and Vimeo, the menu beside 下载 lets you choose a signed-in browser for one download. Optional Douyin credentials are stored locally in plain text. Keep that file private.

</details>

<details>
<summary>Local data and network access</summary>

Bookmarks, notes, keyframes, transcripts and reports live in the local `data/` folder. Videos go to the folder set under 设置 → 视频下载. Shot detection and transcription run locally. Resolving links and downloading contact the source site. Installing components, fetching models and checking for updates require internet access.

Cloud analysis may send clip details, notes, transcripts, keyframes or compressed audio and video to your provider and incur charges. Optional web research also sends search terms. Use only material you have permission to process. Redact paths, keys, cookies and private media from issue reports.

</details>

Developed by Panlus Jing with AI. Original work © 2026 Panlus Jing under the [MIT license](LICENSE). [Third-party terms](THIRD-PARTY-NOTICES.md) apply, including MIT + Commons Clause for React Bits ShapeGrid and Stack.

[Build and test guide (Chinese)](https://github.com/panlus/FrameTrace/blob/main/docs/BUILD.md) · [macOS preview builds](https://github.com/panlus/FrameTrace/actions/workflows/macos.yml)
