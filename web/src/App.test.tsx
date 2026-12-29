import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { App } from "./App";
import { CHAT, device, FakeServer, refuse, STATE } from "./test/fake";

const theme = () => document.documentElement.dataset.theme;
const box = () => screen.findByLabelText<HTMLTextAreaElement>("Message");

it("shows the login page to a stranger, and the app after logging in", async () => {
  const server = new FakeServer(null).on("POST /api/login", refuse(401, "That name and password do not match."));
  render(<App />);
  await userEvent.type(await screen.findByLabelText("Name"), "Ann");
  await userEvent.type(screen.getByLabelText("Password"), "river stones 2027");
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("That name and password do not match.");
  server.on("POST /api/login", () => (server.on("GET /api/state", STATE), { name: "Ann" }));
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  expect(await screen.findByRole("heading", { name: "What are you working on?" })).toBeInTheDocument();
  expect(server.sent("POST /api/login")[0].body).toEqual({ name: "Ann", password: "river stones 2027" });
});

it("signs up with name, password and code, and says which one is wrong", async () => {
  const server = new FakeServer(null);
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Sign up with a code" }));
  await userEvent.type(screen.getByLabelText("Name"), "Ann");
  await userEvent.type(screen.getByLabelText("Password"), "short");
  await userEvent.type(screen.getByLabelText("Sign-up code"), "AAAAA-AAAAA");
  const go = () => userEvent.click(screen.getByRole("button", { name: "Sign up" }));
  await go();
  expect(screen.getByLabelText("Password")).toHaveAccessibleDescription("Use at least 12 characters.");
  expect(server.sent("POST /api/signup")).toHaveLength(0);
  await userEvent.type(screen.getByLabelText("Password"), " river stones");
  for (const [status, words, field] of [[403, "That sign-up code is wrong, used or expired.", "Sign-up code"], [409, "That name is taken.", "Name"]] as const) {
    server.on("POST /api/signup", refuse(status, words));
    await go();
    await waitFor(() => expect(screen.getByLabelText(field)).toHaveAccessibleDescription(words));
    expect(screen.getByLabelText(field)).toBeInvalid();
    expect(screen.getByLabelText("Password")).toBeValid();
  }
  server.on("POST /api/signup", () => (server.on("GET /api/state", STATE), { name: "Ann" }));
  await go();
  expect(await box()).toBeInTheDocument();
});

it("shows the login page, not the sign-up page, after a new person has logged out", async () => {
  const server = new FakeServer().on("GET /api/state", refuse(401, "Log in first.", { open: true }));
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: /sign up/i }));
  await userEvent.type(screen.getByLabelText("Name"), "Ann");
  await userEvent.type(screen.getByLabelText("Password"), "river stones 2027");
  await userEvent.type(screen.getByLabelText("Sign-up code"), "ABCD");
  server.on("POST /api/signup", () => (server.on("GET /api/state", STATE), { name: "Ann" }));
  await userEvent.click(screen.getByRole("button", { name: "Sign up" }));
  await screen.findByRole("heading", { name: "What are you working on?" });
  server.on("GET /api/state", refuse(401, "Log in first.", { open: true }));
  document.dispatchEvent(new Event("visibilitychange"));
  expect(await screen.findByRole("heading", { name: "Log in" })).toBeInTheDocument();
});

it("does not offer sign-up when it is closed", async () => {
  new FakeServer(null).on("GET /api/state", refuse(401, "Log in first.", { open: false }));
  render(<App />);
  await screen.findByLabelText("Name");
  expect(screen.queryByRole("button", { name: /sign up/i })).toBeNull();
});

it("keeps drafts apart when a different person logs in on the same browser", async () => {
  const server = new FakeServer();
  const first = render(<App />);
  await userEvent.type(await box(), "Private to Ann");
  first.unmount();
  server.on("GET /api/state", { ...STATE, person: { id: "ben", name: "Ben" } });
  const second = render(<App />);
  expect(await box()).toHaveValue("");
  second.unmount();
  server.on("GET /api/state", STATE);
  render(<App />);
  expect(await box()).toHaveValue("Private to Ann");
});

it("goes to the login page when the session has ended, and keeps the draft", async () => {
  const server = new FakeServer().on("POST /api/chats", refuse(401, "Log in first.", { open: false }));
  render(<App />);
  await userEvent.type(await box(), "Not lost{Enter}");
  await userEvent.type(await screen.findByLabelText("Name"), "Ann");
  server.on("POST /api/login", { name: "Ann" });
  await userEvent.type(screen.getByLabelText("Password"), "river stones 2027{Enter}");
  expect(await box()).toHaveValue("Not lost");
});

it("lists chats and projects, and marks the open one", async () => {
  new FakeServer().on("GET /api/chats/:id", { chat: CHAT, turn_id: null, files: [], messages: [] });
  render(<App />);
  const nav = await screen.findByRole("navigation", { name: "Chats and projects" });
  expect(within(nav).getByRole("link", { name: "Grant proposal" })).toHaveAttribute("href", "/project/p1");
  await userEvent.click(within(nav).getByRole("link", { name: "Opening paragraph" }));
  expect(location.pathname).toBe("/chat/c1");
  expect(within(nav).getByRole("link", { name: "Opening paragraph" })).toHaveAttribute("aria-current", "page");
  act(() => history.back());
  await waitFor(() => expect(screen.getByRole("heading", { name: "What are you working on?" })).toBeInTheDocument());
});

it("fills the box from a starter", async () => {
  new FakeServer();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Draft an SOP" }));
  expect(await box()).toHaveValue("Help me draft a statement of purpose for ");
  expect(await box()).toHaveFocus();
});

it("opens the menu on a small screen and closes it with Escape", async () => {
  new FakeServer();
  render(<App />);
  const menu = await screen.findByRole("button", { name: "Menu" });
  await userEvent.click(menu);
  expect(menu).toHaveAttribute("aria-expanded", "true");
  await userEvent.keyboard("{Escape}");
  expect(menu).toHaveAttribute("aria-expanded", "false");
  expect(menu).toHaveFocus();
});

it("follows the system theme until one is picked", async () => {
  new FakeServer();
  const first = render(<App />);
  await box();
  expect(theme()).toBe("light");
  act(() => device.goDark(true));
  expect(theme()).toBe("dark");
  await userEvent.click(screen.getByRole("button", { name: "Light mode" }));
  expect(theme()).toBe("light");
  act(() => device.goDark(true));
  expect(theme()).toBe("light");
  first.unmount();
  render(<App />);
  await box();
  expect(theme()).toBe("light");
});

it("says when Vault is away, and when it is back", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const server = new FakeServer({ vault: false, chats: [], projects: [], credit: null, last: null });
  render(<App />);
  expect(await screen.findByText(/Vault is disconnected/)).toBeInTheDocument();
  expect(await box()).toBeInTheDocument();
  server.on("GET /api/state", STATE);
  await vi.advanceTimersByTimeAsync(5000);
  await waitFor(() => expect(screen.queryByText(/Vault is disconnected/)).toBeNull());
});

it("says when the connection is lost, and tries again", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const server = new FakeServer();
  server.down = true;
  render(<App />);
  expect(await screen.findByText(/No connection to Puffgpt/)).toBeInTheDocument();
  server.down = false;
  await vi.advanceTimersByTimeAsync(5000);
  expect(await box()).toBeInTheDocument();
});
