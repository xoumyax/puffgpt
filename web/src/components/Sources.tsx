import type { Source } from "../api";
import { cited } from "../markdown";

const Entry = ({ source }: { source: Source }) => (
  <li>
    [{source.n}] <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title}</a>, {source.site}
  </li>
);

export function Sources({ sources, text }: { sources: Source[]; text: string }) {
  const used = cited(text);
  const named = sources.filter((s) => used.has(s.n)), rest = sources.filter((s) => !used.has(s.n));
  if (!sources.length) return null;
  const more = named.length ? " more" : "";
  return (
    <div className="sources">
      {named.length > 0 && <ul>{named.map((s) => <Entry key={s.n} source={s} />)}</ul>}
      {rest.length > 0 && (
        <details>
          <summary>{rest.length === 1 ? `1${more} page was read` : `${rest.length}${more} pages were read`}</summary>
          <ul>{rest.map((s) => <Entry key={s.n} source={s} />)}</ul>
        </details>
      )}
    </div>
  );
}
