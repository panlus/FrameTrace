# FrameTrace 帧迹

**把收藏的片例整理成能按镜头回看的图文笔记。** Windows 与 macOS 本地应用，由 Panlus J与AI一同开发。

记得某个镜头里一束光扫过画面，却忘了是哪支片子？把影像按收藏夹和标签归档，切分镜头、提取关键帧，再用模型生成带图深度分析报告。下次搜一句旁白或一个手法，就能从全库检索结果找到相关章节和时间码！

## 下载与安装

**[v1.1.5](https://github.com/panlus/FrameTrace/releases/tag/v1.1.5) 正式版。** 请按系统选择安装包，下载后可对照 [SHA-256 校验清单](https://github.com/panlus/FrameTrace/releases/download/v1.1.5/release-manifest-1.1.5.json) 核验文件。

| 平台 | 下载 | 首次使用 |
| --- | --- | --- |
| Windows x64 | [FrameTrace-Setup-1.1.5.exe](https://github.com/panlus/FrameTrace/releases/download/v1.1.5/FrameTrace-Setup-1.1.5.exe) | 运行向导，选择可写目录。已内置 Python、Node.js、Cobalt、yt-dlp 和 FFmpeg。可按需勾选本地分析或抖音组件。 |
| macOS | [FrameTrace-macOS-1.1.5.zip](https://github.com/panlus/FrameTrace/releases/download/v1.1.5/FrameTrace-macOS-1.1.5.zip) | 解压到可写目录，先联网运行 `setup-macos.command`，再运行 `FrameTrace.command`。这是脚本版，需 Python 3.12+ 等本机依赖，建议先装 Homebrew。尚未在 Mac 实机验证。 |

**升级前**请退出帧迹，备份原有 `data/` 和自定义媒体目录。1.1.4 用户可在「设置 → 软件更新」手动检查，更早的版本请直接下载。安装由你确认。使用云端模型前，请确认服务商、费用和允许上传的内容。

## 1.1.5 有哪些变化

- Windows 托盘和重复双击会优先还原当前资料库的窗口。关掉窗口后，点一次托盘即可重新打开。
- 「发现」粘贴框旁和「设置」页都有「支持的平台与设置」。解析后点「收藏」才会保存，配置可稍后完成。关键词只搜 YouTube。
- 抖音解析或下载失败时，可从原卡片或下载任务打开本机配置，检查后直接重试。检查只确认读到了字段，能否访问仍取决于平台。
- 自动导出 PDF 失败时，默认会尝试其他可用浏览器。也可点「浏览器打印」，确认配图后另存为 PDF。

<!-- source-only -->

中文 · [English](README.en.md) · [从源码运行](docs/BUILD.md)

## 先从一个链接开始

| 平台 | 用什么链接 | 设置与下载 |
| --- | --- | --- |
| YouTube、B站、Vimeo | 单个视频、BV/av 视频页或 Vimeo 数字编号页。b23.tv 可先收藏，补全信息请用跳转后的视频页。 | B站和 Vimeo 可在资料库的「下载 ▾」按次选择 Chrome、Edge 或 Firefox。默认不借用浏览器登录状态。 |
| 小红书 | 直接粘贴分享链接或浏览器地址栏里的视频笔记链接。支持 `/explore/` 与 `/discovery/item/`。 | 无需预配 Cookie。只有 xhslink.com 短链未能解析时，才需用浏览器打开并复制跳转后的完整笔记地址再试。 |
| 抖音 | 单个作品页或 v.douyin.com 短链。 | 先收藏也可以。解析和下载需要可选组件与本机配置。 |
| MANA | `manamana.net/video/detail?id=数字` | 直接解析公开视频作品页，无需单独配置。 |
| Instagram、X、Reddit | 公开的单条视频帖，避开相册。 | 下载需要本地 Cobalt，Windows 安装版已内置，macOS 请先完成初始化。 |
| TikTok、Pinterest | 完整的 `tiktok.com/@用户名/video/数字` 或 `pinterest.com/pin/数字` 链接。 | 下载优先使用 Cobalt，未启动或部分兼容问题可用 yt-dlp。 |

**单独启用抖音**　Windows 未安装组件时，在安装目录打开终端运行 `.\setup-local-ai.cmd --douyin-only`。macOS 可重新运行 `setup-macos.command`，跳过 AI 并选择抖音组件（Python 3.12 或 3.13）。补装后退出并重开应用。若已提示缺少本机字段，无需重装。点「打开本机配置」查看或编辑当前资料库的 `douyin_cookie.txt`，按引导只填写所需字段。配置为本地明文，请勿分享文件、字段值或截图。

## 试着拆解一支短片

1. **收藏片例。** 在「发现」粘贴有权使用的视频链接，收藏到「波形研究」，打上「色彩」标签。整理收藏无需模型密钥。
2. **带着问题看镜头。** 下载原片，准备本地分析组件，在「设置」配置可用模型。打开「分析 / 报告」，试着问「亮线怎样把视线带向波峰？」。有对白时可加入转录。
3. **回查与分享。** 在「全库检索」搜索「波峰」，对照章节时间码与关键帧。导出纯 Markdown、带图 ZIP，或在本机支持时导出 PDF。

![资料库中按收藏夹和标签整理的八条合成动态图形片例](docs/images/library.png)

*资料库 · 封面、片名及平台记录均为合成演示，没有使用真实视频。*

![潮汐线报告的章节目录、首段时间码和蓝色波形关键帧](docs/images/report.png)

*报告阅读 · 同一片例的三段时间码和配图。示例文字为手写，未调用模型。*

## 数据与联网

- 收藏、笔记、关键帧、转录和报告保存在本机 `data/`，原片保存在下载目录。解析与下载会访问来源平台，能否下载取决于站点限制和访问权限。
- 镜头切分和转录在本机运行，首次安装依赖或获取模型需要联网。云端分析可能向所选服务商发送片例信息、笔记、转录、关键帧或压缩音视频。启用联网检索还会发送查询词。
- 默认界面启动后，每 7 天最多自动查询一次 GitHub 正式版，失败也计入间隔。检查不附带资料或模型密钥，不自动下载安装。蓝点表示有更新，可稍后提醒或跳过。在「设置 → 软件更新」可关闭自动检查或手动检查。

## 反馈与开发

欢迎在 [Issues](https://github.com/panlus/FrameTrace/issues) 提供系统版本、复现步骤和预期结果。请先遮住个人路径，勿附密钥、Cookie 或私人素材。

[构建与测试](docs/BUILD.md) · [MIT 许可](LICENSE) · [第三方声明](THIRD-PARTY-NOTICES.md)

原创部分 © 2026 Panlus Jing。第三方组件保留各自许可，React Bits 的 ShapeGrid 和 Stack 适用 MIT + Commons Clause。
