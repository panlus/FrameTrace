# FrameTrace changelog

[English guide](README.en.md) · [中文更新记录](CHANGELOG.md) · [All releases and downloads](https://github.com/panlus/FrameTrace/releases)

## 1.2.1 · Report language, bookmarks and download checks

**2026-12-31** · [1.2.1 downloads and checksums](https://github.com/panlus/FrameTrace/releases/tag/v1.2.1) · Windows x64 stable / macOS preview

- Save a YouTube link even when YouTube asks for human verification. The card shows any public preview available. Retry later to fetch the full details or download the video.
- On first launch, FrameTrace selects Chinese or English based on your system display language and remembers your changes. The Windows installer, desktop menus and local AI setup support both languages. English labels now fit in the reader settings.
- New reports use the interface language at the time you start the analysis. Web research prompts and export labels follow the report language. Transcripts and quoted material keep their original wording. Run the analysis again in the other language to keep both versions. English print captions now include a space after the figure number.
- Both download formats check YouTube’s stream list against the resulting file. Videos without an audio track stay silent. FrameTrace rejects files that lost their audio during merging.
- Public metadata requests for X, Vimeo, Pinterest and Reddit now respect system and environment proxy settings.

**Upgrading** · FrameTrace keeps your bookmarks, custom order and previous reports on library schema v12. Back up your data first. Older versions may not read newer data or settings. In particular, 1.2.0 cannot read a settings file that contains `language`.

## 1.2.0 · Custom ordering, edit-ready MP4s and an English interface

**2026-12-28** · [1.2.0 downloads and checksums](https://github.com/panlus/FrameTrace/releases/tag/v1.2.0) · Windows x64 stable / macOS preview

- **Custom order.** In Library, choose Custom, clear the search box and remove any tag or platform filters. Press and hold a card to drag it. The full library, Unfiled and each folder remember separate orders. Sorting by date added preserves your arrangement.
- **Language.** Switch between Chinese and English. Task controls, reports and download settings now fit better on narrow screens.
- **Download format.** New downloads default to Edit-ready MP4. Choose Original streams to keep the source codecs. When transcoding, FrameTrace pads odd dimensions by one pixel on the right or bottom. Fixed frame timing and audio/video start times for some clips after remuxing. Existing files stay unchanged.
- **Links.** On X, right-click a video to copy its address. The `/video/N` suffix selects that video in a post with multiple attachments. FrameTrace also identifies more posts without video and gives clearer explanations when it cannot resolve a link.
- **Updates.** Release notes now support headings, lists and tables. The desktop app opens update downloads in your default browser. Update checks support HTTPS proxies configured in system settings or environment variables. A temporary loss of connectivity no longer clears an existing update notice.

**Upgrading.** Quit FrameTrace and back up your data first. Versions 1.1.7 and 1.2.0 both use library schema v12. Until you upgrade, you will still see the previous version’s update window.

**Returning to 1.1.7.** Quit FrameTrace and make a separate backup of your current data. You only need to restore your old settings if `data/settings.json` contains `download_format`, which 1.1.7 cannot read. In that case, reinstall 1.1.7 and restore just `data/settings.json` from your pre-upgrade backup before launching it. If there was no settings file before the upgrade, move the newer file out of `data/` instead. Keep your current library.

## 1.1.7 · Keep reports after removing bookmarks

**2026-12-22** · [1.1.7 downloads and checksums](https://github.com/panlus/FrameTrace/releases/tag/v1.1.7) · Windows x64 stable / macOS preview

- **Bookmarks and reports.** Review affected files before removing a bookmark and choose whether to delete the original video. Each report version keeps its keyframes, sources and transcript appendix. You can still read, search and export reports. Bookmark the same link again to reconnect them.
- **Storage.** Check disk usage by file type, clear analysis caches that FrameTrace can rebuild and retry failed cleanup tasks.
- **Local analysis.** Check, install or repair components in Settings and download the default speech model in advance. Videos without audio skip transcription. Visual analysis can continue if the speech model fails to download. In automatic mode, FrameTrace tries the CPU if the GPU cannot load the model. If loading still fails and FrameTrace detects a damaged copy of the default model, you can download it again.
- **Reading and progress.** In the report reader, `Ctrl+A` or `⌘A` selects only the report body. Track model loading, decoding and transcription during analysis, then review the time spent on each stage in the report.
- **Upgrading and rolling back.** Quit FrameTrace and back up the entire `data/` folder and any custom download folder. On first launch, 1.1.7 upgrades the library to schema v12. Version 1.1.6 cannot open this library. To go back, save a separate copy of your current data, reinstall 1.1.6 and restore your pre-upgrade backup. Previously lost content can only be recovered if a reliable source still exists.

## 1.1.6 · Douyin share text and a drag-and-drop Mac installer

**2026-12-17** · [1.1.6 downloads and checksums](https://github.com/panlus/FrameTrace/releases/tag/v1.1.6)

- **Mac preview.** On macOS 14 or later, choose the Apple Silicon or Intel DMG. Drag FrameTrace to Applications to use the bundled tools. Install local AI components from the menu bar when needed.
- **Public Douyin links.** Paste full share text or a short link into Discover to try resolving and downloading public clips without installing a separate Douyin component. If the download stops, FrameTrace tries an alternate URL.
- **High-quality Douyin downloads.** With valid local authorization, FrameTrace continues to prefer high-quality downloads after a restart. It prioritizes watermark-free video, then ranks available streams by resolution, bitrate and file size, highest first. If high-quality streams are unavailable, it can fall back to the public share page.
- **Platform guide.** Distinct colors highlight key actions, component status and warnings.
- **Windows and downloads.** Opening FrameTrace from the Windows system tray finds the existing window more reliably. Download errors now distinguish sign-in, transfer and audio/video merging problems.
- **Instagram.** When a video post returns only a cover image, FrameTrace checks the original post and retries. A still image no longer counts as a successful video download.
- **Discover.** Resolve link accepts a single video URL or share text containing one. Keywords alone no longer trigger external searches. You can still search across the app, within Library and inside reports.

## 1.1.5 · Return to the window you were using

**2026-12-15** · [1.1.5 release notes and downloads](https://github.com/panlus/FrameTrace/releases/tag/v1.1.5)

- **Windows.** Double-clicking FrameTrace again or clicking its tray icon restores the current library window when possible. If you closed the window, one click on the tray icon reopens it.
- **Platform guide.** Open the guide from Discover or Settings to see which links to paste and what each of the 11 platforms requires for downloads.
- **Douyin retries.** Open local settings from a link result, clip card or failed task. Retry in place after checking the settings. The new result replaces the previous message.
- **Illustrated PDFs.** If export fails in the default browser, FrameTrace tries other available browsers and checks the resulting file for completeness. You can also use Print to review images before saving a PDF.

## 1.1.4 · First public preview

**2026-12-15** · [1.1.4 release notes and downloads](https://github.com/panlus/FrameTrace/releases/tag/v1.1.4)

- **Bookmarks.** Organize video links into folders and add tags and notes. Organizing references requires no model API key.
- **Shot analysis.** Detect shots, extract keyframes and configure a model to generate illustrated reports. Export as Markdown, a ZIP with images or a PDF on supported systems.
- **Search.** Look up a line of dialogue or a camera technique and jump to the matching chapter and timecode.
- **Update notices.** By default, FrameTrace checks for stable releases at most once every seven days. A blue dot at the lower left signals an update. You decide when to download and install it.
