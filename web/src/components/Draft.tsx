import { useRef, type ReactNode } from "react";
import { CopyButton } from "./CopyButton";

/** Finished text to paste somewhere else. It is copied with its formatting, and as plain text for places without any. */
export function Draft({ children }: { children: ReactNode }) {
  const text = useRef<HTMLDivElement>(null);
  const copy = async () => {
    const html = text.current!.innerHTML, plain = text.current!.innerText ?? text.current!.textContent;
    if (typeof ClipboardItem === "undefined") return navigator.clipboard.writeText(plain);
    await navigator.clipboard.write([
      new ClipboardItem({ "text/html": new Blob([html], { type: "text/html" }), "text/plain": new Blob([plain], { type: "text/plain" }) }),
    ]);
  };
  return (
    <div className="draft">
      <div ref={text}>{children}</div>
      <CopyButton copy={copy} />
    </div>
  );
}
