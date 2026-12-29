import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { Puffgpt } from "../app-context";
import type { ChatView, FileView, State } from "../api";
import { CHAT, device, FakeServer, FILE, refuse, STATE } from "../test/fake";
import { Composer } from "./Composer";

function show({ state = {}, chat = CHAT, files = [] }: { state?: Partial<State>; chat?: ChatView | null; files?: FileView[] } = {}) {
  const server = new FakeServer(state)
    .on("POST /api/chats/:id/messages", { turn_id: "t1" })
    .on("PATCH /api/chats/:id", (a: any) => ({ ...CHAT, ...a.body }));
  const onSent = vi.fn();
  const view = (s = state) => (
    <Puffgpt.Provider value={{ state: { ...STATE, ...s }, refresh: async () => {}, go: () => {}, signedOut: () => {} }}>
      <Composer chat={chat} files={files} onSent={onSent} />
    </Puffgpt.Provider>
  );
  const page = render(view());
  return { server, onSent, box: () => screen.getByLabelText<HTMLTextAreaElement>("Message"), again: (s: Partial<State>) => page.rerender(view(s)), ...page };
}
const file = (name: string, size = 20) => new File([new Uint8Array(size)], name);

it("keeps the draft when sending fails", async () => {
  const { server, box, onSent } = show();
  server.on("POST /api/chats/:id/messages", refuse(503, "Vault is disconnected"));
  await userEvent.type(box(), "Dear Prof Lee");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Vault is disconnected")).toBeInTheDocument();
  expect(box()).toHaveValue("Dear Prof Lee");
  expect(onSent).not.toHaveBeenCalled();
});

it("restores the draft after a reload", async () => {
  const first = show();
  await userEvent.type(first.box(), "Half a thought");
  first.unmount();
  const second = show();
  expect(second.box()).toHaveValue("Half a thought");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(second.onSent).toHaveBeenCalledWith("c1", "t1"));
  expect(second.box()).toHaveValue("");
  second.unmount();
  expect(show().box()).toHaveValue("");
});

it("keeps drafts of different chats and people apart", async () => {
  const first = show();
  await userEvent.type(first.box(), "Mine");
  first.unmount();
  const other = show({ chat: { ...CHAT, id: "c2" } });
  expect(other.box()).toHaveValue("");
  other.unmount();
  expect(show({ state: { person: { id: "ben", name: "Ben" } } }).box()).toHaveValue("");
});

it("offers only low and high for Mistral", async () => {
  const { server } = show();
  expect(screen.queryByText("Uses a separate TAMU allowance")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Claude Opus 5.5" }));
  server.on("PATCH /api/chats/:id", { ...CHAT, model: "mistral-medium-3.5", effort: "low" });
  await userEvent.click(screen.getByRole("button", { name: "Mistral Medium 3.5" }));
  expect(await screen.findByText("Uses a separate TAMU allowance")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Medium" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Low" })).toHaveAttribute("aria-pressed", "true");
  expect(server.sent("PATCH /api/chats/c1")[0].body).toEqual({ model: "mistral-medium-3.5" });
});

it("shows the effort note when a model has one", async () => {
  show();
  expect(screen.getByText("This model may ignore effort")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Claude Opus 5.5" }));
  await userEvent.click(screen.getByRole("button", { name: "Gemini 4 Argon" }));
  await waitFor(() => expect(screen.queryByText("This model may ignore effort")).toBeNull());
});

it("puts a setting back when it could not be saved", async () => {
  const { server } = show();
  server.on("PATCH /api/chats/:id", refuse(503, "Vault is disconnected"));
  await userEvent.click(screen.getByRole("button", { name: "High" }));
  expect(await screen.findByText("Vault is disconnected")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Medium" })).toHaveAttribute("aria-pressed", "true");
});

it("turns web search on, with a number of results", async () => {
  const { server } = show();
  expect(screen.queryByLabelText("Number of web results")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Web search" }));
  await userEvent.selectOptions(await screen.findByLabelText("Number of web results"), "50");
  expect(server.sent("PATCH /api/chats/c1").map((a) => a.body)).toEqual([{ web: true }, { results: 50 }]);
});

it("says why web search is not there", () => {
  show({ state: { search: false } });
  expect(screen.getByRole("button", { name: "Web search" })).toBeDisabled();
  expect(screen.getByText("Web search needs a LangSearch key in .env on the Mac.")).toBeInTheDocument();
});

it.each([["photo.png", 20, "Choose a PDF, TXT or MD file."], ["long.pdf", 10 * 1024 * 1024, "long.pdf is too large. Choose a file under 10 MB."]])(
  "refuses a wrong or large file before upload: %s", async (name, size, words) => {
    const { server } = show();
    await userEvent.upload(screen.getByLabelText("Add a file"), file(name, size), { applyAccept: false });
    expect(await screen.findByText(words)).toBeInTheDocument();
    expect(server.sent("POST /api/files")).toHaveLength(0);
  });

it("uploads a file, waits until it is read, and sends it along", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const { server, box, onSent } = show();
  server.on("POST /api/files", { ...FILE, status: "reading" }).on("GET /api/files/:id", { ...FILE, note: "Read as plain text" });
  await userEvent.upload(screen.getByLabelText("Add a file"), file("plan.pdf"));
  expect(await screen.findByText("Reading")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(1500);
  expect(await screen.findByText("Read as plain text")).toBeInTheDocument();
  const form = server.sent("POST /api/files")[0].body as FormData;
  expect([form.get("chat_id"), (form.get("file") as File).name]).toEqual(["c1", "plan.pdf"]);
  await userEvent.type(box(), "Check this");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(onSent).toHaveBeenCalled());
  expect(server.sent("POST /api/chats/c1/messages")[0].body).toEqual({ text: "Check this", file_ids: ["f1"] });
  expect(screen.queryByText("plan.pdf")).toBeNull();
});

it("waits for a file that is still on its way before it sends", async () => {
  const { server, box, onSent } = show();
  let arrive = (_: unknown) => {};
  server.on("POST /api/files", () => new Promise((done) => (arrive = done)));
  await userEvent.upload(screen.getByLabelText("Add a file"), file("plan.pdf"));
  expect(await screen.findByText("Adding")).toBeInTheDocument();
  await userEvent.type(box(), "Check this{Enter}");
  expect(server.sent("POST /api/chats/c1/messages")).toHaveLength(0);
  arrive(FILE);
  await waitFor(() => expect(onSent).toHaveBeenCalled());
  expect(server.sent("POST /api/chats/c1/messages")[0].body.file_ids).toEqual(["f1"]);
  expect(screen.queryByText("plan.pdf")).toBeNull();
});

it("does not send without a file that could not be added", async () => {
  const { server, box, onSent } = show();
  let arrive = (_: unknown) => {};
  server.on("POST /api/files", () => new Promise((done) => (arrive = done)));
  await userEvent.upload(screen.getByLabelText("Add a file"), file("plan.pdf"));
  await userEvent.type(box(), "Check this{Enter}");
  arrive(refuse(422, "plan.pdf is damaged."));
  expect(await screen.findByText("plan.pdf is damaged.")).toBeInTheDocument();
  expect(onSent).not.toHaveBeenCalled();
  expect(box()).toHaveValue("Check this");
  expect(box()).not.toHaveAttribute("readonly");
  expect(screen.queryByText("Adding")).toBeNull();
});

it("shows files that were added earlier, and removes one", async () => {
  const { server } = show({ files: [{ ...FILE, status: "failed", note: "plan.pdf needs a password." }] });
  expect(screen.getByText("plan.pdf needs a password.")).toBeInTheDocument();
  server.on("DELETE /api/files/:id", {});
  await userEvent.click(screen.getByRole("button", { name: "Remove plan.pdf" }));
  await waitFor(() => expect(screen.queryByText("plan.pdf")).toBeNull());
});

it("makes the chat with the first message, with the chosen settings and project", async () => {
  const server = new FakeServer()
    .on("POST /api/chats", { ...CHAT, id: "new1" })
    .on("PATCH /api/chats/:id", (a: any) => ({ ...CHAT, id: "new1", ...a.body }))
    .on("POST /api/chats/:id/messages", refuse(503, "Vault is disconnected"));
  const onSent = vi.fn();
  render(
    <Puffgpt.Provider value={{ state: STATE, refresh: async () => {}, go: () => {}, signedOut: () => {} }}>
      <Composer chat={null} projectId="p1" files={[]} onSent={onSent} />
    </Puffgpt.Provider>);
  await userEvent.click(screen.getByRole("button", { name: "High" }));
  expect(server.asked).toEqual([]);
  await userEvent.type(screen.getByLabelText("Message"), "Hello{Enter}");
  await screen.findByText("Vault is disconnected");
  server.on("POST /api/chats/:id/messages", { turn_id: "t1" });
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(onSent).toHaveBeenCalledWith("new1", "t1"));
  expect(server.sent("POST /api/chats").map((a) => a.body)).toEqual([{ project_id: "p1" }]); // made once, though sending took two tries
  expect(server.sent("PATCH /api/chats/new1")[0].body).toEqual({ model: "opus-5.5", effort: "high", web: false, results: 10 });
});

it("sends with Enter and adds a line with Shift+Enter; on touch screens Enter adds a line", async () => {
  const first = show();
  await userEvent.type(first.box(), "One{Shift>}{Enter}{/Shift}two");
  expect(first.box()).toHaveValue("One\ntwo");
  await userEvent.type(first.box(), "{Enter}");
  await waitFor(() => expect(first.onSent).toHaveBeenCalledTimes(1));
  expect(first.server.sent("POST /api/chats/c1/messages")[0].body.text).toBe("One\ntwo");
  first.unmount();
  device.touch = true;
  const second = show();
  await userEvent.type(second.box(), "One{Enter}two");
  expect(second.box()).toHaveValue("One\ntwo");
  expect(second.onSent).not.toHaveBeenCalled();
});

it("does not send nothing, or the same message twice", async () => {
  const { server, box, onSent } = show();
  await userEvent.type(box(), "  {Enter}");
  expect(server.sent("POST /api/chats/c1/messages")).toHaveLength(0);
  let answer = (_: unknown) => {};
  server.on("POST /api/chats/:id/messages", () => new Promise((done) => (answer = done)));
  await userEvent.type(box(), "Hi{Enter}{Enter}");
  answer({ turn_id: "t1" });
  await waitFor(() => expect(onSent).toHaveBeenCalledTimes(1));
  expect(server.sent("POST /api/chats/c1/messages")).toHaveLength(1);
});
