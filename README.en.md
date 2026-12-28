<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/frametrace-dark.png">
    <img alt="FrameTrace 帧迹" width="288" src="https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/frametrace-light.png">
  </picture>
</h1>

Collect video references from 11 platforms, generate illustrated shot breakdowns and find scenes by a line of dialogue. **Saving a bookmark requires no AI or video download.**

**FrameTrace 1.2.0** lets you drag clips into order and switch between English and Chinese. New downloads use Edit-ready MP4 by default. You can also keep the original streams.

**[Download the latest release · 1.2.0](https://github.com/panlus/FrameTrace/releases/latest)** · [Changelog (中文)](CHANGELOG.md) · [Report an issue](https://github.com/panlus/FrameTrace/issues) · [中文](README.md)

![FrameTrace 1.1.6 in dark mode showing eight references with folders and tags](docs/images/library.png)

*The 1.1.6 library shown here uses original fractal artwork and sample titles, platforms and download records. This screenshot uses the Chinese interface.*

## Download and install FrameTrace

**Before upgrading, quit FrameTrace and back up the entire `data/` folder and any custom download folder.** Versions 1.1.7 and 1.2.0 both use schema v12. The first launch of 1.2.0 initializes the custom order from your existing library. Version 1.1.6 cannot open the upgraded library. Keep your pre-upgrade backup in case you need to roll back.

| Computer | Download 1.2.0 |
| --- | --- |
| Windows x64 · stable | [Windows installer (.exe)](https://github.com/panlus/FrameTrace/releases/download/v1.2.0/FrameTrace-Setup-1.2.0.exe) |
| macOS 14+ · Apple Silicon (M series) · preview | [Apple Silicon (arm64.dmg)](https://github.com/panlus/FrameTrace/releases/download/v1.2.0/FrameTrace-macOS-1.2.0-arm64.dmg) |
| macOS 14+ · Intel · preview | [Intel (x86_64.dmg)](https://github.com/panlus/FrameTrace/releases/download/v1.2.0/FrameTrace-macOS-1.2.0-x86_64.dmg) |

<details>
<summary>Installation, signatures and checksums</summary>

Check your download against the [SHA-256 manifest](https://github.com/panlus/FrameTrace/releases/download/v1.2.0/release-manifest-1.2.0.json). Both platforms include the basic download tools.

- **Windows** — Run the unsigned installer, choose a writable folder and open FrameTrace 帧迹.
- **Mac** — Check the chip or processor in About This Mac. Open the DMG, drag `FrameTrace.app` to Applications, eject the disk image and launch from Applications. The app has an ad hoc signature and no Developer ID signature. The DMG is unsigned. Neither is notarized by Apple, so macOS may block launch.

</details>

<details>
<summary>Check for updates, roll back or migrate from the old Mac ZIP</summary>

**Check for updates.** By default, FrameTrace checks GitHub for a stable release at most once every seven days. Use Settings → Software updates to check manually or disable automatic checks. You decide when to download and install.

**Upgrade.** Quit from the Windows system tray or Mac menu bar and back up your library. On Windows, run the new installer. On Mac, replacing the app keeps the same user data.

**To return from 1.2.0 to 1.1.7**, quit FrameTrace and back up your current files. Saving any setting in 1.2.0 adds a field that prevents 1.1.7 from loading preferences, including your download folder. After reinstalling 1.1.7 and before opening it, restore only `data/settings.json` from the pre-upgrade backup. If it did not exist, move the newer settings file to a backup folder. Keep your current library and reports. Version 1.1.7 does not display custom ordering.

**To return to 1.1.6**, quit FrameTrace, save a separate copy of your newer data, reinstall 1.1.6 and restore the backup you made before upgrading. Reinstalling the older app alone cannot roll back the library. Your earlier backup will lack any changes made since the upgrade.

**Moving from the old Mac ZIP?** Before you first launch the app, use Finder to copy the entire old `data` folder into `~/Library/Application Support/FrameTrace/`. Keep the `data` folder itself. Avoid overwriting or merging an existing library. Keep the old directory and external media until you have checked all file paths.

</details>

## What’s new in 1.2.0

To reorder clips in the Library, choose **Custom**, clear search and extra filters, then press and hold a thumbnail or an empty area of a card. Drop it to save or press Esc to cancel. Each folder, the full library and unfiled items remember separate orders.

In **Settings → Video downloads**, choose a resolution limit and a download format independently. **Edit-ready MP4** is the default. It copies compatible streams and converts other tracks to H.264 video or AAC audio. Silent videos stay silent. Choose **Original streams** to keep the source codecs. Changes apply to new downloads. X and some other sources may return a higher resolution than requested.

Choose **中文 / English** at the bottom left or in the top bar on smaller screens. Titles, notes, transcripts and existing reports keep their original language.

## Start with one clip

1. **Save a bookmark.** In Discover, paste a video link or share text containing one link. Click Resolve link, then Bookmark on the result. In Library, choose a folder and add tags or notes. Discover does not search external sites by keyword.
2. **Get the video.** In Library, click Download to download the clip. Downloads depend on permissions and network access. For a Douyin clip you have not downloaded, you can also click Link local video to link a local copy.
3. **Install the analysis tools.** Open Settings → Local analysis to check, install or repair components and download the default speech model. You can also use 初始化本地 AI 分析环境 in the Windows Start menu or 安装或修复本地 AI… in the Mac menu bar.
4. **Generate a report.** Go to Settings → AI models and API → Add model. Choose a provider and model, enter a key if required and click Add and save. On the clip card, click Analysis → Start analysis.
5. **Read and export.** Open Reports → Read report to review timecodes and keyframes by chapter. Choose Export report for plain Markdown, a Markdown ZIP with images or PDF. PDF export needs a local installation of Edge, Chrome or Chromium. You can also choose Print.
6. **Find a scene.** Click Search or press `Ctrl + K` on Windows or `⌘ K` on Mac to search notes, reports and transcripts. In the example library below, search for 浪尖 (wave crest) and click Open chapter on the 蓝色浪尖的落点 result.

![FrameTrace 1.1.6 report reader showing chapter timecodes and a blue fractal keyframe](docs/images/report.png)

*This report uses an original sample clip and handwritten chapters. No model was called.*

<details>
<summary>Which links work on the 11 platforms?</summary>

Open Platforms & settings in Discover or Settings to check download requirements and installed tools.

| Platform | Link to paste |
| --- | --- |
| YouTube | A video page, a Short or a `youtu.be` link. |
| Bilibili | A full BV or av video page, optionally with a part number. You can save a `b23.tv` short link. Use the final address after the redirect to fetch missing details. |
| Vimeo | A public page in the form `vimeo.com/123456`. |
| Douyin | A public video page, share link or share text. By default, FrameTrace tries the public share page. |
| Xiaohongshu | A video note. If a short link fails, paste the final URL after the redirect, including the share parameters. |
| MANA | A project page such as `manamana.net/video/detail?id=123`. |
| Instagram, X / Twitter, Reddit | A public post with one video. Use native Reddit videos. Avoid galleries and links to other sites. |
| TikTok, Pinterest | A full video page or a video Pin. Avoid profiles and boards. |

For Bilibili and Vimeo, use the menu beside Download to choose a signed-in browser for one download. Optional Douyin credentials live in the local plain-text file `data/douyin_cookie.txt`. Keep it private.

</details>

## Find your library and exported files

- **Library.** FrameTrace stores bookmarks, notes, keyframes, transcripts and reports locally. Windows uses `data/` under the installation folder by default. The Mac app uses `~/Library/Application Support/FrameTrace/data/`.
- **Videos.** The default folder is `data/downloads/`. Changes under Settings → Video downloads apply to new downloads. If you move a video, use Missing → Relink local file… on its card to locate the file again.
- **Exports.** Choose a destination in the save dialog. If no dialog appears, check your browser’s downloads.

<details>
<summary>Which operations use the network?</summary>

Shot detection and transcription run locally. Resolving links and downloading videos contact the source site. Installing components, fetching models and checking for updates also require internet access.

Cloud analysis may send clip details, notes, transcripts, keyframes or compressed audio and video to your provider and incur charges. Optional web research also sends search terms. Use only material you have permission to process. Redact paths, keys, cookies and private media from issue reports.

</details>

Developed by Panlus Jing with AI. Original work © 2026 Panlus Jing under the [MIT license](LICENSE). [Third-party terms](THIRD-PARTY-NOTICES.md) apply, including MIT + Commons Clause for React Bits ShapeGrid and Stack.

[Build and test guide (Chinese)](https://github.com/panlus/FrameTrace/blob/main/docs/BUILD.md) · [macOS preview builds](https://github.com/panlus/FrameTrace/actions/workflows/macos.yml)
