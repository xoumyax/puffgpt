/** Everything the page asks of the server. */

export type Effort = "low" | "medium" | "high";
export type Settings = { model: string; effort: Effort; web: boolean; results: number };
export type Model = { slug: string; name: string; maker: string; efforts: Effort[]; effort_note: string | null };
export type Credit = {
  left: number;
  total: number;
  active: number | null;
  ready_at: number | null;
  keys: { number: number; state: "ready" | "cooling" | "spent" | "rejected"; spent: number; until: number | null }[];
};
export type ChatView = Settings & { id: string; title: string; project_id: string | null; updated: number; running: boolean };
export type State = {
  person: { id: string; name: string };
  vault: boolean;
  search: boolean;
  models: Model[];
  projects: { id: string; name: string }[];
  chats: ChatView[];
  credit: Credit | null;
  last: Settings | null;
};
export type FileView = {
  id: string; name: string; kind: string; bytes: number; tokens: number; status: "reading" | "ready" | "failed"; note: string;
  searched: boolean; // only the parts that fit the question were used
};
export type Source = { n: number; title: string; url: string; site: string };
export type Status = "done" | "streaming" | "stopped" | "cut_off" | "length" | "waiting" | "failed";
export type MessageView = {
  id: string; role: "user" | "assistant"; text: string; status: Status; note: string; model: string | null; effort: Effort | null;
  key_number: number | null; cost: number; ready_at: number | null; created: number; sources: Source[]; files: FileView[];
};
export type OpenChat = { chat: ChatView; turn_id: string | null; files: FileView[]; messages: MessageView[] };
export type Fact = { id: string; text: string; automatic: boolean };
export type Project = {
  id: string; name: string; instructions: string; notes: string; files: FileView[]; memories: Fact[]; chats: ChatView[];
  counts: { chats: number; files: number };
};
export type Profile = { name: string; instructions: string; notes: string; facts: Fact[] };

export type Event =
  | { type: "start"; message_id: string; text: string }
  | { type: "thinking" }
  | { type: "text"; text: string }
  | { type: "search"; query: string }
  | { type: "sources"; items: Source[] }
  | { type: "notice"; text: string }
  | { type: "reading"; name: string }
  | { type: "title"; title: string }
  | { type: "end"; status: Status; message_id: string; note?: string; ready_at?: number }
  // From this page, not from the server:
  | { type: "lost" } // the connection broke, and is being tried again
  | { type: "back" }
  | { type: "gone" }; // the server no longer has this reply in progress

const NO_CONNECTION = "No connection to Puffgpt.";
const HEADERS = { "ngrok-skip-browser-warning": "1" };

export class Problem extends Error {
  constructor(readonly status: number, message: string, readonly open = false) {
    super(message);
  }
}

/** When Puffgpt is off, ngrok answers in its place, with a web page. */
const isOurs = (answer: Response) => /json|event-stream/.test(answer.headers.get("content-type") ?? "");

async function ask<T>(method: string, path: string, body?: object): Promise<T> {
  const form = body instanceof FormData;
  let answer: Response;
  try {
    answer = await fetch(path, {
      method,
      headers: body && !form ? { ...HEADERS, "content-type": "application/json" } : HEADERS,
      body: form ? body : body && JSON.stringify(body),
      keepalive: method === "PATCH", // so that the last words are saved even when the page is closed
    });
  } catch {
    throw new Problem(0, NO_CONNECTION);
  }
  if (!isOurs(answer)) throw new Problem(0, NO_CONNECTION);
  const found = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Problem(answer.status, found.error ?? "Something went wrong. Try again.", found.open);
  return found as T;
}

type Started = { turn_id: string };

export const api = {
  signUp: (name: string, password: string, code: string) => ask("POST", "/api/signup", { name, password, code }),
  logIn: (name: string, password: string) => ask("POST", "/api/login", { name, password }),
  logOut: () => ask("POST", "/api/logout"),
  logOutEverywhere: () => ask("POST", "/api/logout-everywhere"),
  state: () => ask<State>("GET", "/api/state"),

  newChat: (project_id: string | null) => ask<ChatView>("POST", "/api/chats", { project_id }),
  chat: (id: string) => ask<OpenChat>("GET", `/api/chats/${id}`),
  changeChat: (id: string, change: Partial<Settings & { title: string; project_id: string }>) =>
    ask<ChatView>("PATCH", `/api/chats/${id}`, change),
  deleteChat: (id: string) => ask("DELETE", `/api/chats/${id}`),
  send: (id: string, text: string, file_ids: string[]) => ask<Started>("POST", `/api/chats/${id}/messages`, { text, file_ids }),
  readWhole: (id: string, file_id: string, question: string) => ask<Started>("POST", `/api/chats/${id}/read-whole`, { file_id, question }),
  again: (message: string) => ask<Started>("POST", `/api/messages/${message}/again`),
  goOn: (message: string) => ask<Started>("POST", `/api/messages/${message}/continue`),
  stop: (turn: string) => ask("POST", `/api/turns/${turn}/stop`),

  upload: (file: File, place: { chat_id: string } | { project_id: string }) => {
    const form = new FormData();
    for (const [name, value] of Object.entries(place)) form.append(name, value);
    form.append("file", file);
    return ask<FileView>("POST", "/api/files", form);
  },
  file: (id: string) => ask<FileView>("GET", `/api/files/${id}`),
  deleteFile: (id: string) => ask("DELETE", `/api/files/${id}`),
  wholeCost: (id: string, model: string) => ask<{ cost: number; parts: number }>("GET", `/api/files/${id}/whole-cost?model=${model}`),

  newProject: (name: string) => ask<{ id: string }>("POST", "/api/projects", { name }),
  project: (id: string) => ask<Project>("GET", `/api/projects/${id}`),
  changeProject: (id: string, change: Partial<Pick<Project, "name" | "instructions" | "notes">>) => ask("PATCH", `/api/projects/${id}`, change),
  deleteProject: (id: string) => ask("DELETE", `/api/projects/${id}`),

  profile: () => ask<Profile>("GET", "/api/profile"),
  changeProfile: (change: Partial<Pick<Profile, "instructions" | "notes">>) => ask("PATCH", "/api/profile", change),
  addMemory: (project_id: string | null, text: string) => ask<{ id: string }>("POST", "/api/memories", { project_id, text }),
  changeMemory: (id: string, text: string) => ask("PATCH", `/api/memories/${id}`, { text }),
  forget: (id: string) => ask("DELETE", `/api/memories/${id}`),
  share: (id: string) => ask("POST", `/api/memories/${id}/share`),
};

const QUIET = 40_000; // the server says something at least every 15 seconds
const LONGEST_WAIT = 10_000;

/** Reads a reply as it is written, and connects again by itself. Returns a function that stops reading. */
export function follow(turnId: string, after: number, onEvent: (event: Event) => void): () => void {
  let stopped = false, lost = false, last = after, wait = 1000;
  let timer: ReturnType<typeof setTimeout>, control: AbortController;

  const finish = (event: Event) => {
    stopped = true;
    onEvent(event);
  };

  const connect = async () => {
    control = new AbortController();
    let quiet = setTimeout(() => control.abort(), QUIET);
    try {
      const answer = await fetch(`/api/turns/${turnId}/events?after=${last}`, { headers: HEADERS, signal: control.signal });
      if (stopped) return;
      if (isOurs(answer) && [401, 404].includes(answer.status)) return finish({ type: "gone" });
      if (!answer.ok || !answer.body) throw new Error("no stream");
      if (lost) onEvent({ type: "back" });
      lost = false;
      wait = 1000;
      const reader = answer.body.getReader(), decoder = new TextDecoder();
      let rest = "";
      for (;;) {
        const { done, value } = await Promise.race([reader.read(), aborted(control.signal)]);
        if (stopped) return;
        if (done) throw new Error("ended early");
        clearTimeout(quiet);
        quiet = setTimeout(() => control.abort(), QUIET);
        const parts = (rest + decoder.decode(value, { stream: true })).split("\n\n");
        rest = parts.pop()!;
        for (const part of parts) {
          const found = /^id: (\d+)\ndata: (.*)$/s.exec(part);
          if (!found) continue; // a sign of life
          last = Number(found[1]);
          const event = JSON.parse(found[2]) as Event;
          if (event.type === "end") return finish(event);
          onEvent(event);
          if (stopped) return;
        }
      }
    } catch {
      if (stopped) return;
      if (!lost) onEvent({ type: "lost" });
      lost = true;
      timer = setTimeout(connect, wait);
      wait = Math.min(wait * 2, LONGEST_WAIT);
    } finally {
      clearTimeout(quiet);
      if (stopped) control.abort();
    }
  };
  void connect();
  return () => {
    stopped = true;
    clearTimeout(timer);
    control.abort();
  };
}

const aborted = (signal: AbortSignal) =>
  new Promise<never>((_, fail) => signal.addEventListener("abort", () => fail(new Error("aborted")), { once: true }));
