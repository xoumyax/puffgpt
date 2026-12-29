import { expect } from "@playwright/test";
import { another, look, PASSWORD, say, side, signUp, test } from "./server";

test("a person signs up, sends a message, logs out and logs in again", async ({ page, server }) => {
  await page.goto(server.address);
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
  await look(page, "log-in");
  await page.getByRole("button", { name: "Sign up" }).click();
  await look(page, "sign-up");
  await page.getByLabel("Name").fill("Ann");
  await page.getByLabel("Password").first().fill(PASSWORD);
  await page.getByLabel(/code/i).fill(server.codes[0]);
  await page.getByRole("button", { name: "Sign up" }).click();
  await expect(page.getByRole("heading", { name: "What are you working on?" })).toBeVisible();
  await look(page, "home");

  await say(page, "Tighten my opening paragraph");
  await expect(page.getByText("The river I grew up beside turned green")).toBeVisible();
  await expect(page.getByText("on medium effort")).toBeVisible();
  await look(page, "chat");
  const nav = await side(page);
  await expect(nav.getByRole("link", { name: "Opening paragraph for SOP" })).toBeVisible();
  await look(page, "side");
  await nav.getByRole("link", { name: "About you" }).click();
  await expect(page.getByText("You are logged in as Ann.")).toBeVisible();
  await look(page, "about");
  await page.getByRole("button", { name: "Log out", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible(); // not the sign-up page that was used before

  await page.getByLabel("Name").fill("ann");
  await page.getByLabel("Password").fill("not the password");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "What are you working on?" })).toBeVisible();
  await (await side(page)).getByRole("link", { name: "Opening paragraph for SOP" }).click();
  await expect(page.getByText("The river I grew up beside turned green")).toBeVisible();
});

test("a search names its sources", async ({ ann }) => {
  await ann.getByRole("button", { name: "Web search" }).click();
  await say(ann, "Search whether the programme is still running");
  await expect(ann.getByRole("link", { name: "Summer fieldwork" })).toHaveAttribute("href", "https://www.example.edu/0");
  await expect(ann.getByRole("link", { name: "[2]" })).toHaveAttribute("rel", "noopener noreferrer");
  await look(ann, "search");
});

test("every kind of text is laid out well, and a long chat opens at its end", async ({ ann }) => {
  await say(ann, "show everything");
  await expect(ann.getByText("$0.")).toHaveCount(1);
  await say(ann, "show everything again");
  await expect(ann.getByRole("heading", { name: "What changed" })).toHaveCount(2);
  await expect(ann.getByRole("button", { name: "Send" })).toBeVisible();
  await look(ann, "everything");
  await ann.reload();
  await expect(ann.getByRole("heading", { name: "What changed" })).toHaveCount(2);
  await expect.poll(() => ann.evaluate(() => document.documentElement.scrollHeight - innerHeight - scrollY)).toBeLessThan(2);
  await ann.evaluate(() => scrollTo(0, 0));
  await ann.getByRole("button", { name: "Go to the newest" }).click();
  await expect.poll(() => ann.evaluate(() => document.documentElement.scrollHeight - innerHeight - scrollY)).toBeLessThan(2);
});

test("a PDF is read and can be asked about", async ({ ann }, info) => {
  test.skip(info.project.name !== "wide-light", "the real PDF reader takes 2 GB, so it runs once");
  test.setTimeout(60_000);
  await ann.getByLabel("Add a file").setInputFiles({ name: "Fieldwork plan.pdf", mimeType: "application/pdf", buffer: samplePdf() });
  await expect(ann.getByText("Ready", { exact: true })).toBeVisible({ timeout: 50_000 }); // not the credit line, "five more ready";
  await say(ann, "What does the plan say?");
  await expect(ann.getByRole("article", { name: "You" }).getByText("Fieldwork plan.pdf")).toBeVisible();
  await expect(ann.getByText("on medium effort")).toBeVisible();
  await look(ann, "file");
});

test("a reply goes on while the connection is gone", async ({ ann, server }) => {
  await say(ann, "Write it slowly");
  await expect(ann.getByText("Here is a shorter opening")).toBeVisible();
  await server.cut();
  await expect(ann.getByText(/Connection lost/)).toBeVisible();
  await look(ann, "offline");
  await server.mend();
  await expect(ann.getByText("Your second paragraph is a good place for the field site.")).toBeVisible({ timeout: 15_000 });
  await expect(ann.getByText(/Connection lost/)).toHaveCount(0);
  await expect(ann.getByText("Here is a shorter opening")).toHaveCount(1); // nothing twice
});

test("the page says when all credit is used", async ({ ann }) => {
  await say(ann, "spend everything");
  await expect(ann.getByText("Not answered yet")).toBeVisible();
  await expect(ann.getByText(/^Credit is back at/)).toBeVisible();
  await expect(ann.getByRole("button", { name: "Try again" })).toBeVisible();
  await look(ann, "no-credit");
});

test("what a project remembers stays in the project", async ({ ann }) => {
  await (await side(ann)).getByRole("link", { name: "About you" }).click();
  await ann.getByLabel("Something to remember").fill("Saw the red kite once");
  await ann.getByRole("button", { name: "Add", exact: true }).click();
  await expect(ann.getByText("Saw the red kite once")).toBeVisible();

  await (await side(ann)).getByRole("button", { name: "New project" }).click();
  await look(ann, "new-project");
  await ann.getByLabel("Name of the project").fill("Heron study");
  await ann.getByRole("button", { name: "Make project" }).click();
  await expect(ann.getByRole("heading", { name: "Heron study" })).toBeVisible();
  await ann.getByLabel("Something to remember").fill("Follows the blue heron");
  await ann.getByRole("button", { name: "Add", exact: true }).click();
  await expect(ann.getByText("Follows the blue heron")).toBeVisible();
  await ann.getByLabel("Instructions").fill("Be brief");
  await expect(ann.getByText("Saved")).toBeVisible();
  await look(ann, "project");
  await ann.getByRole("link", { name: "New chat in this project" }).click();
  await say(ann, "what do you know");
  await expect(ann.getByText("I know: the blue heron, the red kite")).toBeVisible();

  await (await side(ann)).getByRole("link", { name: "New chat" }).click();
  await expect(ann.getByText("This chat will be part of")).toHaveCount(0);
  await say(ann, "what do you know");
  await expect(ann.getByText(/^I know:/)).toHaveText("I know: the red kite");
});

test("a second person sees nothing of the first but the same credit", async ({ ann, browser, server }) => {
  await say(ann, "My private paragraph");
  await expect(ann.getByText("on medium effort")).toBeVisible();
  const chat = ann.url(), credit = /\$\d+\.\d\d/;
  const left = (await (await side(ann)).getByText(credit).textContent())!;
  expect(left).not.toBe("$58.50");

  const ben = await another(browser, ann);
  await signUp(ben, server, 1, "Ben");
  const nav = await side(ben);
  await expect(nav.getByText("Your chats will be listed here.")).toBeVisible();
  await expect(nav.getByText(credit)).toHaveText(left);
  await ben.goto(chat);
  await expect(ben.getByText("This chat does not exist, or was deleted.")).toBeVisible();
  await expect(ben.getByText("My private paragraph")).toHaveCount(0);

  const third = await another(browser, ann); // the two places are taken
  await third.goto(server.address);
  await expect(third.getByRole("heading", { name: "Log in" })).toBeVisible();
  await expect(third.getByRole("button", { name: "Sign up" })).toHaveCount(0);
  await Promise.all([ben.context().close(), third.context().close()]);
});

/** One page of real PDF text. */
function samplePdf(): Buffer {
  const words = "BT /F1 18 Tf 72 720 Td (Fieldwork plan) Tj /F1 11 Tf 0 -40 Td (We visit the upper creek in March and the old mill in June.) Tj ET";
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", `<< /Length ${words.length} >>\nstream\n${words}\nendstream`,
  ];
  let out = "%PDF-1.4\n";
  const places = objects.map((body, i) => {
    const place = out.length;
    out += `${i + 1} 0 obj\n${body}\nendobj\n`;
    return place;
  });
  const start = out.length;
  out += `xref\n0 6\n0000000000 65535 f \n${places.map((p) => `${String(p).padStart(10, "0")} 00000 n \n`).join("")}`;
  return Buffer.from(`${out}trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${start}\n%%EOF\n`, "latin1");
}
