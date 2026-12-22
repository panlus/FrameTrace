<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/frametrace-dark.png">
    <img alt="FrameTrace 帧迹" width="288" src="https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/frametrace-light.png">
  </picture>
</h1>

帧迹帮你收藏 11 个平台的视频参考，按镜头生成图文报告，再用一句旁白找回片段。**只收藏无需 AI。**

**1.1.7 新增**　移除收藏或清理分析缓存后，已有报告仍可阅读、检索和导出。在「设置 → 本地分析环境」可补装或修复分析组件。

**[下载最新版 · 1.1.7](https://github.com/panlus/FrameTrace/releases/latest)** · [更新记录](https://github.com/panlus/FrameTrace/blob/main/CHANGELOG.md) · [反馈问题](https://github.com/panlus/FrameTrace/issues) · [English](https://github.com/panlus/FrameTrace/blob/main/README.en.md)

![帧迹 1.1.6 深色资料库全景，八条片例按收藏夹和标签归类](https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/library.png?v=1.1.6)

*1.1.6 深色界面截图。封面为自制分形图，片名、平台和下载记录均为演示数据。*

## 选哪个安装包？

**升级前请退出帧迹，备份整个 `data/` 文件夹和自定义下载目录。** 1.1.7 会将资料库升级到 v12。1.1.6 无法打开升级后的资料库，回退需要升级前的旧备份。

| 电脑 | 下载 1.1.7 |
| --- | --- |
| Windows x64 正式版 | [Windows 安装程序 .exe](https://github.com/panlus/FrameTrace/releases/download/v1.1.7/FrameTrace-Setup-1.1.7.exe) |
| macOS 14+ 预览版 · Apple 芯片（M 系列） | [Apple Silicon · arm64.dmg](https://github.com/panlus/FrameTrace/releases/download/v1.1.7/FrameTrace-macOS-1.1.7-arm64.dmg) |
| macOS 14+ 预览版 · Intel 处理器 | [Intel · x86_64.dmg](https://github.com/panlus/FrameTrace/releases/download/v1.1.7/FrameTrace-macOS-1.1.7-x86_64.dmg) |

<details>
<summary>安装、签名与校验</summary>

先对照 [SHA-256 清单](https://github.com/panlus/FrameTrace/releases/download/v1.1.7/release-manifest-1.1.7.json) 核验安装包。基础下载工具已内置。

- **Windows** 运行 EXE，按向导选择可写目录，安装后打开「FrameTrace 帧迹」。EXE 未签名。
- **Mac** 在「关于本机」查看芯片或处理器。打开 DMG，将 FrameTrace.app 拖进「应用程序」，推出映像后从「应用程序」启动。App 仅临时签名，无 Developer ID 签名，DMG 未签名，均未经 Apple 公证，系统可能阻止打开。

</details>

<details>
<summary>更新与旧版迁移</summary>

先从托盘或菜单栏退出，备份 `data/` 和自定义下载目录。Windows 运行新版安装程序，Mac 已使用 App 的用户可直接替换 App，原资料保留。

**回退到 1.1.6**　先退出帧迹，另存新版资料，再安装 1.1.6 并恢复升级前的旧备份。仅重装旧程序无法回退资料库。旧备份不包含升级后新增的内容。

**从 Mac 旧 ZIP 迁移** 请在首次启动 App 前，用 Finder 把旧版整个 `data` 文件夹复制到 `~/Library/Application Support/FrameTrace/` 下，保留 `data` 这一层。目标已有资料时请勿覆盖或合并。保留旧目录和外部媒体，核对原文件路径。

默认每 7 天最多自动检查一次 GitHub 正式版，下载和安装由你决定。可在「设置 → 软件更新」手动检查或关闭自动检查。

</details>

## 从一条链接开始

1. **收藏**　在「发现」粘贴单条视频链接或含一个链接的分享文案，点「解析链接」，再点结果卡片的「收藏」才会保存。「发现」不再按关键词搜索外站。
2. **下载**　在「资料库」给片例选收藏夹、加标签，无需模型密钥。想分析时，点卡片上的「下载」。能解析链接不保证能下载，实际取决于作品权限和网络。
3. **安装可选分析组件**　1.1.7 可在「设置 → 本地分析环境」检查、补装或修复组件，并预先下载默认语音模型。也可使用 Windows 开始菜单的「初始化本地 AI 分析环境」或 Mac 菜单栏的「安装或修复本地 AI…」。
4. **配置并分析**　在「设置 → AI 模型与分析 API」点「添加模型配置」，选服务商，按需填入密钥，选好模型后点「添加并保存」。回到已下载的卡片，点「分析 / 报告」→「开始深度分析」。
5. **阅读与导出**　在「报告」点「阅读报告」，按章节查看时间码和关键帧。点「导出报告」可选纯 Markdown、带图 ZIP 或 PDF。PDF 需要本机浏览器，也可选「浏览器打印」。
6. **找回片段**　点「全库检索」，或在 Windows 按 `Ctrl + K`、在 Mac 按 `⌘ K`，搜笔记、报告或已转录的旁白。比如在下图的示例库里搜「浪尖」，选择第一条「蓝色浪尖的落点」即可直达章节。

![帧迹 1.1.6 报告阅读器，右侧是章节时间码，正文展示蓝色浪尖关键帧](https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/report.png?v=1.1.6)

*《潮汐之间》使用自制短片和手写示例报告，展示阅读界面，未调用模型。*

<details>
<summary>11 个平台分别粘贴什么链接？</summary>

在「发现」或「设置」打开「支持的平台与设置」，可查看下载条件和本机组件状态。

| 平台 | 建议链接 |
| --- | --- |
| YouTube、Bilibili、Vimeo | 单个视频页。B 站短链可先收藏，补全信息可换成跳转后的 BV 或 av 页面。Vimeo 用数字编号页。 |
| 抖音、小红书 | 抖音作品页或分享短链，默认尝试公开分享。小红书用视频笔记链接，短链失败时复制跳转后的完整地址。 |
| MANA | 作品详情页 `manamana.net/video/detail?id=数字`。 |
| Instagram、X / Twitter、Reddit | 公开的单条视频帖，避开相册。 |
| TikTok、Pinterest | 完整的单个视频页或视频 Pin 链接，避开个人主页和画板。 |

B 站和 Vimeo 可在「下载」旁的下拉菜单按次选择已登录的浏览器。抖音的可选本机授权配置是明文文件，请勿分享。

</details>

<details>
<summary>数据放在哪里？哪些操作会联网？</summary>

收藏、笔记、关键帧、转录和报告保存在本机 `data/`，视频存放在「设置 → 视频下载」指定的目录。镜头切分和转录在本机运行。解析与下载会访问来源平台，安装组件、获取模型和检查更新也需要联网。

云端分析可能将片例信息、笔记、转录、关键帧或压缩音视频发送给所选服务商，并产生费用。开启联网检索还会发送查询词。请只处理有权使用的素材。反馈问题时请隐去个人路径、密钥、Cookie 和私人素材。

</details>

由 Panlus J与AI一同开发。原创部分 © 2026 Panlus Jing，采用 [MIT 许可](LICENSE)。第三方内容保留各自许可，React Bits 的 ShapeGrid 和 Stack 适用 MIT + Commons Clause，详见[第三方声明](THIRD-PARTY-NOTICES.md)。

<!-- source-only -->

[从源码运行与构建](https://github.com/panlus/FrameTrace/blob/main/docs/BUILD.md) · [Mac 预览构建](https://github.com/panlus/FrameTrace/actions/workflows/macos.yml)
