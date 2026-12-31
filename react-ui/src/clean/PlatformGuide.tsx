import { localizedMessage, t, useLanguage } from './i18n';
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
const macRepair = () => <>{t('请从菜单栏退出帧迹，再打开 ', 'Quit FrameTrace from the menu bar and reopen ')}{action('FrameTrace.app')}{t('。若仍不可用，请从原 DMG 重新安装。', '. If the issue persists, reinstall from the original DMG.')}</>;
const success = (text: string) => <span className="text-emerald-700 dark:text-emerald-400">{text}</span>;
const failure = (text: string) => <span className="text-red-700 dark:text-destructive">{text}</span>;

function componentStatus(name: string, ready: boolean | undefined) {
  const running = name === 'Cobalt';
  return <span className="inline-block">{name} {ready
    ? success(running ? t('已启动', 'Running') : t('已检测到', 'Detected'))
    : caution(running ? t('未启动', 'Not running') : t('未检测到', 'Not detected'))}</span>;
}

type Hint = { hosts: string[]; link: ReactNode; action: ReactNode; failure: ReactNode; tools: ReactNode };
const login = () => <>{t('受限时先登录，再从资料库「', 'For restricted content, sign in first. In Library, choose ')}{action(t('下载 ▾', 'Download ▾'))}{t('」或发现页「', ', or in Discover, choose ')}{action(t('详情与更多操作', 'Details and more actions'))}{t('」选择 Chrome、Edge 或 Firefox，', '. Select Chrome, Edge or Firefox for ')}{caution(t('仅本次使用', 'this request only'))}{t('。', '.')}</>;
const guides: Record<Source, Hint> = {
  youtube: {
    hosts: ['youtube.com', 'youtu.be'],
    get link() { return t('单个视频、Shorts 或 youtu.be 链接。', 'A YouTube video, Short or youtu.be link.'); },
    get action() { return <>{t('粘贴', 'Paste a ')}{action(t('视频链接', 'video link'))}{t('可获取信息和下载公开视频。', ' to get details and download a public video.')}</>; },
    get failure() { return <>{t('换用', 'Use a ')}{action(t('公开 watch 视频页', 'public watch page'))}{t('，确认本机能访问 YouTube。', ' and check that YouTube is accessible.')}</>; },
    get tools() { return t('解析和下载使用 yt-dlp。遇到人机验证时，帧迹仅通过 oEmbed 补充标题、作者和封面。', 'FrameTrace uses yt-dlp for video details and downloads. If YouTube asks for human verification, oEmbed can supply only the title, author and cover.'); },
  },
  bilibili: {
    hosts: ['bilibili.com', 'b23.tv'],
    get link() { return <>{t('BV 或 av 视频页，可带分 P 参数。b23.tv 短链请', 'BV or av video pages, including part numbers. For b23.tv links, ')}{action(t('先在浏览器打开', 'open the link in a browser'))}{t('，再复制视频页。', ' and copy the video page URL.')}</>; },
    get action() { return t('完整链接可获取信息和下载。', 'Use a full link for details and downloads.'); },
    get failure() { return login(); },
    get tools() { return <>{t('使用 yt-dlp。短链可先收藏，', 'FrameTrace uses yt-dlp. Short links can be saved, but ')}{caution(t('不能直接补全信息', 'details require a full link'))}{t('。不自动沿用账号。', '. Sign-in is only used on request.')}</>; },
  },
  vimeo: {
    hosts: ['vimeo.com'],
    get link() { return t('vimeo.com/数字编号 的公开视频页。', 'A public video page at vimeo.com/123456.'); },
    get action() { return <>{t('可获取信息，下载', 'Details are available. Downloads ')}{caution(t('取决于作品权限', 'depend on video permissions'))}{t('。', '.')}</>; },
    get failure() { return login(); },
    get tools() { return <>{t('信息可回退至公开 oEmbed。默认下载优先 Cobalt，未启动时', 'Public oEmbed can supply details. Downloads use Cobalt first, with ')}{action(t('可用 yt-dlp', 'yt-dlp as a fallback'))}{t('。按次登录走 yt-dlp。', '. Signed-in downloads use yt-dlp.')}</>; },
  },
  douyin: {
    hosts: ['douyin.com'],
    get link() { return t('公开单条作品页或 v.douyin.com 分享短链。', 'A public video page or v.douyin.com share link.'); },
    get action() { return <>{t('直接粘贴分享文案、短链或作品网址。受限时可先', 'Paste share text, a short link or the full URL. If restricted, choose ')}{action(t('收藏', 'Bookmark'))}{t('，再', ' and then ')}{action(t('关联本地视频', 'Link local video'))}{t('。', '.')}</>; },
    get failure() { return <>{t('网页能播放也', 'Playback in a browser ')}{caution(t('不保证可以下载', 'does not guarantee a download'))}{t('。帧迹不会读取浏览器登录状态。', '. FrameTrace does not read your browser sign-in.')}</>; },
    get tools() { return <>{t('留空时自动通过公开分享页下载；如本机配置了有效 ', 'The public share page is used by default. With a valid local ')}{action('data/douyin_cookie.txt')}{t('，会自动优先获取 4K/1080p 原画，', ' file, FrameTrace tries 4K/1080p first and ')}{caution(t('失效时回退公开下载', 'falls back to the public page if needed'))}{t('。', '.')}</>; },
  },
  xiaohongshu: {
    hosts: ['xiaohongshu.com', 'xhslink.com'],
    get link() { return <>{t('直接粘贴分享链接或浏览器地址栏里的', 'Paste a share link or copy the browser URL for a ')}{action(t('视频笔记链接', 'video post'))}{t('。', '.')}</>; },
    get action() { return t('可获取信息和下载公开视频，无需预先登录。', 'Get details and download public videos without signing in.'); },
    get failure() { return <>{t('确认是公开的视频笔记，粘贴时', 'Use a public video post and ')}{action(t('保留分享参数', 'keep the share parameters'))}{t('。', '.')}</>; },
    get tools() { return <>{t('支持 /explore/ 和 /discovery/item/ 笔记页。使用 yt-dlp，图文笔记或受限作品', 'The /explore/ and /discovery/item/ routes use yt-dlp. Photo or restricted posts ')}{caution(t('可能无法下载', 'may not download'))}{t('。', '.')}</>; },
  },
  mana: {
    hosts: ['manamana.net'],
    get link() { return <>{t('manamana.net/video/detail?id=数字 的', 'Use a manamana.net/video/detail?id=123 ')}{action(t('视频作品页', 'video page'))}{t('。', '.')}</>; },
    get action() { return t('可直接获取信息和下载，无需设置。', 'Get details and download without extra setup.'); },
    get failure() { return <>{t('请从作品列表', 'From the list, ')}{action(t('进入单个视频', 'open a single video'))}{t('，确认页面能播放，再复制地址。', ', verify playback and copy its URL.')}</>; },
    get tools() { return t('直接读取公开作品信息，不依赖海外下载组件。', 'FrameTrace reads public details directly.'); },
  },
  instagram: {
    hosts: ['instagram.com'],
    get link() { return <>{caution(t('公开单条', 'Public'))}{t(' /reel/、/p/ 或 /tv/ 视频帖。', ' video posts at /reel/, /p/ or /tv/.')}</>; },
    get action() { return t('可尝试获取信息和下载，无需设置账号。', 'Try getting details and downloading without account setup.'); },
    get failure() { return <>{t('只支持公开单视频，', 'Use a single public video. For ')}{caution(t('图片与合集', 'images or collections'))}{t('请换链接。', ', choose another link.')}</>; },
    get tools() { return <>{t('信息使用 yt-dlp，下载', 'Details use yt-dlp. Downloads ')}{caution(t('需要 Cobalt', 'require Cobalt'))}{t('。', '.')}</>; },
  },
  tiktok: {
    hosts: ['tiktok.com'],
    get link() { return <>{t('完整的 tiktok.com/', 'Use a full tiktok.com/')}{action(t('@用户名/video/数字', '@username/video/123'))}{t(' 链接。', ' link.')}</>; },
    get action() { return t('可直接获取信息和下载，无需配置抖音。', 'Get details and download without setting up Douyin.'); },
    get failure() { return <>{t('请先在浏览器', 'In a browser, ')}{action(t('展开短链', 'expand short links'))}{t('，再复制单条作品的完整地址。', ' and copy the full URL for one video.')}</>; },
    get tools() { return <>{t('信息使用 yt-dlp，下载优先 Cobalt，未启动或部分兼容问题', 'Details use yt-dlp. Downloads use Cobalt first, with ')}{action(t('可用 yt-dlp', 'yt-dlp as a fallback'))}{t('。', '.')}</>; },
  },
  x: {
    hosts: ['x.com', 'twitter.com'],
    get link() { return <>{t('x.com 或 twitter.com 的单条 ', 'Use a single x.com or twitter.com ')}{action(t('/status/数字', '/status/ID'))}{t(' 视频帖，或右键复制的 /video/序号 链接。', ' post or a copied video link ending in /video/N.')}</>; },
    get action() { return t('可尝试获取信息和下载，无需配置账号。', 'Try getting details and downloading without account setup.'); },
    get failure() { return <>{t('确认帖子公开且含视频，', 'Use a public post with a video, ')}{caution(t('不要粘贴主页', 'not a profile'))}{t('。', '.')}</>; },
    get tools() { return <>{t('信息可回退到公开接口，下载', 'Public data can supply details. Downloads ')}{caution(t('需要 Cobalt', 'require Cobalt'))}{t('。', '.')}</>; },
  },
  pinterest: {
    hosts: ['pinterest.com'],
    get link() { return <>{t('完整的 pinterest.com/pin/数字 ', 'Use a full pinterest.com/pin/123 link for a ')}{action(t('视频 Pin', 'video Pin'))}{t('。', '.')}</>; },
    get action() { return t('可尝试获取信息和下载，无需设置账号。', 'Try getting details and downloading without account setup.'); },
    get failure() { return <>{t('请换成视频 Pin 的完整地址，', 'Use the full link for a video Pin. ')}{caution(t('避开图片与画板', 'Avoid images and boards'))}{t('。', '.')}</>; },
    get tools() { return <>{t('信息可回退至公开页面。下载优先 Cobalt，未启动或部分兼容问题', 'The public page can supply details. Downloads use Cobalt first, with ')}{action(t('可用 yt-dlp', 'yt-dlp as a fallback'))}{t('。', '.')}</>; },
  },
  reddit: {
    hosts: ['reddit.com', 'v.redd.it'],
    get link() { return <>{t('单个 /comments/ 帖子或 v.redd.it ', 'A single /comments/ post or v.redd.it ')}{action(t('原生视频地址', 'native video link'))}{t('。', '.')}</>; },
    get action() { return t('可尝试获取信息和下载，无需设置账号。', 'Try getting details and downloading without account setup.'); },
    get failure() { return <>{t('请用原生视频帖，', 'Use a native video post. ')}{caution(t('避开相册与外站转发', 'Avoid galleries and external links'))}{t('。', '.')}</>; },
    get tools() { return <>{t('信息可回退到公开接口，下载', 'Public data can supply details. Downloads ')}{caution(t('需要 Cobalt', 'require Cobalt'))}{t('。', '.')}</>; },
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

function retryLabel(operation?: GuideRequest['operation']) {
  return t('重试' + (operation ?? ''), operation === '解析' ? 'Retry link' : operation === '下载' ? 'Retry download' : 'Retry');
}

function LocalDouyin({ health, code, operation }: { health: Health | null; code?: string; operation?: GuideRequest['operation'] }) {
  const [message, setMessage] = useState<ReactNode>(null);
  const [busy, setBusy] = useState(false);
  const initial = code === 'cookie_invalid' ? <>{t('访问仍受限，', 'Access is still restricted. ')}{caution(t('已有配置可能失效', 'Your local authorization may have expired'))}{t('。请确认原作品能播放。', '. Verify playback on the original page.')}</>
    : code === 'cookie_unreadable' ? <>{failure(t('文件无法读取', 'Cannot read the file'))}{t('，请检查权限和 UTF-8 编码。', '. Check permissions and UTF-8 encoding.')}</>
    : code === 'public_unavailable' ? <>{caution(t('未返回公开详情', 'No public details returned'))}{t('，请确认原作品能播放。', '. Verify playback on the original page.')}</>
    : code === 'network_error' || code === 'timed_out' ? <>{failure(t('网络请求失败', 'Network request failed'))}{t('，请检查连接后重试。', '. Check your connection and retry.')}</>
    : code === 'cookie_missing' ? <>{t('公开访问受限，', 'Public access is restricted. ')}{caution(t('未配置本机授权', 'No local authorization configured'))}{t('。', '.')}</>
    : health?.capabilities.douyin_guest ? <>{t('公开作品可直接下载，无需登录或配置。如需 4K / 1080p 原画，可在下方', 'Public videos download without signing in. For 4K / 1080p, ')}{action(t('配置本机授权', 'set up local authorization'))}{t('。', '.')}</>
    : <>{success(t('抖音组件已启动', 'Douyin component running'))}{t('。', '.')}</>;
  const caps = health?.capabilities;
  const state = caps?.douyin_state;
  if (caps?.mac_app && (state === 'missing' || code === 'douyin_missing')) {
    return <p className="m-0">{caution(t('未检测到内置抖音组件', 'Built-in Douyin component not detected'))}{t('。', '. ')}{macRepair()}</p>;
  }
  if (state === 'missing' || code === 'douyin_missing') return <p className="m-0">{caution(t('未安装抖音组件', 'Douyin component not installed'))}{t('。', '.')}{caps?.system === 'darwin'
    ? <>{t('运行 ', 'Run ')}{action('setup-macos.command')}{t('，跳过 AI 初始化，抖音', ', skip AI setup and ')}{action(t('选 y', 'select y for Douyin'))}{t('。', '.')}</>
    : <>{t('在安装目录打开终端，运行 ', 'Open a terminal in the installation folder and run ')}{action('.\\setup-local-ai.cmd --douyin-only')}{t(' 单独补装。', ' to install just this component.')}</>}{t('完成后退出并重开帧迹。', ' Then quit and reopen FrameTrace.')}</p>;
  if (state === 'failed' || code === 'douyin_stopped') return <p className="m-0">{failure(t('组件未能运行', 'Component failed to start'))}{t('。请完全退出帧迹再打开，然后重试。', '. Quit and reopen FrameTrace, then retry.')}</p>;
  if (!caps?.douyin_api) return <p className="m-0">{caps ? <>{caution(t('组件未启用', 'Component disabled'))}{t('。请从', '. Open FrameTrace using the ')}{action(t('桌面启动器', 'desktop launcher'))}{t('打开帧迹。', '.')}</> : t('本机组件状态待确认。', 'Checking local components.')}</p>;
  async function run(open: boolean) {
    setBusy(true);
    setMessage(open ? t('正在打开本机配置…', 'Opening local configuration…') : t('正在检查本机配置…', 'Checking local configuration…'));
    try {
      const response = await fetch(open ? '/api/douyin/open-config' : '/api/douyin/check', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      const result = await response.json();
      if (!response.ok) {
        const reason = localizedMessage(result.error?.message || '') || t('操作失败，请确认本机组件已启动。', 'Could not continue. Check that the local component is running.');
        const [summary] = reason.split(/[，。；]/);
        const tone = ['douyin_missing', 'douyin_disabled', 'cookie_missing'].includes(result.error?.code) ? caution : failure;
        setMessage(<>{tone(summary)}{reason.slice(summary.length)}</>);
      } else if (open) {
        setMessage(<>{t('在系统编辑器保存后，回到这里', 'Save in your editor, then come back to ')}{action(t('检查或重试', 'check or retry'))}{t('。', '.')}</>);
      } else if (result.unreadable) {
        setMessage(<>{failure(t('文件无法读取', 'Cannot read the file'))}{t('，请检查权限、大小和 UTF-8 编码。', '. Check permissions, file size and UTF-8 encoding.')}</>);
      } else if (result.has_field) {
        setMessage(<>{success(t('已读到本机配置', 'Local configuration found'))}{t('。', '.')}{operation
          ? <>{t('点「', 'Select ')}{action(retryLabel(operation))}{t('」验证是否可用。', ' to verify access.')}</>
          : <>{t('请在「', 'In ')}{action(t('发现', 'Discover'))}{t('」解析抖音链接，验证是否可用。', ', resolve a Douyin link to verify access.')}</>}</>);
      } else {
        setMessage(<>{caution(t('未找到所需字段', 'Required field missing'))}{t('。请保存配置后再检查。', '. Save the configuration and check again.')}</>);
      }
    } catch { setMessage(<>{failure(t('无法连接本机服务', 'Cannot reach the local service'))}{t('，请重试。', '. Try again.')}</>); }
    finally { setBusy(false); }
  }
  return <>
    <p className="m-0" role="status">{message ?? initial}</p>
    <details>
      <summary className="cursor-pointer">{t('可选 · ', 'Optional · ')}{action(t('本机授权配置', 'Local authorization'))}{t('（高画质 4K / 1080p）', ' (4K / 1080p)')}</summary>
      <div className="grid gap-2 pt-2">
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" disabled={busy} onClick={() => void run(true)}>{action(t('打开本机配置', 'Open configuration'))}</Button>
          <Button type="button" variant="outline" disabled={busy} onClick={() => void run(false)}>{action(t('检查配置', 'Check configuration'))}</Button>
        </div>
        <p className="m-0">{t('用 Chrome 或 Edge 打开抖音网页，', 'Open Douyin in Chrome or Edge, ')}{caps.system === 'darwin' ? t('按 ⌥⌘I', 'press ⌥⌘I') : t('按 F12', 'press F12')}{t('，在「', ', then go to ')}{action(t('应用 → 存储 → Cookie', 'Application → Storage → Cookies'))}{t('」选择抖音站点。将所需字段或完整 Cookie 保存到本机 ', ' and select the Douyin site. Save the required field or the full cookie locally in ')}<code>{action('data/douyin_cookie.txt')}</code>{t('（UTF-8，须含 ', ' (UTF-8, including ')}<code>{action('UIFID')}</code>{t(' 或 ', ' or ')}<code>{action('UIFID_TEMP')}</code>{t('）。', ').')}</p>
        <p className="m-0 text-xs text-muted-foreground">{t('保存后立即生效，重启后自动沿用；授权失效时自动回退公开分享页下载。文件是', 'Changes apply immediately and persist after restart. Expired authorization falls back to the public page. The file contains ')}{caution(t('本地明文', 'unencrypted data'))}{t('，不要把内容、文件或截图发给任何人。', '. Keep its contents, file and screenshots private.')}</p>
      </div>
    </details>
  </>;
}

export function PlatformGuide({ request, health, close }: { request: GuideRequest; health: Health | null; close: () => void }) {
  useLanguage();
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
  return <CleanDialog compact title={t('支持的平台与设置', 'Supported platforms and setup')} onClose={close}>
    <Choice neutral compact inDialog label={t('查看平台', 'Platform')} options={providers} value={source} onChange={value => choose(value as Source)} />
    <div key={source} className="grid min-w-0 gap-2 text-sm leading-6 wrap-anywhere">
      <p className="m-0">{hint.link} {hint.action}</p>
      {source !== 'douyin' && <p className="m-0">{t('解析后点「', 'After resolving a link, choose ')}{action(t('收藏', 'Bookmark'))}{t('」保存链接，可跳过设置。', ' to save it without extra setup.')}</p>}
      {current && source === 'douyin' && original && <>
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline" className="h-9 py-0"><a data-ft-original href={original} target="_blank" rel="noopener noreferrer" onClick={() => setOpened(true)}>{action(t('打开原作验证 ↗', 'Open original to verify ↗'))}</a></Button>
          {request.relink && <Button variant="outline" onClick={() => { close(); request.relink?.(); }}>{action(t('关联本地视频', 'Link local video'))}</Button>}
        </div>
        <p className="m-0 text-xs text-muted-foreground">{t('原站如需验证，完成后回来重试。', 'Complete any verification on the original site and come back to retry. ')}{caution(t('不会同步浏览器登录', 'Your browser sign-in is not synced'))}{t('。', '.')}</p>
      </>}
      {source === 'douyin' ? <LocalDouyin health={health} code={current ? request.code : undefined}
        operation={current && request.retry ? request.operation : undefined} /> : <>
        {showAdvice && <p className="m-0">{hint.failure}</p>}
        {overseas && caps && !caps.cobalt && <p className="m-0">{t('海外下载组件', 'Download component · ')}{caution(t('未启动', 'Not running'))}{t('。', '. ')}{caps.mac_app ? macRepair() : caps.system === 'darwin' ? <>{t('请运行 ', 'Run ')}{action('setup-macos.command')}{t(' 完成初始化，再重开帧迹。', ' to finish setup and reopen FrameTrace.')}</> : <>{t('Windows 安装版已内置，请', 'The Windows installer includes this tool. ')}{action(t('从托盘退出后重开帧迹', 'Quit FrameTrace from the tray and reopen it'))}{t('。', '.')}</>}</p>}
        {caps && !caps.yt_dlp && source !== 'mana' && <p className="m-0">{caution(t('未检测到提取工具', 'Extractor not detected'))}{t('，部分功能受限。', '. Some features are unavailable. ')}{caps.mac_app ? macRepair() : caps.system === 'darwin' ? <>{t('请运行 ', 'Run ')}{action('setup-macos.command')}{t('。', '.')}</> : <>{t('Windows 安装版应已内置，请检查安装目录中的 ', 'The Windows installer includes this tool. Check the installation folder for ')}{action('yt-dlp')}{t('。', '.')}</>}</p>}
      </>}
      <details><summary className="cursor-pointer">{action(t('本机组件与失败处理', 'Local components and troubleshooting'))}</summary>
        <div className="grid gap-2 pt-2">
          {!showAdvice && <p className="m-0">{hint.failure}</p>}
          <p className="m-0">{hint.tools}</p>
          {caps && <p className="m-0">
            {!['douyin', 'mana'].includes(source) && <>{componentStatus('yt-dlp', caps.yt_dlp)} · </>}
            {overseas && <>{componentStatus('Cobalt', caps.cobalt)} · </>}
            {componentStatus('FFmpeg', caps.ffmpeg)}
          </p>}
          <p className="m-0">{t('图标仅表示可识别链接。请粘贴', 'Icons indicate supported links. Paste a ')}{action(t('视频链接', 'video link'))}{t('或含链接的分享文案。能收藏或获取信息', ' or share text that includes one. Saving a link or getting details ')}{caution(t('不代表能下载', 'does not guarantee a download'))}{t('。', '.')}</p>
        </div>
      </details>
    </div>
    <div className="flex flex-wrap justify-end gap-2">
      <Button variant="outline" onClick={close}>{t('返回', 'Back')}</Button>
      {current && request.retry && <Button onClick={() => {
        if (retried.current) return;
        retried.current = true;
        close();
        request.retry?.();
      }}>{opened && source === 'douyin' ? t('已验证，', 'Verified, ') : ''}{retryLabel(request.operation)}</Button>}
    </div>
  </CleanDialog>;
}
