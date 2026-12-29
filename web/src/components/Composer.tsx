import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { api, type ChatView, type FileView, type Settings } from "../api";
import { useApp, useAttempt } from "../app-context";
import { readDraft, saveDraft } from "../drafts";
import { EffortPicker } from "./EffortPicker";
import { ACCEPT, FileChip, useFiles, wrongWith } from "./FileChip";
import { ModelPicker } from "./ModelPicker";

type Props = {
  chat: ChatView | null; // null on the home page: the first message or file makes the chat
  projectId?: string | null;
  files: FileView[]; // added earlier, not sent yet
  starters?: { name: string; text: string }[];
  running?: boolean;
  onStop?: () => void;
  onSent: (chatId: string, turnId: string) => void;
  onChanged?: (chat: ChatView) => void;
};

const settingsOf = ({ model, effort, web, results }: Settings): Settings => ({ model, effort, web, results });

export function Composer({ chat, projectId = null, files: added, starters, running, onStop, onSent, onChanged }: Props) {
  const { state } = useApp();
  const { problem, setProblem, attempt } = useAttempt();
  const place = chat?.id ?? (projectId ? `new:${projectId}` : "new");
  const [draft, setDraft] = useState(() => readDraft(state.person.id, place));
  const [settings, setSettings] = useState<Settings>(() =>
    settingsOf(chat ?? state.last ?? { model: state.models[0].slug, effort: "medium", web: false, results: 10 }));
  const [files, setFiles] = useFiles(added);
  const [choosing, setChoosing] = useState(false);
  const [sending, setSending] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLButtonElement>(null);
  const chatId = useRef(chat?.id ?? "");
  const making = useRef<Promise<string> | null>(null);
  const unsaved = useRef(false); // settings chosen before the chat existed
  const changes = useRef(0);
  const coming = useRef(new Map<Promise<FileView | undefined>, string>()); // files on their way, by name
  const [adding, setAdding] = useState<string[]>([]);
  const model = state.models.find((m) => m.slug === settings.model) ?? state.models[0];

  useEffect(() => saveDraft(state.person.id, place, draft), [state.person.id, place, draft]);

  /** The chat's id. On the home page this makes the chat, once, even if a file and a message both need it. */
  const ensureChat = () =>
    (making.current ??= (async () => {
      chatId.current ||= (await api.newChat(projectId)).id;
      if (unsaved.current) await api.changeChat(chatId.current, settings);
      unsaved.current = false;
      return chatId.current;
    })().finally(() => (making.current = null)));

  const change = async (part: Partial<Settings>) => {
    const before = settings, turn = ++changes.current, next = { ...settings, ...part };
    const efforts = state.models.find((m) => m.slug === next.model)!.efforts;
    if (!efforts.includes(next.effort)) next.effort = "low";
    setSettings(next);
    if (!chatId.current) {
      unsaved.current = true;
      return;
    }
    const saved = await attempt(() => api.changeChat(chatId.current, part));
    if (turn !== changes.current) return;
    setSettings(saved ? settingsOf(saved) : before);
    if (saved) onChanged?.(saved);
  };

  const add = async (file: File) => {
    const wrong = wrongWith(file);
    if (wrong) return setProblem(wrong);
    const upload = attempt(async () => api.upload(file, { chat_id: await ensureChat() }));
    coming.current.set(upload, file.name);
    setAdding([...coming.current.values()]);
    const found = await upload;
    coming.current.delete(upload);
    setAdding([...coming.current.values()]);
    if (found) setFiles((all) => [...all, found]);
  };

  const remove = async (file: FileView) => {
    if (await attempt(() => api.deleteFile(file.id))) setFiles((all) => all.filter((f) => f.id !== file.id));
  };

  const send = async () => {
    const along = files.filter((f) => f.status !== "failed").map((f) => f.id);
    if (sending || running || (!draft.trim() && !along.length && !adding.length)) return;
    setSending(true);
    const late = await Promise.all(coming.current.keys());
    if (!late.every(Boolean)) return setSending(false); // the reason is shown already
    along.push(...late.map((f) => f!.id));
    const sent = await attempt(async () => {
      const id = await ensureChat();
      return { id, turn: (await api.send(id, draft, along)).turn_id };
    });
    setSending(false);
    if (!sent) return;
    saveDraft(state.person.id, place, "");
    setDraft("");
    setFiles((all) => all.filter((f) => !along.includes(f.id)));
    onSent(sent.id, sent.turn);
  };

  const onKey = (e: KeyboardEvent) => {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing || window.matchMedia("(pointer: coarse)").matches) return;
    e.preventDefault();
    void send();
  };

  const notes = [
    model.maker === "Mistral" && "Uses a separate TAMU allowance",
    model.effort_note,
    !state.search && "Web search needs a LangSearch key in .env on the Mac.",
  ].filter(Boolean);
  const least = chat ? 2 : 3;

  return (
    <div className="composer">
      <div className="composer-box">
        <div className="composer-top">
          <textarea ref={box} aria-label="Message" placeholder="Write a message, or add a PDF, TXT or MD file" value={draft}
            rows={Math.min(12, Math.max(least, draft.split("\n").length))} readOnly={sending} onKeyDown={onKey}
            onChange={(e) => setDraft(e.target.value)} />
          {running
            ? <button type="button" className="send stop" onClick={onStop}>Stop</button>
            : <button type="button" className="send" onClick={send}>Send</button>}
        </div>
        {files.length + adding.length > 0 && (
          <div className="files">
            {files.map((f) => <FileChip key={f.id} file={f} onRemove={sending ? undefined : () => remove(f)} />)}
            {adding.map((name, i) => <div key={i} className="file"><span className="file-name">{name}</span><span className="file-note">Adding</span></div>)}
          </div>
        )}
        {problem && <p role="alert" className="problem">{problem}</p>}
        {choosing && (
          <ModelPicker models={state.models} picked={model.slug} onPick={(slug) => {
            setChoosing(false);
            picker.current?.focus();
            if (slug !== model.slug) void change({ model: slug });
          }} />
        )}
        <div className="composer-tools">
          <label className="add">
            <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
              <path d="M9 2V16M2 9H16" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
            </svg>
            <input type="file" accept={ACCEPT} aria-label="Add a file" onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) void add(file);
            }} />
          </label>
          <button ref={picker} type="button" className="pill strong" aria-expanded={choosing} aria-controls="models"
            onClick={() => setChoosing(!choosing)}>{model.name}</button>
          <EffortPicker model={model} effort={settings.effort} onPick={(effort) => change({ effort })} />
          <button type="button" className="pill choice" aria-pressed={settings.web && state.search} disabled={!state.search}
            onClick={() => change({ web: !settings.web })}>Web search</button>
          {settings.web && state.search && (
            <select aria-label="Number of web results" value={settings.results} onChange={(e) => change({ results: Number(e.target.value) })}>
              {[10, 25, 50].map((n) => <option key={n} value={n}>{n} results</option>)}
            </select>
          )}
        </div>
        {notes.length > 0 && <div className="composer-notes">{notes.map((n) => <span key={String(n)}>{n}</span>)}</div>}
      </div>
      {starters && (
        <div className="starters">
          {starters.map((s) => (
            <button key={s.name} type="button" onClick={() => {
              setDraft(s.text);
              box.current?.focus();
            }}>{s.name}</button>
          ))}
        </div>
      )}
    </div>
  );
}
