"""The real server with stand-ins for TAMU, LangSearch and the search model, for trying the page by hand and by Playwright.

  python tests/demo_server.py PORT FOLDER           data goes to FOLDER, which also gets codes.json with two sign-up codes
  python tests/demo_server.py PORT FOLDER --real    with the real search model, for measuring memory
  python tests/demo_server.py PORT FOLDER --behind N    listens on port N, for a relay that is on PORT

What a message says decides what happens: "search" looks on the web, "slowly" writes slowly, "cut" stops half-way,
"refuse" fails, "spend everything" uses up every key, "what do you know" repeats the memories that came with the message.
"""

import json
import sys
import time
from pathlib import Path

import httpx
import uvicorn
from fake_embedder import FakeEmbedder
from fake_gateway import FakeGateway, cut_after, error, error200, reply, tool

from puffgpt import api
from puffgpt.config import ApiKey, Settings

DRAFT = """Here is a shorter opening. It now leads with what you found, and the river stays as the reason you care.

```draft
The river I grew up beside turned green every spring, and in my master's thesis I found out why. I traced the bloom to \
runoff from upstream fields, then built a model that warns towns before it arrives.

I want to spend my doctorate making that warning earlier.
```

Your second paragraph is a good place for the field site."""
FOUND = "The programme is still listed for next summer, and its page asks applicants to name a field site. [1] Others ask for a letter first. [2][3]"
EVERYTHING = """## What changed

1. The **opening** is shorter.
2. The *dates* are gone.

| Part | Before | After |
|---|---:|---:|
| Opening | 120 | 64 |
| Aims | 300 | 280 |

> Keep the last line as it is.

```python
def total(rows):
    # adds up the budget
    return sum(row["cost"] for row in rows if row["kind"] != "travel")
```

See [the guide](https://example.org/guide) or `total(rows)`."""


class Outside(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.tamu = FakeGateway()
        self.tamu.otherwise = self.answer
        self.tamu.quiet = lambda body: reply("Prefers short openings\nResearch focus is river ecology" if "already known" in str(body) else "Opening paragraph for SOP")
        self.spent = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.langsearch.com":
            return await self.tamu.handle_async_request(request)
        pages = [{"id": str(n), "name": title, "url": f"https://www.{site}/{n}", "displayUrl": None, "highlights": [], "datePublished": None,
                  "text": f"{title}. Applicants name a field site in their letter."}
                 for n, (title, site) in enumerate([("Summer fieldwork", "example.edu"), ("River ecology programme", "example.org"),
                                                    ("How to apply for fieldwork", "rivers.example.net")])]
        if json.loads(request.content)["count"] == 50:
            pages += [{**pages[0], "id": str(n), "url": f"https://site{n}.example/", "text": f"Field site {n} floods in spring. " * 400}
                      for n in range(3, 50)]
        return httpx.Response(200, json={"code": 200, "msg": None, "data": {"_type": "SearchResponse", "webPages": {"value": pages}}})

    def answer(self, body: dict):
        said = [m for m in body["messages"] if m["role"] == "user"][-1]["content"].lower()
        if "spend everything" in said:
            return error200("Budget has been exceeded")
        if body["messages"][-1]["role"] == "tool":
            return reply(FOUND, tokens=(3000, 60))
        if "what do you know" in said:
            before = str([m["content"] for m in body["messages"] if m["role"] == "system"])
            return reply("I know: " + ", ".join(w for w in ("the blue heron", "the red kite") if w in before))
        if "search" in said and body.get("tools"):
            return tool("summer river fieldwork programme")
        if "refuse" in said:
            return error(400, "The prompt was refused")
        if "cut" in said:
            return cut_after("Dear Professor Lee, I am writing to")
        if "continue exactly" in str(body["messages"][-1]).lower():
            return reply(" ask about your lab.", tokens=(100, 10))
        answer = reply(EVERYTHING if "show everything" in said else DRAFT, tokens=(1200, 9000), think=20 if "slowly" in said else 0)
        answer.pause = 0.05 if "slowly" in said else 0.001
        return answer


def main() -> None:
    port, folder = int(sys.argv[1]), Path(sys.argv[2])
    if "--real" not in sys.argv:
        api.Embedder = FakeEmbedder
    repo = Path(__file__).parents[2]
    settings = Settings(
        repo=repo, data=folder / "data", mount=None, base_url="https://gateway.example",
        keys=tuple(ApiKey(n, f"sk-fake-{n}") for n in (10, 9, 8, 7, 4, 1)), langsearch_key="ls-fake", ngrok_domain=None,
        accounts=folder / "accounts.json", session_secret="s" * 43, port=port)
    app = api.create_app(settings, http=httpx.AsyncClient(transport=Outside()), clock=time.time)
    accounts = app.state.parts.accounts
    (folder / "codes.json").write_text(json.dumps([accounts.new_code(), accounts.new_code()]))
    listen = int(sys.argv[sys.argv.index("--behind") + 1]) if "--behind" in sys.argv else port
    uvicorn.run(app, host="127.0.0.1", port=listen, log_level="warning")


main()
