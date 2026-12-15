# FrameTrace 帧迹

**把收藏的片例整理成能按镜头回看的图文笔记。** Windows 与 macOS 本地应用，由 Panlus Jing 开发。

记得某个镜头里一束光扫过画面，却忘了是哪支片子？把片例按收藏夹和标签归档，切分镜头、提取关键帧，再用模型生成带图报告。下次搜一句旁白或一个手法，就能从全库检索结果找到相关章节和时间码。

## 下载与安装

**[v1.1.4](https://github.com/panlus/FrameTrace/releases/tag/v1.1.4) 首次公开试用。** 请按系统选择安装包，下载后可对照 [SHA-256 校验清单](https://github.com/panlus/FrameTrace/releases/download/v1.1.4/release-manifest-1.1.4.json) 核验文件。

| 平台 | 下载 | 首次使用 |
| --- | --- | --- |
| Windows x64 | [FrameTrace-Setup-1.1.4.exe](https://github.com/panlus/FrameTrace/releases/download/v1.1.4/FrameTrace-Setup-1.1.4.exe) | 运行向导，选择可写目录。已内置 Python、Node.js、Cobalt、yt-dlp 和 FFmpeg。可按需勾选本地分析或抖音组件。 |
| macOS | [FrameTrace-macOS-1.1.4.zip](https://github.com/panlus/FrameTrace/releases/download/v1.1.4/FrameTrace-macOS-1.1.4.zip) | 解压到可写目录，先联网运行 `setup-macos.command`，再运行 `FrameTrace.command`。这是脚本版，需 Python 3.12+ 等本机依赖，建议先装 Homebrew。尚未在 Mac 实机验证。 |

旧版用户需手动升级一次。先退出应用，备份原目录的 `data/` 和自定义媒体目录。使用云端模型前，请确认服务商、费用和允许上传的内容。

<!-- source-only -->

中文 · [English](README.en.md) · [从源码运行](docs/BUILD.md)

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
