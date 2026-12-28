// The local API still returns display strings. Match only known application messages,
// keeping provider names, model IDs, paths and report titles intact.
const messages = new Map<string, string>([
  ['暂无法实时拉取 /models，已回退到当前配置与已知预设模型（仍可手动输入任意模型 ID）。', 'Could not reach /models. Choose a configured or preset model, or enter an ID manually.'],
  ['该接口未开放 /models 列表，已回退到当前配置与已知预设模型。', 'This endpoint does not list models. Showing configured and preset models.'],
  ['CPU 通用模式（未检测到 NVIDIA 独显）', 'CPU (no dedicated NVIDIA GPU detected)'],
  ['已检测到 FFmpeg，但缺少配套 FFprobe', 'FFmpeg is installed, but FFprobe is missing.'],
  ['未检测到 ffprobe 可执行文件', 'FFprobe was not detected.'],
  ['正在启动本地 AI 环境初始化…', 'Starting local AI setup…'],
  ['已取消本地 AI 环境初始化。', 'Local AI setup cancelled.'],
  ['本地 AI 环境初始化完成，已可直接使用。', 'Local AI is ready.'],
  ['正在取消本地 AI 任务…', 'Cancelling local AI task…'],
  ['已取消语音模型下载。', 'Speech model download cancelled.'],
  ['默认语音模型 large-v3-turbo 已在本地缓存，无需重复下载。', 'The large-v3-turbo speech model is already cached.'],
  ['检测到另一任务正在下载语音模型，等待完成后直接复用…', 'Waiting for another task to finish downloading the speech model…'],
  ['深度分析任务已取消，已完成的中间结果保留。', 'Analysis cancelled. Intermediate results were kept.'],
  ['排队等待本地显卡完成另一视频的镜头切分…', 'Waiting for the GPU to finish detecting shots in another video…'],
  ['排队等待本地显卡完成另一视频的语音转录…', 'Waiting for the GPU to finish transcribing another video…'],
  ['语音转录组件不可用，已跳过转录并仅基于镜头与关键帧继续分析。', 'Transcription unavailable. Continuing with shots and keyframes only.'],
  ['检查或切分视频镜头与关键帧…', 'Checking shots and keyframes…'],
  ['正在切分视频镜头与关键帧…', 'Detecting shots and extracting keyframes…'],
  ['正在检测视频镜头边界…', 'Detecting shot boundaries…'],
  ['已跳过语音转录（无旁白 / 纯视觉模式）。', 'Skipping transcription in visual-only mode.'],
  ['已复用现有语音/歌词转录结果。', 'Reusing the existing transcript.'],
  ['视频无音轨，已跳过语音转录并继续视觉分析。', 'No audio track. Continuing with visuals only.'],
  ['语音转录环境未就绪，已跳过并继续视觉分析。', 'Transcription unavailable. Continuing with visuals only.'],
  ['语音模型下载失败，已跳过语音转录并继续视觉分析。', 'Speech model download failed. Continuing with visuals only.'],
  ['检查语音模型缓存…', 'Checking cached speech models…'],
  ['准备执行语音/歌词转录…', 'Preparing transcription…'],
  ['正在分离 MV 人声轨…', 'Isolating vocals…'],
  ['正在解码音频波形…', 'Decoding audio…'],
  ['正在执行语音/歌词转录…', 'Transcribing speech or lyrics…'],
  ['语音/歌词转录阶段完成。', 'Transcription complete.'],
  ['转录失败已记录，继续基于关键帧生成视觉报告…', 'Transcription failed. Continuing with keyframes…'],
  ['正在调用 AI 模型解读关键帧与结构…', 'Analyzing keyframes and structure…'],
  ['正在联网检索作品背景与技法参考…', 'Searching the web for context and techniques…'],
  ['正在准备轻量音视频流并上传分析…', 'Preparing and uploading a video for analysis…'],
  ['正在保存分析报告…', 'Saving report…'],
]);

function sourceLabel(label: string) {
  return label.replace('自动（优先 HF，超时切魔搭）', 'Auto')
    .replace('魔搭社区（国内直连）', 'ModelScope').replace('HF 国内镜像', 'HF mirror')
    .replace('Hugging Face 官方', 'Hugging Face');
}

function translateProgress(text: string): string | undefined {
  const exact = messages.get(text);
  if (exact) return exact;
  const shots = text.match(/^(已复用现有镜头切分|镜头切分完成)（(\d+) 镜头 \/ (\d+) 帧）。$/);
  if (shots) return (shots[1] === '已复用现有镜头切分' ? 'Reused ' : 'Detected ') + shots[2] + ' shots / ' + shots[3] + ' frames.';
  const frames = text.match(/^正在提取代表关键帧（(\d+\/\d+)）…$/);
  if (frames) return 'Extracting keyframes (' + frames[1] + ')…';
  const audio = text.match(/^(正在转录|补充扫描)（(.+)）…$/);
  if (audio) return (audio[1] === '正在转录' ? 'Transcribing' : 'Scanning again') + ' (' + audio[2].replace(/已识别 (\d+) 段$/, '$1 segments') + ')…';
  const speech = text.match(/^正在加载语音模型(?:（(.+)）)?…$/);
  if (speech) return 'Loading speech model' + (speech[1] ? ' (' + speech[1] + ')' : '') + '…';
  const vision = text.match(/^视觉模型（(.*)）正在记录画面事实(?:（第 (\d+\/\d+) 批）)?…$/);
  if (vision) return 'Analyzing frames with ' + vision[1] + (vision[2] ? ' (batch ' + vision[2] + ')' : '') + '…';
  const report = text.match(/^主模型（(.*)）正在撰写结构化研究报告(（原生音视频流）)?…$/);
  if (report) return 'Writing report with ' + report[1] + (report[2] ? ' (native video)' : '') + '…';
  const complete = text.match(/^分析完成：「(.+)」（(.+)）。$/);
  if (complete) return 'Analysis complete · “' + complete[1] + '” (' + complete[2] + ')';
  const failed = text.match(/^深度分析失败（(.+)），请重试。$/);
  if (failed) return 'Analysis failed (' + failed[1] + '). Try again.';
  const model = text.match(/^首次使用，正在下载语音模型（(.+)）…$/);
  if (model) return 'Downloading speech model (' + sourceLabel(model[1]) + ')…';
  const preparing = text.match(/^准备下载默认语音模型 large-v3-turbo（(.+)）…$/);
  if (preparing) return 'Preparing large-v3-turbo download (' + sourceLabel(preparing[1]) + ')…';
  const ready = text.match(/^默认语音模型 large-v3-turbo 已就绪（来源：(.+)）。$/);
  if (ready) return 'large-v3-turbo is ready (' + sourceLabel(ready[1]) + ').';
  const download = text.match(/^正在从 (.+) 下载 (.+)…$/);
  if (download) return 'Downloading ' + download[2] + ' from ' + sourceLabel(download[1]) + '…';
  const switched = text.match(/^(.+) 连接失败或较慢，已自动切换至(.+)…$/);
  if (switched) return 'Slow or failed connection to ' + sourceLabel(switched[1]) + '. Switched to ' + sourceLabel(switched[2]) + '…';
  if (/^检测到 \.venv (?:来自其他设备|虚拟环境软链接已失效)/.test(text)) return 'The local Python environment is invalid. Rebuild it on this device.';
}

export function englishAnalysisMessage(message: string): string | undefined {
  if (!/[\u4e00-\u9fff]/.test(message)) return;
  const step = message.match(/^步骤 (\d+\/\d+)：(.+)$/);
  if (!step) return translateProgress(message);
  const body = translateProgress(step[2]);
  if (body) return 'Step ' + step[1] + ' · ' + body;
}
