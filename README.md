# FrameTrace 帧迹

**把收藏的片例整理成能按镜头回看的图文笔记。** Windows 与 macOS 本地应用，由 Panlus J与AI一同开发。

记得某个镜头里一束光扫过画面，却忘了是哪支片子？把影像按收藏夹和标签归档，切分镜头、提取关键帧，再用模型生成带图深度分析报告。下次搜一句旁白或一个手法，就能从全库检索结果找到相关章节和时间码！

## 下载与安装

[最新正式版和 SHA-256 校验清单](https://github.com/panlus/FrameTrace/releases/latest) · [Mac 预览构建](https://github.com/panlus/FrameTrace/actions/workflows/macos.yml)

**1.1.6** 的「发现」只解析链接和分享文案，关闭外部关键词搜索。全库检索、资料库和报告仍可本地搜索。内置抖音公开分享解析和直下，实际可用性取决于作品和网络。安装包包含 Python、Node.js、FFmpeg、yt-dlp 和本机下载组件。本地 AI 按需安装。

| 平台 | 1.1.6 文件 | 使用方式 |
| --- | --- | --- |
| Windows x64 | `FrameTrace-Setup-1.1.6.exe` | 退出托盘，选择可写目录安装。旧版先备份资料和自定义下载目录。可在「设置 → 软件更新」检查正式版。 |
| Mac Apple Silicon 预览 | `FrameTrace-macOS-1.1.6-arm64.dmg` | 适合 M 系列芯片。 |
| Mac Intel 预览 | `FrameTrace-macOS-1.1.6-x86_64.dmg` | 适合 Intel 芯片。 |

**Mac 预览** 面向 macOS 14 及以上。仅本地临时签名，无 Developer ID 签名和 Apple 公证，系统可能阻止打开。请核对来源及校验值。打开对应 DMG，将 FrameTrace.app 拖入「应用程序」，推出映像后双击应用。菜单栏可退出或安装本地 AI。

**Mac 升级** 退出应用后替换 App，资料在 `~/Library/Application Support/FrameTrace/data/`。旧 ZIP 用户先退出并备份，首次打开 App 前用 Finder 将原 `data` 整个拷至上述位置。若目标已有资料请勿覆盖。保留原目录和外部媒体，核对旧绝对路径。

<!-- source-only -->

中文 · [English](README.en.md) · [从源码运行](docs/BUILD.md)

## 先从一个链接开始

| 平台 | 用什么链接 | 设置与下载 |
| --- | --- | --- |
| YouTube、B站、Vimeo | 单个视频、BV/av 视频页或 Vimeo 数字编号页。b23.tv 可先收藏，补全信息请用跳转后的视频页。 | B站和 Vimeo 可在资料库的「下载 ▾」按次选择 Chrome、Edge 或 Firefox。默认不借用浏览器登录状态。 |
| 小红书 | 直接粘贴分享链接或浏览器地址栏里的视频笔记链接。支持 `/explore/` 与 `/discovery/item/`。 | 无需预配 Cookie。只有 xhslink.com 短链未能解析时，才需用浏览器打开并复制跳转后的完整笔记地址再试。 |
| 抖音 | 单个作品页或 v.douyin.com 短链。 | 先收藏也可以。1.1.6 默认尝试公开分享。 |
| MANA | `manamana.net/video/detail?id=数字` | 直接解析公开视频作品页，无需单独配置。 |
| Instagram、X、Reddit | 公开的单条视频帖，避开相册。 | 下载需要本地 Cobalt，1.1.6 安装包已内置。 |
| TikTok、Pinterest | 完整的 `tiktok.com/@用户名/video/数字` 或 `pinterest.com/pin/数字` 链接。 | 下载优先使用 Cobalt，未启动或部分兼容问题可用 yt-dlp。 |

**抖音可选配置**　仅按需点「打开本机配置」查看或编辑当前资料库的 `douyin_cookie.txt`，按引导只填写所需字段。配置为本地明文，请勿分享文件、字段值或截图。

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
