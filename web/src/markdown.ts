import type { Source } from "./api";

type Node = { type: string; value?: string; url?: string; title?: string; children?: Node[] };

/** Replaces each piece of plain text by what `cut` makes of it. Text inside links is left alone. */
function eachText(node: Node, cut: (text: string) => Node[]) {
  if (!node.children || node.type === "link" || node.type === "linkReference") return;
  node.children = node.children.flatMap((child) => {
    if (child.type === "text") return cut(child.value!);
    eachText(child, cut);
    return [child];
  });
}

/** [2] becomes a link to source 2, if there is one. */
export const linkCitations = (sources: Source[]) => () => (tree: Node) => {
  const known = new Map(sources.map((s) => [String(s.n), s]));
  if (known.size)
    eachText(tree, (text) =>
      text.split(/(\[\d{1,3}\])/).filter(Boolean).map((part) => {
        const source = known.get(/^\[(\d+)\]$/.exec(part)?.[1] ?? "");
        const words: Node = { type: "text", value: part };
        return source ? { type: "link", url: source.url, title: source.title, children: [words] } : words;
      }));
};

/** In a draft every line break counts: the lines under an email, the lines of an address. */
export const keepLines = () => (tree: Node) =>
  eachText(tree, (text) =>
    text.split(/(\n)/).filter(Boolean).map((part) => (part === "\n" ? { type: "break" } : { type: "text", value: part })));

/** HTML that a model writes is shown as the characters it is made of. */
export const htmlAsText = () => (tree: Node) => {
  const walk = (node: Node) => {
    if (node.type === "raw") node.type = "text";
    node.children?.forEach(walk);
  };
  walk(tree);
};

export const textOf = (node: Node): string => node.value ?? node.children?.map(textOf).join("") ?? "";

/** The numbers of the sources that a reply names. x[1] in code is not one. */
export const cited = (text: string) => {
  const words = text.replace(/```(\w*)([\s\S]*?)(?:```|$)|`[^`\n]*`/g, (_, language, inside) => (language === "draft" ? inside : ""));
  return new Set([...words.matchAll(/\[(\d{1,3})\]/g)].map((m) => Number(m[1])));
};
