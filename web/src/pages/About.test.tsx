import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { FakeServer, refuse } from "../test/fake";

let server: FakeServer;
beforeEach(() => {
  history.replaceState(null, "", "/about");
  server = new FakeServer()
    .on("GET /api/profile", { name: "Ann", instructions: "Be direct.", notes: "", facts: [{ id: "m1", text: "Writes in English", automatic: false }] })
    .on("PATCH /api/profile", {});
});

it("shows and saves what is shared with every chat", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  render(<App />);
  expect(await screen.findByLabelText("Instructions")).toHaveValue("Be direct.");
  expect(screen.getByText("Writes in English")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Share with all chats/ })).toBeNull();
  await userEvent.type(screen.getByLabelText("Notes"), "Ecology");
  await vi.advanceTimersByTimeAsync(900);
  await waitFor(() => expect(server.sent("PATCH /api/profile").at(-1)?.body).toEqual({ notes: "Ecology" }));
});

it.each([["Log out", "/api/logout"], ["Log out everywhere", "/api/logout-everywhere"]])("has %s", async (name, path) => {
  localStorage.setItem("draft:ann:c1", "Private to Ann");
  localStorage.setItem("draft:ben:c2", "Private to Ben");
  render(<App />);
  server.on(`POST ${path}`, () => (server.on("GET /api/state", refuse(401, "Log in first.", { open: false })), {}));
  await userEvent.click(await screen.findByRole("button", { name }));
  expect(await screen.findByRole("heading", { name: "Log in" })).toBeInTheDocument();
  expect(server.sent(`POST ${path}`)).toHaveLength(1);
  expect(Object.keys(localStorage)).toEqual(["draft:ben:c2"]);
  expect(location.pathname).toBe("/");
});

it("says who is logged in", async () => {
  render(<App />);
  expect(await screen.findByText("You are logged in as Ann.")).toBeInTheDocument();
});
