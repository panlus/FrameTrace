export type ChapterSegment<T> =
  | { kind: 'markdown'; text: string }
  | { kind: 'figures'; frames: T[] };

const FENCE_RE = /^\s*(`{3,}|~{3,})/;
const HEADING_RE = /^\s{0,3}#{1,6}\s/;
const FIGURE_REF_RE = /(?:图|Fig\.?|Figure)\s*(\d{1,3})(?:\s*(?:[-–—~～至到])\s*(?:图\s*)?(\d{1,3})|((?:\s*(?:、|,|，|和|与|及)\s*(?:图\s*)?\d{1,3})+))?/gi;

function splitMarkdownBlocks(markdown: string): { text: string; heading: boolean; codeFence: boolean }[] {
  const lines = markdown.replace(/\r\n?/g, '\n').split('\n');
  const blocks: { text: string; heading: boolean; codeFence: boolean }[] = [];
  let buffer: string[] = [];
  let fenceChar = '';
  let fenceLen = 0;

  const flush = (heading = false, codeFence = false) => {
    const joined = buffer.join('\n').trim();
    if (joined) blocks.push({ text: joined, heading, codeFence });
    buffer = [];
  };

  for (const line of lines) {
    if (fenceChar) {
      buffer.push(line);
      const closeMatch = line.match(FENCE_RE);
      if (closeMatch && closeMatch[1][0] === fenceChar && closeMatch[1].length >= fenceLen && line.trim() === closeMatch[1]) {
        fenceChar = '';
        fenceLen = 0;
        flush(false, true);
      }
      continue;
    }

    const openMatch = line.match(FENCE_RE);
    if (openMatch) {
      flush();
      fenceChar = openMatch[1][0];
      fenceLen = openMatch[1].length;
      buffer.push(line);
      continue;
    }

    if (line.trim() === '') {
      flush();
      continue;
    }

    if (HEADING_RE.test(line)) {
      flush();
      blocks.push({ text: line.trim(), heading: true, codeFence: false });
      continue;
    }

    buffer.push(line);
  }

  flush(false, Boolean(fenceChar));
  return blocks;
}

function extractMentionedFigureNumbers(text: string): number[] {
  // Ignore inline code spans so technical tokens never trigger figure placement.
  const prose = text.replace(/`[^`]*`/g, ' ');
  const found: number[] = [];
  const seen = new Set<number>();
  const push = (num: number) => {
    if (Number.isInteger(num) && num > 0 && !seen.has(num)) {
      seen.add(num);
      found.push(num);
    }
  };

  FIGURE_REF_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = FIGURE_REF_RE.exec(prose)) !== null) {
    const start = Number(match[1]);
    if (match[2]) {
      const end = Number(match[2]);
      if (end >= start && end - start <= 12) {
        for (let num = start; num <= end; num += 1) push(num);
      } else {
        push(start);
        push(end);
      }
    } else if (match[3]) {
      push(start);
      for (const extra of match[3].matchAll(/\d{1,3}/g)) {
        push(Number(extra[0]));
      }
    } else {
      push(start);
    }
  }
  return found;
}

/**
 * Interleave chapter figure cards immediately beneath the first Markdown block that cites each `图 N`.
 * Citations inside headings defer to the following non-heading block; uncited figures fall back cleanly to chapter end.
 */
export function interleaveChapterFigures<T extends { figureNo: number }>(
  markdown: string,
  frames: T[],
): ChapterSegment<T>[] {
  const trimmed = (markdown || '').trim();
  if (!frames.length) return trimmed ? [{ kind: 'markdown', text: trimmed }] : [];
  if (!trimmed) return [{ kind: 'figures', frames }];

  const frameByNo = new Map<number, T>();
  for (const frame of frames) {
    if (!frameByNo.has(frame.figureNo)) frameByNo.set(frame.figureNo, frame);
  }

  const blocks = splitMarkdownBlocks(trimmed);
  const placed = new Set<number>();
  const deferred: number[] = [];
  const segments: ChapterSegment<T>[] = [];
  let mdBuffer: string[] = [];

  const flushMarkdown = () => {
    if (!mdBuffer.length) return;
    segments.push({ kind: 'markdown', text: mdBuffer.join('\n\n') });
    mdBuffer = [];
  };

  const collectFreshFrames = (nums: number[]): T[] => {
    const out: T[] = [];
    for (const num of nums) {
      if (placed.has(num)) continue;
      const frame = frameByNo.get(num);
      if (frame) {
        placed.add(num);
        out.push(frame);
      }
    }
    return out;
  };

  for (const block of blocks) {
    mdBuffer.push(block.text);
    const mentioned = block.codeFence ? [] : extractMentionedFigureNumbers(block.text);
    if (block.heading) {
      deferred.push(...mentioned);
      continue;
    }
    const candidates = deferred.length ? [...deferred.splice(0, deferred.length), ...mentioned] : mentioned;
    const toPlace = collectFreshFrames(candidates);
    if (toPlace.length) {
      flushMarkdown();
      segments.push({ kind: 'figures', frames: toPlace });
    }
  }

  flushMarkdown();
  const remaining = frames.filter(frame => !placed.has(frame.figureNo));
  if (remaining.length) {
    segments.push({ kind: 'figures', frames: remaining });
  }
  return segments;
}
