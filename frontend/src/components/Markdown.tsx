import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { linkCitations } from "@/lib/chat";

/** Assistant text: GitHub-flavoured markdown, with handbook citations shown as badges. */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a({ href, children }) {
            if (href?.startsWith("#cite-")) {
              const id = href.slice("#cite-".length);
              return (
                <span
                  title={`Handbook section: ${id}`}
                  className="mx-0.5 inline-flex items-center rounded-md bg-emerald-50 px-1.5 py-0.5 align-baseline font-mono text-[0.72rem] text-emerald-800 ring-1 ring-emerald-200 dark:bg-emerald-950 dark:text-emerald-300 dark:ring-emerald-800"
                >
                  § {id}
                </span>
              );
            }
            return (
              <a href={href} target="_blank" rel="noreferrer">
                {children}
              </a>
            );
          },
        }}
      >
        {linkCitations(text)}
      </ReactMarkdown>
    </div>
  );
}
