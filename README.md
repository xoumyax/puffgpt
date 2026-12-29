# Puffgpt

A private chat app for two people that runs on your Mac. It is for everyday questions, proposals, statements of purpose, emails, resumes, simple web searches and basic programming.

- Nine models through your TAMU keys: Claude, GPT, Gemini and Mistral. When one key's daily credit is used up, the next key takes over.
- Low, medium or high effort for each chat.
- Web search with sources, through LangSearch.
- PDF, TXT and MD files up to 10 MB. Only the text of a PDF is read, not its pictures.
- Projects with their own instructions, notes, files and memory. Only the basics on "About you" are shared between projects.
- Two accounts. Chats, projects, files and memory are private to each person. The credit is shared.

Everything together is kept under 5 GB of memory.

## Set up

You need [uv](https://docs.astral.sh/uv/), Node with [pnpm](https://pnpm.io), and [ngrok](https://ngrok.com): `brew install uv node pnpm ngrok`.

1. Put your TAMU keys in `tamu.env` in this folder:

   ```
   TAMUS_API_KEY1=...
   TAMUS_API_KEY2=...
   ```

2. Put the rest in `.env` in this folder. The file may already exist with a `SESSION_SECRET` line. Keep that line.

   ```
   LANGSEARCH_API_KEY=...
   NGROK_DOMAIN=your-name.ngrok-free.dev
   ```

   The ngrok domain is under Domains at [dashboard.ngrok.com](https://dashboard.ngrok.com). Copy your token from the same place and run `ngrok config add-authtoken YOUR_TOKEN` once.

3. Build the page, then download the models that read PDFs and search files. They take about 700 MB, once.

   ```
   cd web && pnpm install && pnpm build
   cd ../server && uv run puffgpt setup
   ```

Git ignores `tamu.env`, `.env` and `accounts.json`. Never commit them.

## Use it every day

Run these in the `server` folder.

| Command | What it does |
|---|---|
| `uv run puffgpt serve` | Starts Puffgpt. Stop it with Ctrl-C. |
| `uv run puffgpt serve --local` | Starts it for this Mac only, without ngrok. |
| `uv run puffgpt status` | Shows whether it runs, its memory, and what is still missing. |
| `uv run puffgpt signup-code` | Makes a code with which one person can sign up. |
| `uv run puffgpt reset-password NAME` | Sets a new password and ends that person's open sessions. |

The page is at http://localhost:8321 on this Mac, and at your ngrok address everywhere else.

**Signing up.** The first start prints a sign-up code. Make another one for the second person. A code works once, within 24 hours. After two accounts, sign-up is closed.

**Staying reachable.** Puffgpt keeps the Mac from falling asleep while it runs, but closing the lid still puts the Mac to sleep.

**ngrok's free plan** shows a warning page the first time a browser opens your address. Choose Visit Site. All traffic passes through ngrok. Leave full capture off in ngrok's Traffic Inspector, or ngrok will also keep what you send and receive.

## Credit

Each TAMU key has $10 a day. Puffgpt stops using a key at $9.75 of its own estimate, or earlier if TAMU says the credit is used up. The sun in the corner shows what is left of all keys together. When everything is spent, your message stays in the chat with the time at which credit is back.

To leave out keys that TAMU refuses, remove them from `tamu.env` or list their numbers in `.env`: `PUFFGPT_SKIP_KEYS=2,3`.

## Where things are kept

Chats, files and memory are in `/Volumes/Vault/puffgpt`:

| | |
|---|---|
| `puffgpt.db` | chats, projects, memory and spending |
| `files/` | the files you added |
| `backups/` | a copy of the database for each of the last 14 days it ran |
| `logs/` | errors, without keys or message text |

Keys, passwords (as hashes) and the session secret stay in this folder on the Mac. The drive is not encrypted, so anyone who holds it can read the chats. Whoever runs the Mac can read both people's chats.

Deleted chats and forgotten memories stay in the daily copies until those are 14 days old.

### If Vault is not connected

Puffgpt does not start without Vault, and never writes to the Mac's own disk instead. If the drive is unplugged while Puffgpt runs, the page says so and keeps what you were writing. Plug the drive in again and it goes on by itself.

### Go back to a daily copy

The copies are on the same drive. They help after a mistake or a damaged database, not if the drive is lost.

1. Stop Puffgpt.
2. In `/Volumes/Vault/puffgpt`, move `puffgpt.db` and, if they are there, `puffgpt.db-wal` and `puffgpt.db-shm` to another folder.
3. Copy the day you want from `backups`, for example `2026-12-28.db`, and name the copy `puffgpt.db`.
4. Start Puffgpt.

## Change the models

The models, their order and their effort levels are in `server/models.toml`. Start Puffgpt again after a change.

## Tests

None of these use your keys, your credit or Vault.

```
cd server && uv run pytest -n 4        # the server
cd server && uv run pytest -m slow     # the real PDF reader, search model and memory limit, several minutes
cd web && pnpm test                    # the page
cd web && pnpm e2e                     # everything together in a real browser
```

The browser tests need Playwright's browser once: `cd web && pnpm exec playwright install --only-shell chromium`.

`cd server && uv run python ../scripts/live_check.py` checks every key and model against TAMU. It costs about one cent.

The design is in `docs/superpowers/specs`, and the drawings of the page in `web/design`.
