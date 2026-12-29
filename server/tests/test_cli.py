import json
import logging
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psutil
import pytest

from puffgpt import cli
from puffgpt.auth import Accounts
from puffgpt.cli import Tunnel, main, set_up_logs
from puffgpt.config import load_settings

GOOD = "river stones 2027"
START = "import sys; from pathlib import Path; from puffgpt.cli import main; sys.exit(main(sys.argv[2:], repo=Path(sys.argv[1])))"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Home:
    """A repository folder of its own, with a stand-in for ngrok and an address where no TAMU answers."""

    def __init__(self, tmp):
        self.repo, self.bin, self.port, self.running = tmp / "repo", tmp / "bin", free_port(), []
        (self.repo / "web/dist").mkdir(parents=True)
        (self.repo / "web/dist/index.html").write_text("<!doctype html><title>Puffgpt</title>")
        self.bin.mkdir()
        self.env(data=tmp / "data")
        (self.repo / "tamu.env").write_text("TAMUS_API_BASE_URL=http://127.0.0.1:9\nTAMUS_API_KEY1=sk-fake-one\nTAMUS_API_KEY2=sk-fake-two\n")
        fake = self.bin / "ngrok"
        fake.write_text(f'#!/bin/sh\necho "$$ $*" >> "{self.bin}/calls"\n[ -f "{self.bin}/fail" ] && cat "{self.bin}/fail" && exit 1\nexec sleep 60\n')
        fake.chmod(0o755)
        (self.bin / "caffeinate").write_text(f'#!/bin/sh\necho "$*" > "{self.bin}/awake"\n')
        (self.bin / "caffeinate").chmod(0o755)

    def env(self, data, domain="puff.ngrok.app"):
        (self.repo / ".env").write_text(f"PUFFGPT_DATA={data}\nSESSION_SECRET={'s' * 43}\nPUFFGPT_PORT={self.port}\n"
                                        + (f"NGROK_DOMAIN={domain}\n" if domain else ""))

    @property
    def accounts(self):
        s = load_settings(self.repo)
        return Accounts(s.accounts, s.session_secret)

    def join(self, name):
        return self.accounts.sign_up(name, GOOD, self.accounts.new_code())

    def calls(self):
        path = self.bin / "calls"
        return [line.split(" ", 1) for line in path.read_text().splitlines()] if path.exists() else []

    def start(self, *args):
        process = subprocess.Popen([sys.executable, "-c", START, str(self.repo), "serve", *args], text=True, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}"},
                                   start_new_session=True)
        self.running.append(process)
        self.until(lambda: process.poll() is not None or self.answers())
        assert process.poll() is None, process.stdout.read()
        return process

    def answers(self):
        try:
            return httpx.get(f"http://127.0.0.1:{self.port}/").status_code == 401
        except httpx.HTTPError:
            return False

    @staticmethod
    def until(done, seconds=15):
        end = time.monotonic() + seconds
        while not done():
            assert time.monotonic() < end, "waited too long"
            time.sleep(0.05)

    def close(self):
        for process in self.running:
            if process.poll() is None:
                process.kill()
            process.wait()
        for pid, _ in self.calls():
            if alive(int(pid)):
                os.kill(int(pid), signal.SIGKILL)


def alive(pid):
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


@pytest.fixture
def home(tmp_path):
    home = Home(tmp_path)
    yield home
    home.close()


# Commands that only answer

def test_serve_refuses_without_vault(home, capsys):
    home.env(data="/Volumes/NoSuchDrive-puffgpt-test/puffgpt")
    assert main(["serve"], repo=home.repo) == 1
    assert capsys.readouterr().out == "Vault is not connected. Plug it in and run puffgpt serve again.\n"
    assert not Path("/Volumes/NoSuchDrive-puffgpt-test").exists()


def test_signup_code(home, capsys):
    assert main(["signup-code"], repo=home.repo) == 0
    out = capsys.readouterr().out
    code = out.split("Sign-up code: ")[1].split()[0]
    assert "works once" in out and "24 hours" in out and code not in home.accounts.path.read_text()
    assert home.accounts.sign_up("Ann", GOOD, code)
    home.join("Ben")
    assert main(["signup-code"], repo=home.repo) == 1
    assert capsys.readouterr().out == "Both accounts exist.\n"


def test_reset_password(home, capsys, monkeypatch):
    ann = home.join("Ann")
    session = home.accounts.session(ann)
    typed = []
    monkeypatch.setattr(cli, "getpass", lambda _: typed.pop(0))
    for given, words in ((["a" * 11] * 2, "Use at least 12 characters."), (["new river stones", "other"], "Those two did not match.")):
        typed[:] = given
        assert main(["reset-password", "Ann"], repo=home.repo) == 1
        assert capsys.readouterr().out.strip() == words and home.accounts.read(session)
    typed[:] = ["new river stones"] * 2
    assert main(["reset-password", "ann"], repo=home.repo) == 0
    assert "new river stones" not in capsys.readouterr().out + home.accounts.path.read_text()
    assert home.accounts.read(session) is None and home.accounts.log_in("Ann", "new river stones")
    assert main(["reset-password", "Cy"], repo=home.repo) == 1
    assert capsys.readouterr().out == "Nobody has that name.\n"


def test_status_when_stopped(home, capsys):
    home.join("Ann")
    assert main(["status"], repo=home.repo) == 0
    out = capsys.readouterr().out
    assert "Puffgpt is not running." in out and "Accounts: 1 of 2" in out and "TAMU keys: 2" in out and "LANGSEARCH_API_KEY" in out
    assert "sk-fake" not in out


def test_setup(home, capsys, monkeypatch, tmp_path):
    from puffgpt.retrieval import Embedder

    python = home.repo / "parser/.venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/sh\necho "$*" > "{tmp_path}/asked"\n')
    python.chmod(0o755)
    embedded = []
    monkeypatch.setattr(Embedder, "embed", lambda self, texts: embedded.append(texts))
    assert main(["setup"], repo=home.repo) == 0
    assert (tmp_path / "asked").read_text().split() == ["-I", str(home.repo / "parser/worker.py"), "fetch"]
    assert embedded and "Everything is ready" in capsys.readouterr().out


# ngrok

def test_ngrok_command():
    assert Tunnel("puff.ngrok.app", 8321).command == [
        "ngrok", "http", "--url=https://puff.ngrok.app", "--inspect=false", "--log=stdout", "--log-format=json", "127.0.0.1:8321"]


async def test_ngrok_is_started_again(home, monkeypatch, caplog):
    monkeypatch.setenv("PATH", f"{home.bin}:{os.environ['PATH']}")
    (home.bin / "fail").write_text('{"err":"bad\\nYour authtoken: 2abcSECRET\\r\\n\\r\\nERR_NGROK_4018\\r\\n"}\n{"err":"ERR_NGROK_9999"}\n')
    said, waits = [], []

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 9:
            raise EOFError

    with pytest.raises(EOFError):
        await Tunnel("puff.ngrok.app", home.port, say=said.append, sleep=sleep).run()
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60, 60] and len(home.calls()) == 9
    assert len(said) == 2  # each problem is told once
    assert "ngrok config add-authtoken" in said[0] and "err_ngrok_9999" in said[1]
    assert "SECRET" not in str(said) + caplog.text


async def test_ngrok_not_installed(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    said = []
    await Tunnel("puff.ngrok.app", 1, say=said.append).run()
    assert said == ["ngrok is not installed, so Puffgpt is only open on this Mac. Run: brew install ngrok"]


# The server itself

def test_serve(home, capsys):
    process = home.start()
    home.until(home.calls)
    pid, args = home.calls()[0]
    assert "--url=https://puff.ngrok.app" in args and args.endswith(f"127.0.0.1:{home.port}")
    home.until(lambda: (home.bin / "awake").exists())
    assert (home.bin / "awake").read_text().split() == ["-i", "-w", str(process.pid)]
    listening = {c.laddr.ip for c in psutil.Process(process.pid).net_connections() if c.status == "LISTEN"}
    assert listening == {"127.0.0.1"}

    assert main(["status"], repo=home.repo) == 0
    out = capsys.readouterr().out
    assert f"http://localhost:{home.port}" in out and "https://puff.ngrok.app" in out and "server" in out and "Vault: connected" in out
    assert stat.S_IMODE((home.repo / "running.json").stat().st_mode) == 0o600

    second = subprocess.run([sys.executable, "-c", START, str(home.repo), "serve"], capture_output=True, text=True)
    assert (second.returncode, second.stdout) == (1, "Puffgpt is already running.\n")
    assert (home.repo / "running.json").exists()

    process.send_signal(signal.SIGINT)
    said = process.communicate(timeout=10)[0]
    assert process.returncode == 0 and "Traceback" not in said
    assert "Sign-up code: " in said and f"http://localhost:{home.port}" in said and "https://puff.ngrok.app" in said
    assert not alive(int(pid)) and not (home.repo / "running.json").exists()


@pytest.mark.parametrize("sign", [signal.SIGTERM, signal.SIGHUP])
def test_other_ways_to_stop(home, sign):
    process = home.start()
    home.until(home.calls)
    process.send_signal(sign)
    assert process.wait(10) == 0 and not alive(int(home.calls()[0][0]))


def test_an_ngrok_left_behind_is_stopped(home):
    process = home.start()
    home.until(lambda: json.loads((home.repo / "running.json").read_text()).get("ngrok"))
    left = json.loads((home.repo / "running.json").read_text())["ngrok"]["pid"]
    home.until(home.calls)
    process.kill()
    process.wait()
    assert alive(left)
    home.start()
    assert not alive(left)


def test_local_only(home):
    home.join("Ann")
    process = home.start("--local")
    process.send_signal(signal.SIGINT)
    said = process.communicate(timeout=10)[0]
    assert home.calls() == [] and "ngrok" not in said and "Sign-up code" not in said


def test_without_a_domain(home):
    home.env(data=home.repo.parent / "data", domain=None)
    process = home.start()
    process.send_signal(signal.SIGINT)
    assert "NGROK_DOMAIN" in process.communicate(timeout=10)[0] and home.calls() == []


def test_port_in_use(home):
    with socket.socket() as s:
        s.bind(("127.0.0.1", home.port))
        s.listen()
        done = subprocess.run([sys.executable, "-c", START, str(home.repo), "serve"], capture_output=True, text=True, timeout=20)
    assert (done.returncode, done.stdout) == (1, f"Port {home.port} is in use by another program. Close it and run puffgpt serve again.\n")


# Logs

@pytest.fixture
def logs(tmp_path):
    root = logging.getLogger()
    before = root.handlers[:], root.level
    yield tmp_path / "logs", set_up_logs(tmp_path / "logs")
    for handler in root.handlers:
        if handler not in before[0]:
            handler.close()
    root.handlers[:], root.level = before


def test_logs(logs):
    folder, handler = logs
    folder.mkdir()
    assert (handler.maxBytes, handler.backupCount) == (5_000_000, 5)
    log = logging.getLogger("puffgpt.test")
    log.info("key 9 said: %s", "bad key sk-abcdef123456")
    logging.getLogger("httpx").info("GET https://private.example")
    try:
        raise ValueError("private words")
    except ValueError:
        log.exception("it broke")
    text = (folder / "puffgpt.log").read_text()
    assert "key 9 said: bad key [key]" in text and "it broke (ValueError at test_cli.py:" in text
    assert "private" not in text


def test_logs_survive_a_missing_drive(logs, capsys):
    folder, handler = logs
    log = logging.getLogger("puffgpt.test")
    log.warning("nobody hears this")
    folder.mkdir()
    log.warning("one")
    folder.rename(folder.with_name("away"))
    (folder.with_name("away") / "puffgpt.log").unlink()
    folder.mkdir()
    handler.stream.close()  # as when the drive was pulled out
    log.warning("lost")
    log.warning("two")
    assert "two" in (folder / "puffgpt.log").read_text() and capsys.readouterr().err == ""
