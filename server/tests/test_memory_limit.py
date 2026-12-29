"""The whole app under its heaviest load, with the real PDF reader and the real search model."""

import faulthandler
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from sample_pdfs import pdf, prose, table

from puffgpt.watchdog import memory_of

HERE = Path(__file__).parent
MOST_BYTES = 10 * 1024 * 1024


def figure(width: int = 180, height: int = 132) -> str:
    """A grey picture, different on every page, written into the page itself."""
    return f"q 360 0 0 250 120 60 cm BI /W {width} /H {height} /CS /G /BPC 8 /F /AHx ID {os.urandom(width * height).hex()}> EI Q\n"


def big_pdf() -> bytes:
    return pdf([(table() if n % 10 == 0 else prose(n, 20)) + figure() for n in range(1, 201)])


@pytest.fixture
def server(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = subprocess.Popen([sys.executable, str(HERE / "demo_server.py"), str(port), str(tmp_path), "--real"])
    address = f"http://127.0.0.1:{port}"
    try:
        until(lambda: (tmp_path / "codes.json").exists() and up(address), 20)
        yield process.pid, address, json.loads((tmp_path / "codes.json").read_text())
    finally:
        process.terminate()
        process.wait(10)


def until(ready, seconds):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "took too long"
        time.sleep(0.05)


def up(address):
    try:
        httpx.get(address)
        return True
    except httpx.TransportError:
        return False


@pytest.mark.slow
def test_everything_at_once_stays_under_5_gb(server):
    faulthandler.cancel_dump_traceback_later()  # 200 pages take longer than the time that any other test gets
    pid, address, codes = server
    page = httpx.Client(base_url=address, headers={"Origin": address}, timeout=60)
    answer = page.post("/api/signup", json={"name": "Ann", "password": "river stones 2027", "code": codes[0]})
    page.headers["Cookie"] = answer.headers["set-cookie"].split(";")[0]

    def ok(method, path, **more):
        got = page.request(method, path, **more)
        assert got.status_code == 200, got.text
        return got.json()

    book, talk, web = (ok("POST", "/api/chats", json={"project_id": None})["id"] for _ in range(3))
    ok("PATCH", f"/api/chats/{web}", json={"web": True, "results": 50})
    data = big_pdf()
    assert 9.8e6 < len(data) < MOST_BYTES

    seen, done = [], threading.Event()

    def watch():
        while not done.wait(0.1):
            seen.append(memory_of(pid))

    watcher = threading.Thread(target=watch)
    watcher.start()
    try:
        began = time.monotonic()
        file = ok("POST", "/api/files", data={"chat_id": book}, files={"file": ("book.pdf", data)})["id"]
        rounds = 0

        def finish(chat):
            until(lambda: ok("GET", f"/api/chats/{chat}")["turn_id"] is None, 60)

        while ok("GET", f"/api/files/{file}")["status"] == "reading":
            assert time.monotonic() - began < 540
            ok("POST", f"/api/chats/{talk}/messages", json={"text": "Tell me slowly", "file_ids": []})
            ok("POST", f"/api/chats/{web}/messages", json={"text": f"search for field sites, round {rounds}", "file_ids": []})
            finish(web)
            finish(talk)
            rounds += 1
        took = time.monotonic() - began
        until(lambda: "parser" not in memory_of(pid), 5)
    finally:
        done.set()
        watcher.join()

    read = ok("GET", f"/api/files/{file}")
    last = ok("GET", f"/api/chats/{web}")["messages"][-1]
    peak = max(seen, key=lambda sizes: sum(sizes.values()))
    print(f"\npeak {sum(peak.values()) / 1e9:.2f} GB {peak}, {took:.0f} s, {rounds} rounds, {read['tokens']} tokens")
    assert (read["status"], read["note"]) == ("ready", "")  # all of it was read by Docling, not by the way out
    assert last["status"] == "done" and len(last["sources"]) > 3
    assert rounds >= 2 and "parser" in peak
    assert sum(peak.values()) < 5e9
