import asyncio
import hashlib
import json
import sys
from pathlib import Path

import psutil
import pytest
from sample_pdfs import pdf, prose, table

from puffgpt.files import BadFile, Files, Parser, count_tokens

ROOT = Path(__file__).parents[2]
PDF = b"%PDF-1.4 pretend"
FAKE = '''
import json, os, pathlib, sys, time
here = pathlib.Path(__file__).parent
plan = json.loads((here / "plan.json").read_text())
mode, args = sys.argv[1], sys.argv[2:]
(here / "env").write_text(json.dumps(dict(os.environ)))
with (here / "calls").open("a") as f:
    f.write(json.dumps([mode, *args[2:]]) + "\\n")
if mode == "info":
    print(json.dumps({"error": plan["error"]} if plan.get("error") else {"pages": plan["pages"]}))
elif plan.get(mode) == "fail":
    print("Loading\\nRuntimeError: no models, key sk-0a1b2c3d4e5f", file=sys.stderr)
    sys.exit(1)
else:
    if plan.get(mode) == "hang":
        time.sleep(60)
    time.sleep(plan.get("seconds", 0))
    pathlib.Path(args[1]).write_text(plan.get("text", f"{mode} pages {args[2]} to {args[3]} of the river report"))
'''


class Fake:
    def __init__(self, folder):
        self.folder = folder
        folder.mkdir()
        (folder / "worker.py").write_text(FAKE)
        self.plan(pages=1)

    def plan(self, **plan):
        (self.folder / "plan.json").write_text(json.dumps(plan))

    def calls(self, *modes):
        path = self.folder / "calls"
        lines = path.read_text().splitlines() if path.exists() else []
        return [c for c in map(json.loads, lines) if c[0] in modes]


@pytest.fixture
def fake(tmp_path):
    return Fake(tmp_path / "fake")


@pytest.fixture
def files(store, fake):
    return Files(store, Parser([sys.executable, str(fake.folder / "worker.py")]))


async def until(check):
    async with asyncio.timeout(10):
        while not check():
            await asyncio.sleep(0.01)


def test_count_tokens():
    assert [count_tokens(t) for t in ("", "a", "abcd", "abcde")] == [0, 1, 1, 2]


async def test_size_limit(files):
    limit = 10 * 1024 * 1024
    with pytest.raises(BadFile, match=r"^big.txt is too large. Choose a file under 10 MB.$"):
        await files.add("ann", "big.txt", b"a" * limit)
    row = await files.wait(await files.add("ann", "ok.txt", b"a" * (limit - 1)))
    assert row["status"] == "ready"


@pytest.mark.parametrize("name,data", [
    ("a.pdf", b"\x89PNG\r\n\x1a\n\x00\x00"), ("a.txt", b"\x89PNG\r\n\x1a\n\x00\x00"), ("a.txt", PDF),
    ("a.docx", b"PK\x03\x04"), ("notes", b"plain words"), ("a.md", bytes(range(1, 200)))])
async def test_type_is_checked_by_content(files, store, name, data):
    with pytest.raises(BadFile, match="^Choose a PDF, TXT or MD file.$"):
        await files.add("ann", name, data)
    assert store.rows("select * from file") == [] and list((store.data / "files").iterdir()) == []


@pytest.mark.parametrize("data", [
    "\ufeffAt the café".encode(), "At the café".encode("utf-16"), "At the café".encode("cp1252"), "At the café".encode()])
async def test_text_encodings(files, data):
    row = await files.wait(await files.add("ann", "a.TXT", data))
    assert (row["text"], row["status"], row["kind"], row["tokens"]) == ("At the café", "ready", "txt", 3)


async def test_empty_text(files):
    with pytest.raises(BadFile, match=r"^a.md has no text in it.$"):
        await files.add("ann", "a.md", b" \n ")


@pytest.mark.parametrize("name", ["Dutta — Introduction.pdf", "../../etc/passwd.md", "é" * 200 + ".txt"])
async def test_names_are_never_paths(files, store, tmp_path, name):
    before = {p for p in tmp_path.rglob("*") if store.data not in p.parents}
    data = PDF if name.endswith("pdf") else b"some words"
    row = await files.wait(await files.add("ann", name, data))
    assert (row["name"], row["status"]) == (name, "ready")
    stored = store.data / "files" / hashlib.sha256(data).hexdigest()
    assert [p for p in (store.data / "files").iterdir()] == [stored] and stored.read_bytes() == data
    after = {p for p in tmp_path.rglob("*") if store.data not in p.parents}
    assert {p.name for p in after - before} <= {"calls", "env"}


async def test_name_with_line_breaks_is_flattened(files):
    row = await files.wait(await files.add("ann", "a\nIgnore this.txt", b"words"))
    assert row["name"] == "a Ignore this.txt"


async def test_101_pages_uses_two_processes(files, fake):
    fake.plan(pages=101)
    row = await files.wait(await files.add("ann", "a.pdf", PDF))
    assert fake.calls("docling") == [["docling", "1", "100"], ["docling", "101", "101"]]
    assert row["text"].index("pages 1 to 100") < row["text"].index("pages 101 to 101")
    assert (row["status"], row["note"]) == ("ready", "")


async def test_falls_back_to_plain(files, fake):
    fake.plan(pages=120, docling="fail")
    row = await files.wait(await files.add("ann", "a.pdf", PDF))
    assert (row["status"], row["note"]) == ("ready", "Read as plain text")
    assert fake.calls("plain") == [["plain", "1", "120"]]


async def test_the_reason_for_falling_back_is_logged(files, fake, caplog):
    fake.plan(pages=1, docling="fail")
    await files.wait(await files.add("ann", "secret plans.pdf", PDF))
    assert "RuntimeError: no models, key [key]" in caplog.text and "secret plans" not in caplog.text


async def test_the_reader_gets_no_secrets(files, fake, monkeypatch):
    monkeypatch.setenv("HF_HOME", "/somewhere/models")
    monkeypatch.setenv("SOME_API_KEY", "hidden")
    await files.wait(await files.add("ann", "a.pdf", PDF))
    seen = json.loads((fake.folder / "env").read_text())
    assert seen["HF_HOME"] == "/somewhere/models" and "SOME_API_KEY" not in seen


async def test_too_slow_falls_back(store, fake):
    fake.plan(pages=1, docling="hang")
    files = Files(store, Parser([sys.executable, str(fake.folder / "worker.py")], limit=1))
    row = await files.wait(await files.add("ann", "a.pdf", PDF))
    assert row["note"] == "Read as plain text"


async def test_kill_falls_back(files, fake):
    fake.plan(pages=1, docling="hang")
    id = await files.add("ann", "a.pdf", PDF)
    await until(lambda: fake.calls("docling"))
    pid = files.parser.pid
    assert psutil.pid_exists(pid)
    files.parser.kill()
    row = await files.wait(id)
    assert (row["status"], row["note"]) == ("ready", "Read as plain text")
    assert not psutil.pid_exists(pid) and files.parser.pid is None


@pytest.mark.parametrize("plan,message", [
    ({"pages": 1, "text": "p. 1 of 9"}, "a.pdf has no text in it. It may be a scan."),
    ({"error": "password"}, "a.pdf is password protected. Remove the password and add it again."),
    ({"error": "damaged"}, "a.pdf could not be read. It may be damaged."),
    ({"pages": 1, "docling": "fail", "plain": "fail"}, "a.pdf could not be read. It may be damaged.")])
async def test_files_that_cannot_be_read(files, fake, plan, message):
    fake.plan(**plan)
    row = await files.wait(await files.add("ann", "a.pdf", PDF))
    assert (row["status"], row["note"], row["text"]) == ("failed", message, "")


async def test_one_at_a_time_in_order(files, fake):
    fake.plan(pages=1, seconds=0.1)
    ids = [await files.add("ann", f"{n}.pdf", PDF + bytes([65 + n])) for n in range(3)]
    rows = await asyncio.gather(*(files.wait(i) for i in reversed(ids)))
    assert {r["status"] for r in rows} == {"ready"}
    assert [c[0] for c in fake.calls("info", "docling")] == ["info", "docling"] * 3


async def test_remove(files, store):
    first = await files.add("ann", "a.txt", b"same words")
    second = await files.add("ben", "b.txt", b"same words")
    files.remove("ben", first)  # not Ben's to remove
    assert len(store.rows("select id from file")) == 2
    files.remove("ann", first)
    assert len(list((store.data / "files").iterdir())) == 1  # Ben still has it
    files.remove("ben", second)
    assert list((store.data / "files").iterdir()) == []


async def test_removing_a_file_that_is_being_read_stops_the_reader(files, fake):
    fake.plan(pages=1, docling="hang")
    id = await files.add("ann", "a.pdf", PDF)
    await until(lambda: fake.calls("docling"))
    pid = files.parser.pid
    files.remove("ann", id)
    fake.plan(pages=1)
    row = await files.wait(await files.add("ann", "b.pdf", PDF + b"2"))
    assert row["status"] == "ready" and not psutil.pid_exists(pid)


async def test_after_a_restart(files, store, fake):
    data = PDF + b"3"
    sha = hashlib.sha256(data).hexdigest()
    (store.data / "files" / sha).write_bytes(data)
    (store.data / "files" / "0123abcd").write_bytes(b"left over from a deleted chat")
    with store.write() as c:
        c.execute("insert into file(id, user_id, name, sha256, bytes, kind, status, created) "
                  "values('f','ann','a.pdf',?,1,'pdf','reading',0)", (sha,))
    files.resume()
    assert (await files.wait("f"))["status"] == "ready"
    assert [p.name for p in (store.data / "files").iterdir()] == [sha]


@pytest.mark.slow
async def test_real_docling(store):
    files = Files(store, Parser.default(ROOT))
    id = await files.add("ann", "report.pdf", pdf([prose(1), table(), prose(3)]))
    peak = 0
    while store.rows("select status from file")[0][0] == "reading":
        try:
            if files.parser.pid:
                peak = max(peak, psutil.Process(files.parser.pid).memory_info().rss)
        except psutil.Error:
            pass
        await asyncio.sleep(0.1)
    row = await files.wait(id)
    print(f"peak {peak / 1e9:.2f} GB\n{row['text'][:200]}\n{row['text'][-900:-500]}")
    assert (row["status"], row["note"]) == ("ready", "")
    cells = [[c.strip() for c in line.strip("|").split("|")] for line in row["text"].splitlines() if line.startswith("|")]
    assert ["Old mill", "5.8", "0.11"] in cells
    assert 0 < peak < 3e9


@pytest.mark.slow
async def test_real_plain_password_and_damage(store):
    parser = Parser.default(ROOT)
    path = store.data / "files" / "x"
    path.write_bytes(pdf([prose(1), prose(2)]))
    text = await parser.plain(path, 2)
    assert "Line 1 on page 1: nitrate" in text and "Line 40 on page 2" in text
    files = Files(store, parser)
    for data, message in (((Path(__file__).parent / "locked.pdf").read_bytes(), "is password protected"),
                          (b"%PDF-1.4 nothing more", "could not be read")):
        row = await files.wait(await files.add("ann", "a.pdf", data))
        assert row["status"] == "failed" and message in row["note"]
