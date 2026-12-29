import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { said } from "../test/fake";
import { Reply } from "./Reply";
import type { MessageView, Source } from "../api";

const SOURCES: Source[] = [
  { n: 1, title: "Summer fieldwork", url: "https://example.edu/a", site: "example.edu" },
  { n: 2, title: "Rivers", url: "https://example.org/b", site: "example.org" },
  { n: 3, title: "Never cited", url: "https://example.net/c", site: "example.net" },
];
const show = (text: string, more: Partial<MessageView> = {}) => render(<Reply message={said("assistant", text, more)} modelName="Claude Opus 5.5" />);
const fence = "```";

class Clip {
  constructor(readonly parts: Record<string, Blob>) {}
}
function clipboard() {
  const written: any[] = [];
  vi.stubGlobal("ClipboardItem", Clip);
  vi.stubGlobal("navigator", { clipboard: { write: async (i: Clip[]) => written.push(i[0]), writeText: async (t: string) => written.push(t) } });
  return written;
}
const read = (blob: Blob) => new Promise<string>((done) => {
  const reader = new FileReader();
  reader.onload = () => done(String(reader.result));
  reader.readAsText(blob);
});

it("renders a draft block as a panel with Copy", async () => {
  const written = clipboard();
  const { container } = show(`Here it is.\n\n${fence}draft\nDear **Prof Lee**,\n\nThank you.\n${fence}\n\nToo long?`);
  const panel = container.querySelector<HTMLElement>(".draft")!;
  expect(panel).toHaveTextContent("Dear Prof Lee, Thank you.");
  expect(panel.querySelector("strong")).toHaveTextContent("Prof Lee");
  expect(container.querySelector("pre")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Copy" }));
  expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  expect(Object.keys(written[0].parts).sort()).toEqual(["text/html", "text/plain"]);
  expect(await read(written[0].parts["text/html"])).toContain("<strong>Prof Lee</strong>");
  const plain = await read(written[0].parts["text/plain"]);
  expect(plain).toContain("Thank you.");
  expect(plain).not.toMatch(/\*\*|Copy|Too long/);
});

it("says what to do when copying is not allowed", async () => {
  vi.stubGlobal("navigator", { clipboard: { write: () => Promise.reject(new Error("no")), writeText: () => Promise.reject(new Error("no")) } });
  show(`${fence}draft\nHi\n${fence}`);
  fireEvent.click(screen.getByRole("button", { name: "Copy" }));
  expect(await screen.findByText("Select the text to copy it")).toBeInTheDocument();
});

it("shows an unclosed draft block while it streams", () => {
  const { container } = show(`Here:\n\n${fence}draft\nThe river I grew`, { status: "streaming" });
  expect(container.querySelector(".draft")).toHaveTextContent("The river I grew");
  expect(container).not.toHaveTextContent("```");
});

it("gives code blocks a Copy button that copies only the code", async () => {
  const written = clipboard();
  const { container } = show(`Run this:\n\n${fence}python\ndef a():\n    return "x"\n${fence}\n\nand \`b()\`.`);
  expect(container.querySelector("pre .hljs-keyword")).toHaveTextContent("def");
  fireEvent.click(screen.getByRole("button", { name: "Copy" }));
  await waitFor(() => expect(written).toEqual(['def a():\n    return "x"\n']));
});

it("links [2] to source 2 and leaves [9] as text when there is no source 9", () => {
  show("Rivers matter [2]. Nobody knows [9]. In code `x[1]` stays.", { sources: SOURCES });
  const links = screen.getAllByRole("link").filter((l) => l.textContent === "[2]");
  expect(links[0]).toHaveAttribute("href", "https://example.org/b");
  expect(screen.queryByRole("link", { name: "[9]" })).toBeNull();
  expect(screen.getByText("x[1]").querySelector("a")).toBeNull();
  expect(screen.getByRole("link", { name: "Rivers" })).toHaveAttribute("href", "https://example.org/b");
  expect(screen.getByText("2 more pages were read")).toBeInTheDocument();
});

it("never renders raw HTML or loads images", () => {
  const { container } = show(
    'A <img src=x onerror="alert(1)"> <script>alert(1)</script> <b>bold</b> ![chart](http://tracker.example/x.png?q=secret)\n\n<iframe src="https://evil.example"></iframe>');
  expect(container.querySelector("img, script, iframe, b")).toBeNull();
  expect(screen.getByRole("link", { name: "chart" })).toHaveAttribute("href", "http://tracker.example/x.png?q=secret");
});

it("opens links in a new tab without referrer; blocks javascript: links", () => {
  show("[ok](https://example.org) [bad](javascript:alert(1)) [data](data:text/html,hi) [mail](mailto:a@example.org)");
  const ok = screen.getByRole("link", { name: "ok" });
  expect(ok).toHaveAttribute("target", "_blank");
  expect(ok.getAttribute("rel")).toContain("noreferrer");
  expect(screen.queryByRole("link", { name: "bad" })).toBeNull();
  expect(screen.queryByRole("link", { name: "data" })).toBeNull();
  expect(screen.getByRole("link", { name: "mail" })).toBeInTheDocument();
  expect(screen.getByText(/bad/)).toBeInTheDocument();
});

it("renders tables and lists", () => {
  show("| A | B |\n|---|---|\n| 1 | 2 |\n\n- [x] done\n- two");
  expect(screen.getByRole("table")).toBeInTheDocument();
  expect(screen.getAllByRole("listitem")).toHaveLength(2);
});

it("says which model answered and what it cost", () => {
  show("Hi", { effort: "high", cost: 0.0234 });
  expect(screen.getByText("Claude Opus 5.5 on high effort")).toBeInTheDocument();
  expect(screen.getByText("$0.02")).toBeInTheDocument();
});
