import ReactMarkdown from 'react-markdown';

const ALLOWED = ['p', 'strong', 'em', 'a', 'br'];

/** An announcement's message: bold, italics and links; any other Markdown shows as its text. */
export default function AnnouncementMessage({ children }: { children: string }) {
  return (
    <div dir="auto" className="announcement-message">
      <ReactMarkdown
        allowedElements={ALLOWED}
        unwrapDisallowed
        skipHtml
        components={{
          a: ({ href, children: label }) => (
            <a href={href} target="_blank" rel="noopener noreferrer">
              {label}
            </a>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
