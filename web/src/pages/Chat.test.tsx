import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import type { Event, MessageView, OpenChat } from "../api";
import { Puffgpt } from "../app-context";
import { Answer, CHAT, FakeServer, FILE, refuse, said, STATE, Stream } from "../test/fake";
import { Chat } from "./Chat";

const ASKED = said("user", "Write to Prof Lee", { id: "u1" });
const writing = (text = ""): MessageView => said("assistant", text, { id: "a1", status: "streaming" });
const start = (text = ""): Event => ({ type: "start", message_id: "a1", text });
const text = (text: string): Event => ({ type: "text", text });
const end = (more = {}): Event => ({ type: "end", status: "done", message_id: "a1", ...more });

function show(open: Partial<OpenChat> | Answer, ...streams: Stream[]) {
  const server = new FakeServer()
    .on("GET /api/chats/:id", open instanceof Answer ? open : { chat: CHAT, turn_id: null, files: [], messages: [], ...open })
    .on("GET /api/turns/:id/events", () => streams.shift()?.answer ?? refuse(500, "no more"));
  const refresh = vi.fn(async () => {});
  const page = render(
    <Puffgpt.Provider value={{ state: STATE, refresh, go: () => {}, signedOut: () => {} }}><Chat id="c1" /></Puffgpt.Provider>);
  return { server, refresh, ...page };
}

it("shows Thinking until the first word, with Stop", async () => {
  const stream = new Stream();
  const { server, refresh } = show({ turn_id: "t1", messages: [ASKED, writing()] }, stream);
  server.on("POST /api/turns/:id/stop", {});
  stream.send(start(), { type: "thinking" });
  expect(await screen.findByText("Thinking")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(server.sent("POST /api/turns/t1/stop")).toHaveLength(1);
  stream.send(text("Dear"));
  expect(await screen.findByText("Dear")).toBeInTheDocument();
  expect(screen.queryByText("Thinking")).toBeNull();
  server.on("GET /api/chats/:id", { chat: CHAT, turn_id: null, files: [], messages: [ASKED, said("assistant", "Dear", { id: "a1", status: "stopped" })] });
  stream.send(end({ status: "stopped" }));
  expect(await screen.findByRole("button", { name: "Send" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Continue" })).toBeInTheDocument();
  expect(refresh).toHaveBeenCalled(); // credit and titles
});

it("continues without gaps after the connection drops", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const first = new Stream(), second = new Stream(2);
  const { server } = show({ turn_id: "t1", messages: [ASKED, writing()] }, first, second);
  first.send(start(), text("Dear Prof"));
  await screen.findByText("Dear Prof");
  first.drop();
  expect(await screen.findByText(/Connection lost/)).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(1000);
  second.send(text("essor Lee"));
  expect(await screen.findByText("Dear Professor Lee")).toBeInTheDocument();
  expect(screen.queryByText(/Connection lost/)).toBeNull();
  expect(server.asked.filter((a) => a.path.includes("events")).map((a) => a.path.split("after=")[1])).toEqual(["0", "2"]);
});

it("loads the chat again when the reply is no longer in progress", async () => {
  const { server } = show({ turn_id: "t1", messages: [ASKED, writing()] });
  server.on("GET /api/turns/:id/events", () => {
    server.on("GET /api/chats/:id", { chat: CHAT, turn_id: null, files: [], messages: [ASKED, said("assistant", "Saved words", { status: "cut_off" })] });
    return refuse(404, "Not found.");
  });
  expect(await screen.findByText("Saved words")).toBeInTheDocument();
  expect(screen.getByText("The reply was cut off")).toBeInTheDocument();
});

it("goes on from what was already written", async () => {
  const stream = new Stream();
  show({ turn_id: "t1", messages: [ASKED, writing("Dear Prof")] }, stream);
  stream.send(start("Dear Prof"), text("essor"));
  expect(await screen.findByText("Dear Professor")).toBeInTheDocument();
});

it("shows searching, reading and the sources", async () => {
  const stream = new Stream();
  show({ turn_id: "t1", messages: [ASKED, writing()] }, stream);
  stream.send(start(), { type: "reading", name: "plan.pdf" });
  expect(await screen.findByText("Reading plan.pdf")).toBeInTheDocument();
  stream.send({ type: "search", query: "summer fieldwork" });
  expect(await screen.findByText("Searching the web for summer fieldwork")).toBeInTheDocument();
  stream.send({ type: "sources", items: [{ n: 1, title: "Fieldwork", url: "https://example.edu/a", site: "example.edu" }] }, text("It is on. [1]"));
  expect(await screen.findByRole("link", { name: "[1]" })).toHaveAttribute("href", "https://example.edu/a");
  stream.send({ type: "notice", text: "Search is busy." });
  expect(await screen.findByText("Search is busy.")).toBeInTheDocument();
});

it.each([
  ["cut_off", "The reply was cut off", "Continue"],
  ["length", "The reply reached its length limit", "Continue"],
  ["stopped", "Stopped", "Continue"],
  ["waiting", "Not answered yet", "Try again"],
  ["failed", "", "Try again"],
] as const)("status %s", async (status, words, button) => {
  const last = said("assistant", button === "Continue" ? "Dear" : "", { id: "a1", status, note: "TAMU is not answering." });
  const stream = new Stream();
  const { server } = show({ messages: [ASKED, last] }, stream);
  expect(await screen.findByText("TAMU is not answering.")).toBeInTheDocument();
  if (words) expect(screen.getByText(words)).toBeInTheDocument();
  const route = button === "Continue" ? "continue" : "again";
  server.on(`POST /api/messages/:id/${route}`, () => {
    server.on("GET /api/chats/:id", { chat: CHAT, turn_id: "t2", files: [], messages: [ASKED, writing("Dear")] });
    return { turn_id: "t2" };
  });
  await userEvent.click(screen.getByRole("button", { name: button }));
  stream.send(start("Dear"), text(" Lee"));
  expect(await screen.findByText("Dear Lee")).toBeInTheDocument();
  expect(server.sent(`POST /api/messages/a1/${route}`)).toHaveLength(1);
});

it("says when a waiting message can be answered", async () => {
  const at = new Date();
  at.setHours(23, 58, 0, 0);
  show({ messages: [ASKED, said("assistant", "", { status: "waiting", ready_at: at.getTime() / 1000 })] });
  expect(await screen.findByText("Credit is back at 11:58 PM.")).toBeInTheDocument();
});

it("offers Continue only on the last reply", async () => {
  show({ messages: [ASKED, said("assistant", "One", { status: "cut_off" }), said("user", "Go on"), said("assistant", "Two")] });
  await screen.findByText("Two");
  expect(screen.getByText("The reply was cut off")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
});

it("shows file states: reading, ready, read as plain text, searched, failed", async () => {
  const files = [
    { ...FILE, id: "1", name: "a.pdf", status: "reading" as const }, { ...FILE, id: "2", name: "b.pdf" },
    { ...FILE, id: "3", name: "c.pdf", note: "Read as plain text" }, { ...FILE, id: "4", name: "d.pdf", searched: true },
    { ...FILE, id: "5", name: "e.pdf", status: "failed" as const, note: "e.pdf needs a password." }];
  const { server } = show({ messages: [{ ...ASKED, files }, said("assistant", "Read.")] });
  server.on("GET /api/files/:id", files[0]);
  const note = async (name: string) => (await screen.findByText(name)).closest<HTMLElement>(".file")!;
  expect(await note("a.pdf")).toHaveTextContent("Reading");
  expect(await note("b.pdf")).toHaveTextContent("Ready");
  expect(await note("c.pdf")).toHaveTextContent("Read as plain text");
  expect(await note("d.pdf")).toHaveTextContent("Only the parts that fit your question were used");
  expect(await note("e.pdf")).toHaveTextContent("e.pdf needs a password.");
  expect(screen.getAllByRole("button", { name: /Read the whole file/ })).toHaveLength(1);
});

it("asks before Read the whole file, with the cost", async () => {
  const stream = new Stream();
  const { server } = show({ messages: [{ ...ASKED, files: [{ ...FILE, searched: true }] }, said("assistant", "Read.")] }, stream);
  server.on("GET /api/files/:id/whole-cost", { cost: 0.49, parts: 5 });
  await userEvent.click(await screen.findByRole("button", { name: "Read the whole file" }));
  expect(await screen.findByText(/About \$0\.49/)).toBeInTheDocument();
  expect(server.asked.find((a) => a.path.includes("whole-cost"))!.path).toContain("model=opus-5.5");
  expect(screen.getByLabelText("What should the reply cover?")).toHaveValue("Write to Prof Lee");
  expect(server.sent("POST /api/chats/c1/read-whole")).toHaveLength(0);
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByText(/About \$0\.49/)).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Read the whole file" }));
  server.on("POST /api/chats/:id/read-whole", { turn_id: "t1" });
  await userEvent.click(await screen.findByRole("button", { name: "Read it all" }));
  expect(server.sent("POST /api/chats/c1/read-whole")[0].body).toEqual({ file_id: "f1", question: "Write to Prof Lee" });
});

it("does not pull the page down while the owner is reading higher up", async () => {
  const stream = new Stream();
  const page = { height: 2000, y: 1200 };
  Object.defineProperty(document.documentElement, "scrollHeight", { configurable: true, get: () => page.height });
  Object.defineProperty(window, "innerHeight", { configurable: true, value: 800 });
  Object.defineProperty(window, "scrollY", { configurable: true, get: () => page.y });
  const scrolled = vi.fn((_x: number, y: number) => void (page.y = Math.min(y, page.height - 800)));
  window.scrollTo = scrolled as any;
  const { server } = show({ turn_id: "t1", messages: [ASKED, writing()] }, stream);
  stream.send(start(), text("One"));
  await screen.findByText("One");
  await waitFor(() => expect(scrolled).toHaveBeenCalled());
  page.y = 300; // the person scrolls up
  fireEvent.scroll(window);
  scrolled.mockClear();
  page.height = 2600;
  stream.send(text(" two"));
  await screen.findByText("One two");
  expect(scrolled).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Go to the newest" }));
  expect(page.y).toBe(1800);
  scrolled.mockClear();
  stream.send(text(" three"));
  await screen.findByText("One two three");
  await waitFor(() => expect(scrolled).toHaveBeenCalled());
  await new Promise((done) => setTimeout(done, 100));
  server.on("GET /api/chats/:id", { chat: CHAT, turn_id: null, files: [], messages: [ASKED, said("assistant", "One two three", { cost: 0.02 })] });
  scrolled.mockClear();
  stream.send(end()); // the line with the model and the price is added below
  await screen.findByText("$0.02");
  expect(scrolled).toHaveBeenCalled();
});

it("announces the finished reply, not every word", async () => {
  const stream = new Stream();
  const { container } = show({ turn_id: "t1", messages: [ASKED, writing()] }, stream);
  stream.send(start(), text("Dear"));
  await screen.findByText("Dear");
  expect(screen.getByText("Dear").closest("[aria-live], [role=status], [role=alert], [role=log]")).toBeNull();
  stream.send(end());
  await waitFor(() => expect(container.querySelector("[role=status]")).toHaveTextContent("The reply is finished."));
});

it("shows a sent message at once, and keeps the rest of the chat", async () => {
  const stream = new Stream();
  const { server } = show({ messages: [ASKED, said("assistant", "Done.")] }, stream);
  await userEvent.type(await screen.findByLabelText("Message"), "Shorter");
  server.on("POST /api/chats/:id/messages", () => {
    server.on("GET /api/chats/:id", { chat: CHAT, turn_id: "t1", files: [], messages: [ASKED, said("assistant", "Done."), said("user", "Shorter"), writing()] });
    return { turn_id: "t1" };
  });
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  const all = await screen.findAllByRole("article");
  await waitFor(() => expect(screen.getAllByRole("article")).toHaveLength(4));
  expect(within(all[0]).getByText("Write to Prof Lee")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
});

it("says when the chat is not there", async () => {
  show(refuse(404, "Not found."));
  expect(await screen.findByText("This chat does not exist, or was deleted.")).toBeInTheDocument();
});

it("stops following when the page is left", async () => {
  const stream = new Stream();
  const { unmount, server } = show({ turn_id: "t1", messages: [ASKED, writing()] }, stream);
  stream.send(start(), text("Dear"));
  await screen.findByText("Dear");
  unmount();
  const before = server.asked.length;
  stream.send(end());
  await new Promise((done) => setTimeout(done, 50));
  expect(server.asked).toHaveLength(before);
});
