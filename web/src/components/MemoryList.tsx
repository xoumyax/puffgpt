import { useState, type FormEvent } from "react";
import { api, type Fact } from "../api";
import { useAttempt } from "../app-context";

function Row({ fact, onChange, onForget, onShare }: {
  fact: Fact; onChange: (text: string) => Promise<unknown>; onForget: () => void; onShare?: () => Promise<unknown>;
}) {
  const [text, setText] = useState<string>();
  const [shared, setShared] = useState(false);
  if (text !== undefined)
    return (
      <li>
        <form onSubmit={async (e) => {
          e.preventDefault();
          if (text.trim() && (await onChange(text.trim()))) setText(undefined);
        }}>
          <input aria-label="Edit memory" autoFocus maxLength={500} value={text} onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && setText(undefined)} />
          <button type="submit" className="quiet">Save</button>
          <button type="button" className="quiet" onClick={() => setText(undefined)}>Cancel</button>
        </form>
      </li>
    );
  return (
    <li>
      <span>{fact.text}</span>
      <span className="row-buttons">
        <button type="button" className="quiet" aria-label={`Edit: ${fact.text}`} onClick={() => setText(fact.text)}>Edit</button>
        {onShare && (shared ? <span className="hint">Shared</span> : (
          <button type="button" className="quiet" aria-label={`Share with all chats: ${fact.text}`}
            onClick={async () => setShared(!!(await onShare()))}>Share with all chats</button>
        ))}
        <button type="button" className="quiet" aria-label={`Forget: ${fact.text}`} onClick={onForget}>Forget</button>
      </span>
    </li>
  );
}

export function MemoryList({ first, projectId }: { first: Fact[]; projectId: string | null }) {
  const { problem, attempt } = useAttempt();
  const [facts, setFacts] = useState(first);
  const [fresh, setFresh] = useState("");
  const add = async (e: FormEvent) => {
    e.preventDefault();
    const text = fresh.trim();
    if (!text) return;
    const made = await attempt(() => api.addMemory(projectId, text));
    if (!made) return;
    setFacts((all) => (all.some((f) => f.id === made.id) ? all : [...all, { id: made.id, text, automatic: false }]));
    setFresh("");
  };
  return (
    <section className="memories">
      <h2>Remembered</h2>
      {facts.length === 0 && (
        <p className="hint">{projectId
          ? "Nothing remembered yet. Useful details from this project's chats will be listed here."
          : "Nothing yet. Add something that every chat should know."}</p>
      )}
      <ul>
        {facts.map((fact) => (
          <Row key={fact.id} fact={fact}
            onChange={async (text) => {
              const saved = await attempt(() => api.changeMemory(fact.id, text));
              if (saved) setFacts((all) => all.map((f) => (f.id === fact.id ? { ...f, text, automatic: false } : f)));
              return saved;
            }}
            onForget={async () => {
              if (await attempt(() => api.forget(fact.id))) setFacts((all) => all.filter((f) => f.id !== fact.id));
            }}
            onShare={projectId ? () => attempt(() => api.share(fact.id)) : undefined} />
        ))}
      </ul>
      {problem && <p role="alert" className="problem">{problem}</p>}
      <form onSubmit={add}>
        <input aria-label="Something to remember" placeholder="Something to remember" maxLength={500} value={fresh} onChange={(e) => setFresh(e.target.value)} />
        <button type="submit" className="quiet">Add</button>
      </form>
    </section>
  );
}
