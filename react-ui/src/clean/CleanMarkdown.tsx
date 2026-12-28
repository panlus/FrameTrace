import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { safeExternalUrl } from '../api';

export function CleanMarkdown({ content, className, release = false }: { content: string; className?: string; release?: boolean }) {
  const trimmed = content.trim();
  if (!trimmed) return null;
  return <div className={className}>
    <Markdown
      remarkPlugins={[remarkGfm]}
      components={{
        // Release notes are remote text. The dialog owns the installer action.
        ...(release ? { img: () => null } : {}),
        a: ({ href, children }) => {
          const safe = safeExternalUrl(href);
          if (!safe || (release && /\.(?:exe|dmg|pkg|msi|zip)$/i.test(new URL(safe).pathname))) return <span>{children}</span>;
          return <a href={safe} target="_blank" rel="noopener noreferrer">{children}</a>;
        },
        table: ({ children }) => <div className="clean-table-wrap"><table>{children}</table></div>,
      }}
    >
      {trimmed}
    </Markdown>
  </div>;
}
