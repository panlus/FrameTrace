import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { safeExternalUrl } from '../api';

export function CleanMarkdown({ content, className }: { content: string; className?: string }) {
  const trimmed = content.trim();
  if (!trimmed) return null;
  return <div className={className}>
    <Markdown
      remarkPlugins={[remarkGfm]}
      components={{
        a: ({ href, children }) => {
          const safe = safeExternalUrl(href);
          if (!safe) return <span>{children}</span>;
          return <a href={safe} target="_blank" rel="noopener noreferrer">{children}</a>;
        },
        table: ({ children }) => <div className="clean-table-wrap"><table>{children}</table></div>,
      }}
    >
      {trimmed}
    </Markdown>
  </div>;
}
