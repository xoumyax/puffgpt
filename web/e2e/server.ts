import AxeBuilder from "@axe-core/playwright";
import { test as base, expect, type Browser, type Page } from "@playwright/test";
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { connect, createServer, type Socket } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";

const SERVER = join(import.meta.dirname, "../../server");
export const PASSWORD = "river stones 2027";
type Server = { address: string; codes: string[]; cut: () => Promise<void>; mend: () => Promise<void> };

const isUp = (address: string) => fetch(address).then(() => true, () => false);

/** Stands between the page and the server, and can be cut like a cable. The browser's own offline switch leaves open streams alone. */
function relay(port: number, to: number) {
  const open = new Set<Socket>();
  const door = createServer((near) => {
    const far = connect(to, "127.0.0.1");
    for (const [one, other] of [[near, far], [far, near]]) {
      open.add(one);
      one.on("error", () => other.destroy()).on("close", () => (open.delete(one), other.destroy()));
      one.pipe(other);
    }
  });
  return {
    mend: () => new Promise<void>((done, fail) => door.once("error", fail).listen(port, "127.0.0.1", done)),
    cut: () => new Promise<void>((done) => {
      door.close(() => done());
      open.forEach((s) => s.destroy());
    }),
  };
}

/** Every test has the real server to itself, with stand-ins for TAMU and LangSearch and its own empty data folder. */
export const test = base.extend<{ server: Server; ann: Page }>({
  server: async ({}, use, info) => {
    const folder = mkdtempSync(join(tmpdir(), "puffgpt-")), port = 8500 + info.parallelIndex, behind = port + 100;
    const address = `http://localhost:${port}`, cable = relay(port, behind);
    if (await isUp(`http://127.0.0.1:${behind}`)) throw new Error(`Something else is using port ${behind}`);
    await cable.mend();
    const process = spawn(join(SERVER, ".venv/bin/python"), [join(SERVER, "tests/demo_server.py"), String(port), folder, "--behind", String(behind)], { stdio: ["ignore", "inherit", "inherit"] });
    const ended = new Promise((done) => process.once("exit", done));
    try {
      await expect.poll(async () => existsSync(join(folder, "codes.json")) && (await isUp(address)), { timeout: 15_000, intervals: [50] }).toBe(true);
      await use({ address, codes: JSON.parse(readFileSync(join(folder, "codes.json"), "utf8")), ...cable });
    } finally {
      await cable.cut();
      process.kill();
      await ended;
      rmSync(folder, { recursive: true });
    }
  },
  ann: async ({ page, server }, use) => {
    const wrong: string[] = [];
    page.on("pageerror", (error) => wrong.push(String(error)));
    page.on("console", (line) => line.type() === "error" && !/status of 401|ERR_CONNECTION_REFUSED|ERR_INCOMPLETE_CHUNKED_ENCODING|ERR_CONNECTION_RESET|ERR_EMPTY_RESPONSE/.test(line.text()) && wrong.push(line.text()));
    await signUp(page, server, 0, "Ann");
    await use(page);
    expect(wrong, "errors in the browser").toEqual([]);
  },
});

export async function signUp(page: Page, server: Server, which: number, name: string) {
  const answer = await page.request.post(`${server.address}/api/signup`, { data: { name, password: PASSWORD, code: server.codes[which] } });
  expect(answer.status()).toBe(200);
  await page.goto(server.address);
  await expect(page.getByRole("heading", { name: "What are you working on?" })).toBeVisible();
}

/** Somebody else's browser, set up as this one is. */
export async function another(browser: Browser, page: Page): Promise<Page> {
  const dark = await page.evaluate(() => matchMedia("(prefers-color-scheme: dark)").matches);
  return (await browser.newContext({ viewport: page.viewportSize(), colorScheme: dark ? "dark" : "light" })).newPage();
}

export async function say(page: Page, words: string) {
  await page.getByLabel("Message").fill(words);
  await page.getByRole("button", { name: "Send" }).click();
}

/** On a phone the list of chats and projects is behind a button. */
export async function side(page: Page) {
  const menu = page.getByRole("button", { name: "Menu" });
  if (await menu.isVisible()) await menu.click();
  return page.getByRole("navigation", { name: "Chats and projects" });
}

/** Keeps a picture, and checks that nothing is cut off sideways, too small to tap, or hard to use for some people. */
export async function look(page: Page, name: string) {
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => (a.effect?.getTiming().iterations === Infinity ? null : a.finished))));
  await page.screenshot({ path: `e2e/shots/${test.info().project.name}/${name}.png` });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), "wider than the screen").toBeLessThanOrEqual(0);
  const small = await page.locator("button:visible, input:visible, select:visible, textarea:visible, nav a:visible").evaluateAll((all) =>
    all.filter((e) => !(e as HTMLInputElement).type?.match(/file|checkbox|radio/) && e.getBoundingClientRect().height < 43.5).map((e) => e.outerHTML.slice(0, 120)));
  expect(small, "too small to tap").toEqual([]);
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => `${n.target} ${n.failureSummary?.split("\n")[1] ?? ""}`).join(" | ")}`)).toEqual([]);
}
