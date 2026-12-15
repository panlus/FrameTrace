import type { SVGProps } from 'react';
const paths: Record<string, string> = {
  search: 'm21 21-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0',
  discover: 'm16 8-3 5-5 3 3-5 5-3M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
  library: 'M4 3v18M9 3v18M14 3v18M18 3l4 18',
  reports: 'M5 3h10l4 4v14H5V3m10 0v5h4M8 12h8M8 16h6',
  settings: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8M12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2',
  folder: 'M3 6h6l2 2h10v12H3V6', bookmark: 'M6 3h12v18l-6-4-6 4V3',
  download: 'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',
  analyze: 'm12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3',
  sparkles: 'm12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3',
  refresh: 'M20 7A9 9 0 1 0 21 14M20 2v5h-5',
  external: 'M14 3h7v7m0-7L10 14M11 5H4v16h16v-7',
  close: 'm6 6 12 12M6 18 18 6', plus: 'M12 5v14M5 12h14',
  check: 'm4 12 5 5L20 6', edit: 'm15 4 5 5M4 20l4-1L21 6l-4-4L4 15v5',
  trash: 'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
  arrow: 'M4 12h16m-6-6 6 6-6 6', back: 'M20 12H4m6-6-6 6 6 6',
  play: 'm8 5 12 7-12 7V5', film: 'M3 3h18v18H3V3M7 3v18m10-18v18M3 8h4m-4 8h4m10-8h4m-4 8h4',
  star: 'm12 3 3 6 6 1-4 5 1 6-6-3-6 3 1-6-4-5 6-1 3-6',
  book: 'M12 5v16M2 3c4 0 7 0 10 2 3-2 6-2 10-2v16c-4 0-7 0-10 2-3-2-6-2-10-2V3',
  lightbulb: 'M9 18h6m-6 3h6M8 15a7 7 0 1 1 8 0v3H8v-3',
  image: 'M3 3h18v18H3V3m0 14 6-6 4 4 3-3 5 5M8 7h.01',
  layers: 'm12 3 10 6-10 6L2 9l10-6M2 13l10 6 10-6M2 17l10 6 10-6',
  print: 'M6 8V2h12v6M6 17H3V8h18v9h-3M6 14h12v8H6v-8',
  tag: 'M3 3h8l10 10-8 8L3 11V3m4 4h.01', chevron: 'm6 9 6 6 6-6',
};
export function Icon({ name, ...props }: SVGProps<SVGSVGElement> & { name: string }) {
  return <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}><path d={paths[name] ?? paths.film}/></svg>;
}
