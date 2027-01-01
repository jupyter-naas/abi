'use client';

/** A task's Markdown (description, summary, notes): GitHub's flavour, no raw HTML, links in a new tab. */
import { memo } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { linkedImages, MarkdownImage } from '@/components/markdown/markdown-image';

const components: Components = {
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
  img: MarkdownImage,
};

export const Markdown = memo(function Markdown({ text, className }: { text: string; className?: string }) {
  return (
    <div className={className ? `work-panel-markdown ${className}` : 'work-panel-markdown'}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[linkedImages]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  );
});
