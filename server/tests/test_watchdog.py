import os
import subprocess
import sys

import psutil
import pytest

from puffgpt.watchdog import Watchdog, memory_of


class Reader:
    pid = 41
    killed = 0

    def kill(self):
        self.killed += 1


class Model:
    loaded = True
    unloaded = 0

    def unload(self):
        self.unloaded += 1
        self.loaded = False


@pytest.fixture
def dog():
    dog = Watchdog(Reader(), Model(), lambda: dog.now)
    dog.now = {"server": 1.0e9}
    return dog


def test_under_the_limit(dog):
    dog.now = {"server": 1.5e9, "parser": 2.8e9, "ngrok": 0.1e9}
    dog.tick()
    assert dog.parser.killed == dog.embedder.unloaded == 0 and dog.peak == pytest.approx(4.4e9)


def test_the_reader_goes_first(dog):
    dog.now = {"server": 1.5e9, "parser": 3.1e9}
    dog.tick()
    assert (dog.parser.killed, dog.embedder.unloaded) == (1, 0)
    dog.tick()  # still too much, and the same reader: do not kill it again, let go of the model
    assert (dog.parser.killed, dog.embedder.unloaded) == (1, 1)
    dog.parser.pid = 42
    dog.tick()
    assert (dog.parser.killed, dog.embedder.unloaded) == (2, 1)


def test_without_a_reader_the_model_goes(dog):
    dog.parser.pid, dog.now = None, {"server": 4.6e9}
    dog.tick()
    dog.tick()
    assert (dog.parser.killed, dog.embedder.unloaded) == (0, 1)


def test_real_memory_counts_children():
    code = "x = bytearray(200_000_000)\nfor i in range(0, len(x), 4096): x[i] = 1\nprint('ready', flush=True)\ninput()"
    before = memory_of(os.getpid())
    child = subprocess.Popen([sys.executable, "-c", code, "worker.py"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        child.stdout.readline()
        now = memory_of(os.getpid())
        assert now["parser"] - before.get("parser", 0) > 190e6 and now["server"] > 20e6
    finally:
        child.communicate(b"\n")


def test_memory_of_a_process_that_is_gone():
    child = subprocess.Popen([sys.executable, "-c", ""])
    child.wait()
    assert not psutil.pid_exists(child.pid) and memory_of(child.pid) == {}
