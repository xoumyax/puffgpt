import { expect, it, vi } from "vitest";
import { api, follow, Problem, type Event } from "./api";
import { FakeServer, refuse, Stream } from "./test/fake";

const START: Event = { type: "start", message_id: "m1", text: "" };
const text = (text: string): Event => ({ type: "text", text });
const END: Event = { type: "end", status: "done", message_id: "m1" };

/** Follows t1 on a server that answers each connection with the next stream. */
function listen(...answers: (Stream | ReturnType<typeof refuse>)[]) {
  const got: Event[] = [];
  const server = new FakeServer().on("GET /api/turns/:id/events", () => {
    const next = answers.shift();
    return next instanceof Stream ? next.answer : (next ?? refuse(500, "no more"));
  });
  const stop = follow("t1", 0, (event) => got.push(event));
  return { got, server, stop, from: () => server.asked.map((a) => a.path.split("after=")[1]) };
}
const types = (events: Event[]) => events.map((e) => e.type);

it("explains problems in the server's words", async () => {
  new FakeServer().on("GET /api/profile", refuse(503, "Vault is disconnected"));
  await expect(api.profile()).rejects.toMatchObject({ status: 503, message: "Vault is disconnected" });
});

it("says when there is no connection", async () => {
  new FakeServer().down = true;
  const problem = await api.state().catch((e) => e);
  expect(problem).toBeInstanceOf(Problem);
  expect(problem).toMatchObject({ status: 0, message: "No connection to Puffgpt." });
});

it("follows a reply, also when events arrive in pieces", async () => {
  const stream = new Stream();
  const { got } = listen(stream);
  stream.send(START);
  stream.raw(": still here\n\nid: 2\nda");
  stream.raw('ta: {"type":"text","text":"é');
  stream.raw('"}\n\n');
  stream.send(END);
  await vi.waitFor(() => expect(got).toEqual([START, text("é"), END]));
});

it("connects again where it was", async () => {
  vi.useFakeTimers();
  const first = new Stream(), second = new Stream(2);
  const { got, from } = listen(first, second);
  first.send(START, text("Hel"));
  await vi.waitFor(() => expect(got).toHaveLength(2));
  first.drop();
  await vi.waitFor(() => expect(types(got)).toContain("lost"));
  await vi.advanceTimersByTimeAsync(1000);
  second.send(text("lo"), END);
  await vi.waitFor(() => expect(types(got)).toEqual(["start", "text", "lost", "back", "text", "end"]));
  expect(from()).toEqual(["0", "2"]);
});

it("connects again when the line has gone quiet", async () => {
  vi.useFakeTimers();
  const first = new Stream(), second = new Stream(1);
  const { got, from } = listen(first, second);
  first.send(START);
  await vi.waitFor(() => expect(got).toHaveLength(1));
  await vi.advanceTimersByTimeAsync(42_000);
  expect(from()).toEqual(["0", "1"]);
});

it("says when the reply is no longer there, and stops asking", async () => {
  vi.useFakeTimers();
  const { got, from } = listen(refuse(404, "Not found."));
  await vi.waitFor(() => expect(types(got)).toEqual(["gone"]));
  await vi.advanceTimersByTimeAsync(60_000);
  expect(from()).toHaveLength(1);
});

it("does not connect again after it is told to stop", async () => {
  vi.useFakeTimers();
  const stream = new Stream();
  const { got, from, stop } = listen(stream);
  stream.send(START);
  await vi.waitFor(() => expect(got).toHaveLength(1));
  stop();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(from()).toHaveLength(1);
  expect(types(got)).toEqual(["start"]);
});
