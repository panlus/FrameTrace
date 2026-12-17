# FrameTrace 许可与第三方声明

FrameTrace 原创部分按根目录 [LICENSE](LICENSE) 中的 MIT 许可分发，Copyright (c) 2026 Panlus Jing。第三方代码、组件、工具、模型和商标各自适用原有条款。下列包内相对路径以解压目录或安装目录为根。Windows 专有运行时和工具路径仅适用于 Windows 版。macOS App 路径以 `FrameTrace.app/Contents/Resources/FrameTrace/` 为根。

## Border Beam 原生适配器

`frontend/beam-adapter.css` 是 FrameTrace v0.6 的独立原生 CSS 实现，设计归属与参考来源为 **Jakubantalik / border-beam**：

- 上游仓库：https://github.com/Jakubantalik/border-beam
- 视觉参考：https://libraries.dev/beam（Libraries.dev Border Beam）
- 上游许可：MIT。

早期版本使用原生 CSS 实现 rotate / full-border / md / dark-ocean 效果：多个径向椭圆渐变、`@property` 驱动的 360 度锥形遮罩、圆角排除式边环、1px 发光细边与外层模糊光晕。只有主搜索框使用旋转动效；关闭 Glow 或启用应用／系统减少动态效果时停止移动。

此处只描述旧版 CSS 适配器。当前 React 界面使用 border-beam，许可原文另见下方前端构建清单。

## React 前端与样式

- 两平台的前端许可清单 (`frontend/dist/assets/third-party-licenses.md`) 由 Vite 按实际打包模块生成，包含 React、React DOM、Radix、Base UI、Motion、Lucide、Hugeicons、border-beam、Markdown 等依赖的版本和上游许可。Vite、TypeScript、esbuild 等构建工具不作为前端运行时分发。
- 样式许可另附 Tailwind CSS 4.3.3 (`licenses/tailwindcss/LICENSE`)、tw-animate-css 1.4.0 (`licenses/tw-animate-css/LICENSE`) 和 Radix Colors 3.0.0 (`licenses/@radix-ui/colors/LICENSE`)。
- 界面还使用项目内已安装的 [Cult UI](https://www.cult-ui.com/) 与 [shadcn/ui](https://github.com/shadcn-ui/ui) 组件，各自保留上游权利。
- 清单中的 react-remove-scroll-bar 2.3.8 在 npm 包内只声明 MIT，以下补充其[上游许可](https://github.com/theKashey/react-remove-scroll-bar/blob/master/LICENSE)的署名与 MIT 正文。

Copyright (c) 2025 Anton Korzunov <thekashey@gmail.com>

## MIT License — permission and warranty notice

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.


## Cobalt API 11.7.1

FrameTrace starts the unmodified [imputnet/cobalt](https://github.com/imputnet/cobalt/tree/a636575b09de1fc55d9b8cd98cac88f5f2f16b42) API as a separate local loopback process. Cobalt API is licensed under **AGPL-3.0**. Its corresponding unmodified source and license are included under `tools/cobalt/` (`tools/cobalt/LICENSE`, `tools/cobalt/api`, and `tools/cobalt/packages`). On Windows and in the macOS app, its runtime npm dependencies are bundled under `tools/cobalt/node_modules/` and retain their respective upstream licenses.

## React Bits — ShapeGrid & Stack

Clean UI includes ShapeGrid.tsx and Stack.tsx by David Haz. Both are distributed under **MIT + Commons Clause License Condition v1.0**, Copyright (c) 2026 David Haz. The original terms restrict selling, sublicensing or redistributing the components themselves, including in bundles or ports. See the complete bundled texts for ShapeGrid (`licenses/react-bits/ShapeGrid/LICENSE.md`) and Stack (`licenses/react-bits/Stack/LICENSE.md`).

## Markdown Rendering & Academic PDF Export

- **react-markdown** (`^10.1.0`, [remarkjs/react-markdown](https://github.com/remarkjs/react-markdown)) and **remark-gfm** (`^4.0.1`, [remarkjs/remark-gfm](https://github.com/remarkjs/remark-gfm)): MIT License, used in Clean UI (`CleanMarkdown.tsx`) for research report rendering.
- **Python-Markdown** (`markdown` 3.11.4, [Python-Markdown/markdown](https://github.com/Python-Markdown/markdown)): BSD-3-Clause License, used in `frametrace/export_report.py` for offline Markdown-to-HTML conversion when printing academic PDF reports via local Chromium/Edge.

## Simple Icons (Monochrome Platform Vector Marks)

`react-ui/src/clean/PlatformIcons.tsx` uses monochrome SVG vector paths from [Simple Icons](https://github.com/simple-icons/simple-icons) released under the **CC0 1.0 Universal** Public Domain Dedication. Brand trademarks belong to their respective owners.

## Desktop System Tray & Icon Rendering (`pystray` & `Pillow`)

The runtime includes these packages and their distribution metadata under runtime/python/Lib/site-packages/ on Windows and runtime/python/lib/python3.12/site-packages/ in the macOS app. The optional desktop tray integration (`frametrace/launcher.py`) dynamically imports unmodified upstream Python packages when installed:

- **pystray** (`pystray` 0.19.5, [moses-palmer/pystray](https://github.com/moses-palmer/pystray)): LGPL-3.0 License (dynamically imported unmodified from `site-packages`; depends on **six** 1.17.0 under the MIT License).
- **Pillow** (`Pillow` 13.0.0, [python-pillow/Pillow](https://github.com/python-pillow/Pillow)): MIT-CMU License.

## macOS app runtime

The app uses [CPython 3.12](https://github.com/astral-sh/python-build-standalone) under `runtime/python/`, Node.js v24.16.0 (`runtime/node/LICENSE`), and standalone FFmpeg and FFprobe (`tools/ffmpeg-LICENSE` for the selected binaries). [PyObjC](https://github.com/ronaldoussoren/pyobjc), certifi, [yt-dlp](https://github.com/yt-dlp/yt-dlp) with its default dependencies and EJS retain their upstream metadata in Python site-packages. Local AI environments are separate per-user installations.

## Windows and macOS app 1.1.6 HTTP bridge

Both builds pin unmodified [dtk 5.2.0](https://github.com/Evil0ctal/Douyin_TikTok_Download_API/tree/f8333fe68d088d99df334adf1153df94c632d892) under tools/douyin-api (Apache-2.0, LICENSE and NOTICE) and Python dependencies with their license files.

## Source workspace and legacy macOS ZIP optional HTTP bridge

Only the legacy ZIP copies the workspace DTK source without its virtual environment. FrameTrace optionally invokes the unmodified [Evil0ctal/Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API/tree/ed4ec42) (`dtk` 5.1.13, Apache-2.0) inside an isolated local virtual environment under `tools/douyin-api/` via a `127.0.0.1` loopback bridge (`frametrace/douyin_bridge.py`). Upstream source, LICENSE and NOTICE remain in `tools/douyin-api/`, and its dependencies retain their upstream licenses.

## M2 Local Video Preprocessing Engines (`tools/analysis/.venv`)

FrameTrace invokes unmodified upstream shot-detection and media libraries inside an isolated local Python 3.12 virtual environment under `tools/analysis/.venv` via `frametrace/scene_worker.py`:

- **PySceneDetect** (`scenedetect-headless` 0.7.3, [Breakthrough/PySceneDetect](https://github.com/Breakthrough/PySceneDetect)): BSD-3-Clause License.
- **PyAV** (`av` 19.0.2, [PyAV-Org/PyAV](https://github.com/PyAV-Org/PyAV)): BSD-3-Clause License (bundles FFmpeg libraries under their respective LGPL/GPL licenses).
- **TransNetV2** (`transnetv2-pytorch` 1.0.5, [allenday/transnetv2_pytorch](https://github.com/allenday/transnetv2_pytorch), based on [soCzech/TransNetV2](https://github.com/soCzech/TransNetV2)): MIT License.
- **PyTorch** (`torch` 2.11.0+cu128, `torchvision` 0.26.0+cu128, [pytorch/pytorch](https://github.com/pytorch/pytorch)): BSD-3-Clause License (with bundled NVIDIA CUDA runtime redistributables subject to NVIDIA CUDA EULA).

## M3 Local Speech & MV Lyrics Transcription (`tools/analysis/.venv`)

FrameTrace invokes unmodified upstream ASR and vocal-separation libraries inside `tools/analysis/.venv` via `frametrace/transcribe_worker.py` (reusing the CUDA 12 / cuDNN 9 DLLs bundled in `torch/lib`):

- **faster-whisper** (`faster-whisper` 1.2.1, [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper)): MIT License (includes Silero VAD MIT and CTranslate2 `ctranslate2` 4.9.1 MIT). Default model `large-v3-turbo` is based on OpenAI Whisper (MIT), cached locally in `tools/analysis/cache/whisper/`.
- **python-audio-separator** (`audio-separator` 0.49.1, [nomadkaraoke/python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator)) + `onnxruntime-gpu` 1.32.0: MIT License. Default vocal separation model `model_bs_roformer_ep_317_sdr_12.9755.ckpt` is cached locally in `tools/analysis/cache/audio_separator/` under its upstream model terms.

Analysis packages, virtual environments and model caches are not included in either distribution. Versions above describe separately provisioned components, subject to their own upstream licenses.

## Bundled Standalone CLI Tools & Language Runtimes (Windows Installer Aggregate Distribution)

The Windows installer (`FrameTrace-Setup-*.exe`) bundles unmodified official standalone binaries and runtimes invoked as separate processes (aggregate distribution; FrameTrace does not link against GPL libraries in-process):

- **`yt-dlp.exe` (`2026.10.21` official PyInstaller standalone Windows executable)**:
  - Upstream release & corresponding source: https://github.com/yt-dlp/yt-dlp/releases/tag/2026.10.21
  - License: While raw `yt-dlp` Python source files are released into the public domain under **The Unlicense**, the official standalone PyInstaller binary distribution `yt-dlp.exe` bundles CPython, PyInstaller bootloader, OpenSSL, and third-party Python packages and is officially distributed under **GPL-3.0-or-later (GPLv3+)**. Full GPLv3 license text is included at `tools/GPL-3.0-LICENSE.txt`.
- **`FFmpeg` & `FFprobe` (`tools/ffmpeg.exe`, `tools/ffprobe.exe` — `9.0.2-full_build` by Gyan.dev)**:
  - Upstream project & exact build/source manifest: https://ffmpeg.org/download.html and https://www.gyan.dev/ffmpeg/builds/ (full build configuration and upstream library commit manifest included at `tools/FFMPEG-BUILD-README.txt`).
  - License: Configured with `--enable-gpl --enable-version3`, distributed under **GPL-3.0-or-later (GPLv3+)**. Full GPLv3 license text is included at `tools/GPL-3.0-LICENSE.txt`.
- **`Python 3.12 Runtime` (`runtime/python/`, CPython `3.12.10`)**:
  - Upstream project: https://www.python.org/downloads/release/python-31210/
  - License: **PSF License Version 2.0** (full license text included at `runtime/python/LICENSE.txt`, Tcl/Tk retains its own notices).
- **`Node.js Runtime` (`runtime/node/node.exe`, Node.js `v24.16.0`)**:
  - Upstream project: https://nodejs.org/
  - License: **MIT License** and bundled third-party component licenses ([full upstream text](https://github.com/nodejs/node/blob/v24.16.0/LICENSE) included at `runtime/node/LICENSE`).
- **Corresponding Source Availability**: Both GPLv3+ standalone CLI tools (`yt-dlp 2026.10.21` and `FFmpeg 9.0.2-full_build`) are unmodified upstream binary releases whose exact corresponding source code is publicly available from the official release URLs above (and detailed in `tools/FFMPEG-BUILD-README.txt`). Recipients of a binary installer copy may also request a copy of the corresponding upstream source archives for those versions at no charge from the distributor.
