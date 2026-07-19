import { memo } from "react";
import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

export const Markdown = memo(function Markdown({ content }: { content: string }) {
  if (!content) return <span className="muted">正在准备回复…</span>;
  const normalizedContent = content.replace(
    /^\s*\$\$([^\r\n]+?)\$\$\s*$/gm,
    (_, formula: string) => `$$\n${formula.trim()}\n$$`,
  );
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={{
          a: ({ children, ...props }) => (
            <a {...props} rel="noreferrer" target="_blank">
              {children}
            </a>
          ),
        }}
      >
        {normalizedContent}
      </ReactMarkdown>
    </div>
  );
});
