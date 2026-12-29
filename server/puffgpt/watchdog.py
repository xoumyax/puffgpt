"""Keeps Puffgpt under its memory limit, since macOS has no dependable limit of its own."""

from __future__ import annotations

import ctypes
import logging
from collections.abc import Callable
from typing import Protocol

import psutil

log = logging.getLogger(__name__)

LIMIT = 4.5e9
EVERY = 2


class Reader(Protocol):
    pid: int | None

    def kill(self) -> None: ...


class Model(Protocol):
    loaded: bool

    def unload(self) -> None: ...


class _Usage(ctypes.Structure):
    """rusage_info_v0 from macOS's sys/resource.h"""

    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(name, ctypes.c_uint64) for name in (
        "user", "system", "idle_wakeups", "interrupt_wakeups", "pageins", "wired", "resident", "footprint", "started", "ended")]


try:
    _ask = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage
except (OSError, AttributeError):
    _ask = None


def _size(process: psutil.Process) -> int:
    """The larger of what is in memory now and what macOS charges for, which includes compressed memory."""
    resident, usage = process.memory_info().rss, _Usage()
    if _ask and _ask(process.pid, 0, ctypes.byref(usage)) == 0:
        return max(resident, usage.footprint)
    return resident


def _part(process: psutil.Process) -> str:
    if process.name() == "ngrok":
        return "ngrok"
    return "parser" if any(a.endswith("worker.py") for a in process.cmdline()) else "other"


def memory_of(pid: int) -> dict[str, int]:
    """Bytes used by the server with this process id and by everything it started."""
    try:
        server = psutil.Process(pid)
        sizes = {"server": _size(server)}
        children = server.children(recursive=True)
    except psutil.Error:
        return {}
    for child in children:
        try:
            part = _part(child)
            sizes[part] = sizes.get(part, 0) + _size(child)
        except psutil.Error:
            pass  # it ended meanwhile
    return sizes


class Watchdog:
    def __init__(self, parser: Reader, embedder: Model, measure: Callable[[], dict[str, int]], limit: float = LIMIT) -> None:
        self.parser, self.embedder = parser, embedder
        self._measure, self._limit = measure, limit
        self._killed: int | None = None
        self.peak = 0

    def tick(self) -> None:
        sizes = self._measure()
        total = sum(sizes.values())
        self.peak = max(self.peak, total)
        if total <= self._limit:
            return
        pid = self.parser.pid
        if pid and pid != self._killed:
            log.warning("Memory is at %.1f GB: stopping the PDF reader (%s)", total / 1e9, _told(sizes))
            self._killed = pid
            self.parser.kill()
        elif self.embedder.loaded:
            log.warning("Memory is at %.1f GB: letting go of the search model (%s)", total / 1e9, _told(sizes))
            self.embedder.unload()


def _told(sizes: dict[str, int]) -> str:
    return ", ".join(f"{part} {size / 1e6:.0f} MB" for part, size in sizes.items())
