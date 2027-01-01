'use client';

/** What an agent says: GitHub's Markdown, no raw HTML, links in a new tab. */
import { memo, useMemo } from 'react';
import Link from 'next/link';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { linkedImages, MarkdownImage } from '@/components/markdown/markdown-image';
import './agent-session.css';

/** The task that a text is about: its number in the text is a link to it. */
export interface TextTask {
  id: number;
  href: string;
}

interface Node {
  type: string;
  value?: string;
  url?: string;
  children?: Node[];
}

/** The pieces of a text around each `#<id>` of the task: the odd ones are the number itself. */
export function aroundTask(text: string, id: number): string[] {
  return text.split(new RegExp(`((?<![\\w#/&])#${id}(?!\\w))`));
}

/** Makes a link of the task's number, in the text alone: not in code, and not inside another link. */
function linkTask({ id, href }: TextTask) {
  const visit = (node: Node) => {
    if (!node.children || node.type === 'link' || node.type === 'linkReference') return;
    node.children = node.children.flatMap((child): Node[] => {
      if (child.type !== 'text') {
        visit(child);
        return [child];
      }
      return aroundTask(child.value ?? '', id).flatMap((value, index): Node[] => {
        if (!value) return [];
        const text = { type: 'text', value };
        return index % 2 === 1 ? [{ type: 'link', url: href, children: [text] }] : [text];
      });
    });
  };
  return () => visit;
}

export const Markdown = memo(function Markdown({ text, taskId, taskHref }: { text: string; taskId?: number; taskHref?: string }) {
  const components = useMemo<Components>(
    () => ({
      a: ({ href, children }) =>
        href && href === taskHref ? (
          <Link href={href}>{children}</Link>
        ) : (
          <a href={href} target="_blank" rel="noopener noreferrer">
            {children}
          </a>
        ),
      img: MarkdownImage,
    }),
    [taskHref],
  );
  const plugins = useMemo(
    () => (taskId !== undefined && taskHref ? [remarkGfm, linkTask({ id: taskId, href: taskHref })] : [remarkGfm]),
    [taskId, taskHref],
  );
  return (
    <div className="agent-session-markdown" dir="auto">
      <ReactMarkdown remarkPlugins={plugins} rehypePlugins={[linkedImages]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  );
});
