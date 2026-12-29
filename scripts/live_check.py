"""Hand-run check against the real TAMU gateway. It spends real credit.

  cd server && uv run python ../scripts/live_check.py            keys, every model, one tool call each
  cd server && uv run python ../scripts/live_check.py --effort   also measures whether effort does anything
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from pathlib import Path

import httpx

from puffgpt.config import load_models, load_settings, scrub
from puffgpt.gateway import Done, Gateway, GatewayError, Text

ROOT = Path(__file__).parents[1]
TOOL = [{"type": "function", "function": {
    "name": "web_search", "description": "Search the web.",
    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}}]
PROBLEMS = [
    "How many positive integers below 1000 are divisible by exactly two of 4, 6 and 9? Give the number and one line of reasoning.",
    "Five people sit in a row. Ann is not at an end. Ben is directly left of Cal. Dee is not next to Ann. "
    "Eve is somewhere right of Dee. List every possible order.",
    "A tank fills through pipe A in 6 hours and pipe B in 9 hours, and drains through C in 12 hours. A opens at 08:00, "
    "B at 09:30, C at 10:00. When is it full, to the minute?",
]


async def ask(gateway, key, model, effort, words, tools=None, max_tokens=None):
    text, done = "", None
    async for event in gateway.stream(key, model, effort, [{"role": "user", "content": words}], tools, max_tokens):
        if isinstance(event, Text):
            text += event.text
        elif isinstance(event, Done):
            done = event
    return text, done


async def main() -> int:
    options = argparse.ArgumentParser()
    options.add_argument("--effort", action="store_true")
    options.add_argument("--keys", type=int, nargs="*", default=[], help="key numbers to use for the model checks")
    options = options.parse_args()
    settings, models = load_settings(ROOT), load_models(ROOT / "server/models.toml")
    spent, failed, prices = 0.0, 0, {}

    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=20)) as http:
        gateway = Gateway(settings.base_url, http)

        async def check_key(key):
            try:
                return key, await gateway.models(key), "OK"
            except GatewayError as error:
                return key, None, f"{error.failure}: {error.message}"

        working = []
        for key, found, words in await asyncio.gather(*map(check_key, settings.keys)):
            print(f"key {key.number:>2}  {words}")
            if found:
                working.append(key)
                prices = prices or found
        chosen = [k for k in working if not options.keys or k.number in options.keys]
        if not chosen:
            print("No working key.")
            return 1

        def cost(model, sent, made):
            info = prices[model.gateway_id]
            return (sent * info.price_in + made * info.price_out) / 1e6

        async def check_model(n, model):
            nonlocal spent
            key, effort, out = chosen[n % len(chosen)], next(iter(model.efforts)), []
            for label, words, tools in (
                ("reply", "Reply with the single word: ready", None),
                ("search", "Use the search tool to look up the current weather in Oslo.", TOOL),
            ):
                started = time.monotonic()
                try:
                    _, done = await ask(gateway, key, model, effort, words, tools)
                    spent += cost(model, done.tokens_in, done.tokens_out)
                    good = bool(done.calls) if tools else True
                    out.append(f"{label} {'OK' if good else 'NO CALL'} {time.monotonic() - started:.0f}s")
                except GatewayError as error:
                    out.append(f"{label} {error.failure}: {error.message[:120]}")
            info = prices[model.gateway_id]
            return model.name, out, f"${info.price_in:.2f}/${info.price_out:.2f} {info.allowance}"

        for name, out, price in await asyncio.gather(*(check_model(n, m) for n, m in enumerate(models.values()))):
            failed += sum(" OK " not in o for o in out)
            print(f"{name:<20} {price:<24} {'; '.join(out)}", flush=True)

        if options.effort:
            room, results = asyncio.Semaphore(6 * len(chosen)), {}

            async def measure(n, model, effort, words):
                nonlocal spent
                async with room:
                    try:
                        _, done = await ask(gateway, chosen[n % len(chosen)], model, effort, words, max_tokens=5000)
                        sent, made = done.tokens_in, done.tokens_out
                    except GatewayError as error:
                        if not error.ran_out:
                            results.setdefault((model.slug, effort), []).append(None)
                            return
                        sent, made = error.tokens_in, error.tokens_out
                    spent += cost(model, sent, made)
                    results.setdefault((model.slug, effort), []).append(made)

            # A model with a plain on/off switch needs no measuring
            measured = [m for m in models.values() if m.efforts["low"] == "low"]
            jobs = [(m, e, p) for _ in range(3) for p in PROBLEMS for e in ("low", "high") for m in measured]
            await asyncio.gather(*(measure(n, *job) for n, job in enumerate(jobs)))
            print("\neffort: median output tokens, low then high")
            for model in measured:
                low, high = ([v for v in results.get((model.slug, e), []) if v is not None] for e in ("low", "high"))
                if len(low) < 6 or len(high) < 6:
                    print(f"{model.name:<20} too few results ({len(low)} and {len(high)} of 9)")
                    continue
                a, b = statistics.median(low), statistics.median(high)
                capped = sum(v >= 4990 for v in high)
                print(f"{model.name:<20} {a:>6.0f} {b:>6.0f}  x{b / a:.2f}  {'works' if b >= 1.25 * a else 'may ignore effort'}"
                      f"{f'  ({capped} of {len(high)} hit the 5,000 limit)' if capped else ''}")
            print("\nother address for GPT effort")
            for slug in ("gpt-6.2-sol", "gpt-6.3-astra"):
                for path in ("/openai/v1/responses", "/api/v1/responses"):
                    answer = await http.post(
                        settings.base_url + path, timeout=60,
                        headers={"Authorization": f"Bearer {chosen[0].secret}"},
                        json={"model": models[slug].gateway_id, "input": "Say ready.", "reasoning": {"effort": "high"},
                              "max_output_tokens": 2000})
                    print(f"{slug:<14} {path:<22} {answer.status_code} {scrub(answer.text)[:90]!r}")
    print(f"\nestimated cost ${spent:.2f}; {failed} failed")
    return 1 if failed else 0


async def limited() -> int:
    try:
        async with asyncio.timeout(300):
            return await main()
    except TimeoutError:
        print("Stopped after 5 minutes.")
        return 1


sys.exit(asyncio.run(limited()))
