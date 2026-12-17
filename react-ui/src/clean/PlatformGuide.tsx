import { useRef, useState, type ReactNode } from 'react';
import { safeExternalUrl } from '../api';
import type { Health, Source } from '../types';
import { Button } from '../components/ui/button';
import { Choice, CleanDialog, providers } from './CleanControls';

export type GuideRequest = {
  source?: Source; url?: string; code?: string; relink?: () => void; operation?: '解析' | '下载'; retry?: () => void;
};

const action = (text: string) => <span className="text-sky-700 dark:text-primary">{text}</span>;
const caution = (text: string) => <span className="text-amber-800 dark:text-amber-400">{text}</span>;
const macRepair = <>请从菜单栏退出帧迹，再打开 {action('FrameTrace.app')}。若仍不可用，请从原 DMG 重新安装。</>;
const success = (text: string) => <span className="text-emerald-700 dark:text-emerald-400">{text}</span>;
const failure = (text: string) => <span className="text-red-700 dark:text-destructive">{text}</span>;

function componentStatus(name: string, ready: boolean | undefined) {
  const running = name === 'Cobalt';
  return <span className="inline-block">{name} {ready
    ? success(running ? '已启动' : '已检测到')
    : caution(running ? '未启动' : '未检测到')}</span>;
}

type Hint = { hosts: string[]; link: ReactNode; action: ReactNode; failure: ReactNode; tools: ReactNode };
const login = <>受限时先登录，再从资料库「{action('下载 ▾')}」或发现页「{action('详情与更多操作')}」选择 Chrome、Edge 或 Firefox，{caution('仅本次使用')}。</>;
const guides: Record<Source, Hint> = {
  youtube: {
    hosts: ['youtube.com', 'youtu.be'],
    link: '单个视频、Shorts 或 youtu.be 链接。',
    action: <>粘贴{action('视频链接')}可获取信息和下载公开视频。</>,
    failure: <>换用{action('公开 watch 视频页')}，确认本机能访问 YouTube。</>,
    tools: '信息和下载使用 yt-dlp。',
  },
  bilibili: {
    hosts: ['bilibili.com', 'b23.tv'],
    link: <>BV 或 av 视频页，可带分 P 参数。b23.tv 短链请{action('先在浏览器打开')}，再复制视频页。</>,
    action: '完整链接可获取信息和下载。',
    failure: login,
    tools: <>使用 yt-dlp。短链可先收藏，{caution('不能直接补全信息')}。不自动沿用账号。</>,
  },
  vimeo: {
    hosts: ['vimeo.com'],
    link: 'vimeo.com/数字编号 的公开视频页。',
    action: <>可获取信息，下载{caution('取决于作品权限')}。</>,
    failure: login,
    tools: <>信息可回退至公开 oEmbed。默认下载优先 Cobalt，未启动时{action('可用 yt-dlp')}。按次登录走 yt-dlp。</>,
  },
  douyin: {
    hosts: ['douyin.com'],
    link: '公开单条作品页或 v.douyin.com 分享短链。',
    action: <>直接粘贴分享文案、短链或作品网址。受限时可先{action('收藏')}，再{action('关联本地视频')}。</>,
    failure: <>网页能播放也{caution('不保证可以下载')}。帧迹不会读取浏览器登录状态。</>,
    tools: <>留空时自动通过公开分享页下载；如本机配置了有效 {action('data/douyin_cookie.txt')}，会自动优先获取 4K/1080p 原画，{caution('失效时回退公开下载')}。</>,
  },
  xiaohongshu: {
    hosts: ['xiaohongshu.com', 'xhslink.com'],
    link: <>直接粘贴分享链接或浏览器地址栏里的{action('视频笔记链接')}。</>,
    action: '可获取信息和下载公开视频，无需预先登录。',
    failure: <>确认是公开的视频笔记，粘贴时{action('保留分享参数')}。</>,
    tools: <>支持 /explore/ 和 /discovery/item/ 笔记页。使用 yt-dlp，图文笔记或受限作品{caution('可能无法下载')}。</>,
  },
  mana: {
    hosts: ['manamana.net'],
    link: <>manamana.net/video/detail?id=数字 的{action('视频作品页')}。</>,
    action: '可直接获取信息和下载，无需设置。',
    failure: <>请从作品列表{action('进入单个视频')}，确认页面能播放，再复制地址。</>,
    tools: '直接读取公开作品信息，不依赖海外下载组件。',
  },
  instagram: {
    hosts: ['instagram.com'],
    link: <>{caution('公开单条')} /reel/、/p/ 或 /tv/ 视频帖。</>,
    action: '可尝试获取信息和下载，无需设置账号。',
    failure: <>只支持公开单视频，{caution('图片与合集')}请换链接。</>,
    tools: <>信息使用 yt-dlp，下载{caution('需要 Cobalt')}。</>,
  },
  tiktok: {
    hosts: ['tiktok.com'],
    link: <>完整的 tiktok.com/{action('@用户名/video/数字')} 链接。</>,
    action: '可直接获取信息和下载，无需配置抖音。',
    failure: <>请先在浏览器{action('展开短链')}，再复制单条作品的完整地址。</>,
    tools: <>信息使用 yt-dlp，下载优先 Cobalt，未启动或部分兼容问题{action('可用 yt-dlp')}。</>,
  },
  x: {
    hosts: ['x.com', 'twitter.com'],
    link: <>x.com 或 twitter.com 的单条 {action('/status/数字')} 视频帖。</>,
    action: '可尝试获取信息和下载，无需配置账号。',
    failure: <>确认帖子公开且含视频，{caution('不要粘贴主页')}。</>,
    tools: <>信息可回退到公开接口，下载{caution('需要 Cobalt')}。</>,
  },
  pinterest: {
    hosts: ['pinterest.com'],
    link: <>完整的 pinterest.com/pin/数字 {action('视频 Pin')}。</>,
    action: '可尝试获取信息和下载，无需设置账号。',
    failure: <>请换成视频 Pin 的完整地址，{caution('避开图片与画板')}。</>,
    tools: <>信息可回退至公开页面。下载优先 Cobalt，未启动或部分兼容问题{action('可用 yt-dlp')}。</>,
  },
  reddit: {
    hosts: ['reddit.com', 'v.redd.it'],
    link: <>单个 /comments/ 帖子或 v.redd.it {action('原生视频地址')}。</>,
    action: '可尝试获取信息和下载，无需设置账号。',
    failure: <>请用原生视频帖，{caution('避开相册与外站转发')}。</>,
    tools: <>信息可回退到公开接口，下载{caution('需要 Cobalt')}。</>,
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
  const [message, setMessage] = useState<ReactNode>(null);
  const [busy, setBusy] = useState(false);
  const initial = code === 'cookie_invalid' ? <>访问仍受限，{caution('已有配置可能失效')}。请确认原作品能播放。</>
    : code === 'cookie_unreadable' ? <>{failure('文件无法读取')}，请检查权限和 UTF-8 编码。</>
    : code === 'public_unavailable' ? <>{caution('未返回公开详情')}，请确认原作品能播放。</>
    : code === 'network_error' || code === 'timed_out' ? <>{failure('网络请求失败')}，请检查连接后重试。</>
    : code === 'cookie_missing' ? <>公开访问受限，{caution('未配置本机授权')}。</>
    : health?.capabilities.douyin_guest ? <>公开作品可直接下载，无需登录或配置。如需 4K / 1080p 原画，可在下方{action('配置本机授权')}。</>
    : <>{success('抖音组件已启动')}。</>;
  const caps = health?.capabilities;
  const state = caps?.douyin_state;
  if (caps?.mac_app && (state === 'missing' || code === 'douyin_missing')) {
    return <p className="m-0">{caution('未检测到内置抖音组件')}。{macRepair}</p>;
  }
  if (state === 'missing' || code === 'douyin_missing') return <p className="m-0">{caution('未安装抖音组件')}。{caps?.system === 'darwin'
    ? <>运行 {action('setup-macos.command')}，跳过 AI 初始化，抖音{action('选 y')}。</>
    : <>在安装目录打开终端，运行 {action('.\\setup-local-ai.cmd --douyin-only')} 单独补装。</>}完成后退出并重开帧迹。</p>;
  if (state === 'failed' || code === 'douyin_stopped') return <p className="m-0">{failure('组件未能运行')}。请完全退出帧迹再打开，然后重试。</p>;
  if (!caps?.douyin_api) return <p className="m-0">{caps ? <>{caution('组件未启用')}。请从{action('桌面启动器')}打开帧迹。</> : '本机组件状态待确认。'}</p>;
  async function run(open: boolean) {
    setBusy(true);
    setMessage(open ? '正在打开本机配置…' : '正在检查本机配置…');
    try {
      const response = await fetch(open ? '/api/douyin/open-config' : '/api/douyin/check', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      const result = await response.json();
      if (!response.ok) {
        const reason = result.error?.message || '操作失败，请确认本机组件已启动。';
        const [summary] = reason.split(/[，。；]/);
        const tone = ['douyin_missing', 'douyin_disabled', 'cookie_missing'].includes(result.error?.code) ? caution : failure;
        setMessage(<>{tone(summary)}{reason.slice(summary.length)}</>);
      } else if (open) {
        setMessage(<>在系统编辑器保存后，回到这里{action('检查或重试')}。</>);
      } else if (result.unreadable) {
        setMessage(<>{failure('文件无法读取')}，请检查权限、大小和 UTF-8 编码。</>);
      } else if (result.has_field) {
        setMessage(<>{success('已读到本机配置')}。{operation
          ? <>点「{action('重试' + operation)}」验证是否可用。</>
          : <>请在「{action('发现')}」解析抖音链接，验证是否可用。</>}</>);
      } else {
        setMessage(<>{caution('未找到所需字段')}。请保存配置后再检查。</>);
      }
    } catch { setMessage(<>{failure('无法连接本机服务')}，请重试。</>); }
    finally { setBusy(false); }
  }
  return <>
    <p className="m-0" role="status">{message ?? initial}</p>
    <details>
      <summary className="cursor-pointer">可选 · {action('本机授权配置')}（高画质 4K / 1080p）</summary>
      <div className="grid gap-2 pt-2">
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" disabled={busy} onClick={() => void run(true)}>{action('打开本机配置')}</Button>
          <Button type="button" variant="outline" disabled={busy} onClick={() => void run(false)}>{action('检查配置')}</Button>
        </div>
        <p className="m-0">用 Chrome 或 Edge 打开抖音网页，{caps.system === 'darwin' ? '按 ⌥⌘I' : '按 F12'}，在「{action('应用 → 存储 → Cookie')}」选择抖音站点。将所需字段或完整 Cookie 保存到本机 <code>{action('data/douyin_cookie.txt')}</code>（UTF-8，须含 <code>{action('UIFID')}</code> 或 <code>{action('UIFID_TEMP')}</code>）。</p>
        <p className="m-0 text-xs text-muted-foreground">保存后立即生效，重启后自动沿用；授权失效时自动回退公开分享页下载。文件是{caution('本地明文')}，不要把内容、文件或截图发给任何人。</p>
      </div>
    </details>
  </>;
}

export function PlatformGuide({ request, health, close }: { request: GuideRequest; health: Health | null; close: () => void }) {
  const [source, choose] = useState<Source>(request.source ?? 'youtube');
  const hint = guides[source];
  const retried = useRef(false);
  const [opened, setOpened] = useState(false);
  const url = safeExternalUrl(request.url);
  const original = url && /^https:\/\/(?:www\.douyin\.com\/video\/[1-9]\d{14,21}|v\.douyin\.com\/[\w-]{4,32}\/?)$/.test(url) ? url : undefined;
  const caps = health?.capabilities;
  const overseas = ['x', 'instagram', 'reddit', 'vimeo', 'tiktok', 'pinterest'].includes(source);
  const loginOption = source === 'bilibili' || source === 'vimeo';
  const current = request.source === source;
  const showAdvice = loginOption || (current && request.code && source !== 'douyin');
  return <CleanDialog compact title="支持的平台与设置" onClose={close}>
    <Choice neutral compact inDialog label="查看平台" options={providers} value={source} onChange={value => choose(value as Source)} />
    <div key={source} className="grid min-w-0 gap-2 text-sm leading-6 wrap-anywhere">
      <p className="m-0">{hint.link} {hint.action}</p>
      {source !== 'douyin' && <p className="m-0">解析后点「{action('收藏')}」保存链接，可跳过设置。</p>}
      {current && source === 'douyin' && original && <>
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline" className="h-9 py-0"><a data-ft-original href={original} target="_blank" rel="noopener noreferrer" onClick={() => setOpened(true)}>{action('打开原作验证 ↗')}</a></Button>
          {request.relink && <Button variant="outline" onClick={() => { close(); request.relink?.(); }}>{action('关联本地视频')}</Button>}
        </div>
        <p className="m-0 text-xs text-muted-foreground">原站如需验证，完成后回来重试。{caution('不会同步浏览器登录')}。</p>
      </>}
      {source === 'douyin' ? <LocalDouyin health={health} code={current ? request.code : undefined}
        operation={current && request.retry ? request.operation : undefined} /> : <>
        {showAdvice && <p className="m-0">{hint.failure}</p>}
        {overseas && caps && !caps.cobalt && <p className="m-0">海外下载组件{caution('未启动')}。{caps.mac_app ? macRepair : caps.system === 'darwin' ? <>请运行 {action('setup-macos.command')} 完成初始化，再重开帧迹。</> : <>Windows 安装版已内置，请{action('从托盘退出后重开帧迹')}。</>}</p>}
        {caps && !caps.yt_dlp && source !== 'mana' && <p className="m-0">{caution('未检测到提取工具')}，部分功能受限。{caps.mac_app ? macRepair : caps.system === 'darwin' ? <>请运行 {action('setup-macos.command')}。</> : <>Windows 安装版应已内置，请检查安装目录中的 {action('yt-dlp')}。</>}</p>}
      </>}
      <details><summary className="cursor-pointer">{action('本机组件与失败处理')}</summary>
        <div className="grid gap-2 pt-2">
          {!showAdvice && <p className="m-0">{hint.failure}</p>}
          <p className="m-0">{hint.tools}</p>
          {caps && <p className="m-0">
            {!['douyin', 'mana'].includes(source) && <>{componentStatus('yt-dlp', caps.yt_dlp)} · </>}
            {overseas && <>{componentStatus('Cobalt', caps.cobalt)} · </>}
            {componentStatus('FFmpeg', caps.ffmpeg)}
          </p>}
          <p className="m-0">图标仅表示可识别链接。请粘贴{action('视频链接')}或含链接的分享文案。能收藏或获取信息{caution('不代表能下载')}。</p>
        </div>
      </details>
    </div>
    <div className="flex flex-wrap justify-end gap-2">
      <Button variant="outline" onClick={close}>返回</Button>
      {current && request.retry && <Button onClick={() => {
        if (retried.current) return;
        retried.current = true;
        close();
        request.retry?.();
      }}>{opened && source === 'douyin' ? '已验证，' : ''}重试{request.operation}</Button>}
    </div>
  </CleanDialog>;
}
