import { vi } from "vitest";
import type { ChatView, Credit, Event, FileView, MessageView, State } from "../api";

/** What the browser says about the device. */
export const device = {
  dark: false,
  touch: false,
  listeners: new Set<() => void>(),
  media(query: string) {
    const matches = () => (query.includes("dark") ? device.dark : query.includes("coarse") ? device.touch : false);
    return {
      get matches() {
        return matches();
      },
      media: query,
      addEventListener: (_: string, f: () => void) => device.listeners.add(f),
      removeEventListener: (_: string, f: () => void) => device.listeners.delete(f),
    };
  },
  goDark(dark: boolean) {
    device.dark = dark;
    device.listeners.forEach((f) => f());
  },
};

type Asked = { method: string; path: string; body: any };
type Handler = (asked: Asked, id: string) => unknown;

export class Answer {
  constructor(readonly status: number, readonly body: unknown) {}
}
export const refuse = (status: number, error: string, more = {}) => new Answer(status, { error, ...more });

/** A server that answers the page's requests from a table of routes. */
export class FakeServer {
  asked: Asked[] = [];
  down = false;
  private table = new Map<string, Handler>();

  constructor(state: Partial<State> | null = {}) {
    this.on("GET /api/state", state ? { ...STATE, ...state } : refuse(401, "Log in first.", { open: true }));
    vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
      if (this.down) throw new TypeError("Failed to fetch");
      const method = init.method ?? "GET";
      const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
      const asked = { method, path, body };
      this.asked.push(asked);
      const [address] = path.split("?");
      for (const [route, handler] of this.table) {
        const [m, pattern] = route.split(" ");
        const match = m === method && new RegExp(`^${pattern.replace(":id", "([^/]+)")}$`).exec(address);
        if (match) {
          const answer = await handler(asked, match[1]);
          if (answer instanceof Response) return answer;
          const { status, body } = answer instanceof Answer ? answer : new Answer(200, answer);
          return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
        }
      }
      throw new Error(`The test has no answer for ${method} ${path}`);
    });
  }

  on(route: string, answer: Handler | unknown) {
    this.table.delete(route);
    this.table.set(route, typeof answer === "function" ? (answer as Handler) : () => answer);
    return this;
  }

  sent(route: string) {
    const [method, path] = route.split(" ");
    return this.asked.filter((a) => a.method === method && a.path.split("?")[0] === path);
  }
}

/** The stream of one reply, fed by the test. */
export class Stream {
  private feed!: ReadableStreamDefaultController<Uint8Array>;
  private n: number;
  private body: ReadableStream<Uint8Array>;
  constructor(after = 0) {
    this.n = after;
    this.body = new ReadableStream({ start: (c) => void (this.feed = c) });
  }
  get answer() {
    return new Response(this.body, { status: 200, headers: { "content-type": "text/event-stream" } });
  }
  raw(text: string) {
    this.feed.enqueue(new TextEncoder().encode(text));
  }
  send(...events: Event[]) {
    for (const event of events) this.raw(`id: ${++this.n}\ndata: ${JSON.stringify(event)}\n\n`);
  }
  close() {
    this.feed.close();
  }
  drop() {
    this.feed.error(new TypeError("network error"));
  }
}

const all = ["low", "medium", "high"] as const;
export const CREDIT: Credit = {
  left: 56.6, total: 60, active: 10, ready_at: null,
  keys: [10, 9, 8, 7, 4, 1].map((number, i) => ({ number, state: "ready", spent: i ? 0 : 3.4, until: null })),
};
export const CHAT: ChatView = {
  id: "c1", title: "Opening paragraph", project_id: null, model: "opus-5.5", effort: "medium", web: false, results: 10, updated: 100, running: false,
};
export const FILE: FileView = { id: "f1", name: "plan.pdf", kind: "pdf", bytes: 2000, tokens: 900, status: "ready", note: "", searched: false };
export const said = (role: "user" | "assistant", text: string, more: Partial<MessageView> = {}): MessageView => ({
  id: `m-${text.slice(0, 12)}`, role, text, status: "done", note: "", model: "opus-5.5", effort: "medium", key_number: 10, cost: 0.01,
  ready_at: null, created: 100, sources: [], files: [], ...more,
});
export const STATE: State = {
  person: { id: "ann", name: "Ann" }, vault: true, search: true, projects: [{ id: "p1", name: "Grant proposal" }], chats: [CHAT],
  models: [
    { slug: "opus-5.5", name: "Claude Opus 5.5", maker: "Claude", efforts: [...all], effort_note: "This model may ignore effort" },
    { slug: "gemini-4-argon", name: "Gemini 4 Argon", maker: "Gemini 4", efforts: [...all], effort_note: null },
    { slug: "mistral-medium-3.5", name: "Mistral Medium 3.5", maker: "Mistral", efforts: ["low", "high"], effort_note: null },
  ],
  credit: CREDIT, last: { model: "opus-5.5", effort: "medium", web: false, results: 10 },
};
