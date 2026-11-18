"use client";

import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { getHandbookSection, type HandbookSection } from "@/lib/api";
import { linkCitations } from "@/lib/chat";
import { citationLabel } from "@/lib/quick";

/** A handbook citation: a § mark that opens the section it quotes. */
function Citation({ id }: { id: string }) {
  const [open, setOpen] = useState(false);
  const [section, setSection] = useState<HandbookSection | null | "error">(null);
  const box = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  function toggle() {
    setOpen((v) => !v);
    if (section === null) {
      getHandbookSection(id)
        .then((s) => setSection(s ?? "error"))
        .catch(() => setSection("error"));
    }
  }

  return (
    <span ref={box} className="relative inline-block">
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        className="mx-0.5 rounded px-1 align-baseline text-[0.85em] font-bold text-carbon underline decoration-dotted underline-offset-2 hover:bg-carbon-wash"
      >
        §&nbsp;{section && section !== "error" ? section.section.split(" > ").pop() : citationLabel(id)}
      </button>
      {open && (
        <span
          role="dialog"
          aria-label="Handbook section"
          className="slip absolute left-0 top-full z-20 mt-2 block w-[min(26rem,80vw)] p-4 text-[0.95rem] leading-relaxed"
        >
          {section === null && <span className="text-ink-soft">Opening the handbook…</span>}
          {section === "error" && <span className="text-ink-soft">This section isn&apos;t in the handbook any more.</span>}
          {section && section !== "error" && (
            <>
              <span className="block font-bold">Handbook: {section.section}</span>
              <span className="mt-1.5 block whitespace-pre-line">{section.text}</span>
            </>
          )}
        </span>
      )}
    </span>
  );
}

/** Assistant text: GitHub-flavoured markdown, with handbook citations that open the section. */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a({ href, children }) {
            if (href?.startsWith("#cite-")) return <Citation id={href.slice("#cite-".length)} />;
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
