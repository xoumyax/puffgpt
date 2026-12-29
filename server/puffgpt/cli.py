"""The puffgpt command: start the server and ngrok, let people in, and look at how it is doing."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from getpass import getpass
from logging.handlers import RotatingFileHandler
from pathlib import Path

import psutil

from .auth import MOST_PEOPLE, Accounts, Refused
from .config import Settings, load_settings, scrub, where
from .store import AlreadyRunning, VaultMissing
from .watchdog import EVERY, LIMIT, Watchdog, memory_of

log = logging.getLogger(__name__)

LONGEST_WAIT = 60
NGROK_PROBLEMS = {
    "4018": "ngrok needs your token. Copy it from https://dashboard.ngrok.com and run: ngrok config add-authtoken YOUR_TOKEN",
    "105": "ngrok did not accept your token. Copy it again and run: ngrok config add-authtoken YOUR_TOKEN",
    "107": "ngrok did not accept your token. Copy it again and run: ngrok config add-authtoken YOUR_TOKEN",
    "334": "Your ngrok address is already in use somewhere else. Stop the other ngrok and this one will connect by itself.",
}
MODELS = ("docling-project--docling-layout-heron", "docling-project--docling-models", "Qdrant--bge-small-en-v1.5-onnx-Q")


def _say(words: str) -> None:
    print(words, flush=True)


# Logs

class _Plain(logging.Formatter):
    """No keys, and for errors only their kind and place: their words may repeat what someone wrote."""

    def format(self, record: logging.LogRecord) -> str:
        line = f"{self.formatTime(record)} {record.levelname} {record.name}: {record.getMessage()}"
        if record.exc_info and record.exc_info[1]:
            line += f" ({type(record.exc_info[1]).__name__} at {where(record.exc_info[1])})"
        return scrub(line)


class _VaultLog(RotatingFileHandler):
    """Loses lines while the drive is away, and opens the file again once it is back."""

    def handleError(self, record: logging.LogRecord) -> None:
        stream, self.stream = self.stream, None
        try:
            if stream:
                stream.close()
        except (OSError, ValueError):
            pass


def set_up_logs(folder: Path) -> logging.Handler:
    handler = _VaultLog(folder / "puffgpt.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8", delay=True)
    handler.setFormatter(_Plain())
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.WARNING)
    logging.getLogger("puffgpt").setLevel(logging.INFO)
    return handler


# What is running, so that "status" and the next start can find it

class _Running:
    def __init__(self, settings: Settings) -> None:
        self._path = settings.accounts.with_name("running.json")

    def read(self) -> dict:
        try:
            return json.loads(self._path.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def note(self, **facts: object) -> None:
        text = json.dumps(self.read() | facts)
        with os.fdopen(os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(text)

    def clear(self) -> None:
        self._path.unlink(missing_ok=True)

    def process(self, part: str) -> psutil.Process | None:
        """The process that was noted, unless its number now belongs to another program."""
        noted = self.read().get(part)
        try:
            found = psutil.Process(noted["pid"]) if noted else None
            return found if found and abs(found.create_time() - noted["started"]) < 1 else None
        except psutil.Error:
            return None

    @staticmethod
    def facts(pid: int) -> dict:
        return {"pid": pid, "started": psutil.Process(pid).create_time()}

    def stop_left_behind(self) -> None:
        """An ngrok that outlived a server that was killed. It would keep the address to itself."""
        left = self.process("ngrok")
        if left:
            left.terminate()
            try:
                left.wait(3)
            except psutil.TimeoutExpired:
                left.kill()
        self.clear()


# ngrok

class Tunnel:
    def __init__(
        self, domain: str, port: int, say: Callable[[str], None] = _say, started: Callable[[int], None] = lambda _: None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        # Without --inspect=false ngrok keeps every request, passwords included, for its page on port 4040
        self.command = ["ngrok", "http", f"--url=https://{domain}", "--inspect=false", "--log=stdout", "--log-format=json",
                        f"127.0.0.1:{port}"]
        self._say, self._started, self._sleep = say, started, sleep
        self._told: set[str] = set()

    async def run(self) -> None:
        wait = 1
        while True:
            began = time.monotonic()
            try:
                await self._once()
            except FileNotFoundError:
                self._say("ngrok is not installed, so Puffgpt is only open on this Mac. Run: brew install ngrok")
                return
            if time.monotonic() - began > LONGEST_WAIT:
                wait = 1
            log.warning("ngrok stopped. Starting it again in %s s", wait)
            await self._sleep(wait)
            wait = min(wait * 2, LONGEST_WAIT)

    async def _once(self) -> None:
        # In a session of its own, so that Ctrl-C reaches only the server, which then stops ngrok
        process = await asyncio.create_subprocess_exec(
            *self.command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            self._started(process.pid)
            rest = b""
            while part := await process.stdout.read(65536):
                rest += part
                for code in re.findall(rb"ERR_NGROK_(\d+)\b(?=.)", rest, re.DOTALL):
                    self._explain(code.decode())
                rest = rest[-40:]
            await process.wait()
        finally:
            if process.returncode is None:
                process.terminate()
                try:
                    async with asyncio.timeout(3):
                        await process.wait()
                except TimeoutError:
                    process.kill()

    def _explain(self, code: str) -> None:
        """Only the number is used: ngrok's own words can repeat the token."""
        if code not in self._told:
            self._told.add(code)
            log.warning("ngrok reported error %s", code)
            self._say(NGROK_PROBLEMS.get(code, f"ngrok reported a problem: https://ngrok.com/docs/errors/err_ngrok_{code}"))


# Commands

def _serve(settings: Settings, local: bool) -> int:
    import uvicorn

    from .api import create_app
    from .upkeep import Upkeep, every

    running = _Running(settings)
    try:
        app = create_app(settings)
    except VaultMissing:
        _say("Vault is not connected. Plug it in and run puffgpt serve again.")
        return 1
    except AlreadyRunning:
        _say("Puffgpt is already running.")
        return 1
    door = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    door.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        door.bind(("127.0.0.1", settings.port))
    except OSError:
        app.state.parts.store.close()
        _say(f"Port {settings.port} is in use by another program. Close it and run puffgpt serve again.")
        return 1

    set_up_logs(settings.data / "logs")
    running.stop_left_behind()
    running.note(server=running.facts(os.getpid()), local=local or not settings.ngrok_domain)
    if shutil.which("caffeinate"):
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())], stdin=subprocess.DEVNULL, start_new_session=True)

    parts = app.state.parts
    dog = Watchdog(parts.files.parser, parts.embedder, lambda: memory_of(os.getpid()))

    async def memory() -> None:
        await asyncio.to_thread(dog.tick)

    app.state.beside += [*Upkeep(parts, _say).jobs(), lambda: every(EVERY, memory)]
    _say(f"Puffgpt is open on this Mac at http://localhost:{settings.port}")
    if not local and settings.ngrok_domain:
        tunnel = Tunnel(settings.ngrok_domain, settings.port, started=lambda pid: running.note(ngrok=running.facts(pid)))
        app.state.beside.append(tunnel.run)
        _say(f"and everywhere else at https://{settings.ngrok_domain}")
    elif not local:
        _say("To open it elsewhere too, add NGROK_DOMAIN to .env and start again.")
    if not parts.accounts.people:
        _tell_code(parts.accounts)
    _say("Press Ctrl-C to stop.")

    class Server(uvicorn.Server):
        @contextmanager
        def capture_signals(self) -> Iterator[None]:
            """Also closing the Terminal window ends in a clean stop."""
            for sign in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                asyncio.get_running_loop().add_signal_handler(sign, self.handle_exit, sign, None)
            yield

    server = Server(uvicorn.Config(app, log_config=None, access_log=False, server_header=False, proxy_headers=False,
                                   timeout_graceful_shutdown=3))
    try:
        asyncio.run(server.serve(sockets=[door]))
    finally:
        running.clear()
    return 0


def _tell_code(accounts: Accounts) -> int:
    code = accounts.new_code()
    if code is None:
        _say("Both accounts exist.")
        return 1
    _say(f"Sign-up code: {code}\nIt works once, within 24 hours.")
    return 0


def _reset(accounts: Accounts, name: str) -> int:
    try:
        if not accounts.has(name):
            raise Refused(404, "Nobody has that name.")
        password = getpass("New password: ")
        if getpass("The same again: ") != password:
            raise Refused(422, "Those two did not match.")
        accounts.reset_password(name, password)
    except Refused as refused:
        _say(str(refused))
        return 1
    _say("Password changed. Every open session of that account has ended.")
    return 0


def _models_ready(repo: Path) -> bool:
    from huggingface_hub.constants import HF_HUB_CACHE

    return (repo / "parser/.venv/bin/python").exists() and all((Path(HF_HUB_CACHE) / f"models--{m}").is_dir() for m in MODELS)


def _status(settings: Settings, accounts: Accounts) -> int:
    running = _Running(settings)
    server = running.process("server")
    if server:
        away = "" if running.read()["local"] else f" and https://{settings.ngrok_domain}"
        sizes = memory_of(server.pid)
        parts = ", ".join(f"{part} {size / 1e6:.0f} MB" for part, size in sizes.items())
        _say(f"Puffgpt is running at http://localhost:{settings.port}{away}")
        _say(f"Memory: {sum(sizes.values()) / 1e9:.2f} GB, kept under {LIMIT / 1e9:.1f} GB ({parts})")
    else:
        _say("Puffgpt is not running. Start it with: puffgpt serve")
    connected = settings.mount is None or os.path.ismount(settings.mount)
    _say(f"Vault: {'connected' if connected else 'not connected'}")
    _say(f"Accounts: {len(accounts.people)} of {MOST_PEOPLE}")
    _say(f"TAMU keys: {len(settings.keys)}")
    _say(f"Web search: {'ready' if settings.langsearch_key else 'add LANGSEARCH_API_KEY to .env'}")
    _say(f"PDF reading and file search: {'ready' if _models_ready(settings.repo) else 'run puffgpt setup'}")
    return 0


def _setup(settings: Settings) -> int:
    """Downloads what reading and searching files needs, about 700 MB, once."""
    from .retrieval import Embedder

    parser = settings.repo / "parser"
    python = parser / ".venv/bin/python"
    if not python.exists():
        _say("Installing the PDF reader")
        subprocess.run(["uv", "sync", "--frozen"], cwd=parser, check=True)
    _say("Getting the PDF models")
    subprocess.run([python, "-I", parser / "worker.py", "fetch"], check=True)
    _say("Getting the search model")
    Embedder().embed(["ready"])
    _say("Everything is ready. Start with: puffgpt serve")
    return 0


def main(argv: list[str] | None = None, repo: Path | None = None) -> int:
    parser = argparse.ArgumentParser(prog="puffgpt", description="Private chat for two people, on this Mac.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")
    serve = commands.add_parser("serve", help="start Puffgpt, and stop it with Ctrl-C")
    serve.add_argument("--local", action="store_true", help="only on this Mac, without ngrok")
    commands.add_parser("signup-code", help="make a code with which one person can sign up")
    commands.add_parser("reset-password", help="set a new password for someone").add_argument("name")
    commands.add_parser("status", help="show whether it runs and how much memory it uses")
    commands.add_parser("setup", help="download the models for reading and searching files")
    asked = parser.parse_args(argv)

    settings = load_settings(repo or Path(__file__).parents[2])
    if asked.command == "serve":
        return _serve(settings, asked.local)
    if asked.command == "setup":
        return _setup(settings)
    accounts = Accounts(settings.accounts, settings.session_secret)
    if asked.command == "signup-code":
        return _tell_code(accounts)
    if asked.command == "reset-password":
        return _reset(accounts, asked.name)
    return _status(settings, accounts)


if __name__ == "__main__":
    sys.exit(main())
