import { memo, useMemo } from "react";
import Markdown, { type Components } from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import type { MessageView, Source } from "../api";
import { htmlAsText, keepLines, linkCitations, textOf } from "../markdown";
import { CopyButton } from "./CopyButton";
import { Draft } from "./Draft";
import { Sources } from "./Sources";

// What a model writes is cleaned first and coloured after, so the colouring cannot let anything through
const REHYPE = [htmlAsText, rehypeSanitize, [rehypeHighlight, { plainText: ["draft", "text", "txt"] }]] as any;

const outside = (href: string | undefined) => !!href && !href.startsWith("#");

const COMPONENTS: Components = {
  a: ({ href, title, children }) =>
    outside(href) ? <a href={href} title={title} target="_blank" rel="noopener noreferrer">{children}</a> : <span>{children}</span>,
  // Loading an image would tell its server that someone read this, and could carry words from the chat
  img: ({ src, alt }) =>
    typeof src === "string" && outside(src) ? <a href={src} target="_blank" rel="noopener noreferrer">{alt || src}</a> : <span>{alt}</span>,
  table: ({ children }) => <div className="table" tabIndex={0} role="group" aria-label="Table"><table>{children}</table></div>,
  pre: ({ node, children }) => {
    const code = node?.children[0] as any;
    const text = code ? textOf(code) : "";
    if (code?.properties?.className?.includes("language-draft")) return <Draft><Text text={text} draft /></Draft>;
    return (
      <div className="code">
        <pre tabIndex={0}>{children}</pre>
        <CopyButton copy={() => navigator.clipboard.writeText(text)} />
      </div>
    );
  },
};

const NONE: Source[] = [];

function Text({ text, sources = NONE, draft }: { text: string; sources?: Source[]; draft?: boolean }) {
  const remark = useMemo(() => [remarkGfm, draft ? keepLines : linkCitations(sources)] as any, [sources, draft]);
  return <Markdown remarkPlugins={remark} rehypePlugins={REHYPE} components={COMPONENTS}>{text}</Markdown>;
}

export const Reply = memo(function Reply({ message, modelName }: { message: MessageView; modelName: string }) {
  const { text, sources, status, effort, cost } = message;
  return (
    <div className="reply">
      <Text text={text} sources={sources} />
      <Sources sources={sources} text={text} />
      {status !== "streaming" && text && (
        <p className="made-by">
          <span>{modelName}{effort && ` on ${effort} effort`}</span>
          {cost > 0 && <span>{cost < 0.005 ? "Under $0.01" : `$${cost.toFixed(2)}`}</span>}
        </p>
      )}
    </div>
  );
});
