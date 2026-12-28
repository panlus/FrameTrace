import { api, ApiError } from '../api';
import type { ReportExportFormat } from '../types';
import { t } from './i18n';

interface FilePickerAcceptType {
  description?: string;
  accept: Record<string, string[]>;
}

interface SaveFilePickerOptions {
  id?: string;
  suggestedName?: string;
  types?: FilePickerAcceptType[];
}

interface FileSystemWritable {
  write: (data: Blob) => Promise<void>;
  close: () => Promise<void>;
  abort?: () => Promise<void>;
}

interface FileSystemFileHandleLike {
  name?: string;
  createWritable: () => Promise<FileSystemWritable>;
}

interface WindowWithSavePicker extends Window {
  showSaveFilePicker?: (options?: SaveFilePickerOptions) => Promise<FileSystemFileHandleLike>;
}

const FORMAT_META: Record<ReportExportFormat, { ext: string; mime: string; label: string }> = {
  md_zip: { ext: '.zip', mime: 'application/zip', get label() { return t('Markdown 图文报告包 (ZIP)', 'Markdown report with images (ZIP)'); } },
  md: { ext: '.md', mime: 'text/markdown', get label() { return t('Markdown 文档', 'Markdown document'); } },
  pdf: { ext: '.pdf', mime: 'application/pdf', get label() { return t('PDF 文档', 'PDF document'); } },
};

export function safeExportFilename(title: string, reportId: number, format: ReportExportFormat): string {
  const cleaned = (title || `FrameTrace-Report`)
    .replace(/[<>:"/\\|?*\x00-\x1f\x7f]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[. ]+$/, '')
    .slice(0, 60)
    .replace(/[. ]+$/, '') || 'FrameTrace-Report';
  return `${cleaned}-r${reportId}${FORMAT_META[format].ext}`;
}

async function fetchExportBlob(url: string): Promise<Blob> {
  const response = await fetch(url, { credentials: 'same-origin' });
  if (!response.ok) {
    let message = `导出失败 (${response.status})`;
    let code = 'export_failed';
    try {
      const payload = await response.json();
      if (payload?.error?.message) message = String(payload.error.message);
      if (payload?.error?.code) code = String(payload.error.code);
    } catch { /* ignore non-json error body */ }
    throw new ApiError(message, response.status, code);
  }
  return await response.blob();
}

export async function exportReportFile(
  report: { id: number; title: string },
  format: ReportExportFormat,
  includeTranscript = true,
): Promise<{ saved: boolean; cancelled?: boolean; filename: string; method: 'picker' | 'download' }> {
  const suggestedName = safeExportFilename(report.title, report.id, format);
  const url = api.reportExportUrl(report.id, format, includeTranscript);
  const picker = (window as WindowWithSavePicker).showSaveFilePicker;

  if (typeof picker === 'function') {
    let handle: FileSystemFileHandleLike;
    try {
      const meta = FORMAT_META[format];
      handle = await picker({
        id: 'frametrace-report-export',
        suggestedName,
        types: [{ description: meta.label, accept: { [meta.mime]: [meta.ext] } }],
      });
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === 'AbortError') {
        return { saved: false, cancelled: true, filename: suggestedName, method: 'picker' };
      }
      if (reason instanceof Error && reason.name === 'AbortError') {
        return { saved: false, cancelled: true, filename: suggestedName, method: 'picker' };
      }
      // Fall back to regular download if the browser blocks the picker in this context.
      const blob = await fetchExportBlob(url);
      triggerBrowserDownload(blob, suggestedName);
      return { saved: true, filename: suggestedName, method: 'download' };
    }

    const blob = await fetchExportBlob(url);
    const writable = await handle.createWritable();
    try {
      await writable.write(blob);
      await writable.close();
    } catch (err) {
      try { await writable.abort?.(); } catch { /* ignore */ }
      throw err;
    }
    return { saved: true, filename: handle.name || suggestedName, method: 'picker' };
  }

  const blob = await fetchExportBlob(url);
  triggerBrowserDownload(blob, suggestedName);
  return { saved: true, filename: suggestedName, method: 'download' };
}

function triggerBrowserDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = objectUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 10000);
}
