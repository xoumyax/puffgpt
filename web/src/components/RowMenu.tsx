import { useEffect, useRef, useState } from "react";
import { api, type ChatView } from "../api";
import { useApp, useAttempt } from "../app-context";
import { Confirm } from "./Confirm";
import { Dialog } from "./Dialog";
import { NameDialog } from "./NameDialog";

type Option = { name: string; act: () => void };

function Options({ options }: { options: Option[] }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    const onPointer = (e: Event) => !box.current?.contains(e.target as Node) && setOpen(false);
    addEventListener("keydown", onKey);
    addEventListener("pointerdown", onPointer);
    return () => {
      removeEventListener("keydown", onKey);
      removeEventListener("pointerdown", onPointer);
    };
  }, [open]);
  return (
    <div ref={box} className="options">
      <button ref={button} type="button" className="pill" aria-expanded={open} onClick={() => setOpen(!open)}>Options</button>
      {open && (
        <div className="options-list">
          {options.map((o) => (
            <button key={o.name} type="button" onClick={() => {
              setOpen(false);
              button.current?.focus(); // where the focus returns when the question that follows is closed
              o.act();
            }}>{o.name}</button>
          ))}
        </div>
      )}
    </div>
  );
}

export function ChatMenu({ chat }: { chat: ChatView }) {
  const { state, refresh, go } = useApp();
  const { problem, attempt } = useAttempt();
  const [asking, setAsking] = useState<"" | "rename" | "move" | "delete">("");
  const close = () => setAsking("");
  const done = () => {
    close();
    void refresh();
  };
  const options: Option[] = [{ name: "Rename chat", act: () => setAsking("rename") }];
  if (!chat.project_id && state.projects.length) options.push({ name: "Move to project", act: () => setAsking("move") });
  options.push({ name: "Delete chat", act: () => setAsking("delete") });
  return (
    <>
      <Options options={options} />
      {asking === "rename" && (
        <NameDialog title="Rename chat" label="New name" first={chat.title} button="Rename" save={(title) => api.changeChat(chat.id, { title })}
          onDone={done} onClose={close} />
      )}
      {asking === "move" && (
        <Dialog label="Move to project" onClose={close}>
          <h2>Move to project</h2>
          <p>The chat will use the project's instructions, notes, files and memory. It cannot be moved again.</p>
          {problem && <p role="alert" className="problem">{problem}</p>}
          <div className="choices">
            {state.projects.map((p) => (
              <button key={p.id} type="button" className="pill" onClick={async () => {
                if (await attempt(() => api.changeChat(chat.id, { project_id: p.id }))) done();
              }}>{p.name}</button>
            ))}
          </div>
          <button type="button" className="quiet" onClick={close}>Cancel</button>
        </Dialog>
      )}
      {asking === "delete" && (
        <Confirm question={`Delete ${chat.title || "this chat"}?`} detail="Its messages and files go with it." act={() => api.deleteChat(chat.id)}
          onClose={close} onDone={() => {
            go("/");
            void refresh();
          }} />
      )}
    </>
  );
}

const some = (n: number, one: string) => (n ? [`${n} ${one}${n === 1 ? "" : "s"}`] : []);

export function ProjectMenu({ project, onChanged }: {
  project: { id: string; name: string; counts: { chats: number; files: number } }; onChanged: () => void;
}) {
  const { refresh, go } = useApp();
  const [asking, setAsking] = useState<"" | "rename" | "delete">("");
  const close = () => setAsking("");
  const along = [...some(project.counts.chats, "chat"), ...some(project.counts.files, "file")].join(" and ");
  return (
    <>
      <Options options={[{ name: "Rename project", act: () => setAsking("rename") }, { name: "Delete project", act: () => setAsking("delete") }]} />
      {asking === "rename" && (
        <NameDialog title="Rename project" label="New name" first={project.name} button="Rename" save={(name) => api.changeProject(project.id, { name })}
          onClose={close} onDone={() => {
            close();
            onChanged();
            void refresh();
          }} />
      )}
      {asking === "delete" && (
        <Confirm question={`Delete ${project.name}?`} detail={along && `This also deletes ${along}.`} act={() => api.deleteProject(project.id)}
          onClose={close} onDone={() => {
            go("/");
            void refresh();
          }} />
      )}
    </>
  );
}
