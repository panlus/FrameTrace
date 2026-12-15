import { useState } from 'react';
import { safeExternalUrl } from '../api';
import type { Health, Source } from '../types';
import { Button } from '../components/ui/button';
import { Choice, CleanDialog, providers } from './CleanControls';

export type GuideRequest = {
  source?: Source; code?: string; operation?: '解析' | '下载'; retry?: () => void;
};

type Hint = { hosts: string[]; link: string; action: string; failure: string; tools: string };
const login = '登录下载仅限本次。先在自己的浏览器登录，再从资料库卡片「下载 ▾」选择 Chrome、Edge 或 Firefox。发现页从「详情与更多操作 → 登录下载选项」选择并确认。';
const guides: Record<Source, Hint> = {
  youtube: {
    hosts: ['youtube.com', 'youtu.be'], link: '单个视频、Shorts 或 youtu.be 链接。',
    action: '可搜索关键词、获取信息和下载公开视频，无需先登录。',
    failure: '换用公开 watch 视频页，确认本机能访问 YouTube。', tools: '信息、搜索和下载使用 yt-dlp。',
  },
  bilibili: {
    hosts: ['bilibili.com', 'b23.tv'], link: 'BV 或 av 视频页，可带分 P 参数。b23.tv 短链请先在浏览器打开，再复制视频页。',
    action: '完整链接可获取信息和下载。可先直接下载，受限时按次选择浏览器。', failure: login,
    tools: '使用 yt-dlp。短链可先收藏，不能直接补全信息。不自动沿用账号。',
  },
  vimeo: {
    hosts: ['vimeo.com'], link: 'vimeo.com/数字编号 的公开视频页。',
    action: '可获取公开信息并尝试下载。看到标题不代表有下载权限。', failure: login,
    tools: '信息可回退至公开 oEmbed。默认下载优先 Cobalt，未启动时可用 yt-dlp。按次登录走 yt-dlp。',
  },
  douyin: {
    hosts: ['douyin.com'], link: '公开单条作品页或 v.douyin.com 分享短链。',
    action: '可先点「收藏」。获取信息和下载需启用组件并在本机配置授权。',
    failure: '已配置仍失败时，确认网页能播放，检查字段是否过期或作品是否受限。', tools: '授权文件保存在当前资料库的 data/douyin_cookie.txt。仅在本机编辑。',
  },
  xiaohongshu: {
    hosts: ['xiaohongshu.com', 'xhslink.com'], link: '直接粘贴分享链接或浏览器地址栏里的视频笔记链接。',
    action: '可获取公开笔记信息、尝试下载视频。无需预配 Cookie，不会自动沿用浏览器账号。',
    failure: '确认是公开的视频笔记，粘贴时保留分享参数。',
    tools: '支持 /explore/ 和 /discovery/item/ 笔记页。使用 yt-dlp，图文笔记或受限作品可能无法下载。',
  },
  mana: {
    hosts: ['manamana.net'], link: 'manamana.net/video/detail?id=数字 的视频作品页。',
    action: '内置解析，可获取信息和下载公开视频，无需登录或单独配置。',
    failure: '请从作品列表进入单个视频，确认页面能播放，再复制地址。', tools: '直接读取公开作品信息，不依赖海外下载组件。',
  },
  instagram: {
    hosts: ['instagram.com'], link: '公开单条 /reel/、/p/ 或 /tv/ 视频帖。',
    action: '可尝试获取信息和下载，无需设置账号。', failure: '请用公开单视频，避开个人主页、私密内容和多项合集。', tools: '信息使用 yt-dlp，下载需要 Cobalt。',
  },
  tiktok: {
    hosts: ['tiktok.com'], link: '完整的 tiktok.com/@用户名/video/数字 链接。',
    action: '可尝试获取信息和下载，无需配置抖音授权。', failure: '请先在浏览器展开短链，再复制单条作品的完整地址。', tools: '信息使用 yt-dlp，下载优先 Cobalt，未启动或部分兼容问题可用 yt-dlp。',
  },
  x: {
    hosts: ['x.com', 'twitter.com'], link: 'x.com 或 twitter.com 的单条 /status/数字 视频帖。',
    action: '可尝试获取信息和下载，无需配置账号。', failure: '确认帖子公开且含视频，复制帖子地址，不要粘贴个人主页。', tools: '信息可回退到公开接口，下载需要 Cobalt。',
  },
  pinterest: {
    hosts: ['pinterest.com'], link: '完整的 pinterest.com/pin/数字 视频 Pin。',
    action: '可尝试获取信息和下载，无需设置账号。', failure: '打开单个视频 Pin 后复制完整地址，不使用短链、图片或画板地址。', tools: '信息可回退至公开页面。下载优先 Cobalt，未启动或部分兼容问题可用 yt-dlp。',
  },
  reddit: {
    hosts: ['reddit.com', 'v.redd.it'], link: '单个 /comments/ 帖子或 v.redd.it 原生视频地址。',
    action: '可尝试获取信息和下载，无需设置账号。', failure: '改用包含原生视频的公开单帖，避开相册或外站转发。', tools: '信息可回退到公开接口，下载需要 Cobalt。',
  },
};

// Only preselect help. The server remains authoritative for URL validation.
export function guideSource(text: string): Source | undefined {
  const url = safeExternalUrl(text.match(/https?:\/\/[^\s]+/i)?.[0]);
  if (!url) return;
  const host = new URL(url).hostname;
  return (Object.keys(guides) as Source[]).find(key => guides[key].hosts.some(domain => host === domain || host.endsWith('.' + domain)));
}

export function isNoteShort(url: string) {
  const href = safeExternalUrl(url);
  return Boolean(href && /(^|\.)xhslink\.com$/.test(new URL(href).hostname));
}

function LocalDouyin({ health, code, operation }: { health: Health | null; code?: string; operation?: GuideRequest['operation'] }) {
  const [message, setMessage] = useState(() =>
    code === 'cookie_invalid' ? '已配置，但授权可能已失效或访问受限。请先确认网页能正常播放。'
      : code === 'cookie_unreadable' ? '文件无法读取，请检查权限和 UTF-8 编码。'
      : code === 'cookie_missing' ? '组件已启动，缺少本机授权字段。请点「打开本机配置」，无需重装。'
      : '抖音组件已启动。可检查本机字段，不会请求抖音。');
  const [busy, setBusy] = useState(false);
  const caps = health?.capabilities;
  const state = caps?.douyin_state;
  if (state === 'missing' || code === 'douyin_missing') return <p className="m-0">未安装抖音组件。{caps?.system === 'darwin'
    ? '运行 setup-macos.command，跳过 AI 初始化，抖音选 y。'
    : '在安装目录打开终端，运行 .\\setup-local-ai.cmd --douyin-only 单独补装。'}完成后退出并重开帧迹。</p>;
  if (state === 'failed' || code === 'douyin_stopped') return <p className="m-0">组件未能运行。请完全退出帧迹再打开，然后重试。</p>;
  if (!caps?.douyin_api) return <p className="m-0">{caps ? '组件未启用。请从桌面启动器打开帧迹。' : '本机组件状态待确认。'}</p>;
  async function run(open: boolean) {
    setBusy(true);
    setMessage(open ? '正在打开本机配置…' : '正在检查本机配置…');
    try {
      const response = await fetch(open ? '/api/douyin/open-config' : '/api/douyin/check', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      const result = await response.json();
      if (!response.ok) {
        setMessage(result.error?.message || '操作失败，请确认本机组件已启动。');
      } else if (open) {
        setMessage('在系统编辑器保存后，回到这里检查或重试。');
      } else if (result.unreadable) {
        setMessage('文件无法读取，请检查权限、大小和 UTF-8 编码。');
      } else if (result.has_field) {
        setMessage(operation ? `已读到本机配置。点「重试${operation}」验证是否可用。`
          : '已读到本机配置。请在「发现」解析抖音链接，验证是否可用。');
      } else {
        setMessage('未找到所需字段。请保存配置后再检查。');
      }
    } catch { setMessage('无法连接本机服务，请重试。'); }
    finally { setBusy(false); }
  }
  return <>
    <p className="m-0" role="status">{message}</p>
    <div className="flex flex-wrap gap-2">
      <Button type="button" disabled={busy} onClick={() => void run(true)}>打开本机配置</Button>
      <Button type="button" variant="outline" disabled={busy} onClick={() => void run(false)}>检查配置</Button>
    </div>
    <p className="m-0">用 Chrome 或 Edge 打开抖音网页，{caps.system === 'darwin' ? '按 ⌥⌘I' : '按 F12'}，在「应用 → 存储 → Cookie」选择抖音站点。只在本机文本文件写一行 <code>UIFID=对应的值</code> 或 <code>UIFID_TEMP=对应的值</code>，按实际字段名保存为 UTF-8。</p>
    <p className="m-0 text-xs text-muted-foreground">文件是本地明文。单个字段不保证平台放行。无需整份 Cookie，不要把内容、文件或截图发给任何人。</p>
  </>;
}

export function PlatformGuide({ request, health, close }: { request: GuideRequest; health: Health | null; close: () => void }) {
  const [source, choose] = useState<Source>(request.source ?? 'youtube');
  const hint = guides[source];
  const caps = health?.capabilities;
  const overseas = ['x', 'instagram', 'reddit', 'vimeo', 'tiktok', 'pinterest'].includes(source);
  const loginOption = source === 'bilibili' || source === 'vimeo';
  const current = request.source === source;
  const showAdvice = loginOption || (current && request.code && source !== 'douyin');
  return <CleanDialog compact title="支持的平台与设置" onClose={close}>
    <Choice neutral compact inDialog label="查看平台" options={providers} value={source} onChange={value => choose(value as Source)} />
    <div key={source} className="grid min-w-0 gap-2 text-sm leading-6 wrap-anywhere">
      <p className="m-0">{hint.link} {hint.action}</p>
      {source !== 'douyin' && <p className="m-0">在「发现」粘贴并解析，点「收藏」才会保存。可跳过设置先收藏。</p>}
      {source === 'douyin' ? <LocalDouyin health={health} code={current ? request.code : undefined}
        operation={current && request.retry ? request.operation : undefined} /> : <>
        {showAdvice && <p className="m-0">{hint.failure}</p>}
        {overseas && caps && !caps.cobalt && <p className="m-0">海外下载组件未启动。{caps.system === 'darwin' ? '请运行 setup-macos.command 完成初始化，再重开帧迹。' : 'Windows 安装版已内置，请从托盘退出后重开帧迹。'}</p>}
        {caps && !caps.yt_dlp && source !== 'mana' && <p className="m-0">未检测到提取工具，部分功能受限。{caps.system === 'darwin' ? '请运行 setup-macos.command。' : 'Windows 安装版应已内置，请检查安装目录中的 yt-dlp。'}</p>}
      </>}
      <details><summary className="cursor-pointer">本机组件与失败处理</summary>
        <div className="grid gap-2 pt-2">
          {!showAdvice && <p className="m-0">{hint.failure}</p>}
          <p className="m-0">{hint.tools}</p>
          {caps && <p className="m-0">{!['douyin', 'mana'].includes(source) && 'yt-dlp ' + (caps.yt_dlp ? '已检测到' : '未检测到') + ' · '}
            {overseas && 'Cobalt ' + (caps.cobalt ? '已启动' : '未启动') + ' · '}FFmpeg {caps.ffmpeg ? '已检测到' : '未检测到'}</p>}
          <p className="m-0">图标仅表示可识别链接。关键词只搜 YouTube，其他平台请先在原站搜索。能收藏或获取信息不代表能下载。</p>
        </div>
      </details>
    </div>
    <div className="flex flex-wrap justify-end gap-2">
      <Button variant="outline" onClick={close}>{source === 'douyin' ? '暂不配置' : '返回'}</Button>
      {current && request.retry && <Button onClick={() => { close(); request.retry?.(); }}>重试{request.operation}</Button>}
    </div>
  </CleanDialog>;
}
