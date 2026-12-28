<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/frametrace-dark.png">
    <img alt="FrameTrace 帧迹" width="288" src="https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/frametrace-light.png">
  </picture>
</h1>

用帧迹收藏来自 11 个平台的视频参考，按镜头生成图文报告，或凭一句旁白找回片段。**只做收藏，无需 AI，也不用下载视频。**

**1.2.0**　在资料库选择「自定义」，长按卡片即可拖动排序。新下载默认使用「剪辑兼容 MP4」，也可保留原始音视频流。界面支持中文和英文。

**[下载最新版 · 1.2.0](https://github.com/panlus/FrameTrace/releases/latest)** · [更新记录](https://github.com/panlus/FrameTrace/blob/main/CHANGELOG.md) · [反馈问题](https://github.com/panlus/FrameTrace/issues) · [English](https://github.com/panlus/FrameTrace/blob/main/README.en.md)

![帧迹 1.2.0 中文资料库，八张卡片按自定义顺序排列，左下角可切换语言](https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/v1.2.0/library.png)

*1.2.0 中文界面。封面为自制分形图，片名、平台和下载状态均为演示数据。*

## 下载与安装

**升级前请退出帧迹，备份整个 `data/` 文件夹和自定义下载目录。** 备份可能包含模型密钥或登录信息，请勿公开分享。1.1.7 与 1.2.0 使用同一版资料库（v12）。首次打开 1.2.0 时，自定义排序沿用原有顺序。1.1.6 无法打开升级后的资料库，请保留升级前的备份。

| 电脑 | 下载 1.2.0 |
| --- | --- |
| Windows x64 正式版 | [Windows 安装程序 .exe](https://github.com/panlus/FrameTrace/releases/download/v1.2.0/FrameTrace-Setup-1.2.0.exe) |
| macOS 14+ 预览版 · Apple 芯片（M 系列） | [Apple Silicon · arm64.dmg](https://github.com/panlus/FrameTrace/releases/download/v1.2.0/FrameTrace-macOS-1.2.0-arm64.dmg) |
| macOS 14+ 预览版 · Intel 处理器 | [Intel · x86_64.dmg](https://github.com/panlus/FrameTrace/releases/download/v1.2.0/FrameTrace-macOS-1.2.0-x86_64.dmg) |

<details>
<summary>安装、签名与校验</summary>

对照 [SHA-256 清单](https://github.com/panlus/FrameTrace/releases/download/v1.2.0/release-manifest-1.2.0.json) 核验安装包。Windows 和 Mac 版本都已内置基础下载工具。

- **Windows**　运行 EXE，按向导选择可写目录。安装后打开「FrameTrace 帧迹」。EXE 未签名。
- **Mac**　在「关于本机」查看芯片或处理器。打开 DMG，把 `FrameTrace.app` 拖到「应用程序」。推出映像后，从「应用程序」启动。App 仅有临时签名，未使用 Developer ID。DMG 未签名，两者均未经 Apple 公证，系统可能阻止打开。

</details>

<details>
<summary>检查更新、回退版本与迁移旧版资料</summary>

**检查更新**　默认每 7 天最多自动检查一次 GitHub 正式版。可在「设置 → 软件更新」手动检查或关闭自动检查。下载和安装由你决定。

**升级**　从 Windows 托盘或 Mac 菜单栏退出帧迹，备份资料后再操作。Windows 运行新版安装程序，沿用原安装目录。改装到其他目录不会自动迁移原资料。Mac 用户可直接替换「应用程序」中的 FrameTrace，原资料保留。

**从 1.2.0 回退到 1.1.7**　退出帧迹并另存当前资料。检查 `data/settings.json`，如果其中有 `download_format` 字段，1.1.7 将无法读取这些设置，包括自定义下载目录。装回 1.1.7 后、首次启动前，只需从升级前的备份恢复这个设置文件。若升级前没有这个文件，将新版设置文件移出 `data/` 即可。文件没有该字段时无需恢复设置。保留现有收藏和报告，1.1.7 不显示自定义排序。

**回退到 1.1.6**　先退出帧迹，另存新版资料，再安装 1.1.6 并恢复升级前的旧备份。仅重装旧程序无法回退资料库。旧备份不包含升级后新增的内容。

**从 Mac 旧 ZIP 迁移**　首次启动 App 前，用 Finder 把旧版整个 `data` 文件夹复制到 `~/Library/Application Support/FrameTrace/`，保留 `data` 这一层。目标已有资料时请勿覆盖或合并。保留旧目录和外部媒体，确认原文件路径仍能访问。

</details>

## 1.2.0 使用提示

- **自定义排序**　在「全部收藏」「未分类」或某个收藏夹里选择「自定义」。清空搜索，取消平台和标签筛选，再长按封面或卡片空白处拖动。松手保存，按 Esc 取消。各范围分别记住顺序。切换到「最近添加」或「最早添加」浏览，不会改动自定义顺序。
- **下载格式**　在「设置 → 视频下载」选择格式。默认的「剪辑兼容 MP4」使用 H.264 视频和 AAC 音频，只转换不兼容的轨道，无声视频保持无声。选择「原始音视频流」可保留原编码。切换只影响新任务。画质上限用于选流，X 等平台可能提供更高分辨率。
- **界面语言**　在左下角切换「中文 / English」，窄屏入口在顶部。标题、笔记、转录和报告保持原文。

## 从一条链接开始

1. **收藏视频**　在「发现」粘贴单条视频链接或含一个链接的分享文案。点「解析链接」，再点结果卡片上的「收藏」。在「资料库」选择收藏夹、添加标签或笔记。「发现」不支持关键词站外搜索。
2. **准备视频**　在「资料库」点「下载」。下载能否成功取决于作品权限和网络。尚未下载的抖音片例还可用「关联本地视频」选取已有文件。
3. **安装分析组件**　在「设置 → 本地分析环境」检查、补装或修复组件，也可预先下载默认语音模型。其他入口包括 Windows 开始菜单的「初始化本地 AI 分析环境」和 Mac 菜单栏的「安装或修复本地 AI…」。
4. **生成报告**　在「设置 → AI 模型与分析 API」点「添加模型配置」。选择服务商和模型，按需填写密钥，点「添加并保存」。回到视频卡片，点「分析 / 报告」→「开始深度分析」。
5. **阅读与导出**　在「报告」点「阅读报告」，按章节查看时间码和关键帧。点「导出报告」可选纯 Markdown、Markdown 图文包（ZIP）或 PDF。生成 PDF 需要本机的 Edge、Chrome 或 Chromium，也可选择「浏览器打印」。
6. **找回片段**　点「全库检索」，或在 Windows 按 `Ctrl + K`、在 Mac 按 `⌘ K`，搜索笔记、报告或已转录的旁白。以下图的报告为例，搜「浪尖」，在「蓝色浪尖的落点」这条结果上点「直达章节」。

![帧迹 1.2.0 报告阅读器，右侧目录显示三个章节的时间码，正文展示蓝色浪尖关键帧](https://raw.githubusercontent.com/panlus/FrameTrace/main/docs/images/v1.2.0/report.png)

*《潮汐之间》的报告为手写示例，关键帧使用自制分形图，未调用模型。*

<details>
<summary>11 个平台分别粘贴什么链接？</summary>

在「发现」或「设置」打开「支持的平台与设置」，查看下载条件和本机组件状态。

| 平台 | 建议链接 |
| --- | --- |
| YouTube | 单个视频页、Shorts 或 `youtu.be` 链接。 |
| Bilibili | BV 或 av 视频页，可带分 P 参数。`b23.tv` 短链可先收藏，补全信息时请用跳转后的完整地址。 |
| Vimeo | `vimeo.com/数字编号` 的公开视频页。 |
| 抖音 | 公开作品页、分享短链或分享文案。默认尝试公开分享页。 |
| 小红书 | 建议在浏览器打开视频笔记，复制地址栏中的完整链接，保留分享参数。短链可先收藏。 |
| MANA | 作品详情页 `manamana.net/video/detail?id=数字`。 |
| X / Twitter | 粘贴原帖链接，默认取第一段视频。要指定其中一段，请在视频上右键复制视频地址，保留末尾的 `/video/序号`。 |
| Instagram、Reddit | 公开的单条视频帖。Reddit 请用原生视频，避开相册和外站转发。 |
| TikTok、Pinterest | 完整的单条视频页或视频 Pin 链接，避开个人主页和画板。 |

B 站和 Vimeo 可在「下载」旁的下拉菜单选择已登录的浏览器，仅本次下载使用。抖音的可选本机授权文件 `data/douyin_cookie.txt` 以明文保存，请勿分享。

</details>

## 资料与导出文件在哪里？

- **资料库**　收藏、笔记、关键帧、转录和报告保存在本机。Windows 默认使用安装目录下的 `data/`，Mac App 使用 `~/Library/Application Support/FrameTrace/data/`。
- **视频**　默认保存在 `data/downloads/`。在「设置 → 视频下载」更改目录后，新下载的视频会存入新目录。原视频移走后，可在卡片上点「文件已移走」→「重新关联本地文件…」。
- **导出文件**　在保存对话框里选择位置。如果浏览器没有弹出对话框，可在浏览器的下载记录中查找。

<details>
<summary>哪些操作会联网？</summary>

镜头切分和语音转录在本机运行。解析与下载会访问来源平台，安装组件、获取模型和检查更新也需要联网。

云端分析可能将片例信息、笔记、转录、关键帧或压缩音视频发送给所选服务商，并产生费用。开启联网检索还会发送查询词。请只处理有权使用的素材。反馈问题时请隐去个人路径、密钥、Cookie 和私人素材。

</details>

由 Panlus J 与 AI 一同开发。原创部分 © 2026 Panlus Jing，采用 [MIT 许可](LICENSE)。第三方内容保留各自许可。React Bits 的 ShapeGrid 和 Stack 适用 MIT + Commons Clause，详见[第三方声明](THIRD-PARTY-NOTICES.md)。

<!-- source-only -->

[从源码运行与构建](https://github.com/panlus/FrameTrace/blob/main/docs/BUILD.md) · [Mac 预览构建](https://github.com/panlus/FrameTrace/actions/workflows/macos.yml)
