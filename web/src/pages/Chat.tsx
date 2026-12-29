import { useCallback, useEffect, useState } from "react";
import { api, follow, Problem, type Event, type OpenChat, type Source } from "../api";
import { useApp, useAttempt } from "../app-context";
import { Composer } from "../components/Composer";
import { Message } from "../components/Message";
import { Notice } from "../components/Notice";
import { Reply } from "../components/Reply";
import { Hills } from "../components/Scene";
import { Link } from "../route";
import { useStayAtEnd } from "../scroll";

type Live = { text: string; sources: Source[]; doing: string; notice: string; lost: boolean };
const NOTHING: Live = { text: "", sources: [], doing: "Thinking", notice: "", lost: false };
const DRAW_EVERY = 60; // milliseconds: words can arrive faster than a long reply can be laid out

function after(live: Live, event: Event): Live {
  switch (event.type) {
    case "start": return { ...live, text: event.text };
    case "thinking": return { ...live, doing: "Thinking" };
    case "text": return { ...live, text: live.text + event.text, doing: "" };
    case "reading": return { ...live, doing: `Reading ${event.name}` };
    case "search": return { ...live, doing: `Searching the web for ${event.query}` };
    case "sources": return { ...live, sources: event.items, doing: "Reading what was found" };
    case "notice": return { ...live, notice: event.text };
    case "lost": return { ...live, lost: true };
    case "back": return { ...live, lost: false };
    default: return live;
  }
}

export function Chat({ id }: { id: string }) {
  const { state, refresh } = useApp();
  const { problem, attempt } = useAttempt();
  const [open, setOpen] = useState<OpenChat>();
  const [missing, setMissing] = useState(false);
  const [live, setLive] = useState(NOTHING);
  const [said, setSaid] = useState("");
  const turn = open?.turn_id ?? null;
  const { staying, goToEnd } = useStayAtEnd(open, live);

  const load = useCallback(async () => {
    const found = await attempt(() => api.chat(id).catch((error) => {
      if (!(error instanceof Problem && error.status === 404)) throw error;
      setMissing(true);
    }));
    if (found) setOpen(found);
  }, [id, attempt]);
  useEffect(() => void load(), [load, state.vault]);

  useEffect(() => {
    if (!turn) return;
    let now = NOTHING, timer: ReturnType<typeof setTimeout> | undefined;
    setLive(now);
    setSaid("");
    const stop = follow(turn, 0, (event) => {
      now = after(now, event);
      if (event.type === "title") void refresh();
      if (event.type === "gone") void load();
      if (event.type === "end") {
        // First with what is known here, so nothing is lost if the server cannot be reached just now
        const { status, note = "", ready_at = null } = event, { text, sources } = now;
        setOpen((o) => o && {
          ...o, turn_id: null,
          messages: o.messages.map((m) => (m.id === event.message_id ? { ...m, text, sources, status, note, ready_at } : m)),
        });
        setSaid(status === "done" ? "The reply is finished." : "The reply has stopped.");
        void load();
        void refresh();
      }
      timer ??= setTimeout(() => {
        timer = undefined;
        setLive(now);
      }, DRAW_EVERY);
    });
    return () => {
      stop();
      clearTimeout(timer);
    };
  }, [turn, load, refresh]);

  if (missing)
    return (
      <div className="talk">
        <h1>This chat does not exist, or was deleted.</h1>
        <p><Link to="/">Start a new chat</Link></p>
      </div>
    );
  if (!open) return problem ? <div className="talk"><p role="alert" className="problem">{problem}</p></div> : null;

  const started = () => {
    goToEnd();
    void load();
  };
  const resume = async (act: () => Promise<unknown>) => {
    if (await attempt(act)) started();
  };
  const nameOf = (slug: string | null) => state.models.find((m) => m.slug === slug)?.name ?? slug ?? "";
  const model = { slug: open.chat.model, name: nameOf(open.chat.model) };
  const last = open.messages.at(-1);

  return (
    <>
      <div className="talk">
        {open.messages.map((m) => {
          if (m.role === "user")
            return (
              <article key={m.id} aria-label="You">
                <Message key={m.files.map((f) => f.status + f.searched).join()} message={m} chatId={id} model={model} onStarted={started} />
              </article>
            );
          const running = !!turn && m === last;
          return (
            <article key={m.id} aria-label="Reply" aria-busy={running}>
              <Reply message={running ? { ...m, status: "streaming", text: live.text || m.text, sources: live.sources } : m} modelName={nameOf(m.model)} />
              {running && live.doing && <p className="doing"><Sprout />{live.doing}</p>}
              {running && live.notice && <p className="hint">{live.notice}</p>}
              {running && live.lost && <p className="hint">Connection lost. The reply goes on, and will be here when you are back.</p>}
              {!running && (
                <Notice message={m} onAgain={m === last ? () => resume(() => api.again(m.id)) : undefined}
                  onContinue={m === last ? () => resume(() => api.goOn(m.id)) : undefined} />
              )}
            </article>
          );
        })}
        {problem && <p role="alert" className="problem">{problem}</p>}
      </div>
      <div className="dock">
        <Hills />
        {!staying && <button type="button" className="pill to-end" onClick={goToEnd}>Go to the newest</button>}
        <Composer chat={open.chat} files={open.files} running={!!turn} onStop={() => attempt(() => api.stop(turn!))} onSent={started}
          onChanged={(chat) => setOpen((o) => o && { ...o, chat })} />
      </div>
      <p role="status" className="unseen">{said}</p>
    </>
  );
}

const Sprout = () => (
  <svg width="16" height="18" viewBox="0 0 16 18" aria-hidden="true" className="sprout">
    <path d="M8 18V9" stroke="currentColor" strokeWidth="2" />
    <path d="M8 10C2 10 1 6 1 3C6 3 8 6 8 10C8 7 10 5 15 5C15 9 12 11 8 10Z" fill="currentColor" />
  </svg>
);
