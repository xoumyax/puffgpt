# Puffgpt design

Date: 2026-12-28
Status: approved in chat on 2026-12-28, with Mistral Medium 3.5 added, `tamus.py` supplied, and two separate accounts sharing one budget
Visual design: https://claude.ai/artifact/RF2Zb1T2XV2XPCEuzabMJ8 (direction approved)

Items marked **(call)** were decided by the builder and never explicitly confirmed. Everything else came from the owner or was measured.

## 1. Intent

A private chat app that runs on the owner's Mac and opens anywhere through ngrok. It is for general chat, proposals, SOPs, polishing emails, resumes and CVs, light web research and basic programming. It serves two people with separate accounts and one shared budget. It gives them all nine chosen models, remembers the right things per project, and makes full use of several TAMU API keys that each have a $10 daily allowance.

### Goals

- Chat with any of the nine models at low, medium or high effort, with streamed replies.
- Move to the next TAMU key when one is spent, without the owner doing anything.
- Search the web and answer with numbered sources.
- Read PDF, TXT and MD files under 10 MB.
- Keep instructions, files, notes and memory per project, plus a small general profile shared everywhere.
- Stay under 5 GB of RAM in total.
- Keep all data on `/Volumes/Vault`.

### Non-goals

- Images: no upload, generation, or OCR of scanned pages.
- More than two accounts, or sharing chats and projects between accounts **(call)**.
- Running code, editing files on the Mac, or acting as an agent beyond web search.
- Word or PDF export. Replies copy as formatted text or Markdown **(call)**.

### Anti-goals

The app has failed if it does any of these, even if the features work:

- Anyone who finds the ngrok link can read chats or spend TAMU credit.
- A message or draft is lost because a key ran out, the connection dropped or Vault was unplugged.
- Details from one project appear in another, or one person sees anything from the other's account.
- A key appears in a log, an error message, the browser or git.

## 2. Measured facts

Tested on 2026-12-28 against the live gateway and this Mac (Apple M6, 24 GB).

| Fact | Result |
|---|---|
| Working keys | 6 of 10: numbers 1, 4, 7, 8, 9, 10. Numbers 2, 3, 5, 6 return 401. |
| Model IDs | `claude-opus-5-5`, `claude-sonnet-5-5`, `gpt-6.2-sol`, `gpt-6.3-astra`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-argon`, `gemini-4-hydrogen`, `mistralai/Mistral-Medium-3.5-128B` |
| `reasoning_effort` | `low`, `medium`, `high` accepted by every model except Mistral. Measured on 2026-12-28 with 3 problems, 3 runs each at low and high. Median output tokens, low to high: Opus 701 to 775 (×1.11), Sonnet 395 to 495 (×1.25), GPT 6.2 Sol 240 to 252 (×1.05), GPT 6.3 Astra 177 to 255 (×1.44), Neon 1,400 to 1,733 (×1.24), Carbon 670 to 3,412 (×5.09), Argon 536 to 2,278 (×4.25), Hydrogen 1,218 to 1,158 (×0.95). Nine runs per level is a small sample, so results near ×1.25 could go either way. |
| Other address for GPT effort | None. `/openai/v1/responses` answers 403 (turned off by TAMU) and `/api/v1/responses` 405. |
| Mistral effort | Only `none` and `high`. `low` and `medium` return 400. |
| Mistral speed | About 24 tokens a second. A hard question at high effort spent 210 s and 5,000 tokens thinking with no text yet. |
| Separate allowances | The model list marks Mistral `tamus_hosted` and the other eight `cloud`. The size of the hosted allowance is not published there. |
| Prices and limits | `GET /openai/models` returns price, context length and maximum output for each model |
| Streaming with usage | Works on all nine. Usage gives token counts, and cost is worked out from the published prices. |
| Tool calling, two turns | Works on eight while streaming. Mistral made the search call; the answer after it has not been tried yet. |
| Embeddings endpoint | 403 for both listed embedding models, so embeddings must run locally |
| Long streamed answer | Opus 5.5 at high effort streamed for 214 s without being cut off. First words after 57 s, longest silence 4.5 s. It stopped at the 20,000 token limit we set, and thinking counts towards that limit. |
| Docling, 17-page paper, default settings | Peak 3.8 GB, 15 s, tables and headings kept |
| Docling, same file, CPU only, one page at a time | Peak 1.7 GB, 16 s, output identical to default |
| Docling, 102 pages, CPU only, one page at a time | Peak 2.5 GB, 53 s |
| Local embedding model | `bge-small-en-v1.5`: 370 MB peak, 200 passages in 12 s including download |
| SQLite on Vault (exFAT over USB) | WAL works, including with an exclusive lock and no shared-memory file: 35 ms per commit with full sync. DELETE and TRUNCATE journals take about 124 ms. |

Prices per million tokens on 2026-12-28, all with a context of about 1 million tokens except Mistral (262,144, with 32,768 maximum output):

| Model | Input | Output |
|---|---|---|
| Claude Opus 5.5 | $4.00 | $20.00 |
| Claude Sonnet 5.5 | $2.00 | $10.00 |
| GPT 6.2 Sol | $2.20 | $11.00 |
| GPT 6.3 Astra | $8.80 | $44.00 |
| Gemini 4 Neon | $3.30 | $16.50 |
| Gemini 4 Carbon | $4.40 | $22.00 |
| Gemini 4 Argon | $4.40 | $22.00 |
| Gemini 4 Hydrogen | $1.65 | $8.25 |
| Mistral Medium 3.5 | $0.60 | $2.40 |

**Gateway contract.** Base URL is `TAMUS_API_BASE_URL` in `tamu.env` (`https://chat-api.tamu.ai`). Chat is `POST /openai/chat/completions`, the model list is `GET /openai/models`, with `Authorization: Bearer <key>` and no `/v1` in the path. Errors usually look like `{"detail": "..."}`.

Reported by others and not yet seen here: the gateway sometimes returns errors with HTTP 200, either as an `error` object or as reply text that starts with 🚫 and a bold title; its default output limit is 4,096 tokens, which can leave a reply empty; it returns 429 for brief rate limits. LangSearch documents 1 to 50 results per request, 5 requests per second for new accounts, and a daily token allowance that resets at 00:00 UTC.

From the owner's `tamus.py`, learned from real runs: a spent key answers "budget has been exceeded", often inside an HTTP 200; each key has its own allowance and its own cap of 100,000 tokens a minute; TAMU's meter ran about 6% higher than list prices; and a model can use its whole output limit thinking and return nothing.

## 3. Approaches considered

1. **Own app: FastAPI, React, SQLite (recommended in the outline the owner approved; the stack itself is the builder's call).** One Python process serves the API and the built web page. Python is already needed for Docling. Most work of the three, but key switching, project memory and the memory cap are designed in.
2. **Open WebUI, customised.** Fastest start. Key rotation, spend tracking, per-project memory and the visual design would all fight its structure, and its idle memory use is not ours to control.
3. **TypeScript server with a Python helper.** One language for page and server, but two runtimes to keep alive and no benefit here, since the heavy parts are Python.

## 4. Shape of the system

```
browser ── https ── ngrok ── 127.0.0.1:8321  puffgpt server (one process)
                                  ├── web page (built React files)
                                  ├── login and sessions
                                  ├── chat runner ── key pool ── TAMU gateway
                                  │        └── web search ── LangSearch
                                  ├── retrieval (keyword + local embeddings)
                                  ├── memory
                                  └── SQLite + files on /Volumes/Vault/puffgpt
                                  ⇣ only while a PDF is being read
                               parser process (Docling), then exits
```

- Python 3.13 managed by `uv` (the Mac's default 3.15 is too new to rely on for these libraries) **(call)**.
- The server listens on 127.0.0.1 only. ngrok is the only way in from outside.
- `puffgpt serve` checks Vault, starts the server, starts ngrok and prints the address. Ctrl-C stops both. It keeps the Mac from idle sleep while running. Closing the lid still stops access.
- **It runs only when started by hand (default, owner to confirm).** The alternative is starting at login.
- The address is the fixed domain ngrok gives each account, set as `NGROK_DOMAIN`, so bookmarks and logins survive restarts. The app also works at `http://localhost:8321` on the Mac.

### Code layout (call)

```
server/puffgpt/
  config.py      settings, key loading, models.toml
  gateway.py     one request to TAMU: build, stream, classify errors
  keypool.py     which key to use, spend ledger, cooldowns
  runner.py      one chat turn: context, tool loop, saving
  search.py      LangSearch client and rate limiter
  retrieval.py   chunking, keyword and embedding search
  parsing/       upload checks, parser process
  memory.py      project and general memory
  store.py       SQLite schema, migrations, backups, Vault checks
  auth.py        password, sessions, login limits
  api.py         HTTP routes
web/             React, TypeScript, Vite
models.toml      display names, IDs, order; prices and limits come from the gateway
```

## 5. Keys and spend

Keys load from `tamu.env` in the repo folder (ignored by git): every `TAMUS_API_KEY<n>`, gaps allowed. A key is identified everywhere by its number and a short hash, never by its value.

**Order (default, owner to confirm):** highest number first, so 10, 9, 8, 7, 4, 1. The owner's research scripts give keys 1–4 and 5–8 to other jobs, and this order touches those last. `PUFFGPT_SKIP_KEYS` leaves chosen keys alone completely.

**Two allowances.** State and spend are kept per key *and* per allowance (`cloud` or `tamus_hosted`, read from the model list). A key with no cloud credit can still answer with Mistral.

| State | Entered when | Left when |
|---|---|---|
| ready | start of each day | see below |
| cooling | a 429 that survives 3 retries, or an unrecognised error, when another key then answers. If no key does better, the keys are not to blame and none of them rests | after `Retry-After`, or 5 minutes |
| spent | estimated cloud spend reaches $9.75. The hosted allowance has no estimate limit, because its size is unknown | 00:05 UTC |
| spent, says TAMU | an error that clearly means the daily allowance is gone | 00:05 UTC, which is the time shown. A message may try the key again after 1 hour, and if it answers it is ready again |
| rejected | 401 | TAMU accepts it again. This is checked at start, once a day, and once more before a message gives up because no key is left |

- Use one key until it is spent, cooling, or has no room left in its minute, then the next ready one. Each key is held to 90,000 tokens in any 60 seconds, counting input and output, as in `tamus.py`. If every ready key is full, wait for the first to free up.
- **What counts as "allowance gone":** "budget has been exceeded", "daily" with limit or quota, "allowance", "usage limit", "payment required", "insufficient" with credit, balance, funds or quota, and "quota" unless the error is a 429. Providers say "quota" with a 429 for their own brief limits. Anything mentioning "minute" or "rate limit" is a brief limit too. Errors 400, 404, 413 and 422 may repeat the person's own words, so for those only "budget has been exceeded" or "daily … limit reached" counts. `tamus.py` also treats any "limit reached" as spent. This app does not, because TAMU's brief limit is reported to say "Rate Limit Reached". The rule applies to every error shape, including those sent with HTTP 200.
- **Errors that are not about the key** (400, 404, 413, context too long) never change a key's state and are never retried on another key.
- If two keys in a row give the same unrecognised error, stop and show it. One bad request must not disable every key.
- The midnight UTC reset comes from the owner's scripts. One community tool says midnight US Central. The hourly retry covers both.
- Unrecognised messages are logged without keys and without any word that is also in the request, so the rule can be made exact the first time a key really runs out.
- **The budget is shared.** Both people draw on the same keys and see the same credit left. Spend records who used it, but the page does not show a split **(call)**.
- **Spend is an estimate:** tokens × the gateway's published price, refreshed daily and cached. It cannot see spending by the research jobs, so the page always says "estimated".
- **When switching is allowed:** between gateway calls, and within a call until its first word is shown. After that, the partial text is kept, labelled "The reply was cut off", with a Continue button.
- **When no key is ready:** the message is already saved, and appears in the chat marked "Not answered yet" with the time credit returns, in local time, and a Try again button. It is never sent twice.

## 6. A chat turn

1. Save the owner's message. If saving fails, it stays in the box.
2. Build the context in this order: app instructions, general profile, project instructions, project notes, project memory, files, earlier messages, new message.
3. Call the gateway with `stream: true`, `stream_options.include_usage`, the chosen `reasoning_effort`, an explicit `max_tokens` and no sampling settings.
4. If the model asks for a web search, run it, add the results and call again. At most 4 searches per turn **(call)**.
5. Save text about once a second as it streams, and once more at the end with tokens, estimated cost, model, effort and key number.

**Size of a request (call).** Input is capped at 70,000 tokens per call and filled in this order:

| Part | Most it can take |
|---|---|
| Instructions, profile, notes and memory together | 6,000 |
| Files attached to the message | 30,000 |
| Project files | 10,000 |
| Search results, for the whole turn | 12,000 |
| New message and recent history | whatever is left, at least 12,000 |

Text pasted into a message beyond 12,000 tokens is treated as an attached file. Older messages that do not fit are replaced in the request by a saved summary. The full chat stays visible and stored.

One full call costs about $0.28 of input on Opus and $0.62 on GPT 6.3 Astra. The worst case is a message with four searches, which is five calls: about $1.40 on Opus and $3.08 on Astra, before output. Most messages will be far smaller.

**Effort.** Sent as `reasoning_effort`. `max_tokens` is 16,000 for low and medium and 32,000 for high **(call)**. Models whose high setting did not give at least 1.25 times the output of low show "This model may ignore effort" beside the control: Opus 5.5, GPT 6.2 Sol, Neon and Hydrogen (section 2). Mistral has two settings only: Low sends `none`, High sends `high`, and Medium is unavailable. Its `max_tokens` is 12,000 on both, because of its speed.

Details that matter:

- Return Gemini's `extra_content` on tool calls unchanged in the follow-up request.
- Treat these as failures even with HTTP 200: an `error` object, a reply that starts with 🚫 and a bold title, and an empty reply.
- A reply that ends because it reached `max_tokens` is kept, labelled "The reply reached its length limit", and gets the same Continue button.
- A closed browser tab does not stop the reply. Reopening the chat shows it. A Stop button does stop it.
- Send a heartbeat every 15 seconds so ngrok and the browser keep the connection open.

**Drafts.** The app instructions ask models to put finished text the owner will paste elsewhere (an email, a paragraph, a resume section) in a fenced block marked `draft`. The page shows that block as the panel with its own Copy button. If a model does not use one, the reply still has a normal Copy button.

The model, effort and web search setting are saved per chat. New chats start with the last used values.

## 7. Web search and retrieval

- The composer has a Web search switch and a result count: 10 (default), 25 or 50. When off, the model has no search tool.
- Each search asks LangSearch for highlights plus up to 3,000 characters of text per result.
- The results are cut into passages and ranked locally against the query. The best passages go to the model, up to 12,000 tokens across the whole turn **(call)**. This is what makes 50 results affordable.
- Sources keep one number for the whole reply and are saved with it, so old chats keep working links.
- Requests are limited to 5 per second. A 429 waits for `Retry-After`. If search fails, the reply continues and says that search was unavailable.
- Text from web pages and files is marked as reference material in the prompt, with an instruction not to follow directions found inside it. Search is the only tool, so a hostile page cannot trigger anything else.

**Ranking** is the same for web pages and files: SQLite FTS5 keyword search and a small local embedding model (`bge-small-en-v1.5` through `fastembed`, no PyTorch), merged by reciprocal rank. The model loads on first use and unloads after 10 idle minutes **(call)**.

## 8. Files

- Accepts `.pdf`, `.txt` and `.md` under 10 MB, checked by content as well as name. Text files must be UTF-8 or convertible.
- PDFs are read by **Docling** (MIT licence, matches the repo) with OCR off and table reading on. It runs on the CPU with every batch size set to 1. The defaults use the GPU and more than twice the memory for the same result. Memory still grows with page count, so PDFs over 100 pages are read in parts of 100 pages, each in a fresh process, and joined.
- The parser runs as a separate process, one file at a time, with a 5 minute limit per part, and exits when done so its memory is returned.
- If Docling fails or runs out of time, plain text is extracted with `pypdfium2` and the file is labelled "Read as plain text" **(call)**.
- Clear messages for: no text found (scanned), password protected, too large, wrong type.
- **How much of a file the model sees (call):**
  - A file attached to a message goes in whole if it is up to 30,000 tokens, roughly 45 pages of prose or 25 pages of a dense paper. "Review my proposal" therefore covers the full text.
  - Project files go in whole when they total up to 10,000 tokens. Above that they are searched, with the best 12 passages of about 500 tokens across all of them.
  - A longer attached file is searched by default. The chat says so and offers "Read the whole file", which works through it in parts of 30,000 tokens and combines the results, showing the estimated cost first.
- A file added in a chat belongs to that chat. A file added on a project page is available to every chat in the project.

## 9. Projects and memory

| | Project | General ("About you") |
|---|---|---|
| Holds | instructions, notes, files, memory | instructions, notes, basic facts |
| Used in | chats in that project only | every chat |
| Size limit **(call)** | 50 memories | 20 facts |

- Everything in this section belongs to one account. "Every chat" means every chat of that person.
- **Project memory** is filled automatically. When a project chat has been quiet for 10 minutes and has at least 4 new messages, the cheapest configured model at low effort (Mistral today, which uses no cloud credit) adds up to 3 lasting facts **(call)**. They appear under Remembered, where each can be edited or forgotten.
- At 50, a new automatic memory replaces the oldest automatic one. Anything the owner typed or edited is never replaced.
- **General memory is never written automatically.** Facts get there only when the owner types them or chooses "Share with all chats" on a project memory. This keeps it to basic information.
- Chats outside a project use the general profile and save no memory.
- Forgetting deletes the row. Each chat records how far it has been read, so the same messages are never read for memory twice and a forgotten fact does not come back from them.
- A chat can move into a project only if it is not already in one. Chats never move between projects.
- Deleting a project asks first, naming how many chats and files go with it. Deleted and forgotten text remains in the daily backups until they expire after 14 days.

## 10. Storage

Everything lives in `/Volumes/Vault/puffgpt/`:

```
puffgpt.db      chats, projects, memory, passages, spend
files/          original uploads, named by hash
backups/        daily copies of the database, last 14 kept
logs/           rotated, scrubbed of keys and message text
```

- SQLite in WAL mode with `locking_mode=EXCLUSIVE`, `synchronous=FULL`, `fullfsync=ON` and `mmap_size=0`, through one connection in one process. This avoids memory-mapped files, which could crash the server if the drive disappears.
- **Vault missing at start:** the server refuses to start and says so. It checks that Vault is a real mount, so it never creates a look-alike folder on the internal disk.
- **Vault unplugged while running:** the app stops accepting messages and shows "Vault is disconnected". A reply already streaming continues in memory and is saved when Vault returns. The browser keeps the unsent draft. Login does not depend on Vault, so the page still works well enough to say what is wrong. After reconnecting, the server reopens the database and runs an integrity check before accepting messages. If the drive is there but refuses a reply, for example because it is full, the reply stays on the page and saving is tried again.
- macOS `._` companion files are ignored.
- Backups use SQLite's own backup call, once a day while running. They protect against corruption and mistakes, not against losing the drive.
- exFAT has no file permissions or encryption, so anyone holding the drive can read the chats. Keys, password hashes and the session secret therefore stay on the internal disk, in the repo folder's ignored `.env`, `tamu.env` and `accounts.json`, never on Vault. The person who runs the Mac can technically read both accounts' chats.

Every project, chat, file, memory and profile row carries its owner's account id, and every query filters on it. Accounts themselves are in `accounts.json` on the internal disk.

Tables: `project`, `chat`, `message`, `source`, `file`, `passage` (with FTS5 index and embedding), `memory`, `profile`, `summary`, `spend`, `key_state`, `setting`, `schema_version`.

## 11. Access and safety

- Two accounts at most. Each person signs up on the page with a name, a password of at least 12 characters and a sign-up code. `puffgpt signup-code` prints a code on the Mac. It works once and expires after 24 hours **(call)**. Passwords are stored as Argon2id hashes. `puffgpt reset-password NAME` sets a new one.
- Asking for something that belongs to the other account gives the same "not found" as something that does not exist.
- Every route except login and sign-up needs a session, including the web page's data and files.
- Sessions are signed cookies: HttpOnly, SameSite=Lax, 30 days, and Secure whenever the page is opened over https. "Log out everywhere" ends that person's sessions only.
- After five wrong passwords, a name accepts one attempt every 10 seconds until one succeeds, whether or not anyone has that name. All such attempts together are held to one a second after the first 30. A browser that has logged in before carries a signed device cookie and has a limit of its own, so a stranger who knows a name cannot keep its owner out of the browsers they use. A browser that has never logged in can still be held off while someone keeps guessing. A new password ends the waiting. Wrong sign-up codes have one limit, and a right code never waits **(call)**. Open sessions are never affected.
- Requests that change anything must come from the ngrok domain or `localhost:8321`.
- Model output and file text are rendered as sanitised Markdown with no raw HTML. Images in replies are shown as links, so a reply cannot leak data by loading one.
- A single scrubber removes anything shaped like a key from logs and errors.

## 12. Staying under 5 GB

macOS offers no dependable hard limit for a group of processes, so the app limits itself:

| Part | Peak |
|---|---|
| Server, libraries only | about 65 MB measured; allow 400 MB in use |
| Embedding model | 370 MB measured |
| PDF parser, only while reading | 2.5 GB measured for 102 pages |
| ngrok | allow 100 MB |
| Total | about 3.4 GB |

Measured on 2026-12-29 with everything at once (a 200-page PDF of 9.9 MB, a streaming chat, and 50 search results being ranked): **2.20 GB**, of which the parser 1.82 GB and the server 0.36 GB. ngrok was not running and comes on top. The PDF took under two minutes. `server/tests/test_memory_limit.py` repeats the measurement.

- One PDF is parsed at a time and others wait.
- A watchdog adds up the memory of the server, parser and ngrok every 2 seconds. Above 4.5 GB it stops the parser and that file falls back to plain text.
- The figure is shown by `puffgpt status`. The browser is not counted.

## 13. Interface

Follow the canvas for look, colours, type and wording: Averia Serif Libre for headings and drafts, Figtree for everything else, both served by the app itself. Light and dark follow the system until the owner picks one. The amounts, chats and projects on the canvas are samples.

The canvas does not show these, and they follow the same style:

- Login and sign-up. The person's name shows on About you.
- A reply in progress, with Stop. While the model is thinking before any text appears, show that it is thinking.
- Search in progress, and the source list under a reply.
- File being read, read as plain text, and failed.
- Cut-off reply with Continue, failed reply with Try again.
- Credit used up, Vault disconnected, connection lost.
- Rename and delete for chats and projects. Move a chat that has no project into one.
- "Not answered yet" with Try again, and "Read the whole file" with its cost.
- Code blocks with a copy button.

The sun shows estimated credit left across working keys. The number of arcs matches the number of working keys. It covers cloud credit only, and when Mistral is chosen the page says it uses a separate TAMU allowance. Everything works by keyboard, on a phone, and with reduced motion.

## 14. Testing

- A fake gateway that produces every failure in section 5 and 6, used to test key switching, cut-off replies and spend at the UTC day boundary.
- Account separation: every route is tried with the other person's ids and returns 404, and no request to a model contains the other person's text.
- Project separation: a test that fails if any text from one project reaches another project's request.
- Upload tests: scanned, password protected, damaged, 9.9 MB, 10.1 MB and wrongly named files.
- Storage tests: Vault missing at start, and disappearing mid-write.
- Access tests: every route without a session returns 401.
- Memory test: chat, search and parse the largest allowed PDF together, and check the peak stays under 5 GB.
- One small live check against all nine models, run by hand.

## 15. Still needed from the owner

- LangSearch API key, as `LANGSEARCH_API_KEY` in `/Users/xoumyax/puffgpt/.env`.
- ngrok token, added with `ngrok config add-authtoken`, and the account's fixed domain as `NGROK_DOMAIN` in the same `.env`.
- Two defaults were stated and not objected to: key order (section 5) and starting by hand (section 4).
- Removal of keys 2, 3, 5 and 6 from `tamu.env`. Until then the app marks them rejected and skips them.
