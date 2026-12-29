import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import type { Project } from "../api";
import { App } from "../App";
import { CHAT, FakeServer, FILE, refuse, STATE } from "../test/fake";

const PROJECT: Project = {
  id: "p1", name: "Grant proposal", instructions: "Be brief", notes: "", files: [FILE], chats: [{ ...CHAT, id: "c9", title: "Aims page", project_id: "p1" }],
  memories: [{ id: "m1", text: "Due 1 March", automatic: true }, { id: "m2", text: "Budget is small", automatic: false }], counts: { chats: 4, files: 3 },
};
let server: FakeServer;

beforeEach(() => {
  history.replaceState(null, "", "/project/p1");
  server = new FakeServer().on("GET /api/projects/:id", PROJECT).on("PATCH /api/projects/:id", {});
});
const open = async () => {
  render(<App />);
  return screen.findByLabelText<HTMLTextAreaElement>("Instructions");
};
const patches = () => server.sent("PATCH /api/projects/p1").map((a) => a.body);

it("saves instructions and notes 800 ms after typing stops, and on leaving the page", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const instructions = await open();
  expect(instructions).toHaveValue("Be brief");
  fireEvent.change(instructions, { target: { value: "Be very" } });
  await vi.advanceTimersByTimeAsync(700);
  fireEvent.change(instructions, { target: { value: "Be very brief" } });
  await vi.advanceTimersByTimeAsync(700);
  expect(patches()).toEqual([]);
  await vi.advanceTimersByTimeAsync(150);
  expect(patches()).toEqual([{ instructions: "Be very brief" }]);
  expect(await screen.findByText("Saved")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Notes"), { target: { value: "Call Ana" } });
  fireEvent.click(screen.getByRole("link", { name: "New chat" }));
  await screen.findByRole("heading", { name: "What are you working on?" });
  expect(patches()).toEqual([{ instructions: "Be very brief" }, { notes: "Call Ana" }]);
  await vi.advanceTimersByTimeAsync(2000);
  expect(patches()).toHaveLength(2);
});

it("saves when the browser is closed or put away", async () => {
  fireEvent.change(await open(), { target: { value: "Quick" } });
  fireEvent(window, new Event("pagehide"));
  expect(patches()).toEqual([{ instructions: "Quick" }]);
});

it("shows Saved, or keeps the text and says it was not saved", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const instructions = await open();
  server.on("PATCH /api/projects/:id", refuse(503, "Vault is disconnected"));
  fireEvent.change(instructions, { target: { value: "Keep me" } });
  await vi.advanceTimersByTimeAsync(900);
  expect(await screen.findByText("Not saved yet: Vault is disconnected")).toBeInTheDocument();
  expect(instructions).toHaveValue("Keep me");
  server.on("PATCH /api/projects/:id", {});
  await vi.advanceTimersByTimeAsync(5000); // tried again without another key press
  expect(await screen.findByText("Saved")).toBeInTheDocument();
  expect(patches().at(-1)).toEqual({ instructions: "Keep me" });
});

it("edits, forgets and shares a memory", async () => {
  await open();
  const row = (text: string) => screen.getByText(text).closest("li")!;
  server.on("PATCH /api/memories/:id", {}).on("DELETE /api/memories/:id", {})
    .on("POST /api/memories/:id/share", refuse(422, "You can keep 20 facts. Forget one first."));
  await userEvent.click(within(row("Due 1 March")).getByRole("button", { name: "Edit: Due 1 March" }));
  const box = screen.getByLabelText("Edit memory");
  await userEvent.clear(box);
  await userEvent.type(box, "Due 2 March{Enter}");
  expect(await screen.findByText("Due 2 March")).toBeInTheDocument();
  expect(server.sent("PATCH /api/memories/m1")[0].body).toEqual({ text: "Due 2 March" });
  await userEvent.click(within(row("Budget is small")).getByRole("button", { name: "Share with all chats: Budget is small" }));
  expect(await screen.findByText("You can keep 20 facts. Forget one first.")).toBeInTheDocument();
  server.on("POST /api/memories/:id/share", {});
  await userEvent.click(within(row("Budget is small")).getByRole("button", { name: /Share with all chats/ }));
  expect(await screen.findByText("Shared")).toBeInTheDocument();
  await userEvent.click(within(row("Due 2 March")).getByRole("button", { name: "Forget: Due 2 March" }));
  await waitFor(() => expect(screen.queryByText("Due 2 March")).toBeNull());
  expect(server.sent("DELETE /api/memories/m1")).toHaveLength(1);
});

it("adds a memory", async () => {
  await open();
  server.on("POST /api/memories", { id: "m3" });
  await userEvent.type(screen.getByLabelText("Something to remember"), "Uses American spelling{Enter}");
  expect(await screen.findByText("Uses American spelling")).toBeInTheDocument();
  expect(server.sent("POST /api/memories")[0].body).toEqual({ project_id: "p1", text: "Uses American spelling" });
  expect(screen.getByLabelText("Something to remember")).toHaveValue("");
});

it("asks before deleting a project with its counts", async () => {
  await open();
  server.on("DELETE /api/projects/:id", {});
  await userEvent.click(screen.getByRole("button", { name: "Options" }));
  await userEvent.click(screen.getByRole("button", { name: "Delete project" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent(/Delete Grant proposal\?\s*This also deletes 4 chats and 3 files\./);
  await userEvent.click(within(dialog).getByRole("button", { name: "Keep it" }));
  expect(server.sent("DELETE /api/projects/p1")).toHaveLength(0);
  await userEvent.click(screen.getByRole("button", { name: "Options" }));
  await userEvent.click(screen.getByRole("button", { name: "Delete project" }));
  await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));
  expect(await screen.findByRole("heading", { name: "What are you working on?" })).toBeInTheDocument();
  expect(server.sent("DELETE /api/projects/p1")).toHaveLength(1);
});

it.each([[1, 1, "This also deletes 1 chat and 1 file."], [0, 2, "This also deletes 2 files."], [3, 0, "This also deletes 3 chats."]])(
  "counts %i chats and %i files", async (chats, files, words) => {
    server.on("GET /api/projects/:id", { ...PROJECT, counts: { chats, files } });
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Options" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete project" }));
    expect(await screen.findByRole("dialog")).toHaveTextContent(words);
  });

it("counts files that were added after the page was opened", async () => {
  await open();
  server.on("POST /api/files", { ...FILE, id: "f2", name: "call.pdf" }).on("GET /api/projects/:id", { ...PROJECT, counts: { chats: 4, files: 4 } });
  await userEvent.upload(within(screen.getByRole("main")).getByLabelText("Add a file"), new File(["x"], "call.pdf"));
  await screen.findByText("call.pdf");
  await waitFor(() => expect(server.sent("GET /api/projects/p1")).toHaveLength(2));
  await userEvent.click(screen.getByRole("button", { name: "Options" }));
  await userEvent.click(screen.getByRole("button", { name: "Delete project" }));
  expect(await screen.findByRole("dialog")).toHaveTextContent("4 chats and 4 files");
});

it("does not go on trying to save what the server will never take", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  server.on("PATCH /api/projects/:id", refuse(404, "Not found."));
  fireEvent.change(await open(), { target: { value: "Too late" } });
  await vi.advanceTimersByTimeAsync(900);
  expect(await screen.findByText("Not saved: Not found.")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(patches()).toHaveLength(1);
});

it("renames a project", async () => {
  await open();
  await userEvent.click(screen.getByRole("button", { name: "Options" }));
  await userEvent.click(screen.getByRole("button", { name: "Rename project" }));
  const name = await screen.findByLabelText("New name");
  expect(name).toHaveValue("Grant proposal");
  await userEvent.clear(name);
  server.on("GET /api/projects/:id", { ...PROJECT, name: "River grant" });
  await userEvent.type(name, "River grant{Enter}");
  expect(await screen.findByRole("heading", { name: "River grant" })).toBeInTheDocument();
  expect(patches()).toEqual([{ name: "River grant" }]);
});

it("makes a project and opens it", async () => {
  history.replaceState(null, "", "/");
  server.on("POST /api/projects", { id: "p1" });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "New project" }));
  await userEvent.type(await screen.findByLabelText("Name of the project"), "Grant proposal{Enter}");
  expect(await screen.findByRole("heading", { name: "Grant proposal" })).toBeInTheDocument();
  expect(server.sent("POST /api/projects")[0].body).toEqual({ name: "Grant proposal" });
  expect(location.pathname).toBe("/project/p1");
});

it("starts a new chat inside the project", async () => {
  await open();
  await userEvent.click(screen.getByRole("link", { name: "New chat in this project" }));
  expect(await screen.findByText("This chat will be part of Grant proposal.")).toBeInTheDocument();
  server.on("POST /api/chats", { ...CHAT, id: "new1", project_id: "p1" }).on("POST /api/chats/:id/messages", { turn_id: "t1" })
    .on("GET /api/chats/:id", { chat: { ...CHAT, id: "new1", project_id: "p1" }, turn_id: null, files: [], messages: [] });
  await userEvent.type(screen.getByLabelText("Message"), "Hello{Enter}");
  await waitFor(() => expect(location.pathname).toBe("/chat/new1"));
  expect(server.sent("POST /api/chats")[0].body).toEqual({ project_id: "p1" });
});

it("lists the project's chats and files, and adds and removes a file", async () => {
  await open();
  const main = within(screen.getByRole("main"));
  expect(main.getByRole("link", { name: "Aims page" })).toHaveAttribute("href", "/chat/c9");
  server.on("POST /api/files", { ...FILE, id: "f2", name: "call.pdf" }).on("DELETE /api/files/:id", {});
  await userEvent.upload(main.getByLabelText("Add a file"), new File(["x"], "call.pdf"));
  expect(await main.findByText("call.pdf")).toBeInTheDocument();
  expect((server.sent("POST /api/files")[0].body as FormData).get("project_id")).toBe("p1");
  await userEvent.upload(main.getByLabelText("Add a file"), new File(["x"], "a.png"), { applyAccept: false });
  expect(await main.findByText("Choose a PDF, TXT or MD file.")).toBeInTheDocument();
  await userEvent.click(main.getByRole("button", { name: "Remove plan.pdf" }));
  await waitFor(() => expect(main.queryByText("plan.pdf")).toBeNull());
});

it("says when the project is not there", async () => {
  server.on("GET /api/projects/:id", refuse(404, "Not found."));
  render(<App />);
  expect(await screen.findByText("This project does not exist, or was deleted.")).toBeInTheDocument();
});

// Chats

const openChat = async (chat = CHAT) => {
  history.replaceState(null, "", "/chat/c1");
  server.on("GET /api/state", { ...STATE, chats: [chat] }).on("GET /api/chats/:id", { chat, turn_id: null, files: [], messages: [] });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Options" }));
};

it("renames and deletes a chat", async () => {
  await openChat();
  server.on("PATCH /api/chats/:id", () => {
    server.on("GET /api/state", { ...STATE, chats: [{ ...CHAT, title: "Better name" }] });
    return CHAT;
  }).on("DELETE /api/chats/:id", {});
  await userEvent.click(screen.getByRole("button", { name: "Rename chat" }));
  await userEvent.clear(await screen.findByLabelText("New name"));
  await userEvent.type(screen.getByLabelText("New name"), "Better name{Enter}");
  expect(await screen.findByRole("link", { name: "Better name" })).toBeInTheDocument();
  expect(server.sent("PATCH /api/chats/c1")[0].body).toEqual({ title: "Better name" });
  await userEvent.click(screen.getByRole("button", { name: "Options" }));
  await userEvent.click(screen.getByRole("button", { name: "Delete chat" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("Delete Better name?");
  await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
  expect(await screen.findByRole("heading", { name: "What are you working on?" })).toBeInTheDocument();
  expect(server.sent("DELETE /api/chats/c1")).toHaveLength(1);
});

it("offers Move to project only for a chat without one", async () => {
  await openChat({ ...CHAT, project_id: "p1" });
  expect(screen.queryByRole("button", { name: "Move to project" })).toBeNull();
  expect(within(screen.getByRole("banner")).getByRole("link", { name: "Grant proposal" })).toHaveAttribute("href", "/project/p1");
});

it("moves a chat to a project", async () => {
  await openChat();
  server.on("PATCH /api/chats/:id", { ...CHAT, project_id: "p1" });
  await userEvent.click(screen.getByRole("button", { name: "Move to project" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("It cannot be moved again.");
  await userEvent.click(within(dialog).getByRole("button", { name: "Grant proposal" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(server.sent("PATCH /api/chats/c1")[0].body).toEqual({ project_id: "p1" });
});

it("closes the options with Escape or a click elsewhere", async () => {
  await openChat();
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("button", { name: "Rename chat" })).toBeNull();
  expect(screen.getByRole("button", { name: "Options" })).toHaveFocus();
  await userEvent.click(screen.getByRole("button", { name: "Options" }));
  act(() => screen.getByRole("main").dispatchEvent(new MouseEvent("pointerdown", { bubbles: true })));
  expect(screen.queryByRole("button", { name: "Rename chat" })).toBeNull();
});
