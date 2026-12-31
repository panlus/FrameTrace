# FrameTrace 1.2.1 · 从源码运行与打包

以下命令从仓库根目录执行。源码不包含 node_modules、前端 dist、外部工具、个人数据及历史快照。若只想试用，先看[安装说明](../README.md)。开发默认界面、整理收藏和阅读已有报告可从第一节开始。要复建完整发行包，请先准备第二节的外部组件，再执行第三、四节。版本号以 `frametrace/__init__.py` 为准。

## 1. 本地开发 / Development

Windows 使用 PowerShell、带 Tcl/Tk 的完整 Python 3.12 x64 和 Node.js 24.16.0（含 npm、npx）。前端声明 Node.js ≥20.19.0。Windows 发行包固定使用 24.16.0。以下操作会联网安装依赖。

```powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install "markdown==3.11.4" "pystray==0.19.5" "Pillow>=11.0.0"
npm.cmd --prefix react-ui ci
npm.cmd --prefix react-ui run build
npm.cmd --prefix react-ui run verify-build
& $python -B server.py --ui react --open
```

在浏览器打开 `http://127.0.0.1:8765`，按 Ctrl+C 停止服务。直接启动后端前先构建前端，否则默认入口可能回退到旧界面。构建包含 TypeScript 检查，并在 `frontend/dist/` 写入前端文件、依赖许可和校验清单。

修改 React 时，保持后端使用默认端口，在另一个终端运行 `npm.cmd --prefix react-ui run dev`，打开 Vite 打印的本地地址。Vite 会将 `/api` 转发到本机 8765 端口。测试和打包前重新运行 `build`。

macOS 上先安装 Python 3.12、Node.js 22+ 和 npm。运行初始化脚本前按第二节准备 Cobalt 源码，使用抖音组件时也要准备对应源码。以下命令从源码生成界面，随后调用仓库自带的初始化与启动脚本。

```bash
npm --prefix react-ui ci
npm --prefix react-ui run build
bash setup-macos.command
bash FrameTrace.command
```

初始化脚本会尝试通过 Homebrew 安装缺少的工具，创建 `.venv`，检查 Cobalt 并询问是否安装分析和抖音组件。没有 Homebrew 时需自行准备 Python、yt-dlp、FFmpeg 和 Node.js。Cobalt 的 macOS 初始化检查要求 Node.js 22 或更高版本。发行包的自动验证使用下方的原生 App，未覆盖这套旧版源码启动脚本。

构建前端后可在 Windows 运行以下回归测试。完整的本地测试还依赖未随源码分发的历史快照和测试素材。

```powershell
& $python -B -m unittest tests.test_download_format tests.test_v114_updates tests.test_library_order tests.test_order_shutdown tests.test_discovery_messages tests.test_x_media
```

## 2. 外部组件 / External tools

Git 忽略了 `tools/` 下的本地运行时。请在全新工作目录中按需准备。复建与 1.2.1 内容一致的发行包时，Windows 需准备 Cobalt 源码，旧脚本模式另需 DTK 源码。安装版由 scripts/build_douyin.py 校验并安装 DTK 5.2.0，避免安装向导出现选项却缺少对应文件。

```sh
git clone https://github.com/imputnet/cobalt.git tools/cobalt
git -C tools/cobalt checkout --detach a636575b09de1fc55d9b8cd98cac88f5f2f16b42
git clone https://github.com/Evil0ctal/Douyin_TikTok_Download_API.git tools/douyin-api
git -C tools/douyin-api checkout --detach ed4ec42534b1194f8d8c18be7b4ba493334f5321
```

Windows 在 PowerShell 中安装 Cobalt 11.7.1 的生产依赖。请使用打包时相同的 Node.js 24.16.0 x64，原生模块需与运行时匹配。保留 pnpm 默认的目录布局，打包程序从 `tools/cobalt/api/node_modules/` 读取依赖。macOS 初始化脚本会执行同类操作。

```powershell
Push-Location tools/cobalt
try {
    npx.cmd --yes pnpm@9.6.0 install --prod --frozen-lockfile
} finally {
    Pop-Location
}
```

Windows 发行包使用以下工具。下载后保留原始许可和版本信息。

| 组件 | 文件位置或操作 |
| --- | --- |
| [yt-dlp 2026.10.21](https://github.com/yt-dlp/yt-dlp/releases/tag/2026.10.21) | Windows 将官方独立程序存为 `tools/yt-dlp.exe`，并与发行页的 SHA2-256SUMS 核对。Mac 构建脚本固定安装同版本的 `yt-dlp[default]`。`setup-yt-dlp.cmd` 默认获取最新版。 |
| [FFmpeg 9.0.2 full build](https://www.gyan.dev/ffmpeg/builds/) | 将发行目录解压到 `tools/ffmpeg/`，让 `bin/ffmpeg.exe`、`bin/ffprobe.exe`、`LICENSE` 和 `README.txt` 保持原相对位置。打包器从 `bin` 的上级目录复制许可证与构建说明。 |
| Node.js 24.16.0 | 查找顺序为 `runtime/node/node.exe`、`tools/node/node.exe`、`PATH`。Windows 打包器核对二进制版本及 `installer/node-v24.16.0-LICENSE` 的哈希。 |

如需验证本地分析，可执行 `& $python -B scripts/setup_local_ai.py`。单独安装抖音组件可加 `--douyin-only`，需要 Python 3.12 或 3.13。准备完成后按需为 `server.py` 添加 `--cobalt` 或 `--douyin-api`。构建安装包不需要下载模型权重或提供个人 API 密钥。

## 3. macOS 预览

在 Actions → FrameTrace macOS preview → Run workflow 手动触发。Apple 芯片用 `macos-26`，Intel 用 `macos-15-intel`，两者分别原生构建。工作流不发布 Release，不使用签名证书。源码调试用的旧脚本不参与 App 启动。

在 Mac 上按第一节准备前端，使用 Xcode 命令行工具和 Python 3.12，在新目录中准备输入和输出。

```sh
python3.12 -B scripts/mac_inputs.py mac-inputs
python3.12 -B scripts/build_release.py --mac-inputs mac-inputs --out-dir mac-out
python3.12 -B scripts/verify_macos.py mac-out/FrameTrace.dmg 1.2.1
```

输入脚本按架构校验 python-build-standalone、Node、ffmpeg-static 和 Cobalt 归档。构建还需访问 PyPI、npm 和 GitHub。核验脚本挂载、复制、推出映像，使用临时用户目录和受限 PATH 启动应用，检查前端、媒体工具、本地服务与退出。预览包仅临时签名，未公证。还会检查 HTTPS、JavaScript 运行时和媒体转换。B 站和 YouTube 的线上解析仅作诊断，站点可能限制构建机访问。自动验证不覆盖个人设备上的 Gatekeeper 和人工操作。

## 4. 发行包 / Release

保留第一节安装的 `react-ui/node_modules/`，打包时还会读取三份样式依赖许可。构建脚本只收录中文 README 中 `<!-- source-only -->` 之前的使用说明，不收录仓库截图。

Windows 完整打包需要 Inno Setup 6 的 `ISCC.exe`。脚本会从默认位置或 `PATH` 查找编译器，并在暂存的 Python 运行时中联网安装依赖。示例假定 `release/` 是新目录。若已有同版本产物，换用空目录并同步修改校验命令，脚本会重建同版本的暂存目录。

```powershell
$base = & $python -c "import sys; print(sys.base_prefix)"
& $python -B scripts/build_release.py --python-base $base --out-dir release
Get-FileHash -Algorithm SHA256 -LiteralPath "release/FrameTrace-Setup-1.2.1.exe"
```

核对生成的 release-manifest-1.2.1.json 中 Windows 安装包的字节数和 SHA-256。Windows 构建只生成 EXE。正式发行时，三个安装包应来自同一 Git 提交。分别核验两个 DMG 和 EXE 的文件名、字节数和 SHA-256 后，再合并为随版本发布的校验清单。
