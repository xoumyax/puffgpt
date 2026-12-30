# Puffgpt

A private chat app for two people that runs on your own Mac. Use it for everyday questions, proposals, statements of purpose, emails, resumes, simple web searches and basic programming.

The Mac does the serving, an external drive holds the chats, and ngrok makes the page reachable from your phone or another computer. Replies come from nine models through TAMU API keys that you supply.

**On this page:** [Project details](#project-details) · [Features](#features) · [Architecture](#architecture) · [Directory structure](#directory-structure) · [Set up Puffgpt](#set-up-puffgpt) · [Configure Puffgpt](#configure-puffgpt) · [Useful commands](#useful-commands) · [Back up and restore](#back-up-and-restore) · [Fix common problems](#fix-common-problems) · [Develop and test](#develop-and-test)

## Project details

| Item | Details |
| --- | --- |
| People | Two accounts at most. Chats, projects, files and memory are private to each person. The credit is shared. |
| Runs on | macOS, started by hand. Built and tested on an Apple silicon Mac with 24 GB of memory. |
| Memory | Kept under 5 GB in total. The measured peak is about 2.2 GB, with a 200-page PDF, a chat and a web search running at once. |
| Storage | `/Volumes/Vault/puffgpt` by default |
| Server | Python 3.13, FastAPI, uvicorn, httpx, SQLite with FTS5 |
| Page | React 19, TypeScript, Vite |
| PDF reading | Docling, with pypdfium2 as the fallback |
| File search | SQLite FTS5 and the `bge-small-en-v1.5` model through fastembed, both on the Mac |
| Outside services | TAMU (models), LangSearch (web search), ngrok (access from elsewhere) |
| License | [MIT](LICENSE) |

Puffgpt does not generate or read images, run code, or export Word and PDF files.

## Features

### Chat

- **Nine models** from Claude, GPT, Gemini and Mistral. You can switch model at any point in a chat.
- **Low, medium or high effort** for each chat. Mistral has only low and high. The page says so when a model may ignore the setting.
- **Replies that survive a closed tab.** The server finishes the reply, and you find it when you come back. Stop ends it early.
- **Continue and Try again** for replies that were cut off, reached their length limit or failed.
- **Drafts in their own panel.** Text you plan to paste elsewhere, such as an email, comes with its own Copy button.
- **Unsent text is kept** in your browser for each chat until you send it or log out.
- **Starters** for polishing an email, drafting a statement of purpose, tightening a resume and outlining a proposal.
- **The cost of each reply** is shown under it.

### Web search

Turn on **Web search** in a chat and choose 10, 25 or 50 results for each search. The model decides when to search, up to four times for one reply. Sources are numbered in the text and listed under the reply.

### Files

- Add PDF, TXT and MD files under 10 MB, either to one chat or to a project.
- Only the text of a PDF is read. Pictures and scanned pages are skipped.
- A file of up to about 30,000 tokens goes to the model whole. A longer file is searched for the parts that fit your question. **Read the whole file** covers all of it and shows the estimated cost first.
- Very long text that you paste into a message is treated like a file.

### Projects and memory

- A project has its own instructions, notes, files and memory. Every chat in the project uses them, and no other chat does.
- When a project chat has been quiet for 10 minutes, Puffgpt saves up to three lasting facts from it. You can edit or forget each one.
- **About you** holds the basics that every chat may use. Puffgpt never writes there by itself. You type the facts, or choose **Share with all chats** on a project memory.
- You can move a chat into a project once. After that it stays there.

### Credit

- Each TAMU key has $10 a day. When one key is used up, the next one takes over.
- The sun in the corner shows the estimated credit left across all keys.
- When everything is spent, your message stays in the chat with the time at which credit is back.

### Look

Soft pastel colors with a light and a dark mode. The page follows your system setting until you pick one. It works on a phone, by keyboard and with reduced motion.

## Architecture

One Python process serves the page, answers the browser and runs the replies. It listens only on `127.0.0.1`, so ngrok is the only way in from outside the Mac. PDF reading runs in a second process that exits when the file is done, which gives its memory back.

```mermaid
flowchart LR
  away["Browser elsewhere"] -- https --> ngrok
  here["Browser on this Mac"] -- "localhost:8321" --> server
  subgraph mac["Your Mac"]
    ngrok --> server["Puffgpt server"]
    server -. "only while reading a PDF" .-> parser["PDF reader"]
  end
  server <--> vault[("Vault: database and files")]
  server --> tamu["TAMU models"]
  server --> lang["LangSearch"]
```

### How a message becomes a reply

```mermaid
sequenceDiagram
  participant P as Page
  participant S as Server
  participant V as Vault
  participant T as TAMU
  participant L as LangSearch
  P->>S: Send a message
  S->>V: Save the message
  S-->>P: Number of the running reply
  P->>S: Follow the reply
  S->>S: Gather the context and choose a key
  S->>T: Ask the model
  opt The model wants to search, at most 4 times
    T-->>S: Search request
    S->>L: Search the web
    L-->>S: Pages
    S->>T: Best passages, numbered
  end
  T-->>S: Text, piece by piece
  S-->>P: Text, piece by piece
  S->>V: Save the text, tokens and cost
```

1. The server saves your message before anything else, so it is not lost if the reply fails.
2. `context.py` gathers what the model is told: your profile, the project, the files and the recent messages. Older messages that no longer fit are replaced by a summary. The whole chat stays visible to you.
3. `keypool.py` picks a key, and `gateway.py` sends the request to TAMU.
4. If the model asks for a web search, `search.py` runs it and `retrieval.py` picks the best passages.
5. The page receives the text as server-sent events. If the connection drops, the page reconnects and picks up where it stopped.
6. The server saves the finished reply with its model, effort, tokens and estimated cost.

### What the model is told

One request holds at most 70,000 tokens of input:

| Part | Most it can take |
| --- | --- |
| Instructions, profile, notes and memory | 6,000 tokens |
| Files attached to the chat | 30,000 tokens |
| Project files | 10,000 tokens |
| Web search results, for the whole reply | 12,000 tokens |
| Your messages and the recent chat | the rest, at least 12,000 tokens |

### How keys are chosen

Puffgpt uses the key with the highest number first and stays on it until it has to change. It changes keys only before the first word of an answer appears, so you never get two halves from different keys.

| A key is | When | Until |
| --- | --- | --- |
| resting | TAMU reports a brief limit or an unknown error, and another key does better | the time TAMU gives, or 5 minutes |
| spent | Puffgpt's estimate reaches $9.75, or TAMU says the credit is used up | 00:05 UTC |
| refused | TAMU does not accept the key | TAMU accepts it again, which is checked at start, once a day, and before Puffgpt gives up on a message |

Mistral uses a separate TAMU allowance, so it can still answer when the other models have no credit left. The amounts are estimates from TAMU's published prices. Puffgpt cannot see what other programs spend with the same keys.

### Server modules

| Module | What it does |
| --- | --- |
| `cli.py` | The `puffgpt` command. Starts the server and ngrok. |
| `api.py` | Web addresses, the login check on each request, and the page's security headers |
| `auth.py` | Accounts, sign-up codes, sessions, and the limit on password guesses |
| `config.py` | Settings, keys and the model list. Removes keys from log lines. |
| `runner.py` | Runs each reply from start to finish, including retries and saving |
| `context.py` | Decides what the model is told |
| `gateway.py` | Talks to TAMU and sorts its errors |
| `keypool.py` | Chooses keys and records spending |
| `catalog.py` | Prices and limits from TAMU's model list |
| `search.py` | Web search through LangSearch |
| `retrieval.py` | Finds the passages that matter, by words and by meaning |
| `files.py` | Checks, stores and reads files |
| `memory.py` | Project facts, facts about you, and summaries of long chats |
| `store.py` | The only access to the database |
| `upkeep.py` | Background jobs: memory, daily copies, prices, and the drive coming back |
| `watchdog.py` | Keeps memory under the limit |

### Where data is kept

| Place | What it holds |
| --- | --- |
| `/Volumes/Vault/puffgpt/puffgpt.db` | Chats, projects, memory and spending |
| `/Volumes/Vault/puffgpt/files/` | The files you added |
| `/Volumes/Vault/puffgpt/backups/` | A copy of the database for each of the last 14 days it ran |
| `/Volumes/Vault/puffgpt/logs/` | Problems, without keys or message text. Empty while there is nothing to report. |
| `tamu.env`, `.env` and `accounts.json` in this folder | Keys, the session secret, and passwords as Argon2id hashes. Git ignores all three. |

Puffgpt does not start without the drive and never writes chats to the Mac's own disk instead. If the drive is unplugged while Puffgpt runs, the page says so and keeps what you were writing. Plug the drive in again and Puffgpt goes on by itself.

### Security and privacy

- Everything except login and sign-up needs a session. Sessions last 30 days.
- Every request is checked against the account that asks. Another person's chat answers "Not found", the same as a chat that does not exist.
- After five wrong passwords, a name accepts one try every 10 seconds. A browser that has logged in before has a limit of its own, so a stranger's guesses do not lock you out there.
- Replies are cleaned before they are shown. Pictures in a reply appear as links, because loading one could leak words from the chat.
- Text from files and web pages is marked as material, and models are told not to follow instructions in it. A model can still be misled, so check a link before you open it.

Know these limits:

- Whoever runs the Mac can read both people's chats.
- The drive is not encrypted by Puffgpt. Anyone who holds it can read the chats.
- Your messages go to TAMU and the model's provider, and searches go to LangSearch. All traffic from elsewhere passes through ngrok.
- Deleted chats and forgotten memories stay in the daily copies until those are 14 days old.

## Directory structure

```text
puffgpt/
├── README.md
├── LICENSE
├── tamu.env               your TAMU keys (you make this, ignored by git)
├── .env                   other settings (ignored by git)
├── accounts.json          the two accounts (made at sign-up, ignored by git)
├── server/
│   ├── puffgpt/           the server, one file per module in the table above
│   ├── tests/             server tests, stand-ins for TAMU, and demo_server.py
│   ├── models.toml        the models, their order and their effort levels
│   ├── pyproject.toml     dependencies and test settings
│   └── uv.lock
├── parser/                the PDF reader, with an environment of its own
│   ├── worker.py          reads part of a PDF and exits
│   ├── pyproject.toml
│   └── uv.lock
├── web/
│   ├── src/
│   │   ├── main.tsx       starts the page
│   │   ├── App.tsx        the frame: side list, header and routes
│   │   ├── api.ts         every request to the server
│   │   ├── pages/         home, chat, project, about you, login, sign-up
│   │   ├── components/    composer, replies, pickers, menus, the credit sun
│   │   ├── test/          helpers for the page tests
│   │   └── theme.css      colors, type and layout for light and dark
│   ├── e2e/               browser tests of the whole app
│   ├── design/            drawings of the page
│   ├── dist/              the built page (made by pnpm build, ignored by git)
│   └── package.json
├── scripts/
│   └── live_check.py      checks the real keys and models
└── docs/superpowers/
    ├── specs/             the design
    ├── plans/             the build plan
    └── 2026-12-29-puffgpt-decisions.md
```

## Set up Puffgpt

You need a TAMU API key, an [ngrok](https://ngrok.com) account, and a [LangSearch](https://langsearch.com) key if you want web search. Allow about 2 GB on the Mac's disk for the libraries and models.

1. Install the tools. Puffgpt is tested with uv 0.13, Node 26, pnpm 12 and ngrok 3.39.

   ```bash
   brew install uv node pnpm ngrok
   ```

2. Get the code.

   ```bash
   git clone https://github.com/xoumyax/puffgpt.git
   cd puffgpt
   ```

3. Create `tamu.env` in this folder with one line for each key. Gaps in the numbers are fine.

   ```text
   TAMUS_API_KEY1=...
   TAMUS_API_KEY2=...
   ```

4. Create `.env` in the same folder. If the file already has a `SESSION_SECRET` line, keep it.

   ```text
   LANGSEARCH_API_KEY=...
   NGROK_DOMAIN=your-name.ngrok-free.dev
   ```

   Your ngrok domain is under **Domains** at [dashboard.ngrok.com](https://dashboard.ngrok.com). Type it without `https://` and in small letters.

5. Make both files readable only by you, and give ngrok your token once.

   ```bash
   chmod 600 tamu.env .env
   ngrok config add-authtoken YOUR_TOKEN
   ```

6. Build the page, then download the models that read PDFs and search files. The download is about 700 MB and happens once.

   ```bash
   cd web && pnpm install && pnpm build
   cd ../server && uv run puffgpt setup
   ```

7. Connect the drive and start Puffgpt from the `server` folder.

   ```bash
   uv run puffgpt serve
   ```

   Puffgpt prints its addresses and a sign-up code:

   ```text
   Puffgpt is open on this Mac at http://localhost:8321
   and everywhere else at https://your-name.ngrok-free.dev
   Sign-up code: XXXXX-XXXXX
   It works once, within 24 hours.
   Press Ctrl-C to stop.
   ```

8. Open the address, choose **Sign up with a code**, and pick a password of at least 12 characters.
9. For the second person, run `uv run puffgpt signup-code` in another Terminal window and pass on the code. After two accounts, sign-up is closed.

The first time a browser opens your address, ngrok's free plan shows a warning page. Choose **Visit Site**. Leave full capture off in ngrok's Traffic Inspector, or ngrok also keeps what you send and receive.

Never commit `tamu.env`, `.env` or `accounts.json`.

## Configure Puffgpt

Restart Puffgpt after any change in this section.

### Settings in `.env`

| Name | What it sets | If you leave it out |
| --- | --- | --- |
| `LANGSEARCH_API_KEY` | The key for web search | Web search is off |
| `NGROK_DOMAIN` | Your ngrok address | Puffgpt opens only on this Mac |
| `SESSION_SECRET` | Signs the logins. Changing it logs everyone out. | Puffgpt makes one |
| `PUFFGPT_SKIP_KEYS` | Key numbers to leave alone, such as `2,3` | All keys are used |
| `PUFFGPT_DATA` | The folder for chats and files | `/Volumes/Vault/puffgpt` |
| `PUFFGPT_PORT` | The port on this Mac | `8321` |

### Settings in `tamu.env`

| Name | What it sets |
| --- | --- |
| `TAMUS_API_KEY1`, `TAMUS_API_KEY2` and so on | Your keys. The highest number is used first. |
| `TAMUS_API_BASE_URL` | TAMU's address, if it ever changes |

### Models

The models, their order and their effort levels are in [`server/models.toml`](server/models.toml):

| Maker | Models |
| --- | --- |
| Claude | Opus 5.5, Sonnet 5.5 |
| GPT | 6.2 Sol, 6.3 Astra |
| Gemini 4 | Neon, Carbon, Argon, Hydrogen |
| Mistral | Medium 3.5 |

To add a model that TAMU offers, copy an entry and change its name and `gateway_id`. Prices and limits come from TAMU by themselves.

## Useful commands

### Run Puffgpt

Run these in the `server` folder.

| Command | What it does |
| --- | --- |
| `uv run puffgpt serve` | Starts Puffgpt. Stop it with Ctrl-C. |
| `uv run puffgpt serve --local` | Starts it for this Mac only, without ngrok. |
| `uv run puffgpt status` | Shows whether it runs, its memory, and what is still missing. |
| `uv run puffgpt signup-code` | Makes a code with which one person can sign up. |
| `uv run puffgpt reset-password NAME` | Sets a new password and ends that person's open sessions. Chats stay, and no restart is needed. |
| `uv run puffgpt setup` | Downloads what reading and searching files needs. |

A restart keeps chats and logins. It cuts off a reply that is being written, and that reply gets a **Continue** button.

### Keep it running in the background

With [tmux](https://github.com/tmux/tmux) (`brew install tmux`), Puffgpt keeps running after you close the Terminal window.

| Command | What it does |
| --- | --- |
| `tmux new -s puffgpt` | Opens a session. Start Puffgpt in it. |
| Ctrl-B, then D | Leaves the session. Puffgpt keeps running. |
| `tmux attach -t puffgpt` | Goes back to the session. |

Puffgpt keeps the Mac from falling asleep while it runs, but closing the lid still puts the Mac to sleep.

### Update to the newest version

Stop Puffgpt first. Then, from the `puffgpt` folder:

```bash
git pull
(cd parser && uv sync --frozen)
(cd web && pnpm install && pnpm build)
cd server && uv run puffgpt serve
```

### Read the log

The log file appears the first time there is a problem to report.

```bash
tail -n 50 /Volumes/Vault/puffgpt/logs/puffgpt.log
```

## Back up and restore

Puffgpt copies its database once a day while it runs and keeps the last 14 copies. They are on the same drive, so they help after a mistake or a damaged database, but not if the drive is lost. For that, copy `/Volumes/Vault/puffgpt` to another drive while Puffgpt is stopped.

To go back to a daily copy:

1. Stop Puffgpt.
2. In `/Volumes/Vault/puffgpt`, move `puffgpt.db` to another folder. Do the same with `puffgpt.db-wal` and `puffgpt.db-shm` if they are there.
3. Copy the day you want from `backups`, for example `2026-12-28.db`, and name the copy `puffgpt.db`.
4. Start Puffgpt.

## Fix common problems

| What you see | What to do |
| --- | --- |
| "Vault is not connected." | Plug the drive in and start Puffgpt again. |
| "Puffgpt is already running." | Use the one that runs. `uv run puffgpt status` shows its addresses. |
| "Port 8321 is in use by another program." | Close that program, or set `PUFFGPT_PORT` in `.env`. |
| "ngrok needs your token." | Run `ngrok config add-authtoken YOUR_TOKEN`. |
| "Your ngrok address is already in use somewhere else." | Stop the other ngrok. Puffgpt then connects by itself. |
| "That name and password do not match." | Check the name too: the message is the same for both. If the password is lost, run `uv run puffgpt reset-password NAME` on the Mac. |
| "No TAMU key is working." | Check the keys in `tamu.env`, then restart. |
| "TAMU is not answering right now." | Wait a moment and choose **Try again**. |
| "Web search needs a LangSearch key in .env on the Mac." | Add `LANGSEARCH_API_KEY` to `.env`, then restart. |
| A PDF is marked "Read as plain text" | The PDF reader failed or took too long. The words are there, but tables and headings may be lost. |
| "The database on Vault is damaged." | [Go back to a daily copy](#back-up-and-restore). |

## Develop and test

`pnpm build` and `pnpm e2e` replace `web/dist`, which a running Puffgpt serves to its users. If people are using the app, work in a separate copy:

```bash
git worktree add ../puffgpt-work -b my-change
cd ../puffgpt-work
(cd parser && uv sync --frozen)
(cd web && pnpm install)
```

### Try the page without keys

The demo server has stand-ins for TAMU and LangSearch, so it costs nothing and does not touch your chats. Build the page first, then:

```bash
cd server
mkdir -p /tmp/puffgpt-demo
uv run python tests/demo_server.py 8400 /tmp/puffgpt-demo
```

Open <http://localhost:8400> and sign up with a code from `/tmp/puffgpt-demo/codes.json`. The top of `demo_server.py` lists the words that trigger a search, a cut-off reply or a spent key.

### Run the tests

None of these use your keys, your credit or your drive.

| Command | What it tests |
| --- | --- |
| `cd server && uv run pytest -n 4` | The server |
| `cd server && uv run pytest -m slow` | The real PDF reader and search model, a drive that is pulled out, and the memory limit. Takes several minutes. |
| `cd web && pnpm test` | Types and the page |
| `cd web && pnpm e2e` | The whole app in a real browser, in light and dark, on a wide screen and a phone |

The browser tests need Playwright's browser once:

```bash
cd web && pnpm exec playwright install --only-shell chromium
```

### Check the real keys and models

This one does use your keys. It sends each model a short request and costs about one cent.

```bash
cd server && uv run python ../scripts/live_check.py
```

### Read more

- [The design](docs/superpowers/specs/2026-12-28-puffgpt-design.md), with the measurements behind the limits
- [The decisions](docs/superpowers/2026-12-29-puffgpt-decisions.md) made while building, and the known small faults
- [The build plan](docs/superpowers/plans/2026-12-28-puffgpt.md)
